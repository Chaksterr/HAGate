# Site B — Step 8 (backups) in Ansible

> For the **Site B partner**. Step 8 was first done **by hand** ([STEP8-BACKUPS.md](STEP8-BACKUPS.md)).
> This guide puts **the same thing** into Ansible. Same user, same folder, same key → nothing breaks.

## 1. The idea

```
Site A (sender)                                   Site B (receiver)  ← YOU
 cron every hour → dump appdb → rsync ──port 22──► user "backup" → /var/backups/from-site-a/
                                                   restore test (on demand)
```

It is **one role** `backup`, used on both sites. One variable decides what it does:

| `backup_role` | Site | What the role does |
|---|---|---|
| `sender` | A | SSH key, backup script, hourly cron, rsync to B |
| `receiver` | **B** | user `backup`, folder, accept **only A's key**; restore test with `--tags restore_test` |

---

## 2. What you need from Ahmed

1. The folder **`site-a/ansible/roles/backup/`** (4 files in `tasks/`, 1 in `templates/`) → copy it as is into **your** `ansible/roles/`.
2. The file **`offline/backup/id_ed25519.pub`** (A's **public** key) → put it in **your** `HAGate/offline/backup/`.
   (If you don't have it: create it with the `ssh-ed25519 AAAA… root@sitea-mysql` line Ahmed already sent you.)

---

## 3. What to change in your Ansible (3 changes)

### Change 1 — `ansible/group_vars/all.yml` (add at the end)
```yaml
# v2 Step 8 - backups (A = sender, B = receiver + restore test)
backup_role: receiver         # Site A: sender
backup_peer: "{{ peer_db_ip }}"
backup_user: backup
backup_local_dir: /var/backups/mysql
backup_remote_dir: /var/backups/from-site-a
backup_keep_days: 7
backup_cron: "0 * * * *"
backup_pubkey_file: "{{ offline_dir }}/backup/id_ed25519.pub"   # A's public key
```
`offline_dir` and `peer_db_ip` already exist (Step 7). If `offline_dir` is missing, add:
`offline_dir: "{{ playbook_dir }}/../../offline"`.

### Change 2 — `ansible/site.yml` (add a play right **after** the "Database" play)
```yaml
# v2 - Step 8: backups (+ restore test with --tags restore_test)
- name: Backups
  hosts: db
  become: true
  roles:
    - role: backup
      tags: [backup]
```
(`db` = the group of `siteb-mysql` in your inventory; use your group name if different.)

### Change 3 — copy the role
```
ansible/roles/backup/
├── tasks/
│   ├── main.yml           # chooses sender / receiver / restore test
│   ├── sender.yml         # Site A only
│   ├── receiver.yml       # Site B: user, folders, authorized_keys
│   └── restore_test.yml   # Site B: test, only with --tags restore_test
└── templates/
    └── hagate-backup.sh.j2   # Site A only
```
Nothing to edit inside: all values come from `all.yml`.

---

## 4. Run it

In `site-b/` (adapt to how you run your playbook):
```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags backup --limit db --check --diff
```
✅ Dry run: `failed=0`. Because you already did it by hand, almost everything is `ok` (nothing to change).

Then for real:
```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags backup --limit db
```

### The restore test (with Ansible)
```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags restore_test --limit db
```
✅ Expected output:
```
"file: /var/backups/from-site-a/appdb-2026-12-10-2254.sql.gz",
"employees_in_backup",
"4",
"seconds: 0.4"
```
`4` = same as Site A. **Write the seconds in the report** (restore time).
`restore_test` is tagged `never`: it **only** runs when you ask for it, never in a normal run.

---

## 5. Checks

| Check | Command | ✅ Expected |
|---|---|---|
| Key file | `vagrant ssh siteb-mysql -c "sudo cat /home/backup/.ssh/authorized_keys"` | A's `ssh-ed25519 …` line |
| Backups arrive | `vagrant ssh siteb-mysql -c "ls -lh /var/backups/from-site-a/"` | one new file each hour |
| Replication still OK | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" \| grep Running:` | `Yes` / `Yes` |
| B still locked | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SELECT @@super_read_only'"` | `1` |

## 6. If something fails

| Error | Fix |
|---|---|
| `could not locate file in lookup: …id_ed25519.pub` | put A's public key in `offline/backup/id_ed25519.pub` (§2) |
| `'peer_db_ip' is undefined` | Step 7 vars missing: `peer_db_ip: 10.0.2.8` |
| restore test: `ls: cannot access …*.gz` | no backup arrived yet: ask Ahmed to run `sudo /usr/local/bin/hagate-backup.sh` on `sitea-mysql` |
| A gets `Permission denied (publickey)` after your run | the `.pub` file is not A's real key: compare with what Ahmed sent |

## 7. Why (for the professor)

| Question | Answer |
|---|---|
| Why the same role on both sites? | One code, one variable (`sender` / `receiver`): easier to merge into one Ansible project (Step 12). |
| Why does B only get the **public** key? | The private key never leaves A. B can only check it, not use it. |
| Why `never` on the restore test? | It touches MySQL on the replica; it must run only when we decide, not on every provisioning. |
| Is it idempotent? | Yes: running it again changes nothing (`ok`, not `changed`). |
