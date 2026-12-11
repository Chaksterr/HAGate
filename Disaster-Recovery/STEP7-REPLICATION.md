# Step 7 — MySQL replication A → B (with Ansible)

> For **Site A (Ahmed)** and **Site B (partner)**. Everything is done by **Ansible** (role `mysql`),
> no manual SQL. Prerequisite: **Step 6 done** (rule A1: `10.15.15.8 → 10.0.2.8 : 3306` works).

---

## 1. The idea (simple)

MySQL A writes every change in a **diary** (the *binlog*). MySQL B **reads that diary** through the tunnel
and copies each line about 1 second later. B is always a **live copy** of A.

```
 Website ──writes──► MySQL A (primary) ──► diary / binlog (GTID …:41 "add Ali")
                                                 │  B reads it: port 3306, user "repl", ~1 s
                                                 ▼
                                       MySQL B (replica, READ-ONLY) copies the same change
```

There is **no cron** here: once started, B stays connected to A all the time and copies changes live
(cron is for the hourly backups of Step 8).

## 2. Words to know

| Word | Meaning |
|---|---|
| **Primary** | Site A — the boss, accepts writes |
| **Replica** | Site B — the copy, **read-only** |
| **Binlog** | The diary of all changes on the primary |
| **GTID** | Unique number of each transaction (`server_uuid:41`). B always knows where it stopped |
| **server-id** | Unique number of each MySQL (A = 1, B = 2) |
| **ROW format** | The diary stores the changed rows, not the SQL text → always the same result on B |
| **super_read_only** | Even root cannot write on B → protection against **split-brain** (two bosses) |
| **Seed** (starting copy) | A dump of A's database with its GTID position; B starts from it, then only copies the new lines |
| **Asynchronous** | A does not wait for B → fast, but the last ~1 s can be lost = **RPO** |

---

## 3. What was changed in Ansible (Site A — already done ✅)

| File | Change |
|---|---|
| `ansible/group_vars/all.yml` | new variables (below) |
| `ansible/roles/mysql/templates/replication.cnf.j2` | **new** — MySQL settings for replication |
| `ansible/roles/mysql/tasks/replication.yml` | **new** — the replication tasks |
| `ansible/roles/mysql/tasks/main.yml` | 2 small additions (skip writes on a replica + include `replication.yml`) |

### 3.1 Variables (`group_vars/all.yml`)
```yaml
# v2 Step 7 - MySQL replication (A = primary, B = replica)
mysql_role: primary           # Site B: replica
mysql_server_id: 1            # Site B: 2  (must be different on each server)
peer_db_ip: 10.15.15.8        # the other site's MySQL (Site B: 10.0.2.8)
repl_user: repl
repl_pass: repl123
seed_file: "{{ offline_dir }}/replication/start.sql"   # starting copy of appdb, made on A, given to B
```

### 3.2 Template `replication.cnf.j2` → `/etc/mysql/mysql.conf.d/zz-replication.cnf`
```ini
[mysqld]
server-id                = {{ mysql_server_id }}
log_bin                  = mysql-bin
binlog_format            = ROW
gtid_mode                = ON
enforce_gtid_consistency = ON
{% if mysql_role == 'replica' %}
read_only                = ON
super_read_only          = ON
{% endif %}
```
`zz-` = loaded last, so it wins over Ubuntu's `mysqld.cnf` (same trick as `zz-lan.cnf`).
MySQL already listens on the LAN IP (`zz-lan.cnf`, `bind-address = {{ db_ip }}`), so nothing to change there.

### 3.3 Tasks `replication.yml` — what they do

| Who | Task | Why |
|---|---|---|
| both | write `zz-replication.cnf`, restart MySQL | turn on binlog + GTID (+ read-only on B) |
| **primary** | create user `repl`@`peer_db_ip` with only `REPLICATION SLAVE` | least privilege: can only read the diary, only from B |
| **primary** | `mysqldump --databases appdb --single-transaction --set-gtid-purged=ON` (once) | consistent starting copy **with the GTID position**, no table lock |
| **primary** | `fetch` the dump to the laptop: `offline/replication/start.sql` | so you can give it to Site B |
| **replica** | copy `start.sql` to the VM | |
| **replica** | (only once) `RESET MASTER` → load the dump → `CHANGE REPLICATION SOURCE TO … SOURCE_AUTO_POSITION=1` → `START REPLICA` | B starts from A's data and position, then follows A |
| **replica** | create marker `/var/lib/hagate-replica-done` | never reload the dump twice |
| **replica** | show `SHOW REPLICA STATUS` | check Yes / Yes / 0 |

### 3.4 Change in `main.yml`
- Before the "Database, user and sample data" task: a `stat` of `/var/lib/hagate-replica-done`,
  and that task gets `when: not is_replica.stat.exists`
  → on a replica (read-only) we do not try to write; its data comes from A.
- At the end: `include_tasks: replication.yml` (tags `mysql`, `replication`).

---

## 4. What Site B must change in its Ansible (partner)

Copy from Site A's repo into `site-b/ansible/roles/mysql/`:
- `templates/replication.cnf.j2` (as is)
- `tasks/replication.yml` (as is)

In `site-b/ansible/roles/mysql/tasks/main.yml`, add the **same 2 changes** as §3.4
(the `stat` + `when:` on the sample-data task, and the `include_tasks` at the end).

In `site-b/ansible/group_vars/all.yml`, add:
```yaml
# v2 Step 7 - MySQL replication (B = replica)
mysql_role: replica
mysql_server_id: 2
peer_db_ip: 10.0.2.8          # Site A's MySQL
repl_user: repl
repl_pass: repl123
seed_file: "{{ playbook_dir }}/../../offline/replication/start.sql"
```
(If Site B already has `offline_dir`, use `"{{ offline_dir }}/replication/start.sql"`.)

---

## 5. Order of work

| # | Who | Action |
|---|---|---|
| 1 | both | Step 6 OK (tunnel + rule A1 port 3306) |
| 2 | **Ahmed** | run Ansible on Site A (§6.1) → creates `offline/replication/start.sql` |
| 3 | **Ahmed** | give `start.sql` to the partner (USB / chat) |
| 4 | **Partner** | put it in `HAGate/offline/replication/start.sql` on their laptop |
| 5 | **Partner** | make the Ansible changes of §4 |
| 6 | **Partner** | run Ansible on Site B (§6.2) |
| 7 | both | tests (§7) |

**A must run first**: B needs the seed file and the `repl` user that A creates.

## 6. Run Ansible

### 6.1 Site A (Ahmed), in `site-a/`
```bash
TAGS=mysql vagrant provision sitea-haproxy-master --provision-with main
```
Expected: `failed=0`, and the file `~/Documents/HAGate/offline/replication/start.sql` exists.

### 6.2 Site B (partner), in `site-b/`
Same command with Site B's VM that runs Ansible (the last VM of their Vagrantfile), e.g.:
```bash
TAGS=mysql vagrant provision <siteb-ansible-vm> --provision-with main
```
Expected: `failed=0` and the last task shows:
```
Replica_IO_Running: Yes
Replica_SQL_Running: Yes
Seconds_Behind_Source: 0
Last_IO_Error:
Last_SQL_Error:
```

---

## 7. Tests (results for the report 📸)

| # | Who | Test | Expected |
|---|---|---|---|
| 1 | Partner | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" \| grep -E 'Running:\|Behind'` | `Yes`, `Yes`, `0` |
| 2 | Ahmed | add an employee on `http://10.0.2.100` (e.g. "Test Replication") | saved on A |
| 3 | Partner | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SELECT * FROM appdb.employees'"` | "Test Replication" is there ✅ |
| 4 | Partner | `vagrant ssh siteb-mysql -c "sudo mysql -e 'INSERT INTO appdb.employees (name,job_title,email) VALUES (\"x\",\"x\",\"x\")'"` | **ERROR … super-read-only** ✅ (B refuses writes) |
| 5 | Ahmed | Prometheus A / B: `mysql_slave_status_seconds_behind_master` (on B's exporter) | `0` |

### If something fails

| Symptom | Cause | Fix |
|---|---|---|
| `Replica_IO_Running: Connecting` | B cannot reach A:3306 | Step 6 rule A1; `nc -zv 10.0.2.8 3306` from siteb-mysql |
| `Last_IO_Error: Access denied for user 'repl'` | user / password / IP wrong | `repl_user`, `repl_pass`, `peer_db_ip` same on both sides; A must have run first |
| `Last_IO_Error: … caching_sha2_password … secure connection` | password plugin of MySQL 8 | `GET_SOURCE_PUBLIC_KEY = 1` (already in the task) |
| `Replica_SQL_Running: No` + duplicate key error | B had different data / was written to | redo the seed: delete `/var/lib/hagate-replica-done` on B and rerun Ansible |
| Ansible on B: `Could not find … start.sql` | seed file missing | step 3–4 of §5 |
| `Fatal error: … server_uuid … equal` | both MySQL have the same UUID (cloned VM) | on B: delete `/var/lib/mysql/auto.cnf`, restart MySQL |

---

## 8. Questions the professor may ask

| Question | Answer |
|---|---|
| Synchronous or asynchronous? Why? | **Asynchronous**: A never waits for B → no slowdown on A, and A keeps working if the tunnel/B is down. Price: RPO > 0 (≈ 1 s). Middle option: semi-synchronous. |
| Why GTID? | Every transaction has a global ID; B asks "send me what I don't have" (`SOURCE_AUTO_POSITION=1`). No binlog file/position to compute → failover and failback (Steps 10–11) are much simpler. |
| Why ROW format? | Statements like `NOW()`, `UUID()`, `RAND()` could give a different result on B in STATEMENT format. |
| Why different server-id? | Each event carries its origin's id; a server ignores its own events. Same id → replication broken. |
| Why `super_read_only` on B? | Nobody (not even root) can write on the copy → B never diverges from A, and no split-brain. |
| Why a seed (dump) first? | Replication only sends **new** changes; B must start from the same data and the same GTID position. `--set-gtid-purged=ON` writes that position in the dump. |
| Why `--single-transaction`? | Consistent InnoDB snapshot without locking the tables: the website keeps working during the dump. |
| What if the tunnel breaks? | B shows `Connecting`, retries, and when the tunnel is back asks for the missing GTIDs and catches up (A keeps its binlogs ~30 days). |
| Is replication a backup? | **No.** A `DELETE` on A is copied to B in 1 s. That is why Step 8 (backups) exists. |
| Why log_bin on B too? | When B is promoted (Step 10), A must later replicate **from** B (Step 11). |
| Why Ansible? | Infrastructure as Code: reproducible, documented, idempotent (the seed is loaded only once thanks to the marker file). |
| How do you measure RPO? | `Seconds_Behind_Source` / Prometheus `mysql_slave_status_seconds_behind_master`, and in the drill: is the last row written on A before the crash present on B? |

---

**Next step:** Step 8 — backups (3-2-1) + restore test.
