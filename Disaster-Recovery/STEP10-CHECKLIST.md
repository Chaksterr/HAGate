# Step 10 — Checklist, step by step (Ahmed 🟢 + partner 🟣)

> Tick each box in order. **Do not skip ahead.** Do the drill on a call together.
> 🟢 = Ahmed (Site A, his laptop) · 🟣 = partner (Site B, their laptop)
> `sitea-…` commands only work on Ahmed's laptop, `siteb-…` only on the partner's.
> Details and explanations: [STEP10-DISASTER.md](STEP10-DISASTER.md).

```
PHASE 1  Site B ready      (before the drill day)
PHASE 2  Prepare           (15 min before, on the call)
PHASE 3  The drill 💥       (about 10 min)
PHASE 4  Results            (after)
```

---

## PHASE 1 — Site B ready (before the drill)

| ✓ | # | Who | Action | ✅ Expected |
|---|---|---|---|---|
| ☐ | 1.1 | 🟢 | Send the partner: `site-a/ansible/failover.yml`, `Disaster-Recovery/visitor.sh`, this file, `STEP10-DISASTER.md` | received |
| ☐ | 1.2 | 🟣 | `vagrant ssh siteb-mysql -c "sudo mysql -e 'SHOW REPLICA STATUS\G'" \| grep -E "Running:\|Behind"` | `Yes`, `Yes`, `0` |
| ☐ | 1.3 | 🟣 | `vagrant ssh siteb-web -c "sudo kubectl get nodes -o wide; sudo kubectl -n hagate get pods -o wide"` | 2 nodes `Ready`, `web` pods `Running` |
| ☐ | 1.4 | 🟣 | On B's website, try to **add** an employee | error **super-read-only** (page uses B's own DB `10.15.15.8`) |
| ☐ | 1.5 | 🟣 | OPNsense B → Firewall → Rules → IPsec: untick the **allow-all** rule, keep B1/B2/B3 → Apply | — |
| ☐ | 1.6 | 🟢 | `vagrant ssh sitea-mysql -c "nc -zv -w3 10.15.15.7 22"` | **timed out** |
| ☐ | 1.7 | 🟢 | `vagrant ssh sitea-mysql -c "sudo ssh backup@10.15.15.8 hostname"` | `siteb-mysql` |
| ☐ | 1.8 | 🟣 | Restore test (Step 8, [SITE-B-STEP8-GUIDE.md](SITE-B-STEP8-GUIDE.md)) | employees count + time |
| ☐ | 1.9 | 🟣 | Prometheus B → *Status → Targets* | blackbox target `site="A"` **up** |
| ☐ | 1.10 | 🟣 | `failover.yml` copied into your `ansible/` folder | file there |

⚠️ **1.4 is the most important**: if B's page writes to A's database, B's site dies with A.

**Phase 1 done → choose the drill time together.**

---

## PHASE 2 — Prepare (15 min before, on the call)

| ✓ | # | Who | Action | ✅ Expected |
|---|---|---|---|---|
| ☐ | 2.1 | 🟢🟣 | `curl -s http://192.168.1.11 \| grep "<title>"` | `Site A` |
| ☐ | 2.2 | 🟢🟣 | `curl -s http://192.168.1.50 \| grep "<title>"` | `siteb` |
| ☐ | 2.3 | 🟢🟣 | `dig +short @192.168.1.11 www.hagate.lab; dig +short @192.168.1.50 www.hagate.lab` | `192.168.1.11` twice |
| ☐ | 2.4 | 🟣 | replication check (as 1.2) | `Yes`, `Yes`, `0` |
| ☐ | 2.5 | 🟢🟣 | `date -u` on both laptops | same minute |
| ☐ | 2.6 | 🟢 | `cd ~/Documents/HAGate/site-a && ansible-playbook -i ansible/inventory.ini ansible/drill.yml` | `heartbeat started` |
| ☐ | 2.7 | 🟢🟣 | **Terminal 2**: `bash visitor.sh \| tee ~/drill-http.log` (leave it running) | `dns=192.168.1.11 Site A 200` every second |
| ☐ | 2.8 | 🟣 | Prometheus B → **Alerts** (leave the page open) | `SiteDown` green |
| ☐ | 2.9 | 🟢 | **Terminal 3**: type the power-off command (below) but **don't press Enter** | ready |
| ☐ | 2.10 | 🟣 | **Terminal 3**: `cd` to your project; type `ansible-playbook -i ansible/inventory.ini ansible/failover.yml` but **don't press Enter** | ready |

Power-off command (2.9):
```bash
date -u +%T; for vm in sitea-opnsense sitea-mysql sitea-web sitea-k3s-agent sitea-haproxy-master sitea-haproxy-backup; do VBoxManage controlvm $vm poweroff & done; wait
```

Ahmed says on the call: **"Ready? Disaster in 10 seconds."**

---

## PHASE 3 — The drill 💥 (write each time in the sheet, Phase 4)

| ✓ | # | Who | Action | ✅ Expected | 📝 |
|---|---|---|---|---|---|
| ☐ | 3.1 | 🟢 | Press **Enter** in Terminal 3 (power-off) | prints a time; Terminal 2 shows `000` / `dns=none` | **T0** = printed time |
| ☐ | 3.2 | 🟣 | Watch Prometheus B → Alerts (refresh) | `SiteDown{site="A"}` **firing** (red), ~30–60 s | **T1** |
| ☐ | 3.3 | 🟣 | `ping -c 3 192.168.1.11` | no answer | |
| ☐ | 3.4 | 🟢 | `VBoxManage list runningvms \| grep sitea` | nothing | |
| ☐ | 3.5 | 🟢 | Say: **"A is off and stays off"** (FENCE: never restart A until Step 11) | | **T2** |
| ☐ | 3.6 | 🟣 | Press **Enter** in Terminal 3 (`failover.yml`), type **YES** | `failed=0`, prints T3 + last heartbeat | **T3**, **last heartbeat** |
| ☐ | 3.7 | 🟣 | OPNsense B → Services → Unbound DNS → Overrides → edit `www` → **192.168.1.50** → Save → **Apply** | — | **T4** |
| ☐ | 3.8 | 🟣 | `dig +short @192.168.1.50 www.hagate.lab` | `192.168.1.50` | |
| ☐ | 3.9 | 🟢🟣 | Watch Terminal 2 | `dns=192.168.1.50 siteb 200` | **T5** = first such line |
| ☐ | 3.10 | 🟣 | On B's website add employee **"Added During Disaster"** | added ✅ (B is the boss now) | |
| ☐ | 3.11 | 🟢🟣 | Terminal 2: **Ctrl+C** | log saved in `~/drill-http.log` | |

❌ If 3.6 says *"Site A is NOT down/fenced"*: A still answers → do not force it, check 3.4 again.
❌ If 3.9 still shows `Site A`/`000` after 2 min: `resolvectl flush-caches`, check 3.8.

---

## PHASE 4 — Results

| ✓ | # | Who | Action |
|---|---|---|---|
| ☐ | 4.1 | 🟢 | `grep "Site A 200" ~/drill-http.log \| tail -1` → last OK from A |
| ☐ | 4.2 | 🟢 | `grep -iE "site ?b 200" ~/drill-http.log \| head -1` → first OK from B |
| ☐ | 4.3 | 🟢🟣 | Fill the sheet below, compute RPA and RTA |
| ☐ | 4.4 | 🟢🟣 | Screenshots: alert firing · `failover.yml` result · `dig → .50` · Terminal 2 around the switch · employee added on B |
| ☐ | 4.5 | 🟢 | Keep `~/drill-http.log` (report) |
| ☐ | 4.6 | 🟢 | **Leave Site A OFF** → Step 11 (failback) |

### Timing sheet (UTC)

| Mark | Event | Time |
|---|---|---|
| T0 | A powered off | |
| T1 | alert firing on B | |
| T2 | "A is off and stays off" | |
| T3 | B promoted (`failover.yml`) | |
| T4 | DNS → 192.168.1.50 | |
| T5 | first `siteb 200` | |
| HB | last heartbeat on B (`failover.yml` output) | |
| A-last | last `Site A 200` (4.1) | |

| Result | Formula | Value | Objective |
|---|---|---|---|
| **RPA** (data lost) | T0 − HB | | ≤ 1 min |
| **RTA** (downtime) | T5 − A-last | | ≤ 15 min |
| Detection | T1 − T0 | | |
| Decision | T2 − T1 | | |
| Promotion + DNS | T4 − T2 | | |
| Clients follow | T5 − T4 | | (TTL 60 s) |

✅ **Step 10 done** when: B serves `www.hagate.lab`, adding works on B, and the sheet is filled.
