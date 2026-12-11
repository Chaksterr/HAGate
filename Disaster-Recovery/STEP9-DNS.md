# Step 9 — DNS `www.hagate.lab` on both OPNsense

> For **Site A (Ahmed)** and **Site B (partner)**. Both do the **same** configuration on their own OPNsense.
> Done in the OPNsense web page (not Ansible). No Site A VM is touched.

---

## 1. The idea (simple)

Visitors should type a **name**, not an IP. A **DNS server** is a phone book: *name → address*.

```
normal day:    www.hagate.lab  →  192.168.1.11  (OPNsense A)  →  VIP 10.0.2.100   →  website A
disaster day:  www.hagate.lab  →  192.168.1.50  (OPNsense B)  →  VIP 10.15.15.100 →  website B
```

On disaster day (Step 10) we change **one line** in the phone book. The visitor keeps the same name and sees nothing.

**Why the phone book is on BOTH firewalls:** if Site A dies, OPNsense A (and its DNS) dies too.
The client asks A first, then B. So B must also know the name, and B can switch it alone.

```
          ┌──── 1st DNS: 192.168.1.11 (OPNsense A) ─── "www.hagate.lab = 192.168.1.11"
 CLIENT ──┤
          └──── 2nd DNS: 192.168.1.50 (OPNsense B) ─── "www.hagate.lab = 192.168.1.11"
                  (A dead → the client asks B → on disaster day B answers 192.168.1.50)
```

## 2. Words to know

| Word | Meaning |
|---|---|
| **DNS** | phone book: name → IP |
| **Unbound** | the DNS server built into OPNsense |
| **Host override** | a line we write ourselves in the phone book (`www` + `hagate.lab` → IP) |
| **TTL** | how long a client keeps an answer in memory. Low TTL = the switch is seen fast |
| **Port forward (NAT)** | WAN `192.168.1.11:80` → inside VIP `10.0.2.100:80`. Already done in v1 ✅ |

## 3. Before Step 9 (checked from the laptop `192.168.1.189`)

| Check | Result |
|---|---|
| `curl http://192.168.1.11` | ✅ `Employee Directory - Site A` (port forward A works) |
| `curl http://192.168.1.50` | ⚠️ `404` → port forward B works, but the website is **not deployed in B's k3s** yet (partner: Steps 1–5) |
| `dig @192.168.1.11 www.hagate.lab` | ❌ timeout → Unbound does not answer on WAN yet |

So Step 9 = make Unbound **answer on WAN** + add the **name**, on both sides.

---

## 4. What to configure (same on A and on B)

Open your OPNsense GUI (Ahmed: tunnel `vagrant ssh sitea-web -- -L 8443:10.0.2.1:443 -N` → `https://localhost:8443`).

### 4.1 Unbound listens on WAN
**Services → Unbound DNS → General**

| Field | Value |
|---|---|
| Enable Unbound | ✅ |
| Listen Port | `53` |
| Network Interfaces | **LAN** and **WAN** (Ctrl+click) |

**Save** → **Apply**.

### 4.2 Firewall: allow DNS on WAN (only from the home network)
**Firewall → Rules → WAN → +**

| Field | Value |
|---|---|
| Action | Pass |
| Interface | WAN |
| Direction | in |
| TCP/IP Version | IPv4 |
| Protocol | **TCP/UDP** |
| Source | Single host or Network: `192.168.1.0/24` |
| Destination | **WAN address** |
| Destination port | **DNS (53)** |
| Description | `DNS for www.hagate.lab (step 9)` |

**Save** → **Apply**.
Why only `192.168.1.0/24`: least privilege, no DNS for the whole world.

### 4.3 The name (host override)
**Services → Unbound DNS → Overrides → Hosts (or "Host Overrides") → +**

| Field | Value on A | Value on B |
|---|---|---|
| Host | `www` | `www` |
| Domain | `hagate.lab` | `hagate.lab` |
| Type | A (IPv4) | A (IPv4) |
| IP address | **`192.168.1.11`** | **`192.168.1.11`** ← yes, A's address too (normal day) |
| Description | `HAGate - normal: Site A` | `HAGate - normal: Site A` |

**Save** → **Apply**. If your version shows a **TTL** field, put `60` (1 minute).

---

## 5. Tests (from the laptop, on the home Wi-Fi)

```bash
dig @192.168.1.11 www.hagate.lab +short
```
✅ `192.168.1.11`
```bash
dig @192.168.1.50 www.hagate.lab +short
```
✅ `192.168.1.11` (B also says "go to A" on a normal day)

Open the site **by its name**, using the address the DNS gave:
```bash
IP=$(dig @192.168.1.11 www.hagate.lab +short); curl -s --resolve www.hagate.lab:80:$IP http://www.hagate.lab | grep -o "<title>.*</title>"
```
✅ `<title>Employee Directory - Site A</title>`

Same through B's DNS (proves the backup phone book works):
```bash
IP=$(dig @192.168.1.50 www.hagate.lab +short); curl -s --resolve www.hagate.lab:80:$IP http://www.hagate.lab | grep -o "<title>.*</title>"
```
✅ same title.

See the TTL (2nd column):
```bash
dig @192.168.1.11 www.hagate.lab
```
→ line `www.hagate.lab.  3600  IN  A  192.168.1.11` (3600 = 1 h if no TTL field; write it in the report).

`curl --resolve` = "use this IP for this name": it is the same as a browser using our DNS,
without changing the laptop's network settings.

📸 Screenshots: the Unbound General page, the WAN DNS rule, the host override, the 3 tests.

---

## 6. Preview of disaster day (Step 10) — do NOT do it now

Partner, on **OPNsense B**: edit the override → IP **`192.168.1.50`** → Apply.
(A is dead, so nobody can change A; clients that can't reach A ask B.)
After failback (Step 11): put `192.168.1.11` back on both.

---

## 7. If something fails

| Symptom | Cause | Fix |
|---|---|---|
| `dig` → `timed out` | Unbound not on WAN, or no WAN rule | §4.1 (WAN in Network Interfaces) + §4.2 rule, Apply both |
| `dig` → `status: NXDOMAIN` / empty | override missing or not applied | §4.3, check Host `www` + Domain `hagate.lab`, Apply |
| `dig` → `REFUSED` | Unbound Access Lists only allow LAN | **Services → Unbound DNS → Access Lists**: allow `192.168.1.0/24` |
| `curl` → 404 on `.50` | B's website not in k3s yet | partner finishes Steps 1–5 |
| Old answer after a change | client cache (TTL) | `resolvectl flush-caches` on the laptop |

---

## 8. Questions the professor may ask

| Question | Answer |
|---|---|
| Why DNS for failover? | Clients use a name; we move the name to the other site, the client changes nothing. |
| Why the record on both OPNsense? | DNS A dies with Site A; the client falls back to DNS B, which can switch alone. |
| Why does B answer `192.168.1.11` on a normal day? | Only one active site (active/passive): every client must go to A, whichever DNS it asks. |
| What is TTL and why low? | How long clients cache the answer; a low TTL makes the switch visible faster (part of the RTO). |
| Limit of DNS failover? | Caches (browser, OS) may keep the old IP until TTL expires; it is manual here (a person changes the record). |
| Why is DNS on WAN limited to 192.168.1.0/24? | Least privilege: only the home network may query it. |
| Why not a VIP across both sites? | The two sites are different networks (L3, IPsec); a VRRP VIP only works in one L2 network. Between sites we switch by DNS. |
| Could it be automatic? | Yes, with health-checked DNS (GSLB) or a script fired by B's `SiteDown{site="A"}` alert. Here it is manual, after confirmation, to avoid split-brain. |

---

## 9. Results (2026-12-11, from the laptop `192.168.1.189`) ✅ STEP 9 DONE

| # | Test | Result |
|---|---|---|
| 1 | `dig @192.168.1.11 www.hagate.lab +short` (DNS A) | `192.168.1.11` ✅ |
| 2 | `dig @192.168.1.50 www.hagate.lab +short` (DNS B) | `192.168.1.11` ✅ |
| 3 | `curl --resolve www.hagate.lab:80:192.168.1.11 http://www.hagate.lab` | `Employee Directory - Site A` ✅ |
| 4 | TTL on B | `60` s ✅ |
| 5 | TTL on A | `60` s ✅ |

What was configured (both OPNsense):

| | OPNsense A | OPNsense B |
|---|---|---|
| Unbound interfaces | LAN + WAN | LAN + WAN |
| WAN rule | TCP/UDP 53 from `192.168.1.0/24` to WAN address | same |
| Override `www.hagate.lab` | `192.168.1.11` | `192.168.1.11` |
| Port forward WAN:80 | → VIP `10.0.2.100` (v1) | → VIP `10.15.15.100` (v1) |

Still open for Step 10: `http://192.168.1.50` answers `404` → Site B's website must be deployed in its k3s first.

---

**Next step:** Step 10 — the disaster drill (needs Site B's website in k3s first).
