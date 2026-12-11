# 🔐 HAGate v2: Disaster Recovery

**Two company sites joined by an encrypted IPsec tunnel. Site A runs production, and Site B is a warm standby that can take over when Site A is lost.**

![OPNsense](https://img.shields.io/badge/OPNsense-26.7-D94F00?logo=opnsense&logoColor=white) ![IPsec](https://img.shields.io/badge/IPsec-IKEv2%20%2F%20ESP-7C3AED) ![k3s](https://img.shields.io/badge/k3s-offline-FFC61C?logo=k3s&logoColor=black) ![MySQL](https://img.shields.io/badge/MySQL-GTID%20replication-4479A1?logo=mysql&logoColor=white) ![Prometheus](https://img.shields.io/badge/Prometheus-Grafana-E6522C?logo=prometheus&logoColor=white) ![Ansible](https://img.shields.io/badge/Ansible-2.14%2B-EE0000?logo=ansible&logoColor=white)

Version 1 was about **High Availability**: keep the website up when *one machine* fails. Version 2 is about **Disaster Recovery**: keep the business alive when *a whole site* is lost, and measure **how much data** is lost (RPO) and **how long** the service is down (RTO).

| Site | Student | LAN | WAN | Role |
|---|---|---|---|---|
| A | Ahmed Chakcha | `10.0.2.0/24` | `192.168.1.11` | **Primary** (production) |
| B | Mohamed Ali Djemal | `10.15.15.0/24` | `192.168.1.50` | **Standby** (replica) |

**Status:** both sites are built. The failover drill and the failback were done and passed.

## Contents

1. [Architecture](#1-architecture)
2. [RPO and RTO](#2-rpo-and-rto)
3. [What changed from v1](#3-what-changed-from-v1)
4. [Repository layout](#4-repository-layout)
5. [Prerequisites](#5-prerequisites)
6. [Build a site, step by step](#6-build-a-site-step-by-step)
7. [The Ansible, explained](#7-the-ansible-explained)
8. [Disaster Recovery pieces](#8-disaster-recovery-pieces)
9. [Failover drill (Site A is lost)](#9-failover-drill-site-a-is-lost)
10. [Failback (back to Site A)](#10-failback-back-to-site-a)
11. [Results](#11-results)
12. [Troubleshooting](#12-troubleshooting)
13. [Limits and improvements](#13-limits-and-improvements)

---

## 1. Architecture

<p align="center">
  <img src="Disaster-Recovery/architecture-dr.png" alt="HAGate v2 Disaster Recovery architecture" width="820">
</p>

**Normal day:**

```
client ──► DNS (www.hagate.lab = 192.168.1.11) ──► OPNsense A ──► VIP 10.0.2.100
       ──► HAProxy (Keepalived) ──► k3s (Traefik ──► web pods) ──► MySQL primary 10.0.2.8
                                                                       │
                                       IPsec tunnel, MySQL replication │  + hourly backup (rsync)
                                                                       ▼
                                                                MySQL replica 10.15.15.8 (read-only)
```

**After a disaster:** Site A is off. Site B's database is promoted (it can write), and the DNS on OPNsense B is switched to `192.168.1.50`.

### Address plan

| Machine | Role | Site A | Site B |
|---|---|---|---|
| OPNsense WAN | NAT, port forward, IPsec, DNS (Unbound) | `192.168.1.11` | `192.168.1.50` |
| OPNsense LAN | Default gateway | `10.0.2.1` | `10.15.15.1` |
| VIP | Held by the active HAProxy | `10.0.2.100` | `10.15.15.100` |
| `haproxy-master` / `haproxy-backup` | HAProxy + Keepalived | `.5` / `.6` | `.10` / `.11` |
| `web` | k3s **server** (control plane) | `10.0.2.7` | `10.15.15.7` |
| `k3s-agent` | k3s **worker** | `10.0.2.9` | `10.15.15.9` |
| `mysql` | MySQL (`appdb`), backups | `10.0.2.8` (primary) | `10.15.15.8` (replica) |

### Ports and NodePorts

| Service | Where |
|---|---|
| Website | Traefik on port 80 of both k3s nodes, behind HAProxy |
| Prometheus | NodePort `30090` |
| Grafana | NodePort `30300` |
| MySQL replication | `10.15.15.8 → 10.0.2.8:3306`, through IPsec only |
| Backup copy (rsync over SSH) | `10.0.2.8 → 10.15.15.8:22`, through IPsec only |

---

## 2. RPO and RTO

A Disaster Recovery plan is judged by **two numbers**. The professor asks for both, and the drill measures both.

<p align="center">
  <img src="docs/dr/rpo-rto.png" alt="RPO and RTO on a timeline" width="900">
</p>

| | **RPO**: Recovery Point Objective | **RTO**: Recovery Time Objective |
|---|---|---|
| Question | How much **data** can we lose? | How long can the site be **down**? |
| Measured from | The last data copied to B, up to the disaster | The disaster, up to users working again |
| Example | B received data until 22:04:13, A died at 22:04:14: **1 s lost** | A died at 22:04:14, users write on B at 22:08:00: **3 min 46 s down** |
| What makes it small | Copy data often: **replication** (seconds), backups (1 hour) | Detect fast, decide fast, automate: **alert, `failover.yml`, DNS TTL 60** |
| Our objective | **≤ 1 minute** | **≤ 15 minutes** |

- **RPO / RTO** are the **objectives** (what we promise). **RPA / RTA** (Recovery Point / Time **Actual**) are what the drill **really measured**.
- The RTO is the sum of 4 delays: **detect** (alert after 30 s) + **decide** (a human) + **promote B** (`failover.yml`) + **switch the DNS**.
- Smaller numbers cost more: RPO = 0 needs synchronous replication, RTO near 0 needs automatic failover (with a split-brain risk).

---

## 3. What changed from v1

| v1 (High Availability) | v2 (Disaster Recovery) |
|---|---|
| Apache + PHP on one `web` VM | **k3s** cluster (server + agent), website as pods, installed **offline** |
| No monitoring | **Prometheus + Grafana** + exporters, alert `SiteDown` |
| Two independent databases | **MySQL GTID replication** A → B, B is `super_read_only` |
| No backups | **Hourly `mysqldump`**, 7-day retention, copied to B, **restore test** |
| Each site has its own DNS | **DNS on both OPNsense**, TTL 60, switched by hand on failover |
| Broad IPsec rules | **Least-privilege** IPsec rules (one rule per flow) |
| — | `drill.yml` (heartbeat), `failover.yml` (promotion), `visitor.sh` (downtime) |

---

## 4. Repository layout

```
HAGate/
├── README.md                    this guide (v2)
├── Disaster-Recovery/           DR course, step guides, diagrams, visitor.sh
├── docs/                        v1 animations, docs/dr/ = v2 diagrams (+ src/draw_dr.py)
├── report/                      v1 report
├── offline/                     NOT in git: k3s binary, images, keys, seed (see 6.1)
├── site-a/
│   ├── Vagrantfile              5 VMs (mysql, web, haproxy x2, k3s-agent)
│   ├── k8s/                     web.yaml, monitoring.yaml (Kubernetes manifests)
│   └── ansible/
│       ├── inventory.ini        groups: db, web, ha, k3s_agent
│       ├── group_vars/all.yml   the ONLY file that differs between sites
│       ├── network.yml          default route via OPNsense (run after every boot)
│       ├── site.yml             builds the whole site (6 plays)
│       ├── drill.yml            heartbeat for the drill (Site A)
│       ├── failover.yml         promotes Site B (Site B)
│       └── roles/               network, mysql, backup, k3s_files, k3s_server,
│                                k3s_agent, k8s_apps, haproxy, keepalived
└── site-b/                      same roles, Site B values
```

**One design rule:** both sites use the **same roles**. Only `group_vars/all.yml` changes, for example `mysql_role: primary` on A and `replica` on B, or `backup_role: sender` on A and `receiver` on B.

---

## 5. Prerequisites

VirtualBox 7.x, Vagrant 2.4+, Ansible 2.14+, the OPNsense 26.7 ISO.

```bash
ansible-galaxy collection install community.mysql
vagrant --version && VBoxManage --version && ansible --version
```

VirtualBox 7.x, Vagrant 2.4+, Ansible, OPNsense `dvd` amd64 ISO (26.7).

---

## 6. Build a site, step by step

### 6.1 Prepare the offline files (once)

k3s is installed **without Internet** (air-gap). Put these files in `offline/` at the repo root:

| File | Used by |
|---|---|
| `k3s/k3s`, `k3s/install.sh`, `k3s/k3s-airgap-images-amd64.tar.zst` | `k3s_files` |
| `images/hagate-web.tar`, `images/monitoring.tar` | `k3s_files` |
| `backup/id_ed25519.pub` | created by Site A, copied to Site B |
| `replication/start.sql` | created by Site A, copied to Site B (the seed) |

### 6.2 Start the VMs (order matters)

```bash
VBoxManage startvm sitea-opnsense --type headless   # 1. the firewall first
cd site-a
vagrant up --no-provision                           # 2. the 5 Ubuntu VMs
ansible-playbook ansible/network.yml                # 3. route via OPNsense (after EVERY boot)
```

OPNsense install and the IPsec tunnel are the same as v1. See the v1 guide: `git show main:README.md`.

### 6.3 Build everything

```bash
ansible-playbook ansible/site.yml                   # the whole site
ansible-playbook ansible/site.yml --tags k3s        # or one part only
```

| Order | Play | Hosts | Tag | What it does |
|---|---|---|---|---|
| 1 | Database | `db` | `mysql`, `replication` | MySQL on the LAN IP, `appdb`, users, replication |
| 2 | Backups | `db` | `backup` | A: SSH key, script, cron. B: `backup` user, `authorized_keys` |
| 3 | k3s server | `web` | `k3s` | Copy offline files, install the server, read the join token |
| 4 | k3s agent | `k3s_agent` | `k3s` | Copy offline files, join the server with the token |
| 5 | Apps in k3s | `web` | `apps` | Website + monitoring manifests, wait for the pods |
| 6 | Load balancers | `ha` | `haproxy`, `keepalived` | HAProxy towards both k3s nodes, Keepalived VIP |

**Why this order:**
- **MySQL first:** the website needs the database.
- **k3s server before agent:** the agent needs the server's token (passed with `set_fact` and `hostvars`).
- **Apps after both nodes are `Ready`.**
- **HAProxy last:** its backends (port 80 on k3s) must exist first.

### 6.4 Site B

Site B runs the **same** `site.yml`, with `mysql_role: replica` and `backup_role: receiver`. Site A must run first, because it creates the seed (`start.sql`) and the public key that Site B needs.

### 6.5 Check

```bash
vagrant ssh sitea-web -c "kubectl get nodes; kubectl -n hagate get pods"   # 2 nodes Ready
curl -s http://192.168.1.11 | grep "<title>"                              # Employee Directory - Site A
vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" | grep -E "Running:|Behind"   # Yes Yes 0
```

---

## 7. The Ansible, explained

### `site.yml` roles

| Role | Key ideas |
|---|---|
| `network` | Default route via OPNsense, so `apt` works |
| `mysql` | Config file `zz-lan.cnf` (read last). On a replica, the writing SQL is skipped. Includes `replication.yml` |
| `mysql/replication.yml` | Template `zz-replication.cnf` (`server-id`, binlog `ROW`, `gtid_mode ON`, replica: `super_read_only`). **Primary:** user `repl`, seed dump with `--set-gtid-purged=ON`. **Replica:** load the seed, `CHANGE REPLICATION SOURCE … AUTO_POSITION=1`, marker file so it runs once |
| `backup` | `sender.yml` (A): ed25519 key, `ssh-keyscan`, script, cron. `receiver.yml` (B): user, `authorized_keys`. `restore_test.yml`: only with `--tags restore_test` (tag `never`) |
| `k3s_files` | Copies the binary, the install script and the images, offline |
| `k3s_server` | Stops Apache (Traefik takes port 80), installs with `INSTALL_K3S_SKIP_DOWNLOAD`, saves the token |
| `k3s_agent` | Joins `https://<web_ip>:6443` with the token |
| `k8s_apps` | ConfigMap with the PHP page (same template as v1), Deployment/Service/Ingress, monitoring |
| `haproxy` / `keepalived` | Same as v1, backends are now the 2 k3s nodes |

### Idempotence (safe to run again)

| Trick | Where |
|---|---|
| `creates:` | SSH key, seed dump, k3s install |
| Marker file `/var/lib/hagate-replica-done` | Replica setup runs only once |
| `ssh-keygen -F` before `ssh-keyscan` | Host key added only once |
| Tag `never` | Restore test runs only when asked |

**Verified:** `ansible-playbook ansible/site.yml --check` on the running Site A gives `changed=0 failed=0` on all 5 VMs. The code matches what is deployed.

### DR playbooks

| Playbook | Runs on | What it does |
|---|---|---|
| `drill.yml` | Site A | Creates `appdb.hb` and a systemd service that writes the UTC time every second. Stop it with `-e heartbeat=stopped` |
| `failover.yml` | Site B | Asks you to type `YES`, checks that A's MySQL is really unreachable, waits for the relay log to be applied, then `STOP REPLICA; RESET REPLICA ALL; SET PERSIST read_only=OFF`. Prints the promotion time and the last heartbeat |

---

## 8. Disaster Recovery pieces

### Replication (RPO of seconds)

<p align="center">
  <img src="docs/dr/replication.png" alt="MySQL replication from Site A to Site B" width="900">
</p>

1. The website writes on **MySQL A**. Every change goes into the **binlog**, with a unique ID (**GTID**).
2. B's **IO thread** connects to A through the tunnel (user `repl`, TCP 3306) and pulls the new changes.
3. They are stored in B's **relay log** (a waiting list).
4. B's **SQL thread** applies them to B's data.

- **Asynchronous:** A does not wait for B, so a few seconds of data can be lost.
- **GTID:** every transaction has a unique ID, so B knows exactly what it is missing (`SOURCE_AUTO_POSITION=1`), even after a restart.
- **B is `super_read_only`:** nobody can write on B by mistake (protects against **split-brain**).

### Backups (protection against human errors)

<p align="center">
  <img src="docs/dr/backup.png" alt="Hourly backups copied from Site A to Site B and tested" width="900">
</p>

**Replication copies mistakes too**: a `DROP TABLE` on A is dropped on B a second later. A backup lets us go back to **before** the mistake.

1. Every hour, cron runs `mysqldump` on A and compresses it (`appdb-<date>.sql.gz`).
2. Files older than 7 days are deleted.
3. `rsync` copies the folder to B over SSH, through the tunnel, with an ed25519 key (no password).
4. On B, the **restore test** loads the newest file into a separate database and counts the rows.

| What | Value |
|---|---|
| Tool | `mysqldump --single-transaction` + `gzip` |
| When | Every hour (`/etc/cron.d/hagate-backup`) |
| Kept | 7 days on A, then deleted |
| Copy | `rsync` over SSH (ed25519 key) to B: `/var/backups/from-site-a/` |
| Restore test | On B, into a separate `restore_test` database |

```bash
ansible-playbook ansible/site.yml --tags restore_test      # on Site B
```

### Monitoring

Prometheus probes the website. The alert **`SiteDown`** fires when the probe fails for **30 s**. Grafana shows the dashboards.

### DNS

- `www.hagate.lab` is a **host override** in Unbound on **both** OPNsense, TTL 60.
- Normal day: **both** answer `192.168.1.11`.
- Failover: an admin changes OPNsense B to `192.168.1.50`. Clients have both DNS servers, so when A is dead, they ask B.

### IPsec firewall rules (least privilege)

| Rule | Source → destination | Port | Why |
|---|---|---|---|
| A1 | `10.15.15.8 → 10.0.2.8` | TCP 3306 | B replicates from A |
| A2 | `10.15.15.0/24 → 10.0.2.100` | TCP 80 | Test the site across the tunnel |
| A3 | both LANs | ICMP | Ping |
| B1 | `10.0.2.8 → 10.15.15.8` | TCP 22 | Backup copy (rsync) |
| B4 | `10.0.2.8 → 10.15.15.8` | TCP 3306 | Failback only: A copies from B |

| Item | Site A | Site B |
|---|---|---|
| WAN IP | `192.168.1.11` (or fixed one) | `192.168.1.___` |
| LAN | `10.0.2.0/24` | must be `10.15.15.0/24` |
| PSK | `ipsec123`, identical both sides | |

## 9. Failover drill (Site A is lost)

<p align="center">
  <img src="docs/dr/failover.png" alt="Failover in 6 steps, from T0 to T5" width="900">
</p>

🟢 = Site A student, 🟣 = Site B student. Detailed checklist: [`Disaster-Recovery/STEP10-CHECKLIST.md`](Disaster-Recovery/STEP10-CHECKLIST.md).

**Before:**
1. 🟢🟣 Both DNS answer `192.168.1.11`: `dig +short @192.168.1.11 www.hagate.lab; dig +short @192.168.1.50 www.hagate.lab`
2. 🟣 Replication `Yes`, `Yes`, `0`, and B refuses writes (`super-read-only`).
3. 🟢 Start the heartbeat: `ansible-playbook -i ansible/inventory.ini ansible/drill.yml`
4. 🟢🟣 Start the fake visitor: `bash Disaster-Recovery/visitor.sh | tee ~/drill-http.log`

**Disaster:**

5. 🟢 Power off all Site A VMs at once (**T0**):
   ```bash
   date -u +%T; for vm in sitea-opnsense sitea-mysql sitea-web sitea-k3s-agent sitea-haproxy-master sitea-haproxy-backup; do VBoxManage controlvm $vm poweroff & done; wait
   ```
6. 🟣 Alert `SiteDown` turns red (**T1**). 🟢 confirms Site A stays off (**T2**).
7. 🟣 Promote B, type `YES` (**T3**, and **HB** = last heartbeat): `ansible-playbook -i ansible/inventory.ini ansible/failover.yml`
8. 🟣 OPNsense B → Services → Unbound DNS → Overrides → `www` → `192.168.1.50` → Apply (**T4**).
9. 🟣 Add an employee on Site B → it works. The visitor shows `Site B 200` (**T5**).

**Why a human decides (no automatic failover):** if the tunnel breaks but A is still alive, an automatic promotion would give **two primaries** (split-brain). `failover.yml` refuses to run while A's MySQL still answers.

---

## 10. Failback (back to Site A)

Site A's data is **old**: what was written during the disaster is only on B. So A must **copy from B first**.

<p align="center">
  <img src="docs/dr/failback.png" alt="Failback in 3 phases: A catches up, switch roles, back to normal" width="900">
</p>

**Phase 1: A catches up**

1. 🟣 On B: create `repl@10.0.2.8`, add IPsec rule B4.
2. 🟢 Start **only** `sitea-opnsense` and `sitea-mysql`, run `network.yml`, lock A (`SET PERSIST super_read_only=ON`).
3. 🟢 A becomes a replica of B (`SOURCE_HOST='10.15.15.8'`), wait for `Yes`, `Yes`, `0`.

**Phase 2: switch roles** (a few seconds)

4. 🟣 Lock B (`SET PERSIST read_only=ON; SET PERSIST super_read_only=ON`).
5. 🟢 Promote A (`STOP REPLICA; RESET REPLICA ALL; SET PERSIST … OFF`), start the rest of Site A.

**Phase 3: back to normal**

6. 🟣 DNS on OPNsense B back to `192.168.1.11`.
7. 🟣 B becomes a replica of A again.
8. ✅ Test: a write on A appears on B, and a write on B is refused.

**Two traps:**
- **`SET PERSIST` wins over the `.cnf` file**, even after a reboot, so B must be locked again with `SET PERSIST`.
- **Errant GTIDs:** transactions A wrote just before dying that never reached B. Here, only the heartbeat.

Full commands: [`Disaster-Recovery/GUIDE-STEPS-6-11.md`](Disaster-Recovery/GUIDE-STEPS-6-11.md).

---

## 11. Results

| Measure | Objective | Result |
|---|---|---|
| Last heartbeat written on A | — | `22:04:14.273` UTC |
| Last "Site A 200" seen by the visitor | — | `22:04:14` |
| First "Site B 200" seen by the visitor | — | `22:04:16` |
| **Read downtime** (users see the site) | RTA ≤ 15 min | **≈ 2 s** ✅ |
| **Write downtime** (users can add data) = T3 − T0 | RTA ≤ 15 min | _fill in from `failover.yml`_ |
| **Data lost** (RPA) = T0 − HB | RPA ≤ 1 min | _fill in from `failover.yml`_ |
| Failback without data loss | — | ✅ "Added During Disaster" on A, B read-only again |

> **Note:** the read downtime is only 2 s because DNS B already answered `192.168.1.50` before the drill. Before the next drill, check that both DNS answer `192.168.1.11` first, to also measure the DNS switch.

---

## 12. Troubleshooting

| Symptom | Fix |
|---|---|
| `A Vagrant environment or target machine is required` | Run `vagrant` from inside `site-a/` |
| No Internet / `apt` fails | Start OPNsense first, then `ansible-playbook ansible/network.yml` |
| Replica: `nc -zv 10.0.2.8 3306` times out | Tunnel down, or IPsec rule A1 missing |
| Replica: `Slave_IO_Running: Connecting` | `STOP REPLICA; START REPLICA;`, then check the `repl` user and password |
| Replica: error `1045` | Wrong `repl` password, or the user is for another IP |
| Replica: error `1236` | Seed too old: delete `/var/backups/hagate-seed.sql` (A) and `offline/replication/start.sql`, run `--tags mysql` on A, delete `/var/lib/hagate-replica-done` on B, run `--tags mysql` on B |
| Backup: `Permission denied (publickey)` | Run `--tags backup` on A, then on B (B needs A's new public key) |
| Website `404` | The apps are not deployed: `--tags apps` |
| k3s agent not `Ready` | `--tags k3s` again (the token is read from the server) |
| `dig` gives no answer | Unbound must listen on WAN, and a WAN rule must allow TCP/UDP 53 |
| `failover.yml`: "Promotion cancelled" | A's MySQL still answers: A is not dead, do not promote |

---

## 13. Limits and improvements

| Limit | Improvement |
|---|---|
| Asynchronous replication, so RPO > 0 | Semi-synchronous replication |
| DNS switch is manual | API call to OPNsense, or a health-checked DNS |
| Passwords in clear text in `group_vars` | `ansible-vault` |
| Failback is done by hand | A `failback.yml` playbook |
| Only 2 backup copies (A and B), same building | Third copy off-site (3-2-1 rule) |
