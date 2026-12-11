# Step 10 — The disaster drill (failover A → B, measure RPO and RTO)

> For **Site A (Ahmed)** and **Site B (partner)**, done **together, at the same time** (call or chat open).
> **Start only when Site B is ready**: `curl -s http://192.168.1.50 | grep title` → `Employee Directory - Site B`
> (see [SITE-B-READY-STEP10.md](SITE-B-READY-STEP10.md)).

---

## 1. The idea (simple)

We **break Site A on purpose** (power off all its VMs at once, like a fire or a power cut) and prove that
**Site B takes over**: same name `www.hagate.lab`, same data. We **time** everything.

```
BEFORE                                   AFTER
www.hagate.lab → A (primary, writable)   www.hagate.lab → B (promoted, writable)
B = read-only copy                       A = dead, and kept OFF (fenced)
```

Two numbers come out of the drill:

| Number | Question | How we measure it |
|---|---|---|
| **RPA** (real RPO) | how much **data** did we lose? | last heartbeat that reached B vs the power-off time |
| **RTA** (real RTO) | how long was the site **down**? | first `200` from Site B − last `200` from Site A |

Objectives to compare with (write them in the report): **RPO ≤ 1 min**, **RTO ≤ 15 min**.

## 2. The 8 steps of the runbook

```
 1 DETECT  → 2 CONFIRM → 3 FENCE → 4 DRAIN → 5 PROMOTE → 6 DNS → 7 VERIFY → 8 RECORD
 (alarm)    (really     (A stays  (B applies (B becomes  (name →  (site     (write the
             dead?)      off)      everything) writable)  B)       works)    times)
```

| # | Who | Why |
|---|---|---|
| 1 Detect | Partner (Prometheus B) | B's Prometheus watches A's site (`SiteDown{site="A"}`, after 30 s) |
| 2 Confirm | Both | an alarm can be wrong (network glitch); promoting B while A lives = **two bosses** (split-brain) |
| 3 Fence | Ahmed | A must **not come back** by itself and accept writes |
| 4 Drain | Partner | B applies all the changes it already received before becoming the boss |
| 5 Promote | Partner | stop copying A, remove read-only → B accepts writes |
| 6 DNS | Partner | `www.hagate.lab` → `192.168.1.50` on OPNsense B (A's DNS is dead) |
| 7 Verify | Both | page loads from B, adding an employee works |
| 8 Record | Both | fill the timing sheet (§6) |

**Decision rule (who presses the button):** the partner promotes B **only after** Ahmed confirms "A is off and stays off".

---

## 2b. With Ansible (use this)

Two playbooks automate the repeatable parts. The **decision** stays human on purpose (no split-brain).

| Runbook step | How | Who |
|---|---|---|
| Prepare heartbeat | **`ansible/drill.yml`** on A: table `appdb.hb` + service `hagate-heartbeat` (writes UTC time every second) | Ahmed |
| 💥 Disaster | `VBoxManage controlvm … poweroff` (pulling the plug is not Ansible's job) | Ahmed |
| 1 Detect | Prometheus B alert `SiteDown{site="A"}` | partner (eyes) |
| 2 Confirm + 3 Fence | Ahmed: "A is off and stays off" | humans |
| 2 Confirm (check) + 4 Drain + 5 Promote + 8 RPA | **`ansible/failover.yml`** on B: asks **YES**, refuses if A still answers on 3306, waits for the drain, promotes with `SET PERSIST`, checks `0 0`, prints T3 + last heartbeat | partner |
| 6 DNS | OPNsense B GUI override → `192.168.1.50` | partner |
| 7 Verify + 8 RTA | visitor loop (Terminal 2) + `drill-http.log` | both |

**Ahmed** (in `site-a/`, before the drill):
```bash
ansible-playbook -i ansible/inventory.ini ansible/drill.yml
```
✅ `heartbeat started - last value: 2026-…` (replaces §3.2 and Terminal 1).
After Step 11: `… drill.yml -e heartbeat=stopped`.

**Partner** — copy `site-a/ansible/failover.yml` into your `ansible/` (it uses `mysql_role`, `peer_db_ip`,
`db_name` from your Step 7 vars). At the PROMOTE moment (replaces §4 steps 4 and 5 + RPA query):
```bash
ansible-playbook -i ansible/inventory.ini ansible/failover.yml
```
```
Site A confirmed DOWN and FENCED (kept off)? Type YES to promote this server: YES
...
"Promoted, T3 (UTC):     22:11:42.512"
"Last heartbeat from A:  2026-12-11 22:10:59.430"
```
Safety built in: on A it refuses (`runs on the replica only`); if A still answers on 3306 it refuses
(`Site A is NOT down/fenced`); anything other than `YES` changes nothing.

The manual commands below (§3–§4) do exactly the same thing: use them to **understand**, or if Ansible is not available.

---

## 3. Preparation (15 min before, both)

### 3.1 Pre-flight checklist
| Check | Who | Command | ✅ |
|---|---|---|---|
| B's site is ready | both | `curl -s http://192.168.1.50 \| grep title` | `Site B` |
| A's site works | both | `curl -s http://192.168.1.11 \| grep title` | `Site A` |
| Replication OK | partner | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" \| grep -E 'Running:\|Behind'` | `Yes Yes 0` |
| Both DNS | both | `dig +short @192.168.1.11 www.hagate.lab; dig +short @192.168.1.50 www.hagate.lab` | `192.168.1.11` ×2 |
| Prometheus B sees A | partner | Prometheus B → *Alerts*: `SiteDown` **inactive** (green) | |
| Clocks | both | `date -u` on both laptops | same minute (NTP) |

⏱ **All times in UTC** (`date -u`): the VMs are in UTC, the laptops in local time.

### 3.2 Heartbeat table (Ahmed, once) — to measure the RPA
A line rewritten **every second** on A with the current time. It replicates to B. After the disaster,
the time stored on B = the last moment B received → data lost = power-off time − that time.
```bash
cd ~/Documents/HAGate/site-a
vagrant ssh sitea-mysql -c "sudo mysql -e 'CREATE TABLE IF NOT EXISTS appdb.hb (id INT PRIMARY KEY, ts DATETIME(3))'"
```

### 3.3 Open 3 terminals

**Terminal 1 (Ahmed) — heartbeat on A** (leave running; it dies with A):
```bash
cd ~/Documents/HAGate/site-a && vagrant ssh sitea-mysql -c 'while true; do sudo mysql -e "REPLACE INTO appdb.hb VALUES (1, UTC_TIMESTAMP(3))"; sleep 1; done'
```

**Terminal 2 (Ahmed AND partner, each on their laptop) — the visitor**, every second:
asks DNS A, if A doesn't answer asks DNS B (like a real client with 2 DNS servers), then loads the page.
```bash
while true; do
  IP=$(dig +short +time=1 +tries=1 @192.168.1.11 www.hagate.lab 2>/dev/null | grep -E '^[0-9.]+$' \
    || dig +short +time=1 +tries=1 @192.168.1.50 www.hagate.lab 2>/dev/null | grep -E '^[0-9.]+$')
  R=$(curl -s -m 2 --resolve www.hagate.lab:80:${IP:-0.0.0.0} http://www.hagate.lab -w ' %{http_code}' | grep -oiE 'Site [AB]|site[ab]|[0-9]{3}$' | uniq | tr '\n' ' ')
  echo "$(date -u +%T) dns=${IP:-none} $R"
  sleep 1
done | tee ~/drill-http.log
```
Normal line: `22:10:01 dns=192.168.1.11 Site A 200`.

**Terminal 3 (Ahmed) — the "disaster" command, ready but not run yet:**
```bash
date -u +%T; for vm in sitea-opnsense sitea-mysql sitea-web sitea-k3s-agent sitea-haproxy-master sitea-haproxy-backup; do VBoxManage controlvm $vm poweroff & done; wait; date -u +%T
```
`poweroff` = pulling the plug (not a clean shutdown): that is a real disaster.

---

## 4. The drill — minute by minute

### T0 — 💥 Ahmed: the disaster
Run the Terminal 3 command. **Write the first time it prints = T0.**
Say on the call: **"A is down at T0 = …"** (the partner does not react to the call: they must **detect** it, like a real night).

Terminal 2 now shows `000` / `dns=none` → the site is down.

### Step 1 — DETECT (partner)
Prometheus B → **Alerts**: `SiteDown{site="A"}` turns **pending** (yellow), then **firing** (red) after 30 s.
**Write T1 = time the alert is firing.**

### Step 2 — CONFIRM (both)
Partner: confirm A is really dead from B (not just a glitch):
```bash
ping -c 3 192.168.1.11                                    # from the laptop: no answer
vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" | grep -E 'IO_Running|Last_IO_Error'
```
✅ no ping; `Replica_IO_Running: Connecting` + error `can't connect to MySQL server on '10.0.2.8'`.
Ahmed: `VBoxManage list runningvms | grep sitea` → **empty**.
**Decision: "disaster declared". Write T2.**

### Step 3 — FENCE (Ahmed)
A is off. **Keep it off**: do not run `vagrant up` / `VBoxManage startvm` until Step 11.
(If A could still answer, you would disable its port forward 80 and set its MySQL `super_read_only=ON`.)
Why: if A comes back alone, its DNS says "www → A" and its MySQL accepts writes → **two bosses**.

### Step 4 — DRAIN (partner)
B applies everything it already received from A:
```bash
vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" | grep -E 'Retrieved_Gtid_Set|Executed_Gtid_Set|Replica_SQL_Running_State'
```
✅ `Replica_SQL_Running_State: Replica has read all relay log; waiting for more updates`
(the A-part of `Executed_Gtid_Set` covers `Retrieved_Gtid_Set`).

### Step 5 — PROMOTE (partner)
```bash
vagrant ssh siteb-mysql
```
```bash
sudo mysql <<'EOF'
STOP REPLICA;
RESET REPLICA ALL;
SET PERSIST super_read_only = OFF;
SET PERSIST read_only = OFF;
SELECT @@read_only, @@super_read_only;
EOF
```
✅ `0  0` → B is the boss. **Write T3.**

| Command | Why |
|---|---|
| `STOP REPLICA` | stop trying to copy the dead A |
| `RESET REPLICA ALL` | forget A as source (B will not reconnect to A by itself if A comes back) |
| `SET PERSIST … = OFF` | accept writes; **PERSIST** keeps it after a MySQL restart (otherwise `zz-replication.cnf` would make B read-only again) |

⚠️ Partner: do **not** run your Ansible `mysql` role during the disaster: it still says `mysql_role: replica`.

### Step 6 — DNS (partner)
OPNsense B → **Services → Unbound DNS → Overrides** → edit `www.hagate.lab` → IP **`192.168.1.50`** → Save → **Apply**.
```bash
dig +short @192.168.1.50 www.hagate.lab
```
✅ `192.168.1.50`. **Write T4.**

### Step 7 — VERIFY (both)
Terminal 2 now shows: `dns=192.168.1.50 Site B 200` ✅ → **write T5 = first `Site B 200`.**

Write test on B (the site is really usable, not only readable):
```bash
curl -s -o /dev/null -w '%{http_code}\n' --resolve www.hagate.lab:80:192.168.1.50 \
  -X POST -d 'action=add&name=Added During Disaster&job_title=Tester&email=dr@hagate.lab' http://www.hagate.lab/
vagrant ssh siteb-mysql -c "sudo mysql -e 'SELECT id,name FROM appdb.employees'"
```
✅ `200` and **Added During Disaster** is in the list. Stop Terminal 2 (Ctrl+C).

### Step 8 — RECORD (both)
**RPA** — partner, on B:
```bash
vagrant ssh siteb-mysql -c "sudo mysql -e 'SELECT ts AS last_heartbeat_on_B FROM appdb.hb'"
```
**RPA = T0 − last_heartbeat_on_B** (e.g. T0 `22:10:00.0`, heartbeat `22:09:59.4` → RPA ≈ 0.6 s).

**RTA** — from `~/drill-http.log`:
```bash
grep -n "Site A 200" ~/drill-http.log | tail -1     # last OK from A
grep -inE "site ?b 200" ~/drill-http.log | head -1     # first OK from B
```
**RTA = first `Site B 200` − last `Site A 200`.**

---

## 5. What the results mean

| Part of RTA | Comes from | How to make it smaller |
|---|---|---|
| T1 − T0 detection | alert `for: 30s` + scrape 15 s | shorter `for:` (risk: false alarms) |
| T2 − T1 decision | humans confirming | written runbook, on-call person |
| T3 − T2 promote | typing the commands | a script (`promote.sh`) |
| T4 − T3 DNS | the GUI change | OPNsense API / Ansible |
| T5 − T4 clients follow | DNS TTL **60 s** + cache | lower TTL |

RPA is small (≈ 1 s) because replication is **asynchronous but continuous**; it is **not zero**:
what A wrote in its last moment and had not sent yet is lost. Zero would need **synchronous** replication
(slower writes, impossible to do well over a WAN link).

---

## 6. Timing sheet (fill in during the drill)

| Mark | Event | Time (UTC) | Who |
|---|---|---|---|
| T0 | Site A powered off | | Ahmed |
| T1 | `SiteDown{site="A"}` firing on Prometheus B | | partner |
| T2 | Disaster declared (A confirmed dead) | | both |
| T3 | B promoted (`read_only = 0`) | | partner |
| T4 | DNS `www.hagate.lab` → `192.168.1.50` | | partner |
| T5 | First `Site B 200` in the visitor loop | | both |
| — | Last heartbeat found on B | | partner |
| — | Write test on B (`Added During Disaster`) | OK / KO | both |

| Result | Value | Objective | OK? |
|---|---|---|---|
| **RPA** = T0 − last heartbeat | | ≤ 1 min | |
| **RTA** = T5 − last `Site A 200` | | ≤ 15 min | |
| Detection = T1 − T0 | | | |

📸 Screenshots: Prometheus alert firing, `SHOW REPLICA STATUS` (Connecting) before promote, `read_only 0 0`,
`dig → 192.168.1.50`, Terminal 2 around the switch (`000` lines then `Site B 200`), the employee added on B.
Keep `~/drill-http.log` for the report.

---

## 7. After the drill — the situation (do not "fix" it, Step 11 does)

| | Site A | Site B |
|---|---|---|
| VMs | **off** (fenced) | on |
| MySQL | old data (stopped at T0) | **primary**, has the new rows |
| DNS | — | `www.hagate.lab → 192.168.1.50` |
| Backups | off (A was the sender) | none yet → limitation to write in the report |

⚠️ When A is started again (Step 11), **first** change A's DNS override to `192.168.1.50` and make
MySQL A read-only, **before** anything else — otherwise two bosses. Step 11 explains it.

---

## 8. If something goes wrong

| Symptom | Fix |
|---|---|
| alert never fires | Prometheus B → *Status → Targets*: the blackbox target `site="A"` must exist (un-commented in `monitoring.yaml`); rule A2 on OPNsense A |
| Terminal 2 always `dns=none` after T0 | DNS B not reachable: Unbound WAN + rule 53 on OPNsense B (Step 9) |
| `Site B` page but adding fails `super-read-only` | Step 5 not done / wrong: `SELECT @@super_read_only` must be `0` |
| adding fails `Access denied for 'app'@'10.15.15.9'` | SITE-B-READY C7 (user for `.9`) |
| still `Site A` / `000` after DNS change | client cache: wait 60 s (TTL) or `resolvectl flush-caches` |
| `RESET REPLICA ALL` error "replica running" | run `STOP REPLICA;` first |

---

## 9. Questions the professor may ask

| Question | Answer |
|---|---|
| Why is the promotion a playbook but with a YES prompt? | Repeatable and fast (smaller RTO), but a human confirms A is fenced: automation of the action, not of the decision. |
| Why not promote B automatically? | Risk of **split-brain**: a network cut looks like a dead site. A human confirms (Step 2) and fences A (Step 3). Automatic failover needs a witness/quorum (3rd site). |
| What is fencing? | Making sure the old primary **cannot** come back and accept writes (power off, cut NAT, read-only). |
| Why drain before promote? | To apply every change B already received → lose as little as possible (smaller RPA). |
| Why `RESET REPLICA ALL`? | So B never reconnects to the old A by itself. |
| Why `SET PERSIST`? | The config file says read-only (replica); PERSIST survives a MySQL restart. |
| Why is RPA not 0? | Async replication: the last transactions not yet sent are lost. Sync would make every write wait for the other site. |
| What is in your RTA? | Detection + decision + promotion + DNS + client cache (TTL 60 s). |
| How to reduce RTO? | Shorter alert delay, a promotion script, DNS change by API, lower TTL — always keeping a human/witness to avoid split-brain. |
| Difference HA vs DR in your drill? | HA (keepalived, k3s) handles one VM failing inside a site in seconds, automatically. DR handles the **whole site** failing, with a decision, in minutes. |

---

**Next step:** Step 11 — failback to A (A becomes a copy of B, then a planned switch back).
