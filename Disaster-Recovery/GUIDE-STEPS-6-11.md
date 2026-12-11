# HAGate v2 — Disaster Recovery, Steps 6 to 11 (study guide)

For each step: **the idea**, **why**, **who does what**, **the code explained line by line**,
**how to check**, and **questions the professor may ask (with answers)**.

> Example values: Site A OPNsense WAN = `192.168.1.11`, Site B OPNsense WAN = `192.168.1.50`
> (read the real ones on each OPNsense dashboard). Database = `appdb`. Password `repl123` = example.

---

## 0. The big picture (learn this first)

```
          Site A (you)  — ACTIVE                     Site B (friend) — STANDBY
   ┌──────────────────────────────┐            ┌──────────────────────────────┐
   │ VIP 10.0.2.100 (HAProxy x2)  │            │ VIP 10.15.15.100             │
   │ k3s: web pods on .7 and .9   │  IPsec     │ k3s: web pods on .7 and .9   │
   │ MySQL PRIMARY 10.0.2.8 ──────┼──tunnel───►│ MySQL REPLICA 10.15.15.8     │
   │ backups every hour ──────────┼───────────►│ backup folder                │
   │                              │◄───────────┼─ Prometheus B checks A       │
   └──────────────────────────────┘            └──────────────────────────────┘
            ▲                                                ▲
            └───────── www.hagate.lab (DNS) points to A ─────┘ (to B on disaster day)
```

| Word | Simple meaning |
|---|---|
| **HA** (High Availability) | Survive a *small* failure *inside one site* (one VM dies). We already have it: keepalived VIP, 2 HAProxy, 2 k3s nodes. |
| **DR** (Disaster Recovery) | Survive the loss of a *whole site*. That is Steps 6–11. |
| **RPO** (Recovery Point Objective) | How much data we can lose. Replication ≈ 1 second. Backups = up to 1 hour. |
| **RTO** (Recovery Time Objective) | How long the site is down. Measured with a stopwatch in Step 10. |
| **Failover** | Move service from A to B (Step 10). |
| **Failback** | Move it back from B to A (Step 11). |
| **Split-brain** | Two databases both accept writes → data splits in two, impossible to merge cleanly. |
| **Fencing** | Make 100 % sure the old primary is dead/blocked before promoting the new one. |

**Our design choice:** *active / passive*, *asynchronous replication*, *manual failover with a runbook*, *DNS switch*.

---

## Step 6 — Firewall rules in the IPsec tunnel

### Idea
The tunnel already joins `10.0.2.0/24` and `10.15.15.0/24`, but OPNsense **blocks everything by default**.
We open only the 4 flows DR needs.

| # | Who adds it (on which OPNsense) | Source → Destination | Port | Used for |
|---|---|---|---|---|
| 1 | **You** (A) | 10.15.15.8 → 10.0.2.8 | 3306 | B reads A's binlog (Step 7) |
| 3 | **You** (A) | 10.15.15.0/24 → 10.0.2.100 | 80 | Prometheus B checks if A is alive |
| 2 | **Friend** (B) | 10.0.2.8 → 10.15.15.8 | 22 | rsync of backups (Step 8) |
| 4 | **Friend** (B) | 10.0.2.8 → 10.15.15.8 | 3306 | A reads B during failback (Step 11) |

A rule goes on the firewall that **receives** the traffic: *Firewall → Rules → IPsec → Add*,
Action Pass, Protocol TCP, Source, Destination, Port → Save → **Apply changes**.

### Check
```bash
# on siteb-mysql (friend)
nc -zv 10.0.2.8 3306      # nc = netcat, -z = only test, -v = verbose → "succeeded"
# on sitea-mysql (you)
nc -zv 10.15.15.8 22
```

### Why
- **Least privilege**: only exact IPs and ports, not "allow all". If a machine is hacked it cannot reach everything.
- **IPsec** = traffic between sites is encrypted (the MySQL data travels over the Wi-Fi/LAN).
- Rule on the receiving side because OPNsense filters traffic when it *enters* an interface (here the IPsec interface).

### Professor questions
- **Why not allow all traffic in the tunnel?** → Least privilege; reduces attack surface; documents exactly which flows exist.
- **Why is port 80 opened from B to A?** → Monitoring must come from *outside* the site: if A monitors itself and A dies, nobody raises the alarm.
- **Why rule 4 now if it is only for failback?** → It is prepared in advance; during a disaster you do not want to edit firewalls under stress.

---

## Step 7 — MySQL asynchronous replication (A → B)

### Idea
MySQL A writes every change in a journal, the **binary log (binlog)**. Each transaction gets a unique ID, a **GTID**
(`server_uuid:number`). MySQL B connects to A as user `repl`, downloads the binlog (I/O thread → *relay log*)
and replays it (SQL thread). B is **read-only**.

```
 App ──INSERT──► MySQL A ──writes──► binlog (GTID …:41)
                                         │  IO thread of B pulls it (port 3306, user repl)
                                         ▼
                           MySQL B relay log ──SQL thread replays──► data on B (read-only)
```

### Who does what
| Order | You (sitea-mysql) | Friend (siteb-mysql) |
|---|---|---|
| 1 | edit config, restart | edit config, restart |
| 2 | create user `repl`, make dump `start.sql`, send it | wait |
| 3 | wait | load dump, `CHANGE REPLICATION SOURCE`, `START REPLICA` |
| 4 | add an employee | see it appear |

### Code — you (A)
`/etc/mysql/mysql.conf.d/mysqld.cnf`, in `[mysqld]`:
```ini
server-id                = 1        # unique number of this server in the replication group
log_bin                  = mysql-bin # turn on the binlog (files mysql-bin.000001, …)
binlog_format            = ROW      # log the changed ROWS, not the SQL text → always same result on B
gtid_mode                = ON       # give every transaction a global ID
enforce_gtid_consistency = ON       # refuse statements that cannot be logged safely with GTID
```
```bash
sudo systemctl restart mysql
ss -ltnp | grep 3306          # must show 0.0.0.0:3306 (not 127.0.0.1) so B can connect

sudo mysql -e "CREATE USER 'repl'@'10.15.15.8' IDENTIFIED BY 'repl123';
               GRANT REPLICATION SLAVE ON *.* TO 'repl'@'10.15.15.8';
               FLUSH PRIVILEGES;"
#  'repl'@'10.15.15.8' → this user can ONLY log in from B's database IP
#  REPLICATION SLAVE   → the only right it needs: read the binlog (least privilege)

sudo mysqldump --databases appdb --single-transaction --set-gtid-purged=ON > /tmp/start.sql
#  --databases appdb       → dump only the app database (with CREATE DATABASE)
#  --single-transaction    → consistent snapshot WITHOUT locking tables (InnoDB)
#  --set-gtid-purged=ON    → write in the file "these GTIDs are already included",
#                            so B knows exactly where to continue
```
Copy `start.sql` to your friend (scp through the tunnel or USB).

### Code — friend (B)
```ini
server-id                = 2        # different from A, otherwise replication refuses / loops
log_bin                  = mysql-bin # B also keeps a binlog → needed when B becomes primary
binlog_format            = ROW
gtid_mode                = ON
enforce_gtid_consistency = ON
read_only                = ON       # normal users cannot write
super_read_only          = ON       # even root/admin cannot write → protection against split-brain
```
```bash
sudo systemctl restart mysql
sudo mysql -e "RESET MASTER;"   # empty B's own GTID history, required before importing gtid_purged
sudo mysql < start.sql          # load A's data + A's GTID position
```
```sql
CHANGE REPLICATION SOURCE TO
  SOURCE_HOST='10.0.2.8',          -- who is the primary
  SOURCE_USER='repl', SOURCE_PASSWORD='repl123',
  SOURCE_AUTO_POSITION=1,          -- use GTID: B says "I have up to …:40, send me the rest"
  GET_SOURCE_PUBLIC_KEY=1;         -- needed by MySQL 8 password plugin (caching_sha2) without TLS
START REPLICA;
```

### Check
```bash
sudo mysql -e "SHOW REPLICA STATUS\G" | grep -E "Running|Behind|Error"
#   Replica_IO_Running: Yes      ← downloading binlog from A works (network + user OK)
#   Replica_SQL_Running: Yes     ← replaying works
#   Seconds_Behind_Source: 0     ← lag (≈ RPO)
#   Last_IO_Error / Last_SQL_Error: empty
```
Then add an employee on A's website → `SELECT` on B → it is there. Prometheus alerts
`ReplicationStopped` / `ReplicationLag` (from Step 5) now have real data.

### Why
- **Replication** gives a *live* copy → RPO of seconds, fast failover (no restore needed).
- **Asynchronous**: A does not wait for B. The link between sites is slower and can break; with synchronous
  replication every write on A would be slow, and A would **block** if the tunnel is down.
  Price: we can lose the last ~1 s of data (the RPO).
- **GTID** instead of file+position: after a failover, every server knows exactly which transactions it has;
  `SOURCE_AUTO_POSITION=1` finds the right point automatically. Makes failover/failback much easier.
- **ROW format**: statements like `NOW()`, `RAND()`, `UUID()` could give a different result on B with STATEMENT format.
- **super_read_only**: a replica must never receive writes, otherwise it diverges from A ("errant transactions").

### Professor questions
- **Sync vs async?** → Async: no latency on A, A keeps working if B/tunnel is down. Cost: RPO > 0. Middle option: *semi-synchronous* (A waits until B *received* the event, not applied).
- **What happens if the tunnel breaks for 10 minutes?** → IO thread shows `Connecting`, retries. When back, B asks for the missing GTIDs and catches up, as long as A still has the binlog files (kept 30 days by default: `binlog_expire_logs_seconds`).
- **Why must server-id be different?** → Each event carries the server-id of its origin; a server ignores its own events, so equal ids break replication.
- **Is replication a backup?** → No! A `DELETE` on A is replicated to B in 1 s. That is why Step 8 exists.
- **Why log_bin on B too?** → When B is promoted (Step 10), A must later replicate *from* B (Step 11).
- **How do you measure RPO?** → `Seconds_Behind_Source`, or in the drill: the last employee written before the crash — is it on B?

---

## Step 8 — Backups (3-2-1) and restore test

### Idea
Every hour, a **logical dump** (SQL file) of `appdb` is created on A, compressed, kept 7 days,
and copied to B with **rsync over SSH**. Then we **prove** it works by restoring it.

**3-2-1 rule**: 3 copies of the data (live DB, dump on A, dump on B), on 2 different machines/media, 1 off-site (B).

### Who does what
| Order | You (sitea-mysql) | Friend (siteb-mysql) |
|---|---|---|
| 1 | create SSH key, send the `.pub` | create user `backup` + folder |
| 2 | wait | put your key in `authorized_keys` |
| 3 | script + cron, run once | check the file arrived |
| 4 | restore test, note the time | — |

### Code — friend (B)
```bash
sudo useradd -m backup                                  # dedicated user, no admin rights
sudo mkdir -p /var/backups/from-site-a
sudo chown backup /var/backups/from-site-a
sudo -u backup mkdir -p /home/backup/.ssh
sudo -u backup nano /home/backup/.ssh/authorized_keys   # paste YOUR public key, save
sudo chmod 700 /home/backup/.ssh && sudo chmod 600 /home/backup/.ssh/authorized_keys
```

### Code — you (A)
```bash
sudo ssh-keygen -t ed25519 -N "" -f /root/.ssh/id_ed25519   # key for root (cron runs as root), no passphrase
sudo cat /root/.ssh/id_ed25519.pub                          # send this line to your friend
sudo ssh backup@10.15.15.8 true                             # once: answer "yes" to save B's host key
```
`/usr/local/bin/backup.sh`:
```bash
#!/bin/bash
set -e                                                   # stop at the first error
mkdir -p /var/backups/mysql
F=/var/backups/mysql/appdb-$(date +%F-%H%M).sql.gz       # file name with date: appdb-2026-12-10-1400.sql.gz
mysqldump --single-transaction appdb | gzip > "$F"       # consistent dump, compressed
find /var/backups/mysql -name '*.gz' -mtime +7 -delete   # retention: delete files older than 7 days
rsync -a /var/backups/mysql/ backup@10.15.15.8:/var/backups/from-site-a/
#  rsync -a → copies only new/changed files, keeps dates; over SSH → encrypted, key auth
```
```bash
sudo chmod +x /usr/local/bin/backup.sh
echo "0 * * * * root /usr/local/bin/backup.sh" | sudo tee /etc/cron.d/hagate-backup
#  cron: minute 0, every hour, every day, as root
sudo /usr/local/bin/backup.sh          # run once now
```

### Check + restore test
```bash
ls -lh /var/backups/from-site-a/       # friend: the .gz file is there

# you: restore the newest dump into a TEST database, and time it
sudo mysql -e "CREATE DATABASE restore_test"
time (gunzip < $(ls -t /var/backups/mysql/*.gz | head -1) | sudo mysql restore_test)
sudo mysql -e "SHOW TABLES FROM appdb"                         # find the table name
sudo mysql -e "SELECT COUNT(*) FROM appdb.employees; SELECT COUNT(*) FROM restore_test.employees;"
sudo mysql -e "DROP DATABASE restore_test"
```
Same count → the backup is valid. Note the `real` time → that is the **RTO of the backup path**.

### Why
- Replication protects against **losing a machine/site**; backups protect against **losing data**
  (human error, bug, ransomware, corrupted table) because they are *in the past*.
- `--single-transaction`: InnoDB snapshot → consistent dump while the site keeps running (no table locks).
- **Off-site copy** (B): if site A burns, the dumps on A burn with it.
- **Retention 7 days**: you can go back to before an error that was noticed late.
- **Restore test**: "a backup that was never restored is not a backup". It also gives a real number for the report.
- **SSH key, dedicated user**: no password in the script; user `backup` can only write to its folder.

### Professor questions
- **Difference between replication and backup?** → Replication = availability, copies errors instantly. Backup = point-in-time copy to recover from errors.
- **What is the RPO of the backups?** → Up to 1 hour (cron every hour). Could be improved with binlog backups (point-in-time recovery).
- **Logical vs physical backup?** → Logical (mysqldump) = SQL text, portable, slower to restore on big DBs. Physical (e.g. Percona XtraBackup) = copy of data files, faster for large DBs. Our DB is small → logical is fine.
- **Why compress?** → Less disk and less traffic in the tunnel.
- **How do you know the backup works?** → Restore test, row counts compared, time measured.

---

## Step 9 — DNS name `www.hagate.lab` and the port forward

### Idea
Users type a **name**. The DNS (Unbound on OPNsense) answers with an IP. Normally: **A's WAN IP**.
On disaster day: change that one record to **B's WAN IP**. Each OPNsense forwards port 80 of its WAN to its own VIP.

```
browser ──"www.hagate.lab?"──► Unbound ──"192.168.1.11"──► OPNsense A WAN:80 ──port forward──► VIP 10.0.2.100
disaster day:                          ──"192.168.1.50"──► OPNsense B WAN:80 ──port forward──► VIP 10.15.15.100
```

### Who does what (same time, each on own OPNsense)
1. *Firewall → NAT → Port Forward → Add*: Interface **WAN**, TCP, Destination **WAN address** port **80**,
   Redirect target IP = your VIP (A: `10.0.2.100`, B: `10.15.15.100`), port 80 → Save → Apply.
2. *Services → Unbound DNS → Overrides → Host → Add*: Host `www`, Domain `hagate.lab`,
   IP **192.168.1.11** (both point to A for now) → Save → Apply.
   (If your Unbound version allows, set a short TTL such as 60 s.)

### Check (from the laptop)
```bash
dig +short @192.168.1.11 www.hagate.lab         # ask A's DNS → 192.168.1.11
dig +short @192.168.1.50 www.hagate.lab         # ask B's DNS → 192.168.1.11 too
curl -s -o /dev/null -w "%{http_code}\n" --resolve www.hagate.lab:80:192.168.1.11 http://www.hagate.lab   # 200
```
`--resolve` forces the name → IP for this test, without changing the laptop's DNS settings.

### Why
- **Why DNS and not one VIP for both sites?** → A VIP (VRRP/keepalived) works only inside **one L2 network**.
  A and B are different networks in different places → the standard way across sites is DNS.
- **Two DNS servers** (A and B): if site A dies, its DNS dies too; B's DNS still answers.
- **Short TTL**: clients cache the answer for TTL seconds. Long TTL = clients keep going to dead A → adds to RTO.
- **`.lab`**: private name for the lab, no need to buy a public domain.

### Professor questions
- **What is the weakness of DNS failover?** → Caching (TTL, browser cache) → some clients switch late. Mitigation: short TTL.
- **Why not automatic DNS switch?** → Possible (health-checked DNS), but automatic switching without fencing risks split-brain; we chose manual with a runbook.
- **What is a port forward (DNAT)?** → OPNsense rewrites the destination `WAN:80` → `VIP:80`, so the internal network stays hidden.

---

## Step 10 — The disaster drill (failover A → B)

### Idea
We **simulate** the loss of site A (power off all its VMs) and bring B up following a fixed **runbook**,
with a stopwatch. Result = measured **RTO** and **RPO**.

### Runbook (who does what)
| # | Step | Who | Command / action | Why |
|---|---|---|---|---|
| 0 | Prepare | You | Add employee "Last-Before-Crash" on A, note the time, start stopwatch | To measure RPO |
| 1 | DETECT | Friend | Prometheus B → Alerts → `SiteDown` firing | Monitoring from outside the failed site |
| 2 | CONFIRM | Friend | `curl -m 3 http://192.168.1.11` and `ping 10.0.2.8` fail | Avoid failing over for a false alarm (e.g. only the tunnel is down) |
| 3 | FENCE | **You** | power off every A VM and keep them off | Old primary must not come back → no split-brain |
| 4 | DRAIN | Friend | wait `Retrieved_Gtid_Set` = `Executed_Gtid_Set` | Apply everything already received → lose nothing more |
| 5 | PROMOTE | Friend | SQL below + remove `read_only` lines from cnf | B becomes primary (writable) |
| 6 | DNS | Friend | Unbound override on B → `192.168.1.50` | Users now go to B |
| 7 | VERIFY | Both | site gives 200, "Last-Before-Crash" present, add new employee works → **stop stopwatch** | Proves service is back = RTO |
| 8 | RECORD | Both | write times of each step in the report | Evidence + improvement |

### Code
```bash
# 3 FENCE — you, on the laptop
for vm in $(VBoxManage list runningvms | grep -o '"sitea[^"]*"' | tr -d '"'); do
  VBoxManage controlvm "$vm" poweroff        # brutal power-off = like a real power cut
done
```
```bash
# 4 DRAIN — friend
sudo mysql -e "SHOW REPLICA STATUS\G" | grep -E "Retrieved_Gtid_Set|Executed_Gtid_Set"
```
```sql
-- 5 PROMOTE — friend
STOP REPLICA;                    -- stop trying to reach A
RESET REPLICA ALL;               -- forget A as source (B is not a replica anymore)
SET GLOBAL super_read_only = OFF;
SET GLOBAL read_only = OFF;      -- B accepts writes now
```
Remove `read_only`/`super_read_only` from B's `mysqld.cnf` so a reboot does not make it read-only again.

### Why
- **Manual failover**: B cannot know if A is really dead or if only the **tunnel** is broken (network partition).
  If B promoted itself automatically while A is alive → **two primaries = split-brain**. A human confirms + fences.
  (Automatic would need a 3rd site as witness/quorum.)
- **Fence before promote**: the golden rule. Never two writable primaries.
- **Drain before promote**: anything B already downloaded but not applied would be lost otherwise.
- **A runbook**: under stress people forget steps; a fixed list makes RTO short and repeatable.

### Professor questions
- **What is your RTO / RPO?** → Give the measured numbers (example: RTO ≈ 8 min 30 s, RPO ≈ 0–1 s). Explain what took the most time (detection + human confirmation).
- **How to reduce RTO?** → Faster alert (shorter scrape/`for:` time), short DNS TTL, scripts for steps 4–6, automation with a witness.
- **What is split-brain and how do you prevent it?** → Two primaries accept writes; prevented by fencing + `super_read_only` + manual confirm.
- **What if A comes back alone after the failover?** → That is why we fence (keep it off) and why in Step 11 A starts **read-only**.
- **Why does the website on B work without changes?** → Same k3s app, its DB settings point to B's local MySQL (10.15.15.8), which is now writable.

---

## Step 11 — Failback (B → A)

### Idea
A is repaired but its data is **old** (everything written during the disaster is only on B).
So A first becomes a **replica of B**, catches up, then in a short planned window the roles are switched back.

### Who does what
| Order | You (A) | Friend (B) |
|---|---|---|
| 1 | start only `sitea-mysql`, make it read-only | — |
| 2 | — | create user `repl` for `10.0.2.8` |
| 3 | A replicates from B, wait lag 0 | — |
| 4 | — | set B read-only (start of window) |
| 5 | promote A, start the other A VMs | — |
| 6 | DNS → A | DNS → A, B replicates from A again |

### Code
```bash
# 1 — you, laptop: start ONLY the DB (web VMs stay off → nobody writes to A)
VBoxManage startvm sitea-mysql --type headless
```
```bash
# on sitea-mysql: add read_only = ON and super_read_only = ON to mysqld.cnf, then
sudo mysql -e "SET GLOBAL super_read_only = ON;"
```
```sql
-- 2 — friend, on B
CREATE USER 'repl'@'10.0.2.8' IDENTIFIED BY 'repl123';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'10.0.2.8';

-- 3 — you, on A (uses firewall rule 4)
CHANGE REPLICATION SOURCE TO SOURCE_HOST='10.15.15.8', SOURCE_USER='repl',
  SOURCE_PASSWORD='repl123', SOURCE_AUTO_POSITION=1, GET_SOURCE_PUBLIC_KEY=1;
START REPLICA;                    -- GTID: A says "I have up to X", B sends everything after X
-- wait until SHOW REPLICA STATUS\G shows Seconds_Behind_Source: 0

-- 4 — friend, on B (window starts: no more writes anywhere)
SET GLOBAL super_read_only = ON;

-- 5 — you, on A (when A has executed everything)
STOP REPLICA; RESET REPLICA ALL;
SET GLOBAL super_read_only = OFF; SET GLOBAL read_only = OFF;
```
Then remove the `read_only` lines from A's cnf, start the other Site A VMs, change both Unbound overrides
back to `192.168.1.11`. Friend: run the Step 7 `CHANGE REPLICATION SOURCE TO SOURCE_HOST='10.0.2.8' …` +
`START REPLICA;` and put `read_only` lines back in B's cnf.

### Check
`www.hagate.lab` → 200 on A; employees added during the disaster are present; on B
`Replica_IO_Running: Yes`, `Replica_SQL_Running: Yes`.

### Why
- **Never restart the old primary as primary**: its data is behind; it may also contain transactions that never
  reached B (the lost RPO). Making it a replica first brings it up to date.
- **GTID makes this easy**: no need to compute binlog file/positions; `SOURCE_AUTO_POSITION` does it.
- **Planned window**: B read-only → A promoted → DNS back. Only seconds of downtime, zero data loss, because it is calm and controlled.

### Professor questions
- **Why not just copy B's data back with a dump?** → Possible, but slower and needs downtime; replication catches up online.
- **What if A had transactions that never reached B?** → GTID would show them as *errant transactions* (A has GTIDs B does not have). They must be examined and either discarded or re-applied manually; it is the data lost within the RPO.
- **Is failback mandatory?** → No; you could keep B as primary and make A the new standby. We go back because A is the "main" site in our design.

---

## Quick revision sheet

| Step | One sentence | Key protection |
|---|---|---|
| 6 | Open only the 4 needed ports in the tunnel | Least privilege |
| 7 | B copies A's binlog live (async, GTID, ROW) | Site loss, RPO ≈ seconds |
| 8 | Hourly dump, copied to B, restore tested | Human error / corruption, 3-2-1 |
| 9 | Users use a name; the name points to the active site | Switch traffic across networks |
| 10 | Detect → confirm → fence → drain → promote → DNS → verify → record | Measured RTO/RPO, no split-brain |
| 11 | A follows B, catches up, roles swap back in a window | Return without data loss |

**The three sentences to remember**
1. *Replication is not a backup.*
2. *Never two primaries at the same time (fence first).*
3. *A backup or a DR plan that was never tested does not exist.*
