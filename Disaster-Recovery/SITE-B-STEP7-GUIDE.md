# Site B — Step 7 guide: configure MySQL replication with Ansible

> **For the partner (Site B).** Follow it from top to bottom.
> Result: MySQL B (`10.15.15.8`) becomes a **live, read-only copy** of MySQL A (`10.0.2.8`).

---

## 0. Before you start ✅

- [ ] **Step 6 done**: from `siteb-mysql`, `nc -zv -w 3 10.0.2.8 3306` → `succeeded`
- [ ] Ahmed has already run his Ansible (Site A) and **sent you the file `start.sql`**
- [ ] All your Site B VMs are running

## 1. The idea in 20 seconds

```
 MySQL A (10.0.2.8) — the boss — writes every change in a diary (binlog)
          │   your MySQL B reads the diary through the tunnel (port 3306, user "repl")
          ▼
 MySQL B (10.15.15.8) — the copy — READ-ONLY, copies each change ~1 s later
```
- No cron: B stays connected to A all the time.
- B is **read-only** (even root cannot write) → never two bosses (no split-brain).
- `start.sql` = starting copy of A's database **with its position (GTID)**. B loads it once, then copies only the new changes.

---

## 2. Put the starting copy in place

On your laptop, create the folder and put Ahmed's file inside:
```
HAGate/offline/replication/start.sql
```
(`offline/` is next to `site-b/`, at the root of the HAGate folder.)

---

## 3. Ansible changes (4 files)

All paths are in `site-b/ansible/`.

### 3.1 `group_vars/all.yml` — add at the end

```yaml
# v2 Step 7 - MySQL replication (B = replica)
mysql_role: replica           # Site A is "primary"
mysql_server_id: 2            # Site A is 1 (must be different)
peer_db_ip: 10.0.2.8          # Site A's MySQL
repl_user: repl               # SAME as Site A
repl_pass: repl123            # SAME as Site A
seed_file: "{{ playbook_dir }}/../../offline/replication/start.sql"
```

### 3.2 NEW file `roles/mysql/templates/replication.cnf.j2`

(create the folder `templates/` if it does not exist)

```jinja
# Managed by Ansible (role mysql, v2 Step 7) - MySQL replication
[mysqld]
# unique number of this server (A = 1, B = 2)
server-id = {{ mysql_server_id }}
# the "diary" of changes (binlog)
log_bin = mysql-bin
# log the changed rows -> same result on the copy
binlog_format = ROW
# a unique ID (GTID) for every transaction
gtid_mode = ON
enforce_gtid_consistency = ON
{% if mysql_role == 'replica' %}
# replica: nobody can write, not even root (no split-brain)
read_only = ON
super_read_only = ON
{% endif %}
```

### 3.3 NEW file `roles/mysql/tasks/replication.yml`

```yaml
---
# v2 Step 7 - asynchronous MySQL replication with GTID
#   primary (Site A): binlog on, user "repl" for the replica, starting copy (seed) sent to the laptop
#   replica (Site B): read-only, loads the seed once, then follows the primary

# ---------- both ----------
- name: Replication settings (binlog, GTID, server-id, read-only on the replica)
  ansible.builtin.template:
    src: replication.cnf.j2
    dest: /etc/mysql/mysql.conf.d/zz-replication.cnf
    mode: "0644"
  notify: Restart mysql

- name: Apply the replication settings now
  ansible.builtin.meta: flush_handlers

# ---------- primary (Site A) ----------
- name: User that the replica logs in with (only from the replica's IP, only REPLICATION SLAVE)
  ansible.builtin.command:
    cmd: mysql
    stdin: |
      CREATE USER IF NOT EXISTS '{{ repl_user }}'@'{{ peer_db_ip }}' IDENTIFIED BY '{{ repl_pass }}';
      GRANT REPLICATION SLAVE ON *.* TO '{{ repl_user }}'@'{{ peer_db_ip }}';
  changed_when: false
  no_log: true
  when: mysql_role == 'primary'

- name: Starting copy of the database, with its GTID position (made once)
  ansible.builtin.shell: >
    mysqldump --databases {{ db_name }} --single-transaction --set-gtid-purged=ON
    > /var/backups/hagate-seed.sql
  args:
    creates: /var/backups/hagate-seed.sql
  when: mysql_role == 'primary'

- name: Bring the starting copy to the laptop (give this file to Site B)
  ansible.builtin.fetch:
    src: /var/backups/hagate-seed.sql
    dest: "{{ seed_file }}"
    flat: true
  when: mysql_role == 'primary'

# ---------- replica (Site B) ----------
- name: Already following the primary?
  ansible.builtin.stat:
    path: /var/lib/hagate-replica-done
  register: replica_done
  when: mysql_role == 'replica'

- name: Put the starting copy (from Site A) on the replica
  ansible.builtin.copy:
    src: "{{ seed_file }}"
    dest: /var/backups/hagate-seed.sql
    mode: "0600"
  when: mysql_role == 'replica' and not replica_done.stat.exists

- name: Load the copy and start following the primary (only once)
  ansible.builtin.command:
    cmd: mysql
    stdin: |
      SET GLOBAL super_read_only = OFF;
      RESET MASTER;
      SOURCE /var/backups/hagate-seed.sql;
      CHANGE REPLICATION SOURCE TO
        SOURCE_HOST = '{{ peer_db_ip }}',
        SOURCE_USER = '{{ repl_user }}',
        SOURCE_PASSWORD = '{{ repl_pass }}',
        SOURCE_AUTO_POSITION = 1,
        GET_SOURCE_PUBLIC_KEY = 1;
      START REPLICA;
      SET GLOBAL super_read_only = ON;
  no_log: true
  when: mysql_role == 'replica' and not replica_done.stat.exists

- name: Remember that the replica is set up (so it is never reloaded twice)
  ansible.builtin.file:
    path: /var/lib/hagate-replica-done
    state: touch
    mode: "0644"
  when: mysql_role == 'replica' and not replica_done.stat.exists

- name: Replication status
  ansible.builtin.shell: mysql -e 'SHOW REPLICA STATUS\G' | grep -E 'Running:|Seconds_Behind|Last_.*Error:'
  register: repl_status
  changed_when: false
  failed_when: false
  when: mysql_role == 'replica'

- name: Show the status (expect Yes / Yes / 0)
  ansible.builtin.debug:
    var: repl_status.stdout_lines
  when: mysql_role == 'replica'
```

### 3.4 EDIT `roles/mysql/tasks/main.yml` — 3 additions

**a.** Just **before** the task `- name: Database, user (only from the web server) and sample data`, add:
```yaml
# v2 Step 7: once a replica follows the primary it is read-only, so the SQL below
# (which writes) is skipped there; its data then comes from the primary.
- name: Is this server already a replica?
  ansible.builtin.stat:
    path: /var/lib/hagate-replica-done
  register: is_replica
```

**b.** **Inside** that task, under the line `no_log: true`, add (same indentation):
```yaml
  when: not is_replica.stat.exists
```

**c.** At the **very end** of the file, add:
```yaml
# v2 Step 7: replication (primary on Site A, replica on Site B)
- name: Replication
  ansible.builtin.include_tasks:
    file: replication.yml
    apply:
      tags: [mysql, replication]
  tags: [mysql, replication]
```

The end of `main.yml` should now look like:
```yaml
      INSERT INTO {{ db_name }}.employees (name, job_title, email)
        SELECT 'Sarah Ben Ali', 'Developer', 'sarah@olive.lab' FROM DUAL
        WHERE NOT EXISTS (SELECT 1 FROM {{ db_name }}.employees);
  changed_when: false
  no_log: true
  when: not is_replica.stat.exists

# v2 Step 7: replication (primary on Site A, replica on Site B)
- name: Replication
  ansible.builtin.include_tasks:
    file: replication.yml
    apply:
      tags: [mysql, replication]
  tags: [mysql, replication]
```

### 3.5 Check the handler exists
`roles/mysql/handlers/main.yml` must contain:
```yaml
- name: Restart mysql
  ansible.builtin.service:
    name: mysql
    state: restarted
```

---

## 4. Run Ansible

1. Check the syntax (in `site-b/`):
```bash
ansible-playbook -i ansible/inventory.ini --syntax-check ansible/site.yml
```
2. Run only the MySQL part. Use **the VM that runs Ansible in your Vagrantfile** (the last one):
```bash
TAGS=mysql vagrant provision <your-ansible-vm> --provision-with main
```
(If your Vagrantfile has no `TAGS` / named provisioner, run instead:
`ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags mysql`)

✅ Expected at the end: `failed=0`, and the last task prints:
```
Replica_IO_Running: Yes
Replica_SQL_Running: Yes
Seconds_Behind_Source: 0
Last_IO_Error:
Last_SQL_Error:
```

---

## 5. Tests (take screenshots 📸)

| # | Who | Command / action | Expected |
|---|---|---|---|
| 1 | you | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" \| grep -E 'Running:\|Behind'` | `Yes`, `Yes`, `0` |
| 2 | Ahmed | adds an employee "Test Replication" on Site A's website | saved on A |
| 3 | you | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SELECT * FROM appdb.employees'"` | "Test Replication" is there ✅ |
| 4 | you | `vagrant ssh siteb-mysql -c "sudo mysql -e \"INSERT INTO appdb.employees (name,job_title,email) VALUES ('x','x','x')\""` | **ERROR … super-read-only** ✅ (B refuses writes = good) |

---

## 6. If something goes wrong

| Symptom | Cause | Fix |
|---|---|---|
| Ansible: `Could not find or access … start.sql` | file not in place | §2: `HAGate/offline/replication/start.sql` |
| Ansible: `'offline_dir' is undefined` | you used `offline_dir` | use the `seed_file` line of §3.1 exactly |
| `Replica_IO_Running: Connecting` | B cannot reach A:3306 | `nc -zv -w 3 10.0.2.8 3306` from siteb-mysql; Step 6 rule A1 |
| `Last_IO_Error: Access denied for user 'repl'` | password / user different, or A did not run first | same `repl_user` / `repl_pass` as Site A; ask Ahmed to run his Ansible |
| `Last_IO_Error: … server_uuid … equal` | both MySQL have the same UUID | on siteb-mysql: `sudo rm /var/lib/mysql/auto.cnf && sudo systemctl restart mysql`, then `sudo mysql -e 'START REPLICA'` |
| `Replica_SQL_Running: No` (duplicate key …) | B was written to / wrong data | redo: `sudo rm /var/lib/hagate-replica-done` on siteb-mysql, rerun Ansible (§4) |
| A website write on Site B fails | normal: B is read-only while A is the boss | it becomes writable only on disaster day (Step 10) |

---

## 7. What each part does (for the professor)

| Item | Why |
|---|---|
| `server-id = 2` | each MySQL has its own number; same number breaks replication |
| `log_bin` + `gtid_mode` | B has a diary too → needed when B becomes the boss (Step 10) and A copies from B (Step 11) |
| `binlog_format = ROW` | the exact changed rows are copied → identical result |
| `read_only` + `super_read_only` | nobody writes on the copy → no divergence, no split-brain |
| `RESET MASTER` + `SOURCE start.sql` | start from exactly A's data and GTID position |
| `SOURCE_AUTO_POSITION = 1` | B asks A "send me the GTIDs I don't have" → no file/position to compute |
| `GET_SOURCE_PUBLIC_KEY = 1` | needed by MySQL 8's password method without TLS |
| marker `/var/lib/hagate-replica-done` | the copy is loaded **only once** (Ansible stays idempotent) |
| asynchronous | A never waits for B; cost = up to ~1 s of data lost (**RPO**) |

---

**After this:** tell Ahmed "replication OK" → Step 8 (backups A → B every hour).
