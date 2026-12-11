# HAGate v2: Disaster Recovery, progress report

Branch: `disaster-recovery` · Last update: 2026-12-11

This file says, in plain words, **what is already built**, **how we proved it works**, and
**what is left to do**. The detailed checklist is [STEPS.md](STEPS.md), the full commands are in
[BUILD-GUIDE-v2.md](BUILD-GUIDE-v2.md), and the theory (RPO, RTO, HA vs DR…) is in [README.md](README.md).

---

## 1. Where we are, in one picture

```
                        CLIENT
                          │ 80/443
              ┌───────────▼──────────┐
              │  OPNsense + DNS      │   ✅ OPNsense + IPsec rules (step 6)   ✅ DNS `www.hagate.lab` (step 9)
              └───────────┬──────────┘
                 ┌────────┴────────┐        VIP 10.0.2.100
        ┌────────▼──────┐ ┌────────▼──────┐
        │HAProxy+Keepal.│ │HAProxy+Keepal.│   ✅ now sends to both k3s nodes
        └────────┬──────┘ └────────┬──────┘
        ┌────────▼─────────────────▼───────┐
        │  k3s cluster                     │
        │  control plane      worker       │   ✅ sitea-web .7 + sitea-k3s-agent .9
        │  web pods ×2   Prometheus/Grafana│   ✅ website + monitoring running
        └────────────────┬─────────────────┘
                 ┌───────▼───────┐
                 │ MySQL primary │            ✅ replication to B running (step 7)
                 └───────┬───────┘
                 ┌───────▼───────┐
                 │ Backups (RPO) │            ✅ hourly dump → B (step 8)   ⏳ restore test on B
                 └───────────────┘
```

| Step | What | Status |
|---|---|---|
| 1 | Turn on Site A | ✅ done |
| 2 | New VM for Kubernetes (`sitea-k3s-agent`) | ✅ done |
| 3 | Install k3s (control plane + worker) | ✅ done |
| 4 | Website in k3s + HAProxy to both nodes | ✅ done, failover tested |
| 5 | Prometheus + Grafana | ✅ done, dashboard imported |
| 6 | IPsec firewall rules (least privilege) | ✅ done, tested both ways |
| 7 | MySQL replication A → B | ✅ running (B connected: `Binlog Dump GTID`) |
| 8 | Hourly backup on A, copied to B | ✅ A side done · ⏳ restore test on B |
| 9 | DNS `www.hagate.lab` on both OPNsense | ✅ done, both answer `192.168.1.11` |
| 10–11 | Disaster drill, failback | ⬜ needs Site B |
| 12 | Merge Ansible + report | ⬜ |

**Steps 1 to 9 are finished** (step 8: restore test on B still to confirm). Next: Site B finishes its k3s website, then the disaster drill (step 10).

---

## 2. What we built, step by step

### Step 1: Turn on Site A
- Started OPNsense, then the 4 Ubuntu VMs (`vagrant up --no-provision`).
- `ansible-playbook ansible/network.yml` makes OPNsense (`10.0.2.1`) the way out for every VM.
  It must be run **after every boot**, because Vagrant puts its own NAT route back.

### Step 2: A second machine for Kubernetes
**Why:** the professor's diagram has a k3s cluster with a **control plane** and a **worker**.
Two machines means the website survives if one dies.

| File | Change |
|---|---|
| `site-a/ansible/group_vars/all.yml` | `k3s_agent_ip: 10.0.2.9` |
| `site-a/Vagrantfile` | new VM `sitea-k3s-agent`, added **at the end** of the list (SSH port 2205, old ports unchanged); `LAST` stays `haproxy-master`; 2 GB RAM for the two k3s VMs |
| `site-a/ansible/inventory.ini` | group `[k3s_agent]`, port 2205 |

| VM | IP | RAM | Role |
|---|---|---|---|
| `sitea-web` | 10.0.2.7 | 2 GB | k3s **control plane** (Apache is now disabled) |
| `sitea-k3s-agent` | 10.0.2.9 | 2 GB | k3s **worker** (new) |

### Step 3: k3s (lightweight Kubernetes), installed offline
**Why offline:** the VMs cannot reach the Internet (see §4), so every file is downloaded on the
laptop into `offline/` (ignored by Git) and copied with `vagrant upload`.

1. Downloaded `k3s`, `k3s-airgap-images-amd64.tar.zst` and `install.sh` into `offline/k3s/`.
2. Copied them into both VMs; images placed in `/var/lib/rancher/k3s/agent/images/`.
3. `sitea-web`: `systemctl disable --now apache2` (port 80 is now Traefik's), then
   `k3s server --node-ip 10.0.2.7 --flannel-iface enp0s8`.
4. `sitea-k3s-agent`: `k3s agent` joined with the server's token,
   `--node-ip 10.0.2.9 --flannel-iface enp0s8`.

`--node-ip` and `--flannel-iface enp0s8` are essential: without them k3s uses the Vagrant NAT
card (`192.168.250.x`) and the nodes cannot see each other.

**Result:** `kubectl get nodes` → 2 nodes `Ready` (v1.37.3+k3s1), Traefik answers `404` on port 80.

### Step 4: The website in k3s
**Why:** in v1 the page ran in Apache on one VM. Now 2 copies (pods) run, one per node, and
k3s restarts a copy that crashes (self-healing).

```
v1:  HAProxy ──► Apache on sitea-web
v2:  HAProxy ──► Traefik (.7 or .9) ──► web pod 1 / web pod 2 ──► MySQL .8
```

| Part | Detail |
|---|---|
| Image | `hagate-web:1.0` = `php:8.2-apache` + `mysqli` (the page uses `new mysqli`). Built on the laptop, `docker save` → `vagrant upload` → `k3s ctr images import` on both nodes |
| k3s objects | `site-a/k8s/web.yaml`: Namespace `hagate`, Deployment (2 replicas, spread over the 2 nodes, health checks), Service, Ingress (Traefik) |
| The page | ConfigMap `web-page`, made from the Ansible template `roles/web/templates/index.php.j2` |
| MySQL | user `app` also allowed from `10.0.2.9` (pods reach MySQL with their node IP). Added to the Ansible `mysql` role |
| HAProxy | `roles/haproxy/templates/haproxy.cfg.j2`: backend `k3s-server .7` + `k3s-agent .9` (was `web1 .7` only) |

### Step 5: Monitoring (Prometheus + Grafana)
**Why:** detect problems fast. Faster detection = smaller RTO.

File `site-a/k8s/monitoring.yaml`, namespace `monitoring`:

| Component | Role |
|---|---|
| Prometheus (NodePort 30090) | collects metrics every 15 s, evaluates the alerts |
| node-exporter (1 per node) | CPU / RAM / disk of `.7` and `.9` |
| mysqld-exporter | MySQL health (and replication status later, on B). MySQL user `exporter`, read-only, from `.7` and `.9` (also in the Ansible `mysql` role) |
| blackbox-exporter | visits `http://10.0.2.100` like a client |
| Grafana (NodePort 30300) | dashboards; Prometheus data source created automatically |

Alert rules: `SiteDown`, `NodeDown`, `MySQLDown`, `ReplicationStopped`, `ReplicationLag`
(the last two only have data on the replica site, after step 7).

Images (pinned versions, imported offline): `prom/prometheus:v2.53.0`, `grafana/grafana:11.1.0`,
`prom/node-exporter:v1.8.1`, `prom/mysqld-exporter:v0.15.1`, `prom/blackbox-exporter:v0.25.0`.
Grafana dashboard **Node Exporter Full (1860)** imported from a JSON file downloaded on the laptop.

### Step 6: Firewall rules inside the IPsec tunnel
**Why:** least privilege. The tunnel joins two networks; only the flows DR needs may cross it.
Rules are on the interface **"IPsec encapsulation"** (new OPNsense rules UI). The tunnel itself
(IKE UDP 500 / NAT-T UDP 4500 / ESP) is allowed by OPNsense's *automatically generated* rules on WAN.

| Rule | Firewall | From → To | Port | Used for |
|---|---|---|---|---|
| A1 | OPNsense A | `10.15.15.8` → `10.0.2.8` | TCP 3306 | replication (B reads A) |
| A2 | OPNsense A | `10.15.15.0/24` → `10.0.2.100` | TCP 80 | B's monitoring watches A's site |
| A3 | OPNsense A | `10.15.15.0/24` → `10.0.2.0/24` | ICMP echo | ping tests |
| B1 | OPNsense B | `10.0.2.8` → `10.15.15.8` | TCP 22 | backups (rsync over SSH) |
| B2/B3 | OPNsense B | mirror of A2 / A3 | 80, ICMP | |

Full guide: [STEP6-FIREWALL.md](STEP6-FIREWALL.md).

### Step 7: MySQL replication A → B (Ansible)
**Why:** a live copy of the data on the other site (RPO of a few seconds).
A writes every change in its **binlog** (GTID numbered); B reads it and replays it. B is
`super_read_only` (nobody can write there → no split-brain).

| File (role `mysql`) | Change |
|---|---|
| `group_vars/all.yml` | `mysql_role: primary`, `mysql_server_id: 1`, `peer_db_ip: 10.15.15.8`, `repl_user/repl_pass`, `seed_file` |
| `templates/replication.cnf.j2` | `server-id`, `log_bin`, `binlog_format ROW`, `gtid_mode ON`, `enforce_gtid_consistency`; on the replica `read_only` + `super_read_only` |
| `tasks/replication.yml` | primary: user `repl@10.15.15.8`, seed dump `--set-gtid-purged=ON`, fetched to `offline/replication/start.sql` · replica: load the seed, `CHANGE REPLICATION SOURCE … SOURCE_AUTO_POSITION=1`, `START REPLICA` (run once, marker file) |
| `tasks/main.yml` | `include_tasks: replication.yml` (tags `mysql, replication`) |

Run: `TAGS=mysql vagrant provision sitea-haproxy-master --provision-with main`.
Guides: [STEP7-REPLICATION.md](STEP7-REPLICATION.md), partner: [SITE-B-STEP7-GUIDE.md](SITE-B-STEP7-GUIDE.md).

### Step 8: Backups (3-2-1) + restore test
**Why:** replication copies **mistakes** too; a backup is a copy of the **past**.

| Where | What |
|---|---|
| A `sitea-mysql` | SSH key `/root/.ssh/id_ed25519`; script `/usr/local/bin/hagate-backup.sh` (template `roles/backup/templates/hagate-backup.sh.j2`): `mysqldump --single-transaction --set-gtid-purged=OFF appdb \| gzip`, keep 7 days, `rsync` to B |
| A | cron `/etc/cron.d/hagate-backup`: `0 * * * *` (every hour) |
| B `siteb-mysql` | user `backup` (key only), folder `/var/backups/from-site-a/` |
| B | restore test into a separate DB `restore_test` (`sql_log_bin=0`, replica stays intact), timed |

First done by hand (to understand it), then saved as the Ansible role **`backup`**
(same paths, same names; dry run on A: only the comment line of the script differs):

| File | Content |
|---|---|
| `group_vars/all.yml` | `backup_role: sender` (B: `receiver`), `backup_peer`, `backup_user`, dirs, `backup_keep_days: 7`, `backup_cron: "0 * * * *"`, `backup_pubkey_file: offline/backup/id_ed25519.pub` |
| `roles/backup/tasks/sender.yml` | rsync, SSH key, fetch the public key to the laptop, trust B's host key, script, cron |
| `roles/backup/tasks/receiver.yml` | user `backup`, folders, `authorized_keys` = A's public key |
| `roles/backup/tasks/restore_test.yml` | restore into `restore_test`, count, time (only with `--tags restore_test`) |
| `site.yml` | play "Backups" on `db`, after "Database" |

Run on A: `TAGS=backup vagrant provision sitea-haproxy-master --provision-with main`.
Partner: [SITE-B-STEP8-GUIDE.md](SITE-B-STEP8-GUIDE.md).
Guide: [STEP8-BACKUPS.md](STEP8-BACKUPS.md).

---

## 3. Tests and results (for the report)

| # | Test | Result |
|---|---|---|
| 1 | `kubectl get nodes` | 2 nodes `Ready`, IPs 10.0.2.7 / 10.0.2.9 ✅ |
| 2 | Page through each node: `curl http://10.0.2.7` and `http://10.0.2.9` | `Sarah Ben Ali` found on both (data read from MySQL) ✅ |
| 3 | Page through the VIP `http://10.0.2.100` | `200 OK` ✅ |
| 4 | **Full restart** of all Site A VMs (`vagrant reload`) | everything came back by itself: k3s, pods, HAProxy, site `200` ✅ |
| 5 | **Worker VM powered off** (`VBoxManage controlvm sitea-k3s-agent poweroff`) | 1 request `504` during detection, then only `200` ✅ |
| 6 | Worker back | rejoined, its pod restarted by itself ✅ |
| 7 | Prometheus targets | 5 / 5 `up` ✅ |
| 8 | Step 6: from `sitea-mysql`: `nc -zv 10.15.15.8 22`, `nc -zv 10.15.15.8 3306`, `ping 10.15.15.8` | succeeded, ttl=62 (through both OPNsense) ✅ |
| 9 | Step 7: `gtid_mode` on A, seed file `offline/replication/start.sql` | `ON`, file has `GTID_PURGED` + the employees ✅ |
| 10 | Step 7: on A, `processlist` user `repl` | `10.15.15.8 … Binlog Dump GTID … waiting for more updates` (B connected) ✅ |
| 11 | Step 7: employee "Test Replication" added on A (4 employees) | to confirm on B ⏳ |
| 12 | Step 8: `hagate-backup.sh` run by hand | `appdb-2026-12-10-2254.sql.gz` (886 B) on A **and** on B ✅ |
| 13 | Step 8: restore test on B | expect `4` employees + time ⏳ |
| 14 | Step 9: `dig @192.168.1.11` and `@192.168.1.50 www.hagate.lab` | both `192.168.1.11` ✅ (TTL 60 s on both) |
| 15 | Step 9: site by name (`curl --resolve www.hagate.lab:80:192.168.1.11`) | `Employee Directory - Site A` ✅ |

**What test 5 teaches (RTO):** failover is never instant. HAProxy checks every 2 s and marks a
server down after 3 failures (about 6 s); k3s marks a node `NotReady` after about 40 s. During
that window one request failed. That is the *detection* part of the RTO:
`RTO = detection + decision + switch + verification`.

Screenshots to keep: `kubectl get nodes`, the 6 × `200` / `504` test, Prometheus *Status → Targets*,
the Grafana dashboard.

---

## 4. Problems we met and how we solved them

| Problem | Cause | Solution |
|---|---|---|
| VMs have no Internet (`apt-get update` times out) | The home box lets OPNsense reach `192.168.1.1` but **not the Internet**: OPNsense uses a fixed IP (`.11`) the box never gave out, and its WAN is bridged on **Wi-Fi**. Firewall rules, NAT (Automatic) and gateway were all checked OK | Work **offline**: download on the laptop, `vagrant upload` into the VMs. To fix for real: network cable, or WAN in DHCP, or another network |
| Worker could not join (`not authorized`) | Token badly pasted in the terminal (only `6~` arrived) | Read the token automatically: `TOKEN=$(vagrant ssh sitea-web -c "sudo cat …node-token")` |
| `network.yml` failed with `Connection reset` | It was started **while `vagrant reload` was still rebooting** the VMs | Wait for each command to give the prompt back |
| `docker pull` of Prometheus failed once | Network hiccup (`connection reset by peer`) | Run it again |
| `systemctl stop k3s-agent` did not prove failover | Stopping k3s **leaves the containers running** | Real test: power the VM off |
| `zsh: event not found: /bin/bash` | In zsh, `!` inside double quotes is history expansion | Put the script in a file and `vagrant upload` it (now a template of the `backup` role) |
| `backup@10.15.15.8: Permission denied (publickey)` | Key not (correctly) in B's `authorized_keys` | Paste the exact line, `chown -R backup:backup ~/.ssh`, `chmod 700/600` |
| Laptop can't open `http://10.0.2.100` or the OPNsense GUI | Site A LAN is internal to VirtualBox | SSH tunnel: `vagrant ssh sitea-web -- -L 8080:10.0.2.100:80 -N` (site), `-L 8443:10.0.2.1:443` (OPNsense) |
| Ping to `10.15.15.8` from the laptop fails | The laptop is not inside the IPsec tunnel | Test from a VM (`vagrant ssh sitea-mysql -c "ping …"`) |

---

## 5. What to do next

| # | Who | What |
|---|---|---|
| 1 | Partner | Step 8 restore test on B (expect `4` + time); confirm "Test Replication" is on B |
| 2 | Partner | Disable the old "allow everything" IPsec rule on OPNsense B (keep B1–B3) |
| 3 | Partner | **Finish Site B steps 1–5** (k3s + worker `.9` + website + monitoring), can reuse A's 4 k3s roles. Needed before step 10 |
| 4 | Ahmed | Commit the `disaster-recovery` branch |
| 5 | Ahmed | Run the `backup` role for real (`TAGS=backup`), send `offline/backup/id_ed25519.pub` + the role to the partner; test the k3s roles (`TAGS=k3s,apps`) |
| 6 | Ahmed | ~~Step 9: TTL 60 on A~~ ✅ done |
| 7 | Both | **Step 10** disaster drill (measure RPO/RTO), **Step 11** failback |
| 8 | Both | **Step 12** one Ansible for both sites + report |

### Every time you start Site A again
```bash
VBoxManage startvm sitea-opnsense --type headless     # wait 1 min
cd ~/Documents/HAGate/site-a && vagrant up --no-provision
ansible-playbook ansible/network.yml                   # Ctrl+C at "Check 3/3" if no Internet
vagrant ssh sitea-web -c "kubectl get nodes; curl -sI http://10.0.2.100 | head -1"
```
k3s, the pods, HAProxy, monitoring, replication and the hourly backup start by themselves.
