# HAGate v2: Disaster Recovery, step by step

Branch: `disaster-recovery`. Tick each box as you go.
Full commands and explanations live in [BUILD-GUIDE-v2.md](BUILD-GUIDE-v2.md); the section number is given for each step.
What is already built, the test results and the next steps: [PROGRESS.md](PROGRESS.md).

> **RAM:** this laptop has 14 GB. One v2 site needs about 9 GB, so run **only Site A here**
> and Site B on your partner's laptop.

---

## Step 0: Downloads (no VM needed) · guide §0

- [x] `offline/` added to `.gitignore` (done on this branch)
- [ ] Download k3s into `offline/k3s/` (binary, airgap images, `install.sh`)
- [ ] Build the app image `hagate-web:1.0` (PHP 8.2 + `mysqli`) and save it to `offline/images/hagate-web.tar`
- [ ] Pull and save the 5 monitoring images to `offline/images/monitoring.tar`
- [ ] Check: `ls -lh ~/Documents/HAGate/offline/*/`

## Step 1: Boot Site A

```bash
VBoxManage startvm sitea-opnsense --type headless
cd ~/Documents/HAGate/site-a && vagrant up --no-provision
ansible-playbook ansible/network.yml
```

- [ ] Install the extra tools in the 4 VMs (skipped: home box blocks OPNsense Internet): `rsync mysql-client curl jq` (guide §0, last block)

## Step 2: New k3s agent VM · guide §4

Edit `site-a/Vagrantfile` and `site-a/ansible/group_vars/all.yml`:

- [x] Add `k3s_agent_ip: 10.0.2.9` to `group_vars/all.yml`
- [x] Add `["#{name}-k3s-agent", cfg["k3s_agent_ip"]]` to `NODES`.
      ⚠️ The SSH port comes from the list position (2201 + i) and Ansible runs from the **last** VM.
      Put the agent at the end, then change `LAST` to `"#{name}-haproxy-master"`, so the
      existing ports stay the same and the agent gets **2205**.
- [x] RAM 2048 MB for `sitea-web` and `sitea-k3s-agent` (keep 1024 for the others)
- [x] Add to `inventory.ini`:
      `[k3s_agent]` / `sitea-k3s-agent ansible_port=2205 ansible_ssh_private_key_file=.vagrant/machines/sitea-k3s-agent/virtualbox/private_key`
- [x] `vagrant up sitea-k3s-agent && vagrant reload sitea-web && ansible-playbook ansible/network.yml`
- [x] Check: `vagrant ssh sitea-k3s-agent -c "ping -c2 10.0.2.7"`

## Step 3: Install k3s (offline) · guide §6

- [x] Upload the `offline/` files to `sitea-web` and `sitea-k3s-agent`
- [x] On both: install the `k3s` binary + copy the airgap images
- [x] On `sitea-web` (server): `systemctl disable --now apache2`, then install k3s with
      `--node-ip 10.0.2.7 --flannel-iface enp0s8`
- [x] On `sitea-k3s-agent`: join with the token, `--node-ip 10.0.2.9 --flannel-iface enp0s8`
- [ ] Import `hagate-web.tar` and `monitoring.tar` on both nodes
- [x] Check: `kubectl get nodes -o wide` → 2 nodes Ready with IPs 10.0.2.7 / 10.0.2.9

## Step 4: Web app in k3s + HAProxy · guide §7

- [x] MySQL grant `'app'@'10.0.2.9'` (only the worker IP; also added to the Ansible mysql role)
- [x] ConfigMap `web-page` from the rendered `index.php`
- [x] `kubectl apply -f web.yaml` (file: `site-a/k8s/web.yaml`) (Deployment ×2, Service, Ingress)
- [x] HAProxy backend → `10.0.2.7:80` and `10.0.2.9:80`, then `ansible-playbook ansible/site.yml --tags haproxy`
- [x] Check: `curl -I http://10.0.2.100` → 200; delete a pod, it comes back

- [x] Failover test: worker VM powered off → 1 × 504 during detection, then 200 only (note this for the RTO part of the report)

## Step 5: Prometheus + Grafana · guide §8

- [x] MySQL user `exporter` (from .7 and .9, read-only; also in the Ansible mysql role)
- [x] `kubectl apply -f monitoring.yaml` (file: `site-a/k8s/monitoring.yaml`)
- [x] Check: Prometheus targets all UP (port 30090), Grafana opens (port 30300)
- [x] Grafana dashboard "Node Exporter Full" (1860) imported from a JSON file (Grafana has no Internet)

---

**Steps 6–9 need both sites and the IPsec tunnel up: do them with your partner.**

## Step 6: IPsec firewall rules · guide §9

- [x] OPNsense A: allow 10.15.15.8 → 10.0.2.8 TCP 3306
- [x] OPNsense A: allow 10.15.15.0/24 → 10.0.2.100 TCP 80
- [x] OPNsense B: allow 10.0.2.8 → 10.15.15.8 TCP 22
- [x] Check from B's MySQL: `nc -zv -w3 10.0.2.8 3306`

## Step 7: MySQL replication A → B · guide §10

- [x] `zz-replication.cnf` (Ansible): binlog, ROW, GTID on both; `server_id` 1 (A) / 2 (B); B `super_read_only`
- [x] User `repl@10.15.15.8` on A
- [x] Initial dump A → load on B → `CHANGE REPLICATION SOURCE` → `START REPLICA`
- [x] B connected to A (`Binlog Dump GTID`) · [ ] confirm on B: `SHOW REPLICA STATUS\G` → IO Yes, SQL Yes, lag 0; insert on A appears on B; insert on B is refused

## Step 8: Backups + restore test · guide §11

- [x] `backup` user + `/var/backups/from-site-a` on B, A's SSH key authorized
- [x] `hagate-backup.sh` + hourly cron on A
- [ ] Restore test on B (DB `restore_test`), **write down the restore time**

## Step 9: DNS on OPNsense · guide §12

- [x] Unbound on both firewalls, override `www.hagate.lab → 192.168.1.11`
- [x] Check: `dig @192.168.1.11 www.hagate.lab +short` and `dig @192.168.1.50 …`

---

## Step 10: Disaster drill · guide §13–14

- [ ] Create the `appdb.hb` heartbeat table, start the heartbeat loop and the curl loop
- [ ] Power off all Site A VMs at once
- [ ] Follow the runbook: detect → confirm → fence → drain → promote → DNS → verify
- [ ] Write down **RPA** and **RTA** next to the RPO / RTO objectives

## Step 11: Failback to A · guide §15

- [ ] Rebuild A, make it a replica of B, wait for lag 0
- [ ] Switch back: B read-only → promote A → DNS back to 192.168.1.11 → B replica of A again

## Step 12: Report

- [ ] Screenshots (k3s nodes, replica status, Grafana, drill output)
- [ ] RPO/RTO table + answers to the oral questions (guide §17)
