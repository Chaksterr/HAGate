# Step 6 — Firewall rules in the IPsec tunnel

> For **Site A (Ahmed)** and **Site B (partner)**. Each person does **their own part** on **their own OPNsense**.

---

## 1. Goal

Let **only** the traffic needed for Disaster Recovery cross the IPsec tunnel between Site A and Site B.
Everything else stays blocked.

## 2. Situation before Step 6

- ✅ The IPsec tunnel works (`ping` from `sitea-mysql` to `10.15.15.8` passes)
- ❌ Each OPNsense blocks what comes in from the tunnel
- ❌ So replication (Step 7), backups (Step 8) and monitoring of A from B (Step 10) are impossible

## 3. Concepts

| Concept | Meaning |
|---|---|
| **Firewall rule** | **Source** (who) → **Destination** (to whom) → **Port** (which service) |
| **Ports** | **3306** = MySQL · **22** = SSH / rsync · **80** = website (`http`) |
| **Least privilege** | Open only what is needed, nothing more |
| **Placement** | A rule is added on the firewall that **receives** the traffic |
| **IPsec** | Encrypted tunnel between the 2 sites |
| **Stateful firewall** | Replies of an allowed connection pass automatically (no extra rule for the answer) |

## 4. Picture

```
        Site A (Ahmed)                                  Site B (partner)
   OPNsense A lets in:                             OPNsense B lets in:
   A1  B → MySQL A    3306  ◄────────     ────────►  B1  A → MySQL B   22
   A2  B → website A  80    ◄────────     ────────►  B2  A → MySQL B   3306
   A3  B → A          ping  ◄────────     ────────►  B3  A → B         ping
```

---

## 5. Before you start (both)

- [ ] Both laptops on the **same Wi-Fi**, all VMs started (OPNsense first, then `vagrant up`)
- [ ] Tunnel OK:
  - Site A: `vagrant ssh sitea-mysql -c "ping -c 3 10.15.15.8"` → `3 received`
  - Site B: `vagrant ssh siteb-mysql -c "ping -c 3 10.0.2.8"` → `3 received`
- [ ] Open the OPNsense web page through an SSH tunnel (**leave this terminal open**, it looks "frozen", that is normal):

| Site | Command | Then open |
|---|---|---|
| A | `vagrant ssh sitea-web -- -L 8443:10.0.2.1:443 -N` | `https://localhost:8443` |
| B | `vagrant ssh siteb-web -- -L 8443:10.15.15.1:443 -N` | `https://localhost:8443` |

Chrome warns about the certificate → **Advanced → Proceed to localhost**. Log in → **Firewall → Rules**.

> Why a tunnel? The OPNsense page is on the LAN (`10.x.x.1`), an internal VirtualBox network the laptop is not
> plugged into. The VM carries the traffic: `browser → localhost:8443 → VM → OPNsense:443`.

---

## 6. How to fill one rule (the form)

Click the orange **+** (bottom right) → form "Edit rule":

| Field | Value |
|---|---|
| Enabled | ☑ |
| Description | (see tables below) |
| Invert Interface | ☐ (never tick) |
| Interface | **IPsec encapsulation** |
| Quick | ☑ |
| Action | **Pass** |
| Direction | **in** |
| Version | **IPv4** |
| Protocol | TCP or ICMP (see tables) |
| ICMP type | only for ICMP rules: **Echo request** |
| Invert Source | ☐ |
| Source | **Single host or Network** + type the IP in the box |
| Source Port | **any** (never fill) |
| Invert Destination | ☐ |
| Destination | **Single host or Network** + type the IP in the box |
| Destination Port | **Single port or range** + type the port (empty for ICMP) |
| Log | optional |
| Gateway | **None** |

→ **Save**. After all rules → orange **Apply** (without Apply nothing is active).

---

## 7. Site A — Ahmed (3 rules on OPNsense A) ✅ done

| | **A1** | **A2** | **A3** |
|---|---|---|---|
| Description | `DR replication B to A` | `DR monitoring B to A` | `DR ping` |
| Protocol | TCP | TCP | ICMP (Echo request) |
| Source | `10.15.15.8` | `10.15.15.0/24` | `10.15.15.0/24` |
| Destination | `10.0.2.8` | `10.0.2.100` | `10.0.2.0/24` |
| Destination Port | `3306` | `80` | — |
| Why | B copies A's database (Step 7) | B checks that A's website is alive (Step 10) | tests |

---

## 8. Site B — partner (3 rules on OPNsense B)

| | **B1** | **B2** | **B3** |
|---|---|---|---|
| Description | `DR backups A to B` | `DR failback A to B` | `DR ping` |
| Protocol | TCP | TCP | ICMP (Echo request) |
| Source | `10.0.2.8` | `10.0.2.8` | `10.0.2.0/24` |
| Destination | `10.15.15.8` | `10.15.15.8` | `10.15.15.0/24` |
| Destination Port | `22` | `3306` | — |
| Why | A sends its backups to B (Step 8) | A copies B when coming back (Step 11) | tests |

---

## 9. Tests

Each site tests the **other** site's rules.

### Site B tests Site A's rules (run on partner's laptop, in `site-b/`)
```bash
vagrant ssh siteb-mysql -c "nc -zv -w 3 10.0.2.8 3306"                                   # A1 → succeeded
vagrant ssh siteb-web   -c "curl -s -o /dev/null -w '%{http_code}' http://10.0.2.100"     # A2 → 200
vagrant ssh siteb-mysql -c "ping -c 2 10.0.2.8"                                           # A3 → 2 received
```

### Site A tests Site B's rules (run on Ahmed's laptop, in `site-a/`)
```bash
vagrant ssh sitea-mysql -c "nc -zv -w 3 10.15.15.8 22"      # B1 → succeeded
vagrant ssh sitea-mysql -c "nc -zv -w 3 10.15.15.8 3306"    # B2 → succeeded
vagrant ssh sitea-mysql -c "ping -c 2 10.15.15.8"           # B3 → 2 received
```

### Proof that the rest is blocked (least privilege)
```bash
vagrant ssh sitea-mysql -c "nc -zv -w 3 10.15.15.7 22"      # → timed out  (= blocked, good)
```

### If a test fails

| Result | Cause | Fix |
|---|---|---|
| `timed out` | rule missing / wrong | Interface = IPsec encapsulation? IPs and port right? Enabled ☑? **Apply** clicked? |
| `Connection refused` | firewall OK, but the service does not listen on that IP | fix MySQL `bind-address` = `0.0.0.0` (start of Step 7) |
| ping fails but `nc` works | ICMP rule missing | add the ping rule |

---

## 10. Results to keep for the report 📸

- [ ] Screenshot of the rules list on **OPNsense A** (A1, A2, A3)
- [ ] Screenshot of the rules list on **OPNsense B** (B1, B2, B3)
- [ ] Screenshot of the 6 tests (`succeeded` / `200` / `2 received`)
- [ ] Screenshot of the blocked test (`timed out`)

## 11. Questions the professor may ask

| Question | Answer |
|---|---|
| Why not allow everything in the tunnel? | **Least privilege**: smaller attack surface; every open flow is documented and justified. |
| Why is the rule on the receiving firewall? | OPNsense filters traffic when it **enters** an interface (here the IPsec interface). |
| Why no rule for the replies? | The firewall is **stateful**: replies of an allowed connection are let through by the state table. |
| Why port 80 from B to A? | Monitoring must come from **outside**: a dead site cannot raise its own alarm. |
| Why prepare rule B2 (3306 A→B) now? | It is used for failback (Step 11); during a disaster you do not want to edit firewalls under stress. |
| Is the data encrypted? | Yes, it travels inside the **IPsec** tunnel. |

---

**Next step:** Step 7 — MySQL replication A → B (see `GUIDE-STEPS-6-11.md`).
