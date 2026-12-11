# Step 8 — Backups (3-2-1) + restore test

> For **Site A (Ahmed)** and **Site B (partner)**. Each part says **who** does it.
> Prerequisites: **Step 6 done** (rule B1: `10.0.2.8 → 10.15.15.8 : 22`) and **Step 7 done** (B is a read-only replica).

---

## 1. The idea (simple)

Every hour, MySQL A takes a **photo** of the database (a backup file) and sends it to a **safe** on Site B.
If someone makes a mistake (deletes data), we take an old photo and **put it back**.

```
 every hour (cron)
 ┌──────────────────────────┐   appdb-2026-12-10-1400.sql.gz   ┌──────────────────────────┐
 │ MySQL A  10.0.2.8        │ ──────── rsync over SSH ───────► │ MySQL B  10.15.15.8      │
 │ 1. take the photo        │            (port 22)             │ 3. keep the photos       │
 │ 2. keep 7 days           │                                  │ 4. RESTORE TEST          │
 └──────────────────────────┘                                  └──────────────────────────┘
```

## 2. Why Step 7 is not enough

```
Replication (Step 7):  10:00 someone deletes all employees on A → 1 s later B is empty too ❌
Backup (Step 8):       10:05 take the 09:00 photo → put it back → employees are back ✅
```

| | Step 7 Replication | Step 8 Backup |
|---|---|---|
| What | live copy | photo every hour |
| Delay | ~1 second | up to 1 hour |
| Copies mistakes? | yes | no (it is the past) |
| Protects against | loss of the **site** | loss of **data** (mistake, bug, virus) |
| Cron? | no | **yes** |

## 3. Words to know

| Word | Meaning |
|---|---|
| **Backup / dump** | file with all the data of `appdb` (`mysqldump`), compressed (`.gz`) |
| **3-2-1 rule** | **3** copies (live DB, photo on A, photo on B), on **2** machines, **1** off-site (B) |
| **Retention** | how long photos are kept (7 days) |
| **cron** | Linux alarm clock: runs a command at fixed times |
| **rsync** | copies files, only the new/changed ones |
| **SSH key** | lets the script log in to B **without a password** (needed at 3 a.m.) |
| **Restore test** | load a photo for real to prove it works; measure the time |
| **RPO of backups** | up to **1 hour** (one photo per hour) |

---

## 4. Order of work

| # | Who | Action |
|---|---|---|
| 1 | 🟣 Partner | create user `backup` + folder (the "safe") |
| 2 | 🟢 Ahmed | create an SSH key, send the **public** line to the partner |
| 3 | 🟣 Partner | install that key in the safe |
| 4 | 🟢 Ahmed | test the connection |
| 5 | 🟢 Ahmed | write the backup script |
| 6 | 🟢 Ahmed | run it once by hand |
| 7 | 🟢 Ahmed | cron: every hour |
| 8 | 🟣 Partner | check the photos arrived |
| 9 | 🟣 Partner | **restore test** + write down the time |

---

## 5. Step by step

### 🟣 Step 1 (Partner) — prepare the safe on B
On your laptop, in `site-b/`:
```bash
vagrant ssh siteb-mysql
```
Inside the VM:
```bash
sudo useradd -m -s /bin/bash backup
sudo mkdir -p /var/backups/from-site-a /home/backup/.ssh
sudo chown backup:backup /var/backups/from-site-a /home/backup/.ssh
sudo chmod 700 /home/backup/.ssh
```
**Why:** a dedicated user that can only receive the backups (least privilege).
✅ No error.

### 🟢 Step 2 (Ahmed) — create the key on A
In `site-a/`:
```bash
vagrant ssh sitea-mysql
```
Inside the VM:
```bash
sudo ssh-keygen -t ed25519 -N "" -f /root/.ssh/id_ed25519
sudo cat /root/.ssh/id_ed25519.pub
```
✅ One line `ssh-ed25519 AAAA… root@sitea-mysql` → **send it to the partner**.
(It is the *public* key: safe to share. The private key never leaves sitea-mysql.)

### 🟣 Step 3 (Partner) — install the key
Inside `siteb-mysql` (replace the text between quotes by Ahmed's line):
```bash
echo "ssh-ed25519 AAAA...  root@sitea-mysql" | sudo tee /home/backup/.ssh/authorized_keys
sudo chown backup:backup /home/backup/.ssh/authorized_keys
sudo chmod 600 /home/backup/.ssh/authorized_keys
```
**Why:** now B trusts A's key, and only that key.

### 🟢 Step 4 (Ahmed) — test the connection
Inside `sitea-mysql`:
```bash
sudo ssh backup@10.15.15.8 hostname
```
First time it asks *"Are you sure you want to continue connecting?"* → type **`yes`**.
✅ Prints `siteb-mysql` **without asking a password**.

### 🟢 Step 5 (Ahmed) — the backup script
Inside `sitea-mysql`:
```bash
sudo tee /usr/local/bin/hagate-backup.sh <<'EOF'
#!/bin/bash
set -e
mkdir -p /var/backups/mysql
F=/var/backups/mysql/appdb-$(date +%F-%H%M).sql.gz
mysqldump --single-transaction --set-gtid-purged=OFF appdb | gzip > "$F"
find /var/backups/mysql -name '*.gz' -mtime +7 -delete
rsync -a /var/backups/mysql/ backup@10.15.15.8:/var/backups/from-site-a/
EOF
sudo chmod +x /usr/local/bin/hagate-backup.sh
```

| Line | What it does | Why |
|---|---|---|
| `set -e` | stop at the first error | never send a broken file |
| `F=…$(date +%F-%H%M)…` | name with date/time: `appdb-2026-12-10-1400.sql.gz` | find the right photo easily |
| `mysqldump --single-transaction` | consistent photo **without locking** the tables | the website keeps working |
| `--set-gtid-purged=OFF` | a "plain" photo, without replication info | can be loaded anywhere (needed for the restore test on B) |
| `\| gzip` | compress | less disk, less traffic in the tunnel |
| `find … -mtime +7 -delete` | delete photos older than 7 days | retention 7 days |
| `rsync -a … backup@10.15.15.8:…` | copy the photos to B (only new ones) over SSH | off-site copy, encrypted |

### 🟢 Step 6 (Ahmed) — run it once by hand
```bash
sudo /usr/local/bin/hagate-backup.sh
ls -lh /var/backups/mysql/
```
✅ A file `appdb-….sql.gz` (a few KB).

### 🟢 Step 7 (Ahmed) — every hour (cron)
```bash
echo "0 * * * * root /usr/local/bin/hagate-backup.sh" | sudo tee /etc/cron.d/hagate-backup
```
`0 * * * *` = at minute **0** of **every** hour, **every** day → 13:00, 14:00, 15:00 …
✅ Done. `exit` to leave the VM.

### 🟣 Step 8 (Partner) — the photos arrived
On your laptop:
```bash
vagrant ssh siteb-mysql -c "ls -lh /var/backups/from-site-a/"
```
✅ The same `appdb-….sql.gz` file as on A.

### 🟣 Step 9 (Partner) — RESTORE TEST on B
Inside `siteb-mysql`:
```bash
F=$(ls -t /var/backups/from-site-a/*.gz | head -1)
echo "Testing: $F"
gunzip -c "$F" > /tmp/restore.sql
time sudo mysql <<'EOF'
SET GLOBAL super_read_only = OFF;
SET SESSION sql_log_bin = 0;
CREATE DATABASE restore_test;
USE restore_test;
SOURCE /tmp/restore.sql;
SELECT COUNT(*) AS employees_in_backup FROM restore_test.employees;
DROP DATABASE restore_test;
SET GLOBAL super_read_only = ON;
EOF
rm /tmp/restore.sql
```

| Line | Why |
|---|---|
| `super_read_only = OFF` | B is read-only (Step 7): open it **for a few seconds** |
| `sql_log_bin = 0` | do not write this test in B's diary → replication is not disturbed |
| `CREATE DATABASE restore_test` | a **separate test room**: the real `appdb` is never touched |
| `SOURCE` | load the photo |
| `COUNT(*)` | how many employees are in the photo? |
| `DROP` + `super_read_only = ON` | clean up, lock B again |
| `time` | how long the restore took |

✅ Expected:
- `employees_in_backup` = the same number as on the website
- a time like `real 0m0.5s` → **write it down** (restore time, for the report)

Check that B is locked again:
```bash
sudo mysql -e "SELECT @@super_read_only"      # → 1
```

---

## 6. Final checks

| # | Who | Check | ✅ Expected |
|---|---|---|---|
| 1 | Ahmed | `vagrant ssh sitea-mysql -c "ls -lh /var/backups/mysql/"` | `.gz` files |
| 2 | Ahmed | `vagrant ssh sitea-mysql -c "cat /etc/cron.d/hagate-backup"` | `0 * * * * root …` |
| 3 | Partner | `vagrant ssh siteb-mysql -c "ls -lh /var/backups/from-site-a/"` | same files |
| 4 | Partner | restore test | same employee count + time |
| 5 | Partner | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" \| grep Running:` | still `Yes / Yes` (test did not break replication) |
| 6 | Ahmed | after the next full hour: `ls /var/backups/mysql/` | a new file appeared by itself (cron works) |

📸 Screenshots: files on A, files on B, restore result (count + time), replication still `Yes / Yes`.

---

## 7. If something fails

| Symptom | Cause | Fix |
|---|---|---|
| `ssh: connect … port 22: Connection timed out` | firewall | Step 6 rule B1 (`10.0.2.8 → 10.15.15.8 : 22`) |
| `Permission denied (publickey)` | key not installed / wrong rights | redo Step 3: exact line, `chmod 700 .ssh`, `chmod 600 authorized_keys`, owner `backup` |
| `Host key verification failed` (from cron) | the first `yes` was never answered | redo Step 4 as root (`sudo ssh …`) |
| `rsync: … Permission denied` on B | folder not owned by `backup` | `sudo chown backup:backup /var/backups/from-site-a` |
| restore: `GTID_PURGED … cannot be changed` | dump made with GTID info | the script must have `--set-gtid-purged=OFF` |
| restore: `ERROR 1290 … super-read-only` | first line missing | keep `SET GLOBAL super_read_only = OFF;` at the top |
| no new file every hour | cron | `cat /etc/cron.d/hagate-backup`; file must end with a new line; `grep CRON /var/log/syslog` |

---

## 8. Questions the professor may ask

| Question | Answer |
|---|---|
| Why backups if you have replication? | Replication copies **mistakes** instantly; a backup is a copy of the **past** to undo them. |
| What is 3-2-1 here? | 3 copies (live DB, dump on A, dump on B), 2 machines, 1 off-site (B). |
| What is the RPO of the backups? | Up to **1 hour** (hourly cron). Could be reduced with binlog backups (point-in-time recovery). |
| Why `--single-transaction`? | Consistent InnoDB snapshot without table locks: the site keeps running. |
| Logical or physical backup? | Logical (`mysqldump`): portable, simple, fine for a small DB. Physical (XtraBackup) is faster for big DBs. |
| Why an SSH key? | The cron runs alone: no password to type. Key auth is also safer than a password in a script. |
| Why a dedicated user `backup` on B? | Least privilege: it can only write in its folder, it is not admin. |
| Why a restore test? | A backup never restored is not a backup; and it measures the **restore time** (part of the RTO). |
| Why `sql_log_bin = 0` in the test? | The test must not create transactions in B's diary, otherwise B would differ from A (errant GTIDs). |
| Why on B? | The professor's diagram: "Backups + restore test" on the replica site; it proves the off-site copy is usable if A is lost. |
| Why keep 7 days? | To go back before a mistake noticed late, while limiting disk space. |

---

**In Ansible:** all of this is the role `site-a/ansible/roles/backup` (run with `TAGS=backup`); partner side: [SITE-B-STEP8-GUIDE.md](SITE-B-STEP8-GUIDE.md).

**Next step:** Step 9 — DNS `www.hagate.lab` (+ port forward on both OPNsense).
