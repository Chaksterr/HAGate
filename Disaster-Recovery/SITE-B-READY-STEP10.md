# Site B — get ready for Step 10 (disaster drill)

> For the **Site B partner**. Step 10 = Ahmed switches off **all of Site A**, and **Site B must serve the website**.
> Today Site B cannot do that yet. This guide lists everything to finish, in order.

---

## 1. Where Site B is today (checked from Site A through the tunnel, 2026-12-11)

| Check | Result | Meaning |
|---|---|---|
| `http://10.15.15.7` | `200`, **Apache/2.4.52** | still the **v1** website (Apache), not k3s |
| `10.15.15.7:6443` (k3s API) | refused | **no k3s server** yet |
| `http://10.15.15.9` | no answer | **no k3s worker VM** yet |
| `http://10.15.15.100` (VIP) / `http://192.168.1.50` | `404` | HAProxy answers but there is no website behind it |
| `10.15.15.7:22` from Site A | **succeeds** | the old **allow-all** IPsec rule is still on (B1 only allows `.8:22`) |
| Replication B ← A | ✅ connected | Step 7 OK |
| Backups A → B | ✅ file arrived | Step 8 OK (restore test still to do) |
| DNS `www.hagate.lab` on B | ✅ `192.168.1.11`, TTL 60 | Step 9 OK |

**Goal:** `curl -s http://192.168.1.50 | grep title` → `<title>Employee Directory - Site B</title>`

```
Today:   visitor → OPNsense B → HAProxy B → (nothing) → 404 ❌
Needed:  visitor → OPNsense B → HAProxy B → k3s (.7 + .9) → web pods → MySQL B → page ✅
```

---

## 2. The to-do list

| # | What | Time |
|---|---|---|
| A | Finish Step 7 and 8 checks | 5 min |
| B | Disable the allow-all IPsec rule | 2 min |
| C | Build Site B's k3s + website + monitoring (Steps 2–5) with Ahmed's Ansible roles | 1–2 h |
| D | Final checks → tell Ahmed "B is ready" | 5 min |

---

## A. Finish Step 7 and Step 8 (checks only)

```bash
vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G' | grep -E 'Running:|Behind'"
```
✅ `Yes`, `Yes`, `0`
```bash
vagrant ssh siteb-mysql -c "sudo mysql -e 'SELECT id,name FROM appdb.employees'"
```
✅ 4 employees, including **Test Replication**

Restore test (Step 8), with Ansible (see [SITE-B-STEP8-GUIDE.md](SITE-B-STEP8-GUIDE.md)):
```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags restore_test --limit db
```
✅ `4` + the seconds → send the screenshot to Ahmed.

---

## B. Disable the allow-all IPsec rule (OPNsense B)

**Firewall → Rules → IPsec encapsulation** (or *IPsec*):
1. Check that **B1** (`10.0.2.8 → 10.15.15.8` TCP 22), **B2** (`10.0.2.0/24 → 10.15.15.100` TCP 80) and **B3** (ICMP) exist.
2. Find the old rule **source any / destination any / port any** → click it → **untick Enabled** → Save → **Apply**.

Test (Ahmed runs it): `vagrant ssh sitea-mysql -c "nc -zv -w3 10.15.15.7 22"` → must now **time out** ✅,
and the backups must still work: `vagrant ssh sitea-mysql -c "sudo ssh backup@10.15.15.8 hostname"` → `siteb-mysql` ✅.

---

## C. Build Site B's k3s with Ahmed's roles (same as Site A Steps 2–5)

### C1. Files to get from Ahmed (USB key or shared folder)

| From Ahmed | Put it in (your side) |
|---|---|
| `offline/k3s/` (`k3s`, `install.sh`, `k3s-airgap-images-amd64.tar.zst`) | your `offline/k3s/` |
| `offline/images/` (`hagate-web.tar`, `monitoring.tar`) | your `offline/images/` |
| `site-a/ansible/roles/k3s_files`, `k3s_server`, `k3s_agent`, `k8s_apps` | your `ansible/roles/` |
| `site-a/k8s/web.yaml`, `site-a/k8s/monitoring.yaml` | your `k8s/` (next to `ansible/`) |

### C2. New VM `siteb-k3s-agent` (the worker)
In your Vagrantfile `LAB` table add the worker, and give `siteb-web` 2 GB (k3s needs it):
```ruby
"siteb-web"       => { ip: "10.15.15.7", net: "siteB-lan", memory: 2048 },
"siteb-k3s-agent" => { ip: "10.15.15.9", net: "siteB-lan", memory: 2048 },
```
```bash
vagrant up siteb-k3s-agent
vagrant reload siteb-web            # to get the 2 GB
vagrant ssh-config siteb-k3s-agent | grep -E "Port|IdentityFile"
```

### C3. `ansible/inventory.ini` — new group
```ini
[k3s_agent]
siteb-k3s-agent lan_ip=10.15.15.9 ansible_port=<Port from ssh-config> ansible_ssh_private_key_file=<IdentityFile from ssh-config>
```
Then run your `network.yml` on it (on Site B it also writes the LAN IP):
```bash
ansible-playbook -i ansible/inventory.ini ansible/network.yml --limit siteb-k3s-agent
```

### C4. `ansible/group_vars/all.yml` — add
```yaml
# v2 - k3s installed offline
k3s_agent_ip: 10.15.15.9
offline_dir: "{{ playbook_dir }}/../../offline"   # adapt: the folder where you put offline/
k8s_dir: "{{ playbook_dir }}/../k8s"
k3s_server_ip: "{{ web_ip }}"
k3s_images:
  - hagate-web.tar
  - monitoring.tar
```
(`offline_dir` may already exist from Step 7: keep only one.)

### C5. `ansible/site.yml` — replace the "Web server" play by these 3 plays
```yaml
# v2: the website runs in k3s (the "web" role is no longer played;
# its template index.php.j2 is reused by k8s_apps)
- name: k3s server
  hosts: web
  become: true
  roles:
    - role: k3s_files
      tags: [k3s]
    - role: k3s_server
      tags: [k3s]

- name: k3s agent
  hosts: k3s_agent
  become: true
  roles:
    - role: k3s_files
      tags: [k3s]
    - role: k3s_agent
      tags: [k3s]

- name: Apps in k3s
  hosts: web
  become: true
  roles:
    - role: k8s_apps
      tags: [apps]
```
Keep `roles/web/` in the folder: `k8s_apps` uses its `templates/index.php.j2` (it shows `Site {{ site_id }}` → **Site B**).

### C6. HAProxy → both k3s nodes
In `roles/haproxy/templates/haproxy.cfg.j2`, the backend servers become:
```
    server k3s-server {{ web_ip }}:80 check
    server k3s-agent  {{ k3s_agent_ip }}:80 check
```
(keep your own `check inter/fall/rise` options if you have some).

### C7. MySQL users for the worker ⚠️ (by hand, because B is a read-only replica)
Your `mysql` role **skips** the user task on a replica, and B is `super_read_only`.
So add the users once by hand, **without writing them in B's diary** (`sql_log_bin=0`):
```bash
vagrant ssh siteb-mysql
```
```bash
sudo mysql <<'EOF'
SET GLOBAL super_read_only = OFF;
SET SESSION sql_log_bin = 0;
CREATE USER IF NOT EXISTS 'app'@'10.15.15.9' IDENTIFIED BY 'app123';
GRANT ALL PRIVILEGES ON appdb.* TO 'app'@'10.15.15.9';
CREATE USER IF NOT EXISTS 'exporter'@'10.15.15.7' IDENTIFIED BY 'exporter123' WITH MAX_USER_CONNECTIONS 3;
CREATE USER IF NOT EXISTS 'exporter'@'10.15.15.9' IDENTIFIED BY 'exporter123' WITH MAX_USER_CONNECTIONS 3;
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'10.15.15.7';
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'10.15.15.9';
SET GLOBAL super_read_only = ON;
EOF
sudo mysql -e "SELECT user,host FROM mysql.user WHERE user IN ('app','exporter'); SELECT @@super_read_only"
```
✅ `app` from `.7` and `.9`, `exporter` from `.7` and `.9`, `super_read_only = 1`.

Why: the web pods connect to MySQL **with their node IP** (`.7` or `.9`).
Note: on a normal day the B website can **show** the employees but **not add** (B is read-only). That is correct: B is passive. In Step 10, after the promotion, adding works.

### C8. `k8s/monitoring.yaml` — Site B values

| Line | Site A value | Site B value |
|---|---|---|
| `site: A` (Prometheus external label, ~line 31) | `A` | **`B`** |
| node-exporter targets (~line 43) | `'10.0.2.7:9100', '10.0.2.9:9100'` | **`'10.15.15.7:9100', '10.15.15.9:9100'`** |
| blackbox target (~line 54) + label | `http://10.0.2.100`, `site: A` | **`http://10.15.15.100`**, **`site: B`** |
| the commented block "On SITE B only" (~line 59) | commented | **un-comment it**: probe `http://10.0.2.100` with `site: A` |
| `--mysqld.address` (~line 237) | `10.0.2.8:3306` | **`10.15.15.8:3306`** |

The un-commented probe is **the watcher of Site A living on Site B**: on disaster day, B's Prometheus sees `SiteDown{site="A"}` → that is the **DETECT** step of Step 10. (It works thanks to rule A2 on OPNsense A.)

`k8s/web.yaml`: copy as is (no IP inside).

### C9. Run
```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml --syntax-check
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags k3s,apps,haproxy --check
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags k3s,apps,haproxy
```
✅ `failed=0`. The `k3s_server` role stops Apache on `.7` by itself (Traefik takes port 80).

---

## D. Final checks — "Site B is ready"

| # | Command | ✅ Expected |
|---|---|---|
| 1 | `vagrant ssh siteb-web -c "sudo kubectl get nodes"` | `siteb-web` + `siteb-k3s-agent` **Ready** |
| 2 | `vagrant ssh siteb-web -c "sudo kubectl -n hagate get pods -o wide"` | 2 `web` pods **Running**, one per node |
| 3 | `curl -s http://192.168.1.50 \| grep title` | `Employee Directory - Site B` |
| 4 | same page | the **4 employees** (read from B's replica) |
| 5 | Prometheus B *Status → Targets* (`http://10.15.15.7:30090` via tunnel) | targets up, incl. **blackbox `site="A"`** |
| 6 | `SHOW REPLICA STATUS` on B | still `Yes / Yes` |
| 7 | Ahmed: `nc -zv -w3 10.15.15.7 22` | times out (allow-all disabled) |

📸 Screenshots: `kubectl get nodes`, the page with "Site B", Prometheus targets.

When 1–7 are ✅ → tell Ahmed **"Site B is ready"** → **Step 10**.

---

## If something fails

| Symptom | Fix |
|---|---|
| agent `not authorized` / never joins | token: let Ansible read it (the roles do); check `10.15.15.7:6443` reachable from `.9` |
| nodes use `10.0.2.15` / `192.168.x` IP | `--node-ip` comes from `web_ip` / `k3s_agent_ip` and `--flannel-iface {{ lan_iface }}` (`enp0s8`): check `all.yml` |
| page: `Access denied for user 'app'@'10.15.15.9'` | redo C7 |
| page: `The MySQL server is running with --super-read-only` when adding | normal on a normal day (B is passive) |
| VIP still 404 | HAProxy template not updated / not applied (`--tags haproxy`); `curl http://10.15.15.7` must give the page first |
| pods `ImagePullBackOff` | images not imported: check `offline/images/*.tar` and rerun `--tags k3s` |
| VM too slow / OOM | 2 GB for `siteb-web` and `siteb-k3s-agent`; stop `siteb-client` if not needed |
