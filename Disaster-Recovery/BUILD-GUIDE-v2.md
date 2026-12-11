# HAGate v2 — Complete guide: concepts and how to build it (offline-ready)

This file explains the new architecture (Disaster Recovery between site A and site B)
and how to build it step by step, assuming you may have **no internet** while building.
Everything that must be downloaded is listed in section 0.

---

## Contents

0. Offline preparation (what to download)
1. The project in one page
2. The concepts you must understand
3. Target architecture and addressing plan
4. Build phase 1 — the new k3s VM in Vagrant
5. Build phase 2 — one Ansible project for both sites
6. Build phase 3 — k3s (offline install)
7. Build phase 4 — the web app in k3s + HAProxy change
8. Build phase 5 — Prometheus + Grafana
9. Build phase 6 — IPsec rules for the new flows
10. Build phase 7 — MySQL replication A → B
11. Build phase 8 — backups, off-site copy, restore test
12. Build phase 9 — DNS on OPNsense
13. The failover runbook (disaster day)
14. Disaster drill: measuring RPO and RTO
15. Failback to A
16. Troubleshooting
17. Oral exam questions

---

## 0. Offline preparation

Everything goes in `~/Documents/HAGate/offline/`. Do not commit this folder (add `offline/` to `.gitignore`: the images are large).

| What | Why | Command |
|---|---|---|
| k3s binary + airgap images + install script | install k3s without internet | see below |
| App image `hagate-web:1.0` (PHP + mysqli) | your page uses `mysqli`, missing in stock `php:8.2-apache` | see below |
| Monitoring images | Prometheus, Grafana, exporters | see below |
| apt packages in VMs (`rsync`, `mysql-client`, `curl`, `jq`) | backups and tests | `apt-get install` while online |

Already present on this machine (checked): Docker, Vagrant box `ubuntu/jammy64`, Ansible
collections `community.mysql`, `community.general`, `ansible.posix`, `kubernetes.core`.

```bash
# k3s
mkdir -p ~/Documents/HAGate/offline/k3s && cd ~/Documents/HAGate/offline/k3s
curl -LO https://github.com/k3s-io/k3s/releases/latest/download/k3s
curl -LO https://github.com/k3s-io/k3s/releases/latest/download/k3s-airgap-images-amd64.tar.zst
curl -L https://get.k3s.io -o install.sh && chmod +x install.sh k3s

# app image (PHP + mysqli)
mkdir -p ~/Documents/HAGate/offline/webimg ~/Documents/HAGate/offline/images
cd ~/Documents/HAGate/offline/webimg
printf 'FROM php:8.2-apache\nRUN docker-php-ext-install mysqli\n' > Dockerfile
docker build -t hagate-web:1.0 .
docker save -o ../images/hagate-web.tar hagate-web:1.0

# monitoring images
cd ~/Documents/HAGate/offline/images
for i in prom/prometheus:v2.53.0 grafana/grafana:11.1.0 prom/node-exporter:v1.8.1 \
         prom/mysqld-exporter:v0.15.1 prom/blackbox-exporter:v0.25.0; do docker pull $i; done
docker save -o monitoring.tar prom/prometheus:v2.53.0 grafana/grafana:11.1.0 \
  prom/node-exporter:v1.8.1 prom/mysqld-exporter:v0.15.1 prom/blackbox-exporter:v0.25.0

ls -lh ~/Documents/HAGate/offline/*/
```

> Image tags are **pinned** (not `latest`) on purpose: Kubernetes always tries to re-download
> an image tagged `latest` (`imagePullPolicy: Always`), which fails offline. With a pinned tag
> it uses the local copy (`IfNotPresent`).

Inside the VMs, while you still have internet:

```bash
cd ~/Documents/HAGate/site-a
for vm in sitea-mysql sitea-web sitea-haproxy-master sitea-haproxy-backup; do
  vagrant ssh $vm -c "sudo apt-get update && sudo apt-get install -y rsync mysql-client curl jq"
done
```

---

## 1. The project in one page

**v1 (done):** two sites, each with OPNsense, 2× HAProxy + Keepalived (VIP), 1 Apache VM,
1 MySQL VM, and an IPsec tunnel between them. This is **High Availability**: survive the
failure of **one machine** inside a site.

**v2 (new):** **Disaster Recovery**: survive the loss of a **whole site**. Site A is
production, site B is a **warm standby** that always holds a fresh copy of A's data and can take
over.

```
                         Client
                 80/443 /      \ failover (DNS change)
                       v        v
 ┌──────── Site A (production) ──┐      ┌──────── Site B (standby) ──────┐
 │ OPNsense + DNS   ◄═════ IPsec ═════► │ OPNsense + DNS                 │
 │ HAProxy x2 + VIP 10.0.2.100   │      │ HAProxy x2 + VIP 10.15.15.100  │
 │ k3s: web pods + Prometheus    │      │ k3s: web pods + Prometheus     │
 │ MySQL primary  ───── binlog replication ────►  MySQL replica (RO)    │
 │ Backups (hourly) ─── rsync copy ───────────►  Backups + restore test │
 └───────────────────────────────┘      └────────────────────────────────┘
                    ▲            Ansible builds both          ▲
```

**What is new**, and what it improves:

| New part | Replaces / adds | Improves |
|---|---|---|
| Site B as standby of A | B was independent | makes DR possible |
| k3s cluster (server + agent) | the single Apache VM | self-healing, same deploy on A and B → RTO |
| Prometheus + Grafana | nothing | fast detection → RTO; watches lag and backups |
| MySQL primary A → replica B | two unrelated databases | B has A's data → RPO of seconds |
| Backups on A + restore tests on B | nothing | recover from deleted/corrupted data |
| DNS on OPNsense | nothing | move clients to B with one change → RTO |
| One Ansible project for both sites | two separate folders | rebuild a site from code → RTO |

**Unchanged:** HAProxy + Keepalived (only the HAProxy backend target changes), IPsec tunnel
(only new firewall rules).

---

## 2. The concepts you must understand

### 2.1 HA vs DR vs Backup

| | High Availability | Disaster Recovery | Backup |
|---|---|---|---|
| Protects against | one component failing | a whole site lost | data deleted/corrupted/encrypted |
| Where is the spare | same site | other site | separate storage, off-site |
| Speed | seconds | minutes | minutes to hours |
| Automatic? | yes | no, a human decides | no |
| In HAGate | Keepalived, k3s | site B, replica, DNS | dumps, restore test |

Example: HAProxy master crashes → HA (VIP moves in ~3 s). Site A loses power → DR (promote B,
change DNS). Someone runs `DELETE FROM employees;` → Backup (replication already copied the
delete to B).

### 2.2 RPO and RTO

```
   data safe on B      │lost│          service down              │
 ──────────────────────┼────┼────────────────────────────────────┼──────►
                   10:30:58 10:31:00                          10:46:00
                   last copy DISASTER                      back on B
                       ◄────►◄────────────────────────────────────►
                        RPO                   RTO
```

- **RPO** (Recovery Point Objective): max data loss accepted, measured in time. Looks back.
- **RTO** (Recovery Time Objective): max downtime accepted. Looks forward.
- **RPA / RTA**: the *actual* values measured during a drill. Success = RPA ≤ RPO and RTA ≤ RTO.

Where your RPO comes from:

| Disaster | Saved by | RPO |
|---|---|---|
| Site A lost | MySQL replica on B | replication lag (1–3 s) |
| Bad DELETE / corruption | last backup (+ binlogs) | 1 h (hourly dump), seconds with point-in-time recovery |
| Tunnel down, then A lost | replica, frozen at tunnel cut | grows every second the tunnel is down |

Where your RTO comes from: detection (Prometheus) + decision (written procedure) +
promotion (script) + DNS switch (+ TTL) + verification.

### 2.3 Asynchronous replication

MySQL writes each change to the **binlog**. The replica connects to the primary, copies the
binlog into its **relay log** (receiver/IO thread), then replays it (applier/SQL thread).

```
 web pod ──INSERT──► MySQL A ──OK──► web pod        (A answers before B has it)
                       │
                       └── binlog via IPsec, TCP 3306 ──► relay log on B ──► tables on B
                 [ loss window = RPO if A dies here ]
```

- **Async** = fast, but can lose the last seconds. **Sync** = zero loss, but every write waits
  for B over the VPN (slow, blocks if the tunnel drops). Async is the right choice between sites.
- **GTID**: each transaction has a unique ID. The replica always knows what it already has;
  resuming after a tunnel cut and failing back are automatic (`SOURCE_AUTO_POSITION=1`).
- **ROW format**: the binlog stores changed rows, not SQL text → B ends up exactly like A.
- **super_read_only on B**: nobody can write to the replica by mistake.
- Two kinds of lag: data not yet received (truly lost if A dies) and data received but not yet
  applied (safe — **let the applier finish before promoting**).
- **Replication is not a backup**: `DROP TABLE` on A is replayed on B.

### 2.4 Split-brain, fencing

If B is promoted while A is still alive (e.g. only the tunnel was cut), both databases accept
writes and diverge (order 43 = Alice on A, Bob on B). Cannot be merged.
Protections: a **human decides**; **fencing** = make sure A cannot write before promoting B
(disable the NAT 80/443 rule on OPNsense A, or `SET GLOBAL super_read_only=ON` on A);
**quorum** = a third witness votes (not in this lab, but cite it). You already know the small
version: two Keepalived nodes with different `vrid`/password both take the VIP.

### 2.5 Why DNS for the site switch (and not a VIP)

A VIP moves with **gratuitous ARP**, which only works inside one Ethernet network. A and B are
different networks → no VIP can span them. Clients find the site by name, so we change what the
name points to: `www.hagate.lab → 192.168.1.11` (A) becomes `→ 192.168.1.50` (B).
**TTL**: clients cache the answer for TTL seconds → TTL 60 s, not 1 h, or the RTO grows by the TTL.
The client must have **both** DNS servers (A's DNS dies with A).

### 2.6 k3s (lightweight Kubernetes)

| Term | Meaning here |
|---|---|
| Node | a VM in the cluster (2 per site) |
| Server (control plane) | API server (6443), scheduler, controllers, SQLite state. Also runs pods. `.7` |
| Agent (worker) | runs pods. New VM `.9` |
| Pod | a running container (your PHP page) |
| Deployment | "keep 2 web pods running": recreated if they die (self-healing) |
| Service | stable internal IP/name pointing to the current pods |
| Ingress / Traefik | HTTP entry on port 80 of each node → routes to the Service |
| Pod network | 10.42.0.0/16 (internal). Pods talk to MySQL with their **node IP** (SNAT) |

**Reconciliation loop**: you declare the desired state, controllers compare with reality and fix
the difference, forever. Same YAML on A and B → same app on both sites.

Limit: one k3s server = the control plane is not redundant. If `.7` dies, pods on `.9` keep
serving, but nothing is rescheduled. Site B covers that case.

### 2.7 Prometheus / Grafana

Prometheus **pulls** metrics (`/metrics`) every 15 s from exporters, evaluates alert rules
(inactive → pending → firing). Grafana draws dashboards.
**Rule**: the watcher must be outside what can fail → **Prometheus on B probes site A**.

### 2.8 Backups and the 3-2-1 rule

3 copies, 2 media, 1 off-site: live DB on A, dump on A, dump copied to B.
A backup that was never restored is not a backup → **restore test on B**, which also measures
restore time (RTO for corruption). Dump + binlogs allow **point-in-time recovery** (restore 02:00
dump, replay binlogs to 10:14:59, just before the mistake).

### 2.9 Ansible

Idempotent: describes a state, changes only what differs. Run twice → `changed=0`.
All differences between A and B live in `group_vars/site_a.yml` / `site_b.yml`.
Rebuild a lost site = `vagrant up` + `ansible-playbook site.yml --limit site_a`.

---

## 3. Target architecture and addressing plan

| Machine | Site A | Site B | Role |
|---|---|---|---|
| OPNsense WAN | 192.168.1.11 | 192.168.1.50 | NAT, IPsec, **DNS** |
| OPNsense LAN | 10.0.2.1 | 10.15.15.1 | gateway |
| VIP | 10.0.2.100 | 10.15.15.100 | Keepalived |
| haproxy-master / backup | .5 / .6 | .10 / .11 | unchanged |
| **k3s server** (ex-web) | 10.0.2.7 | 10.15.15.7 | control plane + pods |
| **k3s agent** (new VM) | 10.0.2.9 | 10.15.15.9 | pods, monitoring |
| MySQL | 10.0.2.8 (**primary**, server_id 1) | 10.15.15.8 (**replica**, server_id 2) | |

New flows through IPsec:

| From | To | Port | Purpose |
|---|---|---|---|
| 10.15.15.8 | 10.0.2.8 | TCP 3306 | replica reads binlog |
| 10.0.2.8 | 10.15.15.8 | TCP 22 | rsync backups to B |
| 10.15.15.7/.9 | 10.0.2.100 | TCP 80 | Prometheus on B probes site A |

> k3s VMs need **2048 MB RAM** (1024 is too little for k3s + Prometheus + Grafana).

---

## 4. Build phase 1 — the new k3s agent VM

In the Vagrantfile, add a VM `sitea-k3s-agent` with IP `10.0.2.9` on the same internal network
(`siteA-lan`), and raise the RAM of `sitea-web` and the new VM to 2048 MB.
Same on site B (`10.15.15.9`, `siteB-lan`). Then:

```bash
vagrant up sitea-k3s-agent
vagrant reload sitea-web          # for the RAM change
ansible-playbook ansible/network.yml   # restore the default route via OPNsense
```

Add the VM to the inventory (`[k3s_agent]` group).

---

## 5. Build phase 2 — one Ansible project for both sites

Target layout (you can keep the two folders at first and merge later; the important part is
the variables):

```
ansible/
  inventory.ini        # [site_a:children] db_a web_a ha_a ... / [site_b:children] ...
  group_vars/
    site_a.yml
    site_b.yml
  roles/ network mysql k3s app haproxy keepalived monitoring backup
  site.yml
```

New variables (site A shown; site B mirrors them):

```yaml
k3s_server_ip: 10.0.2.7
k3s_agent_ip: 10.0.2.9
lan_cidr_mysql: "10.0.2.%"        # MySQL grant for pods (they use node IPs)
mysql_role: primary               # replica on site B
mysql_server_id: 1                # 2 on site B
peer_db_ip: 10.15.15.8            # the other site's MySQL
repl_user: repl
repl_pass: CHANGE_ME              # use ansible-vault in real life
www_ip: 192.168.1.11
```

---

## 6. Build phase 3 — k3s, offline install

**Vagrant pitfall**: each VM has 2 NICs. `enp0s3` is the Vagrant NAT (192.168.250.x),
`enp0s8` is the real LAN. Without options, k3s picks the NAT IP and the cluster breaks.
Always pass `--node-ip` and `--flannel-iface enp0s8`.

Copy the files into the VMs:

```bash
cd ~/Documents/HAGate/site-a
for vm in sitea-web sitea-k3s-agent; do
  vagrant upload ../offline/k3s/k3s /tmp/k3s $vm
  vagrant upload ../offline/k3s/k3s-airgap-images-amd64.tar.zst /tmp/k3s-airgap-images-amd64.tar.zst $vm
  vagrant upload ../offline/k3s/install.sh /tmp/install.sh $vm
  vagrant upload ../offline/images/hagate-web.tar /tmp/hagate-web.tar $vm
  vagrant upload ../offline/images/monitoring.tar /tmp/monitoring.tar $vm
done
```

On **each** node (prepare):

```bash
sudo install -m 755 /tmp/k3s /usr/local/bin/k3s
sudo mkdir -p /var/lib/rancher/k3s/agent/images
sudo cp /tmp/k3s-airgap-images-amd64.tar.zst /var/lib/rancher/k3s/agent/images/
```

On the **server** (10.0.2.7). First stop Apache, it uses port 80 that Traefik needs:

```bash
sudo systemctl disable --now apache2
sudo INSTALL_K3S_SKIP_DOWNLOAD=true \
     INSTALL_K3S_EXEC="server --node-ip 10.0.2.7 --flannel-iface enp0s8 --write-kubeconfig-mode 644" \
     sh /tmp/install.sh
sudo cat /var/lib/rancher/k3s/server/node-token
```

On the **agent** (10.0.2.9):

```bash
sudo INSTALL_K3S_SKIP_DOWNLOAD=true K3S_URL=https://10.0.2.7:6443 K3S_TOKEN=<token> \
     INSTALL_K3S_EXEC="agent --node-ip 10.0.2.9 --flannel-iface enp0s8" \
     sh /tmp/install.sh
```

Import your images on **both** nodes:

```bash
sudo k3s ctr images import /tmp/hagate-web.tar
sudo k3s ctr images import /tmp/monitoring.tar
```

Check (on the server):

```bash
kubectl get nodes -o wide        # 2 nodes Ready, INTERNAL-IP 10.0.2.7 and 10.0.2.9
kubectl get pods -A              # traefik, coredns, svclb-traefik ... Running
curl -I http://10.0.2.7          # 404 from Traefik = good (no Ingress yet)
```

---

## 7. Build phase 4 — the web app in k3s + HAProxy change

### 7.1 MySQL grant (pods connect with node IPs .7 and .9)

On MySQL A:

```sql
CREATE USER IF NOT EXISTS 'app'@'10.0.2.%' IDENTIFIED BY 'app123';
GRANT ALL PRIVILEGES ON appdb.* TO 'app'@'10.0.2.%';
```

(Site B: `10.15.15.%` — but on B the replica is read-only, see phase 7.)

### 7.2 The page as a ConfigMap

Render your existing `index.php.j2` with the site values (Ansible `template`), then:

```bash
kubectl create namespace hagate
kubectl -n hagate create configmap web-page --from-file=index.php=/tmp/index.php
```

### 7.3 Deployment + Service + Ingress (`web.yaml`)

```yaml
apiVersion: apps/v1
kind: Deployment
metadata: { name: web, namespace: hagate }
spec:
  replicas: 2
  selector: { matchLabels: { app: web } }
  template:
    metadata: { labels: { app: web } }
    spec:
      containers:
      - name: php
        image: hagate-web:1.0
        imagePullPolicy: IfNotPresent
        ports: [{ containerPort: 80 }]
        volumeMounts: [{ name: page, mountPath: /var/www/html }]
        readinessProbe: { httpGet: { path: /, port: 80 }, periodSeconds: 5 }
        livenessProbe:  { httpGet: { path: /, port: 80 }, periodSeconds: 10 }
      volumes:
      - name: page
        configMap: { name: web-page }
---
apiVersion: v1
kind: Service
metadata: { name: web, namespace: hagate }
spec:
  selector: { app: web }
  ports: [{ port: 80, targetPort: 80 }]
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata: { name: web, namespace: hagate }
spec:
  rules:
  - http:
      paths:
      - path: /
        pathType: Prefix
        backend: { service: { name: web, port: { number: 80 } } }
```

```bash
kubectl apply -f web.yaml
kubectl -n hagate get pods -o wide         # 2 pods, ideally one on each node
curl -s http://10.0.2.7 | grep -c 'Sarah Ben Ali'   # 1
curl -s http://10.0.2.9 | grep -c 'Sarah Ben Ali'   # 1
```

### 7.4 HAProxy backend (`haproxy.cfg.j2`)

```
backend web_servers
    balance roundrobin
    option httpchk GET /
    server k3s-server {{ k3s_server_ip }}:80 check
    server k3s-agent  {{ k3s_agent_ip }}:80 check
```

```bash
ansible-playbook ansible/site.yml --tags haproxy
curl -I http://10.0.2.100          # 200
kubectl -n hagate delete pod -l app=web ; kubectl -n hagate get pods -w   # pods come back
```

---

## 8. Build phase 5 — Prometheus + Grafana

Minimal setup, all in namespace `monitoring`, images already imported.

```yaml
# monitoring.yaml
apiVersion: v1
kind: Namespace
metadata: { name: monitoring }
---
apiVersion: v1
kind: ConfigMap
metadata: { name: prometheus-config, namespace: monitoring }
data:
  prometheus.yml: |
    global: { scrape_interval: 15s, evaluation_interval: 15s }
    rule_files: [ /etc/prometheus/alerts.yml ]
    scrape_configs:
      - job_name: node
        static_configs: [{ targets: ['10.0.2.7:9100','10.0.2.9:9100'] }]
      - job_name: mysql
        static_configs: [{ targets: ['mysqld-exporter:9104'] }]
      - job_name: site-web
        metrics_path: /probe
        params: { module: [http_2xx] }
        static_configs:
          - targets: ['http://10.0.2.100']          # own site
            labels: { site: local }
          # ON SITE B ONLY, add the other site:
          # - targets: ['http://10.0.2.100']
          #   labels: { site: A }
        relabel_configs:
          - { source_labels: [__address__], target_label: __param_target }
          - { source_labels: [__param_target], target_label: instance }
          - { target_label: __address__, replacement: 'blackbox:9115' }
  alerts.yml: |
    groups:
    - name: dr
      rules:
      - alert: SiteADown
        expr: probe_success{site="A"} == 0
        for: 30s
      - alert: ReplicationLag
        expr: mysql_slave_status_seconds_behind_master > 60
        for: 2m
      - alert: ReplicationStopped
        expr: mysql_slave_status_slave_io_running == 0 or mysql_slave_status_slave_sql_running == 0
        for: 1m
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: prometheus, namespace: monitoring }
spec:
  replicas: 1
  selector: { matchLabels: { app: prometheus } }
  template:
    metadata: { labels: { app: prometheus } }
    spec:
      containers:
      - name: prometheus
        image: prom/prometheus:v2.53.0
        args: ["--config.file=/etc/prometheus/prometheus.yml"]
        ports: [{ containerPort: 9090 }]
        volumeMounts: [{ name: cfg, mountPath: /etc/prometheus }]
      volumes: [{ name: cfg, configMap: { name: prometheus-config } }]
---
apiVersion: v1
kind: Service
metadata: { name: prometheus, namespace: monitoring }
spec: { type: NodePort, selector: { app: prometheus }, ports: [{ port: 9090, nodePort: 30090 }] }
---
apiVersion: apps/v1
kind: DaemonSet
metadata: { name: node-exporter, namespace: monitoring }
spec:
  selector: { matchLabels: { app: node-exporter } }
  template:
    metadata: { labels: { app: node-exporter } }
    spec:
      hostNetwork: true
      containers:
      - name: node-exporter
        image: prom/node-exporter:v1.8.1
        ports: [{ containerPort: 9100 }]
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: blackbox, namespace: monitoring }
spec:
  replicas: 1
  selector: { matchLabels: { app: blackbox } }
  template:
    metadata: { labels: { app: blackbox } }
    spec:
      containers:
      - { name: blackbox, image: prom/blackbox-exporter:v0.25.0, ports: [{ containerPort: 9115 }] }
---
apiVersion: v1
kind: Service
metadata: { name: blackbox, namespace: monitoring }
spec: { selector: { app: blackbox }, ports: [{ port: 9115 }] }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: mysqld-exporter, namespace: monitoring }
spec:
  replicas: 1
  selector: { matchLabels: { app: mysqld-exporter } }
  template:
    metadata: { labels: { app: mysqld-exporter } }
    spec:
      containers:
      - name: mysqld-exporter
        image: prom/mysqld-exporter:v0.15.1
        args: ["--mysqld.address=10.0.2.8:3306", "--mysqld.username=exporter"]
        env: [{ name: MYSQLD_EXPORTER_PASSWORD, value: "exporter123" }]
        ports: [{ containerPort: 9104 }]
---
apiVersion: v1
kind: Service
metadata: { name: mysqld-exporter, namespace: monitoring }
spec: { selector: { app: mysqld-exporter }, ports: [{ port: 9104 }] }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: grafana, namespace: monitoring }
spec:
  replicas: 1
  selector: { matchLabels: { app: grafana } }
  template:
    metadata: { labels: { app: grafana } }
    spec:
      containers:
      - { name: grafana, image: grafana/grafana:11.1.0, ports: [{ containerPort: 3000 }] }
---
apiVersion: v1
kind: Service
metadata: { name: grafana, namespace: monitoring }
spec: { type: NodePort, selector: { app: grafana }, ports: [{ port: 3000, nodePort: 30300 }] }
```

MySQL user for the exporter (on each site's MySQL; on B create it on A, it replicates):

```sql
CREATE USER 'exporter'@'10.0.2.%' IDENTIFIED BY 'exporter123' WITH MAX_USER_CONNECTIONS 3;
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'10.0.2.%';
```

```bash
kubectl apply -f monitoring.yaml
kubectl -n monitoring get pods
# Prometheus UI: http://10.0.2.7:30090  (Status → Targets: all UP)
# Grafana:       http://10.0.2.7:30300  (admin/admin) → add data source http://prometheus.monitoring:9090
```

Reach these UIs from your PC with an SSH tunnel, like OPNsense:
`vagrant ssh sitea-web -- -L 9090:10.0.2.7:30090 -L 3000:10.0.2.7:30300`.

---

## 9. Build phase 6 — IPsec firewall rules

**Firewall → Rules → IPsec** (decrypted traffic, not WAN):

| Firewall | Source | Destination | Port |
|---|---|---|---|
| OPNsense A | 10.15.15.8 | 10.0.2.8 | TCP 3306 |
| OPNsense A | 10.15.15.0/24 | 10.0.2.100 | TCP 80 (probably already allowed) |
| OPNsense B | 10.0.2.8 | 10.15.15.8 | TCP 22 |

```bash
# from site B's MySQL VM
nc -zv -w3 10.0.2.8 3306         # succeeded
```

---

## 10. Build phase 7 — MySQL replication A → B

### 10.1 Configuration (Ansible `mysql` role, file `zz-lan.cnf`)

Site A:

```ini
[mysqld]
bind-address             = 10.0.2.8
server_id                = 1
log_bin                  = mysql-bin
binlog_format            = ROW
gtid_mode                = ON
enforce_gtid_consistency = ON
```

Site B:

```ini
[mysqld]
bind-address             = 10.15.15.8
server_id                = 2
log_bin                  = mysql-bin
binlog_format            = ROW
gtid_mode                = ON
enforce_gtid_consistency = ON
read_only                = ON
super_read_only          = ON
```

Restart MySQL on both (`sudo systemctl restart mysql`).

### 10.2 Replication user (on A)

```sql
CREATE USER 'repl'@'10.15.15.8' IDENTIFIED BY 'CHANGE_ME';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'10.15.15.8';
```

### 10.3 Initial copy A → B

On A:

```bash
sudo mysqldump --all-databases --single-transaction --triggers --routines --events \
     --set-gtid-purged=ON > /tmp/full.sql
scp /tmp/full.sql vagrant@10.15.15.8:/tmp/      # or via rsync user, through IPsec
```

On B (MySQL 8.0 on Ubuntu 22.04):

```sql
SET GLOBAL super_read_only = OFF;
RESET MASTER;                 -- MySQL 8.4: RESET BINARY LOGS AND GTIDS;
SOURCE /tmp/full.sql;
CHANGE REPLICATION SOURCE TO
  SOURCE_HOST='10.0.2.8', SOURCE_USER='repl', SOURCE_PASSWORD='CHANGE_ME',
  SOURCE_AUTO_POSITION=1, GET_SOURCE_PUBLIC_KEY=1;
START REPLICA;
SET GLOBAL super_read_only = ON;
SHOW REPLICA STATUS\G
```

Expected: `Replica_IO_Running: Yes`, `Replica_SQL_Running: Yes`, `Seconds_Behind_Source: 0`.

### 10.4 Tests

```sql
-- on A
INSERT INTO appdb.employees (name, job_title, email) VALUES ('Repl Test','QA','r@olive.lab');
-- on B, 1 s later
SELECT * FROM appdb.employees WHERE name='Repl Test';     -- found
INSERT INTO appdb.employees (name, job_title, email) VALUES ('x','x','x');  -- ERROR 1290 (read-only)
```

Cut the tunnel for 1 min, insert on A, restore the tunnel → the row arrives on B (GTID resume).

Note: the web pods on B read B's replica, so B's page shows A's data (read-only). Writes on B
only work after promotion (section 13). That is expected for a warm standby.

---

## 11. Build phase 8 — backups, off-site copy, restore test

### 11.1 On B: a backup user and folder

```bash
sudo useradd -m -s /bin/bash backup && sudo mkdir -p /backup && sudo chown backup /backup
```

Put A's MySQL VM root public key in `/home/backup/.ssh/authorized_keys` on B.

### 11.2 On A: `/usr/local/bin/hagate-backup.sh`

```bash
#!/bin/bash
set -euo pipefail
F=/backup/appdb-$(date +%F-%H%M).sql.gz
mkdir -p /backup
mysqldump --single-transaction --source-data=2 --all-databases --triggers --routines | gzip > "$F"
rsync -a "$F" /var/lib/mysql/mysql-bin.[0-9]* backup@10.15.15.8:/backup/
find /backup -name 'appdb-*.sql.gz' -mtime +7 -delete
echo "backup ok $(date)" >> /var/log/hagate-backup.log
```

Cron (`/etc/cron.d/hagate-backup`): `0 * * * * root /usr/local/bin/hagate-backup.sh`

### 11.3 On B: restore test in a scratch instance (port 3307, never the replica)

```bash
sudo mkdir -p /var/lib/mysql-test && sudo chown mysql:mysql /var/lib/mysql-test
sudo mysqld --initialize-insecure --user=mysql --datadir=/var/lib/mysql-test
sudo mysqld --user=mysql --datadir=/var/lib/mysql-test --port=3307 \
     --socket=/tmp/mysql-test.sock --mysqlx=OFF --server-id=99 --log-bin=OFF &
sleep 10
time (zcat "$(ls -t /backup/appdb-*.sql.gz | head -1)" | mysql -S /tmp/mysql-test.sock)
mysql -S /tmp/mysql-test.sock -e "SELECT COUNT(*) FROM appdb.employees"
mysqladmin -S /tmp/mysql-test.sock shutdown
```

(On Ubuntu, AppArmor may block the extra datadir: if so, run the test in a 3rd small VM, or
`sudo aa-complain /usr/sbin/mysqld` for the lab.)

Write down the `time` result: it is your RTO for a corruption scenario.

### 11.4 Point-in-time recovery (know how, test once)

```bash
zcat appdb-2026-12-09-0200.sql.gz | mysql
mysqlbinlog --stop-datetime="2026-12-09 10:14:59" /backup/mysql-bin.0000* | mysql
```

---

## 12. Build phase 9 — DNS on OPNsense

On **both** OPNsense: **Services → Unbound DNS → General**: enabled, listen on LAN (and WAN if
your test client is on 192.168.1.0/24). **Services → Unbound DNS → Overrides → Host**:

| Host | Domain | IP (normal) |
|---|---|---|
| www | hagate.lab | 192.168.1.11 |

Client: configure **both** DNS servers (OPNsense A first, OPNsense B second).
TTL: Unbound local data uses a default TTL; keep it low and flush the client cache in tests:
`resolvectl flush-caches`.

```bash
dig @192.168.1.11 www.hagate.lab +short    # 192.168.1.11
dig @192.168.1.50 www.hagate.lab +short    # 192.168.1.11 (normal mode)
```

If DNS on the WAN interface is not wanted, the test client can just use
`curl --resolve www.hagate.lab:80:192.168.1.50 http://www.hagate.lab` to simulate the change.

---

## 13. The failover runbook (disaster day)

```
1. DETECT    Prometheus on B: SiteADown firing
2. CONFIRM   A really down? (VirtualBox console, ping 192.168.1.11, Grafana) → declare disaster
3. FENCE     if A answers at all: disable NAT 80/443 on OPNsense A, super_read_only=ON on MySQL A
4. DRAIN     on B: wait until Retrieved_Gtid_Set == Executed_Gtid_Set (all received data applied)
5. PROMOTE   on B:  STOP REPLICA; RESET REPLICA ALL;
                    SET GLOBAL super_read_only=OFF; SET GLOBAL read_only=OFF;
6. DNS       OPNsense B: www.hagate.lab → 192.168.1.50
7. VERIFY    curl -I http://www.hagate.lab → 200 ; add a row via the page ; it is saved
8. RECORD    write down the times (detection, decision, back online) → RTA, RPA
```

Also, after promotion, the app on B needs the `app` user to be allowed to write:
`GRANT ALL ON appdb.* TO 'app'@'10.15.15.%'` (create it on A beforehand: it replicates to B).

---

## 14. Disaster drill: measuring RPO and RTO

Prepare on A:

```sql
CREATE TABLE IF NOT EXISTS appdb.hb (id INT PRIMARY KEY, ts DATETIME(3));
```

Run during the drill:

```bash
# on MySQL A: heartbeat every second
while true; do sudo mysql -e "REPLACE INTO appdb.hb VALUES (1, NOW(3))"; sleep 1; done

# on the client: HTTP status every second
while true; do echo "$(date +%T) $(curl -s -o /dev/null -m 2 -w '%{http_code}' http://www.hagate.lab)"; sleep 1; done

# the disaster: power off all site A VMs at once
for vm in sitea-opnsense sitea-mysql sitea-web sitea-k3s-agent sitea-haproxy-master sitea-haproxy-backup; do
  VBoxManage controlvm $vm poweroff &
done
```

- **RPA** = time of power-off − `SELECT ts FROM appdb.hb` on B.
- **RTA** = first `200` after the cut − last `200` before the cut.

Write them in the report next to the objectives (e.g. RPO 1 min, RTO 30 min).

---

## 15. Failback to A

1. Rebuild A: `vagrant up` + `ansible-playbook site.yml --limit site_a` with
   `mysql_role: replica` for A.
2. Make A a replica of B (same commands as phase 7, roles swapped:
   `SOURCE_HOST='10.15.15.8'`, user `repl@10.0.2.8` created on B, IPsec rule 3306 B←A).
3. Wait for `Seconds_Behind_Source = 0`.
4. Maintenance window: B `super_read_only=ON` → wait lag 0 → promote A → DNS back to
   192.168.1.11 → make B a replica of A again.

---

## 16. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `kubectl get nodes` shows 192.168.250.x | forgot `--node-ip` / `--flannel-iface enp0s8` |
| Agent never joins | wrong token, or 6443 blocked; `journalctl -u k3s-agent -f` |
| Pod `ErrImagePull` | image not imported on that node, or tag `latest`; `sudo k3s ctr images ls \| grep hagate` |
| Traefik not on port 80 | Apache still running on the server node: `systemctl disable --now apache2` |
| Page: `Access denied for user 'app'@'10.0.2.9'` | widen grant to `'app'@'10.0.2.%'` |
| Page: `Call to undefined function mysqli` | you used stock `php:8.2-apache` instead of `hagate-web:1.0` |
| HAProxy 503 | backend still points to Apache; check `haproxy -c -f /etc/haproxy/haproxy.cfg` |
| `Replica_IO_Running: Connecting` | IPsec rule 3306 missing, wrong `bind-address`, or wrong repl password |
| Error 1236 "purged binlogs" | B is too far behind / GTIDs mismatch → redo the initial copy |
| `Replica_SQL_Running: No` with duplicate key | someone wrote on B → check `super_read_only` |
| Pods OOMKilled / VM frozen | raise VM RAM to 2048 MB |
| `SiteADown` never fires | blackbox target is the local site, not A; check `site="A"` label on B |

---

## 17. Oral exam questions

- **HA vs DR?** HA: one component, automatic, seconds, same site. DR: whole site, other site,
  minutes, human decision.
- **Why backups if you replicate?** Replication copies mistakes (`DROP TABLE` replayed on B).
- **Your RPO?** Site loss: replication lag (seconds). Corruption: 1 h, or seconds with PITR.
- **Your RTO and how to reduce it?** Detection + decision + promotion + DNS(+TTL) + checks.
  Prometheus, written runbook, scripts, TTL 60 s, Ansible for rebuild.
- **Why async?** VPN latency; sync would slow every write and block if the tunnel drops.
- **Split-brain?** Two primaries writing; avoided by human decision, fencing, super_read_only.
- **Tunnel down?** A keeps serving, RPO grows, alert on lag; GTID resumes automatically.
- **Why DNS and not a VIP between sites?** VIP = gratuitous ARP = one Ethernet segment only.
- **Weak points of the design?** Single k3s server per site; single MySQL per site (a MySQL VM
  failure on A forces a choice: wait for restart or full DR); DNS TTL caching.
