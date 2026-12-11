# Disaster Recovery: the complete course for HAGate v2

The professor changed the architecture. In version 1, HAGate was about **High Availability**: keeping the website up when *one machine* fails. In version 2, it is about **Disaster Recovery**: keeping the business alive when *a whole site* is lost, and being able to say **how fast** we come back (RTO) and **how much data** we lose (RPO).

This document explains every concept in detail, with diagrams, analogies and examples taken from our own architecture. Every term has its own heading, so you can find it with `Ctrl+F`, and every section ends with a space for your notes.

<p align="center">
  <img src="architecture-dr.png" alt="HAGate v2 Disaster Recovery architecture (from the professor)" width="820">
</p>

> 📝 **What the professor said in class:**
>
> -
> -
> -

---

## Contents

**Part 1: Understand the idea**
1. [The story of a disaster (read this first)](#1-the-story-of-a-disaster-read-this-first)
2. [The new architecture, explained piece by piece](#2-the-new-architecture-explained-piece-by-piece)
3. [HA vs DR vs Backup](#3-ha-vs-dr-vs-backup)

**Part 2: The time metrics (what the professor insisted on)**

4. [RPO: Recovery Point Objective](#4-rpo-recovery-point-objective)
5. [RTO: Recovery Time Objective](#5-rto-recovery-time-objective)
6. [RPA, RTA, WRT, MTD and the other recovery terms](#6-rpa-rta-wrt-mtd-and-the-other-recovery-terms)
7. [MTBF, MTTR, MTTF, MTTD, MTTA: reliability metrics](#7-mtbf-mttr-mttf-mttd-mtta-reliability-metrics)
8. [Availability, the "nines", SLA, SLO, SLI](#8-availability-the-nines-sla-slo-sli)

**Part 3: The techniques**

9. [DR strategies and site types](#9-dr-strategies-and-site-types)
10. [Failover, failback, switchover](#10-failover-failback-switchover)
11. [Replication](#11-replication)
12. [Backups](#12-backups)
13. [Split-brain, quorum, fencing](#13-split-brain-quorum-fencing)
14. [k3s, Prometheus, Grafana and Ansible in a DR plan](#14-k3s-prometheus-grafana-and-ansible-in-a-dr-plan)

**Part 4: Organization, method and practice**

15. [Planning: BIA, DRP / PRA, BCP / PCA, risk](#15-planning-bia-drp--pra-bcp--pca-risk)
16. [Testing the plan](#16-testing-the-plan)
17. [Incident management vocabulary](#17-incident-management-vocabulary)
18. [Types of disasters](#18-types-of-disasters)
19. [Standards and references](#19-standards-and-references)
20. [HAGate: every component, its RTO and RPO](#20-hagate-every-component-its-rto-and-rpo)
21. [Step-by-step disaster scenarios](#21-step-by-step-disaster-scenarios)
22. [How to measure RTO and RPO in the lab](#22-how-to-measure-rto-and-rpo-in-the-lab)
23. [Exam / oral questions with answers](#23-exam--oral-questions-with-answers)
24. [A to Z index](#24-a-to-z-index)
25. [Free notes](#25-free-notes)

---

# Part 1: Understand the idea

## 1. The story of a disaster (read this first)

Imagine our company runs its online shop on **site A**. It is Tuesday, 10:00.

- **10:00**: The nightly backup finished at 02:00. MySQL on site A replicates every write to **site B** through the IPsec tunnel. Site B is about 2 seconds behind.
- **10:30**: A fire starts in the server room of site A. At **10:31:00** everything on site A goes dark: OPNsense, HAProxy, k3s, MySQL.
- **10:31:30**: Prometheus on site B notices that site A is not answering and sends an alert.
- **10:33**: The engineer on call reads the alert, calls site A, and confirms there is a fire. At **10:37** they **declare a disaster** and start the **Disaster Recovery Plan**.
- **10:38**: They check MySQL on site B. The last write it received was at **10:30:58**, so the writes between 10:30:58 and 10:31:00 are lost. **That 2-second gap is the data loss.**
- **10:39**: They **promote** the MySQL replica on B to primary (it now accepts writes).
- **10:41**: They change the DNS record of the shop so it points to the public IP of site B.
- **10:44**: The DNS **TTL** expires everywhere, and customers start arriving on site B.
- **10:46**: The engineer places a test order and it works. **The service is back. The outage lasted 15 minutes.**
- **11:30**: Accounting has checked the orders of the morning. The company is fully back to normal.
- **Next week**: Site A is rebuilt with **Ansible**, receives all the data from B, and production is moved back to A during a quiet night (**failback**).

Everything in this course is a name for something in this story:

| Moment in the story | Name |
|---|---|
| "We accept losing at most 1 minute of data" (decided **before** the fire) | **RPO** (objective) |
| "We accept being down at most 30 minutes" (decided **before** the fire) | **RTO** (objective) |
| 2 seconds of writes actually lost | **RPA** (actual) |
| 15 minutes of real outage | **RTA** (actual) |
| 10:46 to 11:30, checking the data | **WRT** |
| The longest outage the company can survive (say 4 hours) | **MTD** |
| 10:31:00 to 10:31:30 | detection time (**MTTD** when averaged) |
| Switching from A to B | **failover** |
| Going back from B to A next week | **failback** |
| The document the engineer followed | **DRP** (in French: **PRA**) |
| B being ready and running all the time | **warm standby** |

> 📝 Notes:

---

## 2. The new architecture, explained piece by piece

<p align="center">
  <img src="diagrams/12-hagate-normal-vs-disaster.svg" alt="HAGate normal mode vs disaster mode" width="900">
</p>

### 2.1 What changed compared to version 1

| | **Version 1 (HA only)** | **Version 2 (Disaster Recovery)** |
|---|---|---|
| Role of site B | A second site, independent of A | The **recovery site** of A: ready to take over |
| Web tier | One Apache VM (a single point of failure) | A **k3s cluster** (control plane + worker) running **Ingress + web pods** |
| Monitoring | None | **Prometheus + Grafana** inside k3s |
| Database | One MySQL per site, not linked | **MySQL primary on A, replicated to MySQL replica on B through IPsec** |
| Backups | None | **Backups on A** (their frequency = the RPO), **backups + restore tests on B** |
| DNS | Not used | **OPNsense + DNS** on both sites, used to redirect clients |
| Client path | Always site A | Site A on 80/443, **failover to site B** (dashed arrow) |
| Provisioning | Ansible per site | **Ansible provisions both sites**, so a lost site can be rebuilt from code |

### 2.2 Each box of the diagram and its role in DR

**Client.** The user's browser. It reaches the site through a public IP or DNS name. In normal mode it goes to site A on ports 80/443. The dashed "failover" arrow means: if A is lost, the client is sent to B instead. That redirection is usually done with **DNS**.

**OPNsense + DNS.** The firewall of each site. It does the **DNAT** (port forwarding 80/443 to the VIP), terminates the **IPsec tunnel** between the sites, and now also serves **DNS**. DNS matters for DR because changing a DNS record is the simplest way to send the clients to another site.

**IPsec tunnel (purple arrow).** The encrypted link between the two LANs. In v2 it carries two important flows: **database replication** from A to B, and **backup copies** going off-site. If the tunnel is down, site B stops receiving new data, so **the RPO gets worse every second the tunnel is down**.

**HAProxy + Keepalived (VIP 10.0.2.100 / .100).** Two load balancers per site sharing a **virtual IP**. If one dies, Keepalived (VRRP) moves the VIP to the other within a few seconds. This is **high availability** (inside one site), not disaster recovery.

**k3s cluster (control plane + worker).** A lightweight Kubernetes. The **control plane** is the brain (API server, scheduler, cluster database). The **worker** runs the containers. **Ingress** is the HTTP entry point inside the cluster (Traefik by default in k3s). **Web pods** are the containers of the website. If a pod crashes, Kubernetes restarts it automatically: that is **self-healing**, another form of HA.

**Prometheus / Grafana.** Prometheus collects metrics (CPU, HTTP errors, MySQL replication lag, backup age...) and fires alerts. Grafana displays them as dashboards. For DR they matter because **you cannot recover from a disaster you haven't noticed**: they reduce the **detection time** (MTTD), which is part of the RTO.

**MySQL primary (A) and MySQL replica (B).** The primary receives every write. Through **asynchronous replication over IPsec**, the replica on B receives a copy of every change, a few milliseconds to seconds later. If A is lost, the replica is **promoted** and becomes the new primary. The delay between the two (the **replication lag**) is the data you lose when A dies, so it is **your RPO for a site loss**.

**Backups (RPO) on A.** Point-in-time copies of the database. The professor wrote "RPO" next to them because **the backup frequency defines how much data you can lose** in a data corruption scenario. Backups every hour mean up to 1 hour of data lost.

**Backups + restore test on B.** B also keeps copies (that is the **off-site** copy) and regularly **restores** them to prove they work. A backup that has never been restored might be empty, corrupted or incomplete. The restore test also measures **how long a restore takes**, which tells you part of the RTO.

**Ansible (provisions both sites).** All servers are described as code. If site A burns, we don't reinstall by hand for days: we create new VMs and run the playbooks. This is **Infrastructure as Code**, and it shortens the RTO of a full rebuild a lot.

### 2.3 The four flows to remember

1. **Normal web flow:** Client → OPNsense A (DNAT 80/443) → VIP 10.0.2.100 → active HAProxy → k3s Ingress → web pod → MySQL primary.
2. **Data protection flow:** MySQL primary (A) → asynchronous replication through IPsec → MySQL replica (B). Plus backups copied to B.
3. **Disaster flow:** A is lost → MySQL replica on B is promoted → DNS points to B → Client → OPNsense B → VIP .100 → HAProxy B → k3s B → MySQL (now primary) on B.
4. **Rebuild flow:** Ansible recreates site A → A becomes a replica of B → planned failback to A.

> 📝 Notes:

---

## 3. HA vs DR vs Backup

These three words are often mixed up, and the professor will very likely ask the difference. They protect against **different problems**, at **different speeds**.

<p align="center">
  <img src="diagrams/02-ha-dr-backup.svg" alt="HA vs DR vs Backup" width="900">
</p>

### High Availability (HA)

**Definition.** High Availability is the design of a system so that the failure of **one component** does not stop the service. There is redundancy (two of each important element) and an **automatic** mechanism that switches to the healthy one, usually in seconds, **inside the same site**.

**Analogy.** A car with a spare tire that changes itself while driving.

**In HAGate.** Two HAProxy with Keepalived: if the MASTER dies, the BACKUP takes the VIP in about 3 seconds. In k3s, if a web pod crashes, it is restarted automatically.

**Limit.** If the whole site loses power, both HAProxy die together. HA does not help against a site-level disaster, because all the redundant pieces are in the same place (same **failure domain**).

### Disaster Recovery (DR)

**Definition.** Disaster Recovery is the set of **policies, tools and procedures** used to **restore** IT services after a **major event** that makes the main site unusable: fire, flood, long power outage, ransomware, loss of the internet link. It relies on **a second site** located elsewhere, plus a written plan.

**Analogy.** Your house burns down, but you have a second house in another city with copies of your important papers. You lose the time to drive there, and maybe the papers you signed this morning.

**In HAGate.** Site B, with a MySQL replica fed through IPsec, and the possibility to point DNS to B.

**Key difference with HA.** DR is usually **not fully automatic**. A human decides "this is a disaster", because switching sites by mistake can be very dangerous (see [split-brain](#13-split-brain-quorum-fencing)). It is measured in **minutes or hours**, not seconds.

### Fault Tolerance (FT)

**Definition.** A stronger level than HA: the failure of a component causes **zero interruption and zero data loss**. Users don't notice anything. It needs fully duplicated hardware working in lockstep (e.g. VMware FT, aircraft systems). It is very expensive, and HAGate doesn't do it.

### Backup

**Definition.** A **copy of data taken at a precise moment**, stored separately from the original, used to **go back in time**. Backups protect against **data** problems: someone deletes a table, an application bug corrupts records, ransomware encrypts the disk.

**Analogy.** Photos of your documents, taken every evening and kept in a safe. If someone writes nonsense on your documents today, you take yesterday's photo.

**In HAGate.** "Backups (RPO)" on A and "Backups + restore test" on B.

### Business Continuity (BC)

**Definition.** The **largest** umbrella: keeping the whole **business** running during a crisis. Not only IT, but people (where do employees work?), offices, suppliers, communication with customers. **DR is the IT part of Business Continuity.**

### Resilience

**Definition.** The general ability of a system to **absorb** failures and **come back**. HA, DR, backups and monitoring are all ingredients of resilience. Our whole v2 architecture is a resilience project.

### Replication is not a backup

This is one of the most important ideas, and a classic exam trap.

<p align="center">
  <img src="diagrams/10-replication-is-not-backup.svg" alt="Replication is not a backup" width="900">
</p>

Replication copies **everything**, immediately, including mistakes. If someone runs `DROP TABLE orders` on the primary, the replica executes the same `DROP TABLE` a few milliseconds later. You now have **two empty databases**. Only a **backup** (a copy from the past) plus the **binary logs** can bring the table back.

Replication protects against losing a **site**. Backups protect against losing **data**.

### RAID is not a backup

The same idea applies to disks. RAID (mirroring or parity across disks) protects against **one disk failing**. It does not protect against deletion, corruption, ransomware or fire, because all disks are in the same server.

### Summary table

| | HA | DR | Backup |
|---|---|---|---|
| Protects against | one component failing | a whole site lost | data deleted / corrupted / encrypted |
| Where | same site | another site | separate storage, ideally off-site |
| Speed | seconds | minutes to hours | slowest (restore time) |
| Automatic? | yes | usually a human decides | human |
| Data loss | none | replication lag | everything since the last backup |
| HAGate | Keepalived, k3s | site B, MySQL replica, DNS | Backups (RPO), restore test |

> 📝 Notes:

---

# Part 2: The time metrics

The two key terms are **RPO** and **RTO**. Before going into each one, here they are on a single timeline:

<p align="center">
  <img src="diagrams/01-rpo-rto-timeline.svg" alt="RPO and RTO on a timeline" width="900">
</p>

The disaster is the centre of the timeline. **RPO looks backward** from the disaster: how much of the past can we afford to lose? **RTO looks forward**: how long until the service works again?

## 4. RPO: Recovery Point Objective

### Definition

The **Recovery Point Objective** is the **maximum amount of data, measured in time, that the business accepts to lose** after a disaster. It is the answer to the question: *"When we restart, how far back in the past is our data allowed to be?"*

If the RPO is 15 minutes, we accept that after a disaster, the most recent 15 minutes of data may be lost (at most). Everything written before that point must be recoverable.

### In simple words

The RPO is about **the point** we can recover to: the **P** in RPO. It is measured in time (seconds, minutes, hours), but it really describes **data loss**.

### Analogy

You're writing a long document. Word auto-saves every 10 minutes. If the computer crashes, you lose at most 10 minutes of typing. Your RPO is 10 minutes.

### What decides the RPO?

The RPO is achieved by **how often you copy the data** somewhere safe:

| Technique | Resulting RPO |
|---|---|
| Daily backup at 02:00 | up to 24 h |
| Backup every hour | up to 1 h |
| Backup every 15 min | up to 15 min |
| Backup + binary logs copied continuously (PITR) | a few seconds |
| Asynchronous replication | the replication lag (usually seconds) |
| Semi-synchronous replication | close to 0 |
| Synchronous replication | 0 |

### Who chooses the RPO?

**The business, not the IT team.** It comes from the **Business Impact Analysis (BIA)**: how much does it cost if we lose 1 hour of orders? 1 day? The IT team then builds a system that meets this RPO and tells the business what it costs. A lower RPO costs more (more frequent backups, more storage, more bandwidth, synchronous replication...).

### RPO = 0

An RPO of zero means **no committed transaction can ever be lost**. Only **synchronous** replication (or something equivalent) can deliver it: the application gets its "OK" only when the data is on two sites. The cost is that every write waits for the network round trip to the other site.

### HAGate has two RPOs

This is a subtle and important point to say in an oral:

1. **RPO for a site loss** (fire on A): given by the **replication lag** of MySQL A → B. Typically **a few seconds**.
2. **RPO for data corruption** (someone deletes data, ransomware): replication is useless here, because the error is copied too. The RPO is given by the **backup frequency** (plus binary logs if we keep them). For example, **1 hour** with hourly backups.

That's why the professor wrote **"Backups (RPO)"** on the diagram.

### Watch out

- The RPO is a **maximum**. With backups every hour, a disaster at 10:05 loses 5 minutes and a disaster at 10:59 loses 59 minutes. The RPO is the **worst case**.
- If the IPsec tunnel is down for 2 hours and A burns at the end, the replica is 2 hours behind: **the real RPO depends on monitoring the lag**.
- A backup that fails silently every night gives an RPO of "since the last *successful* backup". That's why we monitor **backup age**.

> 📝 Notes:

---

## 5. RTO: Recovery Time Objective

### Definition

The **Recovery Time Objective** is the **maximum acceptable time between the disaster and the moment the service is available again**. It is the answer to: *"How long can we be down?"*

If the RTO is 1 hour, the service must be working again at most 1 hour after the disaster happened.

### In simple words

RTO is about **time** (the **T** in RTO): the duration of the **outage**.

### Analogy

Your car breaks down. The RTO is the time until you're driving again: waiting for the tow truck, getting a rental car, transferring your things into it.

### What decides the RTO?

The RTO is achieved by **how fast and how prepared** the recovery is:

| Technique | Resulting RTO |
|---|---|
| Buy new hardware, reinstall by hand, restore backups | days |
| Rebuild VMs with Ansible, restore backups | hours |
| DR site already running, promote the DB, change DNS | minutes |
| Both sites already active (active/active) | seconds |

Things that shorten the RTO: a site that is already running (warm/hot standby), **automation** (Ansible, scripts), a **written and rehearsed runbook**, good **monitoring** (fast detection), a **low DNS TTL**, and a clear rule for **who decides**.

### What is inside the RTO?

The RTO is not only the technical switch. It includes everything from the disaster to the moment users can work again:

<p align="center">
  <img src="diagrams/11-rto-breakdown.svg" alt="RTO breakdown" width="900">
</p>

```
RTO  =  detection  +  decision  +  technical recovery  +  DNS propagation  +  validation
```

- **Detection time:** how long until someone (or something) notices. Prometheus alerting reduces it.
- **Decision time:** how long until a responsible person **declares the disaster**. In real life this is often the **longest** part, because people hesitate ("maybe it comes back by itself?"). A DR plan with clear criteria ("if site A doesn't answer for 10 minutes, we fail over") makes it shorter.
- **Technical recovery:** promoting the database, starting or scaling the applications on B.
- **DNS propagation:** clients and DNS resolvers keep the old IP in their cache until the **TTL** expires. With a TTL of 1 hour, some users wait up to 1 hour even if everything else took 5 minutes.
- **Validation:** checking that the site really works (test order, check the last records).

### RTO vs RPO: they are independent

| | RPO | RTO |
|---|---|---|
| Measures | data lost | time down |
| Direction | backward from the disaster | forward from the disaster |
| Achieved by | frequency of backups / replication | speed and preparation of recovery |
| Example of a bad combination | RPO 0 but RTO 3 days: you have all the data but it takes 3 days to restart | RTO 5 min but RPO 24 h: you restart fast with yesterday's data |

A system can have a very good RPO and a very bad RTO, or the opposite. You must give **both** numbers.

### HAGate example

Losing site A: RTO target maybe **30 minutes** (manual decision, promotion, DNS switch). Losing one HAProxy: about **3 seconds** (automatic, but that's HA, not DR).

### Watch out

- The RTO is an **objective**, decided **before** any disaster. What you really measure during a test is the **RTA** (see next section).
- Don't forget **DNS TTL** in the RTO. It's a classic forgotten item.
- If restoring a backup is needed (corruption scenario), the RTO includes the **restore time**, which grows with the size of the database. That's exactly what the **restore test on B** measures.

> 📝 Notes:

---

## 6. RPA, RTA, WRT, MTD and the other recovery terms

### RPA: Recovery Point Actual

The **real** amount of data lost, measured during a test or an actual incident. In the story: 2 seconds. The goal is always **RPA ≤ RPO**. If the RPA is bigger, the system doesn't meet its objective and must be improved.

### RTA: Recovery Time Actual

The **real** recovery time, measured with a stopwatch during a DR test or an incident. In the story: 15 minutes. The goal is **RTA ≤ RTO**. You only know your RTA if you **test**. Without tests, the RTO is just a wish.

### WRT: Work Recovery Time

The time **after** the systems are back online, needed to verify the data, re-enter missing transactions, re-run failed jobs, and get users working normally again. During the WRT the service is technically up, but the business is not fully back.

In the story: from 10:46 (site works) to 11:30 (accounting has checked everything) = 44 minutes.

### MTD: Maximum Tolerable Downtime

Also called **MTPD** (Maximum Tolerable Period of Disruption) or **MAO** (Maximum Acceptable Outage).

The **absolute limit**: if the outage lasts longer than this, the business suffers **unacceptable** damage (lost customers, legal penalties, bankruptcy). It comes from the **BIA**.

The golden rule:

```
RTO + WRT  ≤  MTD
```

Example: MTD = 4 h. If the WRT is 1 h, the RTO must be at most 3 h.

### MTDL: Maximum Tolerable Data Loss

The equivalent of MTD for data: the maximum data loss the business can survive. The RPO must be **smaller or equal** to it.

### RCO: Recovery Consistency Objective

How **consistent** the restored data must be across systems. Example: if you restore the database to 10:00 but the uploaded files to 09:00, orders point to files that don't exist. An RCO of 100% means all systems are restored to exactly the same point.

### RLO: Recovery Level Objective

The **level of service** that must be restored, as a percentage of normal capacity. Example: "during DR, 50% of the normal capacity is enough". Useful when the DR site is smaller than production (warm standby).

### SDO: Service Delivery Objective

The minimum level of service during the disaster. Example: "the shop must at least be readable; orders can be disabled for 2 hours" (**degraded mode**).

### NRO: Network Recovery Objective

The time to restore the network (links, VPN, DNS, firewall). Sometimes listed separately because applications can't recover until the network works. In HAGate: the time to get OPNsense B reachable and the DNS changed.

### Detection time, decision time, failover time

The parts of the RTO, explained in [section 5](#what-is-inside-the-rto).

### Worked example

> A company has MTD = 8 h, WRT = 2 h. Its backups run every 4 hours and restoring takes 3 hours.
> - Maximum allowed RTO = 8 − 2 = **6 h**.
> - Restore = 3 h, plus detection and decision (say 1 h) = RTA ≈ 4 h. OK, it is under 6 h.
> - RPO with backups every 4 h = **4 h** of data lost at worst. If the business says it can lose at most 1 h, the backups must run every hour (or use replication).

> 📝 Notes:

---

## 7. MTBF, MTTR, MTTF, MTTD, MTTA: reliability metrics

RTO and RPO are **objectives** (targets for a disaster). The "MT..." metrics are **averages measured over many failures**. They describe how reliable a system is in daily life.

<p align="center">
  <img src="diagrams/08-mtbf-mttr.svg" alt="MTBF and MTTR" width="900">
</p>

### MTBF: Mean Time Between Failures

The **average time a repairable system works** between two failures. If a server failed 4 times in 4000 hours, its MTBF is 1000 h. **Higher is better.**

### MTTF: Mean Time To Failure

The same idea for **non-repairable** parts that are replaced, not fixed: a disk, a fan, a power supply. "This disk has an MTTF of 1.2 million hours."

### MTTR: Mean Time To Repair (or Recover, Restore, Respond)

The **average time to fix a failure** and get the service back. **Lower is better.** ⚠️ The "R" has several meanings depending on the source (Repair, Recovery, Restore, Respond). In an oral, say which one you mean. In general MTTR covers the whole down period: detect, acknowledge, diagnose, repair, verify.

**RTO vs MTTR:** the RTO is a **target** for a disaster. The MTTR is a **statistic** from past incidents. If your MTTR for site failures is 40 min and your RTO is 30 min, you have a problem.

### MTTD: Mean Time To Detect

Average time between the start of a failure and its **detection**. Good monitoring (Prometheus alerts, external probes) reduces it. A failure nobody detects can last for hours.

### MTTA: Mean Time To Acknowledge

Average time between the **alert** and the moment a **human** says "I'm on it". It depends on the on-call organization.

### MTTI: Mean Time To Identify (or Investigate)

Average time to find the **cause** of the problem.

### MTRS: Mean Time to Restore Service

An ITIL term. Time from the failure until the **service is usable for the end user** again (not just "the server is repaired").

### MTBSI: Mean Time Between Service Incidents

An ITIL term: MTBF + MTRS. The average time from the start of one incident to the start of the next.

### Failure rate (λ, lambda)

The number of failures per unit of time: **λ = 1 / MTBF**. With an MTBF of 1000 h, λ = 0.001 failures per hour.

### The availability formula

```
Availability = MTBF / (MTBF + MTTR)
```

Worked examples:

- MTBF = 1000 h, MTTR = 1 h → 1000 / 1001 = **99.90 %**
- MTBF = 500 h, MTTR = 2 h → 500 / 502 = **99.60 %**
- Same MTBF but MTTR reduced to 6 min (0.1 h) → 1000 / 1000.1 = **99.99 %**

The last example shows why **automation and DR preparation matter**: you don't need fewer failures to be more available, you can also **repair faster**.

### Redundancy in parallel (HA pair)

Two components where **one is enough** (like our two HAProxy). If they fail independently:

```
A_total = 1 − (1 − A1) × (1 − A2)
```

Two HAProxy at 99% each → 1 − (0.01 × 0.01) = **99.99 %**. Redundancy multiplies the "nines".

### Components in series (a chain)

Components that are **all needed** (client path: OPNsense → HAProxy → k3s → MySQL):

```
A_total = A1 × A2 × A3 × ...
```

OPNsense 99.9% × HAProxy pair 99.99% × k3s 99.9% × MySQL 99.9% ≈ **99.69 %**. **A chain is weaker than its weakest link.** In v2, OPNsense is still alone on each site, so it limits the availability of the site.

> 📝 Notes:

---

## 8. Availability, the "nines", SLA, SLO, SLI

### Availability

The percentage of time a service is usable: `uptime / (uptime + downtime)`. It is often expressed in "nines".

| Availability | Name | Downtime per year | per month | per week |
|---|---|---|---|---|
| 99 % | two nines | 3.65 days | 7.31 h | 1.68 h |
| 99.5 % | | 1.83 days | 3.65 h | 50.4 min |
| 99.9 % | three nines | 8.77 h | 43.8 min | 10.1 min |
| 99.95 % | | 4.38 h | 21.9 min | 5.04 min |
| 99.99 % | four nines | 52.6 min | 4.38 min | 1.01 min |
| 99.999 % | five nines | 5.26 min | 26.3 s | 6.05 s |

How to compute: downtime per year = (1 − availability) × 8766 h. Example: (1 − 0.999) × 8766 = 8.77 h.

**Link with RTO:** if your SLA promises 99.9% per month (43.8 min), a single disaster with an RTO of 1 hour already breaks the SLA. The RTO must fit inside the availability budget.

### Uptime / Downtime

**Uptime** is the time the service works. **Downtime** is the time it doesn't.

### Planned vs unplanned downtime

**Planned downtime** is announced maintenance (often excluded from the SLA). **Unplanned downtime** is caused by failures and disasters.

### SLA: Service Level Agreement

A **contract** between a provider and a customer, with **penalties** if it is not respected. Example: "The shop is available 99.9% of each month; otherwise the customer gets 10% of the monthly fee back."

### SLO: Service Level Objective

An **internal target**, usually stricter than the SLA so there is a safety margin. Example: SLA 99.9%, SLO 99.95%. **RTO and RPO are SLOs** for disaster situations.

### SLI: Service Level Indicator

The **measurement** used to check the SLO. Example: "percentage of HTTP requests answered with a code below 500 in less than 300 ms", measured by Prometheus.

**Memory trick:** **I**ndicator = what you measure, **O**bjective = what you aim for, **A**greement = what you sign.

### Error budget

`100% − SLO`. With an SLO of 99.9%, you are "allowed" 43.8 minutes of downtime per month. Teams use this budget to decide if they can take risks (deploy new versions, run DR tests in production).

### OLA: Operational Level Agreement

An agreement **between internal teams** that supports the SLA. Example: "The database team answers incidents within 15 minutes."

### Durability

The probability that data is **not lost** over a period. It is a different idea from availability: a service can be unavailable for a while (low availability) without losing any data (high durability). Amazon S3 advertises 99.999999999% durability ("11 nines").

> 📝 Notes:

---

# Part 3: The techniques

## 9. DR strategies and site types

The central question of a DR strategy is: **what is already running on the recovery site before the disaster?** The more that is running, the faster the recovery, and the higher the cost.

<p align="center">
  <img src="diagrams/05-dr-strategies.svg" alt="The four DR strategies" width="900">
</p>

### Backup & Restore

Only **backup files** are sent to another location. Nothing runs there. After a disaster, you create new servers (by hand or with Ansible), then restore the data. It is the cheapest option and the slowest: RPO = time since the last backup (hours), RTO = hours to days.

### Pilot Light

Named after the small flame always burning in a gas heater, ready to light the big burner. Only the **core**, usually the **database replica**, runs on the DR site and receives data continuously. The web servers and proxies are off (or don't exist yet) and are started at failover. RPO: seconds to minutes. RTO: tens of minutes.

### Warm Standby

A **complete but possibly smaller** copy of production runs all the time on the DR site. It receives the replicated data but no users. At failover, you promote the database, scale up if needed, and switch the traffic. RPO: seconds. RTO: minutes.

**➡️ HAGate v2 is a warm standby**: site B has OPNsense, HAProxy, k3s and a MySQL replica already running, but no client traffic until failover. If site B had the same size as A, you could also call it a **hot standby**.

### Multi-site Active/Active (also called Hot Standby or Mirrored)

**Both sites serve real users at the same time** (for example 50/50 with a global load balancer). If one dies, the other is already serving, so the RTO is close to zero. It requires a database that accepts writes on both sites (multi-primary, like Galera or MySQL Group Replication), which brings **conflict** problems. It's the most expensive option.

### The classic "site" vocabulary

These older terms describe the same idea from the hardware point of view:

| Site type | What is there | Typical RTO |
|---|---|---|
| **Cold site** | An empty room with power, cooling and network. Hardware must be brought in, installed, and data restored. | days to weeks |
| **Warm site** | Hardware and software installed, but data is not up to date (restored from recent backups). | hours to a day |
| **Hot site** | Complete copy, running, data replicated in near real time. | minutes |
| **Mirrored site** | Identical to production and active at the same time. | ~0 |
| **Mobile site** | A truck or container with equipment, brought where needed. | days |

### Other related terms

**Active-Passive.** One site serves, the other waits (HAGate v2). Simple, no write conflicts, but the passive site's resources are "wasted" most of the time.

**Active-Active.** Both serve. Uses all resources, but needs a multi-primary database or splitting users between sites.

**Reciprocal agreement.** Two companies agree to host each other's systems in case of disaster. Cheap, but rarely reliable in practice.

**DRaaS: Disaster Recovery as a Service.** A cloud provider hosts the recovery site and you pay mostly when you use it.

**Geo-redundancy.** Keeping copies in places far enough apart that one event (flood, earthquake, regional power cut) cannot hit both. Our two sites should be in different buildings or cities.

**Failure domain (fault domain).** A group of components that can fail **together** because they share something: the same rack, the same power supply, the same building. HA works within a failure domain only if the redundant parts are in different sub-domains. DR exists to survive the loss of a whole failure domain.

**Blast radius.** How much is affected when something fails. Good architecture keeps the blast radius small.

**SPOF: Single Point Of Failure.** A component whose failure stops the whole service. In v1: the single Apache VM, the single MySQL. In v2, there are still some SPOFs inside each site: **one OPNsense**, **one internet link**, **one k3s control plane**. Site B covers them at the DR level, but recovering from them takes a failover instead of seconds.

**N+1, N+2, 2N.** Redundancy levels. N is the number of components needed. N+1 = one spare. 2N = everything doubled (like our two HAProxy and two sites).

**Infrastructure as Code (IaC).** Describing servers and configuration in files (Ansible, Vagrant, Terraform) so they can be recreated automatically and identically. In DR it turns "reinstall for 3 days" into "run the playbook for 30 minutes".

**Immutable infrastructure.** Servers are never modified by hand. To change something, you rebuild them from code. This guarantees the DR copy matches production.

**Golden image.** A pre-built VM or container image with everything installed, used to start new servers quickly.

> 📝 Notes:

---

## 10. Failover, failback, switchover

<p align="center">
  <img src="diagrams/07-failover-failback.svg" alt="Failover, rebuild, failback" width="900">
</p>

### Failover

**Moving production from the failed primary to the secondary.** In HAGate: from site A to site B. It is usually **unplanned** (it happens because of a failure). It can be:

- **Automatic**: a program decides (Keepalived for the VIP, k3s for pods). Fast, but there's a risk of a false alarm or a split-brain.
- **Manual**: a human decides and runs the procedure. Slower, but safer for whole-site failover. **HAGate site failover is manual.**

### Failback

**Moving production back to the original site** once it has been repaired. It is often **harder than failover**, because:

1. Site A was down while B kept receiving new data, so A is **out of date**.
2. A must first become a **replica of B** and catch up.
3. Only then can roles be swapped, in a maintenance window, with another DNS change.

Many companies forget to plan the failback and end up stuck on the DR site for months.

### Switchover

A **planned and controlled failover**, with both sites healthy. You stop the writes, wait until the replica has received everything (lag = 0), then swap roles. **No data is lost.** Switchovers are used for maintenance, for DR tests, and for the failback.

### Promotion and demotion

**Promotion** turns a replica into a primary (it starts accepting writes). In MySQL:

```sql
STOP REPLICA;
RESET REPLICA ALL;
SET GLOBAL super_read_only = OFF;
SET GLOBAL read_only = OFF;
```

**Demotion** is the reverse: the old primary becomes a replica (`read_only = ON`, then `CHANGE REPLICATION SOURCE TO ...`).

### Flapping

When a service switches back and forth repeatedly between two nodes (A, B, A, B...), usually because of an unstable network or a too-sensitive health check. You prevent it with delays (hold-down timers), priorities, and options like Keepalived `nopreempt`.

### Preemption

When the original MASTER comes back after a failure, it automatically takes its role back. This is the Keepalived default (the higher priority wins). For databases, preemption is usually **disabled**: you don't want the old primary to take over automatically with old data.

### Health check

A regular test to see if a component is alive: HAProxy `check` on backends, Keepalived `vrrp_script`, Kubernetes **liveness** probes (restart if it fails) and **readiness** probes (don't send traffic if it fails). Health checks trigger automatic failovers.

### Heartbeat

A regular "I'm alive" message between two nodes. In Keepalived, the MASTER sends a VRRP advertisement every second. If the BACKUP misses about 3 of them, it considers the MASTER dead.

### VIP: Virtual IP

An IP address that doesn't belong to one machine but **moves** between machines. Our 10.0.2.100 belongs to whichever HAProxy is MASTER. It's how HA works without changing anything on the client side.

### VRRP: Virtual Router Redundancy Protocol

The protocol Keepalived uses to elect a MASTER and move the VIP.

### DNS failover

Changing the DNS record (e.g. `shop.example.com`) so it points to the public IP of the DR site. It is the simplest way to move clients from site A to site B, because the VIP can't move between sites (they are different networks).

### TTL: Time To Live (DNS)

How long DNS resolvers and clients **keep a DNS answer in cache** before asking again. If the TTL is 3600 s (1 h), some clients keep going to the dead site A for up to 1 hour after you changed the record. For DR, keep a **low TTL** (30 to 300 s) on the records you may need to switch. The TTL is directly part of the RTO.

### GSLB: Global Server Load Balancing

A DNS server that **checks the health of each site** and automatically answers with the IP of a healthy site. It makes DNS failover automatic.

### Anycast

The same IP address is announced from several sites with BGP routing. The network sends each user to the closest working site. Used by big providers (Cloudflare, Google DNS). Out of scope for HAGate, but a good term to know.

### Graceful degradation (degraded mode)

The service keeps working with fewer features instead of stopping completely. Example: during DR the shop is read-only, or the search function is disabled.

### Runbook / Playbook

A **step-by-step procedure** to execute a task like a failover: exact commands, checks, who to inform. A runbook can be a document or directly an **Ansible playbook**. A good runbook can be followed by someone who is stressed at 3 a.m.

> 📝 Notes:

---

## 11. Replication

### Replication

Continuously copying the changes of a database (or disk) from one node to another. It keeps a **second, up-to-date copy** on another site, ready to take over.

### Primary / Source / Master and Replica / Secondary / Slave / Standby

The **primary** (also called source or master) accepts the writes. The **replica** (also called secondary, slave or standby) receives a copy and is read-only. Modern MySQL says **source / replica**.

### Synchronous, asynchronous and semi-synchronous replication

The difference is **when the application gets its "OK"**:

<p align="center">
  <img src="diagrams/03-sync-async-replication.svg" alt="Synchronous vs asynchronous vs semi-synchronous replication" width="900">
</p>

**Synchronous replication.** The primary confirms a write only after the replica has it too. **RPO = 0**: no confirmed data can be lost. The cost: every write waits for the round trip to the other site, so writes are slower over a WAN, and if the replica or the link is down, writes on the primary can block.

**Asynchronous replication.** The primary confirms immediately and sends the change to the replica afterwards. Writes are fast and the primary doesn't depend on the replica. The cost: if the primary dies, the changes not yet sent are **lost**. **RPO = replication lag.** This is the MySQL default and **what HAGate v2 uses**.

**Semi-synchronous replication.** The primary waits until at least one replica has **received** the change (written it to its relay log), but not until it has **applied** it. RPO close to 0, with less latency than full sync. If the replica doesn't answer within a timeout, MySQL **falls back to asynchronous**, and from that moment the RPO is not 0 anymore. In MySQL it's a plugin (`rpl_semi_sync_source` / `rpl_semi_sync_replica`).

### Replication lag

The delay between a write on the primary and the same write on the replica. In MySQL: `Seconds_Behind_Source` in `SHOW REPLICA STATUS`. **This is your real RPO for a site loss**, so you should monitor it with Prometheus and raise an alert if it grows (e.g. above 30 s). Lag grows when the link is slow, the replica is overloaded, or the IPsec tunnel is down.

### Binary log (binlog)

The MySQL file where the primary writes **every change** (every INSERT, UPDATE, DELETE). It's the source of replication (the replica reads it) and of **point-in-time recovery**.

### Relay log

On the replica, the local copy of the events received from the primary's binlog, before they are applied.

### GTID: Global Transaction Identifier

A unique ID for every transaction (e.g. `3E11FA47-...:23`). With GTIDs, each server knows exactly which transactions it already has. This makes failover much easier: you can point a replica to a new primary without calculating file positions.

### Delayed replica

A replica deliberately kept **N hours behind** (MySQL: `SOURCE_DELAY = 3600`). If someone runs `DROP TABLE` by mistake, you have N hours to stop the delayed replica before it executes the same mistake. It's a clever protection against **human error**, halfway between replication and backup.

### Multi-primary / Multi-master

Several nodes accept writes at the same time (MySQL Group Replication, Galera Cluster). Necessary for **active/active** sites. The difficulty is **conflicts**: two sites modifying the same row at the same time.

### Log shipping

Sending the transaction log files periodically (e.g. every 5 minutes) to the DR site and applying them there. RPO = shipping interval. An older, simpler alternative to continuous replication.

### Storage replication

Replication at the **disk** level instead of the database level (DRBD on Linux, SAN replication). The application doesn't know about it.

### CDC: Change Data Capture

Reading the stream of changes from a database (e.g. the binlog) and sending them to other systems (Debezium, Kafka). Used for integration more than for DR.

### Data consistency and eventual consistency

**Consistency** means the data is valid (no half-finished transaction). **Eventual consistency** means replicas may differ for a short time but will become identical "eventually". This is the case with asynchronous replication.

### Bandwidth and latency of the link

Replication goes through the **IPsec tunnel**, so its throughput and latency limit how fast the replica can follow. Synchronous replication over a high-latency link makes every write slow. That's one reason to choose **async** between distant sites.

> 📝 Notes:

---

## 12. Backups

### Backup

A copy of the data at a precise moment, stored separately, used to **restore**. Backups are the only protection against **logical** problems (deletion, corruption, ransomware), because they keep **the past**.

### Full, incremental and differential backups

<p align="center">
  <img src="diagrams/04-backup-types.svg" alt="Full vs incremental vs differential backups" width="900">
</p>

**Full backup.** A complete copy of everything. Simple to restore (one file), but slow and big.

**Incremental backup.** Only what changed since the **last backup of any type** (full or incremental). Very small and fast. But to restore, you need the last full **plus every incremental** since then, in order. If one file in the chain is broken, everything after it is lost.

**Differential backup.** Only what changed since the **last full** backup. It grows every day until the next full. To restore you need only **two** files: the last full and the last differential.

**Synthetic full.** A full backup that is **built on the backup server** by merging the last full and the incrementals, without reading the production server again. You get the restore simplicity of a full without its load on production.

### Snapshot

An **instant** image of a disk, volume or VM at a precise moment (LVM, ZFS, VirtualBox snapshots, cloud volume snapshots). Very fast to take and restore. But a snapshot usually lives **on the same storage** as the original: if the storage dies, the snapshots die with it. **A snapshot alone is not a real backup**; it must be copied elsewhere.

### CDP: Continuous Data Protection

Every write is captured as it happens, so you can restore to **any second**. RPO ≈ 0. It's like a backup combined with a full history.

### PITR: Point-In-Time Recovery

Restoring the database to an **exact moment**, for example 10:41:59, just before a bad `DROP TABLE` at 10:42. How it works in MySQL:

1. Restore the last **full backup** (e.g. from 10:00).
2. **Replay the binary logs** from 10:00 until 10:41:59, and stop there.

```bash
mysqlbinlog --start-datetime="2026-12-05 10:00:00" \
            --stop-datetime="2026-12-05 10:41:59" \
            binlog.000042 binlog.000043 | mysql -u root -p
```

PITR is what makes the RPO for data corruption **almost zero** even with hourly backups, as long as the binary logs are kept and copied safely.

### Logical vs physical backup

**Logical backup:** exports the data as SQL statements (`mysqldump`, `mydumper`). Portable between versions and readable, but slow to restore for big databases (everything is re-inserted and re-indexed).

**Physical backup:** copies the raw database files (Percona XtraBackup, MySQL Enterprise Backup). Much faster to restore, but tied to the MySQL version and configuration.

### Hot backup vs cold backup

**Hot (online) backup:** taken while the database is running and serving users. Example: `mysqldump --single-transaction` (consistent for InnoDB without locking) or XtraBackup.

**Cold (offline) backup:** the database is stopped during the copy. Perfectly consistent, but it causes downtime.

### Crash-consistent vs application-consistent

**Crash-consistent:** like pulling the power cord. Files are consistent at the disk level, and the database will need to recover at startup (it usually can, thanks to its journal).

**Application-consistent:** the application was told to flush and pause before the backup (e.g. `FLUSH TABLES WITH READ LOCK`), so the backup is guaranteed clean.

### Backup frequency and schedule

How often backups run (every 15 min, hourly, daily). **This directly defines the RPO for data loss.**

### Backup window

The time slot in which backups are allowed to run (often at night, when the load is low). With 24/7 services, there's no real window, so online backups and incrementals are used.

### Retention and retention policy

How long backups are **kept** before being deleted. Example: 7 daily, 4 weekly, 12 monthly. Long retention lets you recover from problems discovered late (silent corruption, ransomware that waited for weeks).

### GFS: Grandfather-Father-Son

A classic retention scheme: daily backups (**sons**) kept for a week, weekly (**fathers**) kept for a month, monthly (**grandfathers**) kept for a year.

### The 3-2-1 rule and the 3-2-1-1-0 rule

<p align="center">
  <img src="diagrams/09-3-2-1-rule.svg" alt="3-2-1-1-0 backup rule" width="900">
</p>

**3-2-1:** keep **3 copies** of your data, on **2 different types of media**, with **1 copy off-site**.

**3-2-1-1-0** (modern version): plus **1 copy offline or immutable** (ransomware can't delete it), and **0 errors** when you verify the backups with a restore test.

### Off-site backup

A copy stored in **another location**, so a fire or flood can't destroy production and backups together. In HAGate: site B, reached through IPsec.

### Air gap / offline backup

A backup **physically or logically disconnected** from the network (a removable disk stored in a safe, a tape). Ransomware can't reach what isn't connected.

### Immutable backup / WORM

A backup that **cannot be modified or deleted** until its retention ends, not even by an administrator. WORM = **W**rite **O**nce, **R**ead **M**any. Examples: S3 Object Lock, some backup appliances. It's the main defense against ransomware, which often tries to delete backups first.

### Encryption at rest and in transit

**At rest:** the backup files are encrypted on disk (if a backup disk is stolen, the data is unreadable). **In transit:** encrypted while being copied. In HAGate the IPsec tunnel encrypts the transfers between sites.

### Checksum / integrity check

A hash (SHA-256...) computed on the backup to detect corruption later.

### Restore test (recovery test)

**Actually restoring** a backup into a test environment, then checking it (does MySQL start? are the tables there? is the row count right?). It proves the backup works and **measures the restore time**, which is part of the RTO. That's the "**restore test**" box on site B. A backup that was never restored is only a hope.

### Deduplication and compression

**Deduplication** stores identical blocks only once (many backups contain mostly the same data). **Compression** makes files smaller. Both save storage and bandwidth.

### Backup catalog

The index that lists what is in which backup, so you can find "the version of table X from last Tuesday".

### BMR: Bare-Metal Restore

Restoring a **whole machine** (operating system, applications, data) onto empty hardware. With IaC, we usually prefer rebuilding the OS with Ansible and restoring only the data.

> 📝 Notes:

---

## 13. Split-brain, quorum, fencing

<p align="center">
  <img src="diagrams/06-split-brain.svg" alt="Split-brain" width="900">
</p>

### Split-brain

The situation where **two nodes both believe they are the primary** at the same time. It happens when the link between them is cut but both are still alive. Each one thinks "the other is dead, I take over".

**Example in HAGate:** the IPsec tunnel goes down. Site A is fine and keeps serving. If site B promoted itself automatically because it "lost contact" with A, both sites would accept orders. When the tunnel comes back, the two databases contain **different and conflicting** data (**data divergence**), and there's no automatic way to merge them.

This is why **site failover is usually decided by a human**: a slightly longer RTO is better than corrupted data.

### Quorum

A **majority vote** needed before acting. A node can be primary only if it can talk to more than half of the members. With 3 members, you need 2. In a network split, only one side can have the majority, so only one side can be primary. That's why clusters have an **odd number** of members (3, 5...).

### Witness / Arbiter / Tie-breaker

A small third member, ideally in a **third location**, whose only job is to **vote**. With 2 sites + 1 witness you have 3 votes, so quorum works.

### Fencing

**Isolating** a node that might still be alive so it **cannot write anymore** before another node takes over. Examples: block it at the firewall, cut its storage access, set its database `read_only`.

### STONITH

"**S**hoot **T**he **O**ther **N**ode **I**n **T**he **H**ead": the most radical fencing. **Power off** the other node (through IPMI, the hypervisor or a smart power strip) to be 100% sure it's not writing.

### Data divergence

The result of a split-brain: two copies of the data that have evolved separately and contain contradictory changes.

> 📝 Notes:

---

## 14. k3s, Prometheus, Grafana and Ansible in a DR plan

### Cluster

A group of machines working together as one system (the k3s cluster, the Keepalived pair).

### Control plane

The "brain" of k3s/Kubernetes: the API server (receives commands), the scheduler (decides where pods run), the controllers (keep the desired state), and the **datastore** that holds the cluster state. By default, a single-server k3s uses **SQLite**; a multi-server k3s uses **embedded etcd**.

With **one** control plane (as in the diagram), if it dies the **running pods keep running**, but nothing can be rescheduled or changed. It's a **SPOF for management**. For real HA you would run **3 control-plane nodes** with embedded etcd (quorum of 3).

### Worker node

A machine that runs the pods (the containers).

### Pod, Deployment, ReplicaSet

A **pod** is one or more containers running together. A **Deployment** says "I want 3 copies of the web pod" and Kubernetes keeps that number, restarting or moving pods when they fail. That's **self-healing**.

### Ingress / Ingress controller

The HTTP(S) entry point of the cluster. It routes requests to the right service according to the hostname or path. k3s ships **Traefik** as its default ingress controller.

### Liveness and readiness probes

Kubernetes health checks. **Liveness:** if it fails, the container is restarted. **Readiness:** if it fails, the pod stops receiving traffic until it's ready.

### Self-healing

The system automatically replaces failed parts without a human. In k3s: crashed pods are restarted, pods from a dead node are rescheduled elsewhere (by default after about 5 minutes).

### etcd snapshot / datastore backup

The cluster state (deployments, services, secrets) must be backed up too. With embedded etcd: `k3s etcd-snapshot save`. With the default SQLite: back up `/var/lib/rancher/k3s/server/db/` and the server token.

### Velero

An open-source tool to back up and restore Kubernetes resources **and** persistent volumes, and to migrate them to another cluster (useful for DR between site A and B clusters).

### PV / PVC: Persistent Volume / Persistent Volume Claim

Where pods store data that must survive restarts. Stateless web pods don't need them; databases running inside Kubernetes do, and those volumes must be backed up.

### GitOps

Keeping all the Kubernetes manifests in **Git**, and having a tool (Argo CD, Flux) apply them automatically. In a disaster, a new cluster can be filled again from Git. The configuration is "backed up" by design.

### Prometheus

Collects metrics by regularly **scraping** HTTP endpoints, stores them as time series, and evaluates **alert rules**. For DR it watches what matters:

- Is site A reachable? (detection time → RTO)
- MySQL replication lag (`mysql_slave_status_seconds_behind_master` from mysqld_exporter) → the live RPO
- Age of the last successful backup → the RPO for corruption
- IPsec tunnel status

### Alertmanager

The Prometheus component that **sends** alerts (email, Slack, SMS), groups them and avoids duplicates.

### Grafana

Builds **dashboards** from Prometheus data. During a disaster, a good dashboard shows the state of both sites at a glance.

### Observability

The ability to understand what is happening inside a system from its **metrics**, **logs** and **traces**.

### Ansible in DR

Ansible describes every server as code. Its role in DR:

- **Rebuild** a lost site quickly and identically (shorter RTO).
- **Automate the failover** itself: a playbook can promote MySQL, update DNS and run smoke tests, so it isn't done by hand under stress.
- Guarantee that **site B matches site A** (same versions, same config), so the failover doesn't fail because of a difference.

> 📝 Notes:

---

# Part 4: Organization, method and practice

## 15. Planning: BIA, DRP / PRA, BCP / PCA, risk

### BIA: Business Impact Analysis

The **first step** of any DR project. It's a study that asks, for every business process: *What happens if it stops for 1 hour? 1 day? 1 week? What if we lose 1 hour of its data?* It identifies **critical processes**, their dependencies, and the cost of their interruption. **The BIA produces the MTD, RTO and RPO values.** Without a BIA, RTO and RPO are random numbers.

### Risk assessment / risk analysis

Identifying the **threats** (fire, ransomware, human error...), their **probability** and their **impact**.

```
Risk = Probability × Impact
```

The BIA says "what happens if it stops". The risk assessment says "how likely it is to stop".

### ALE, SLE, ARO

A way to put numbers on risk:

- **SLE** (Single Loss Expectancy): the cost of one occurrence. Example: one site fire costs 200 000 €.
- **ARO** (Annual Rate of Occurrence): how many times per year. Example: once every 50 years = 0.02.
- **ALE** (Annual Loss Expectancy) = SLE × ARO = 4 000 € per year.

If the DR solution costs less than the ALE it removes, it's financially justified.

### Risk treatment

The four answers to a risk: **accept** it (too small or too expensive to fix), **avoid** it (stop the risky activity), **mitigate/reduce** it (add DR, backups), **transfer** it (insurance, outsourcing).

### Residual risk

The risk that **remains** after all protections. Example: both sites are destroyed at the same time.

### Cost of downtime

How much money the company loses per hour of outage (lost sales, penalties, idle employees, reputation). It justifies the DR budget: a shop that loses 10 000 € per hour can afford a warm standby.

### DRP: Disaster Recovery Plan (in French: PRA, Plan de Reprise d'Activité)

The **document** that explains how to recover IT after a disaster. A good DRP contains:

1. Scope: which systems, and their RTO and RPO.
2. Roles: who declares the disaster, who executes, who communicates (**RACI**).
3. Contacts and **call tree**.
4. **Disaster declaration criteria** ("site A unreachable for 10 min").
5. Step-by-step **runbooks** for failover, validation and failback.
6. **Recovery order** (network → DNS → database → applications → monitoring).
7. Test plan and history of tests.
8. Version and date of the last update.

**PRA** (*Plan de Reprise d'Activité*) means the activity **stops**, then **restarts**: a DR plan with an RTO greater than zero.

### BCP: Business Continuity Plan (in French: PCA, Plan de Continuité d'Activité)

The plan to keep the **whole business** running. It includes the DRP, plus people, offices and suppliers.

**PCA** (*Plan de Continuité d'Activité*) means the activity **never stops**, which requires active/active or automatic failover (RTO ≈ 0). If the professor uses French terms: **PCA = no interruption**, **PRA = interruption, then recovery**.

### BCM: Business Continuity Management

The **ongoing process** (not a one-time document) of managing continuity: analyzing, planning, testing, improving.

### Critical asset / critical service

A system whose loss would hurt the business the most. It is recovered **first**.

### Recovery order / recovery priority

The order of restart, following the **dependencies**. You can't start the website before the database, and you can't start anything before the network.

### Dependency map

A diagram of which service depends on which. Example: web pods → MySQL → network → OPNsense. It helps define the recovery order.

### Call tree / escalation list

Who calls whom, in which order, when a disaster happens.

### Disaster declaration

The **formal decision**, by an authorized person, that the situation is a disaster and the DRP is activated. It's an important moment because it triggers the failover and its costs.

### RACI

A table of roles for each task: **R**esponsible (does it), **A**ccountable (decides, signs), **C**onsulted (gives advice), **I**nformed (is told).

### Plan maintenance

Updating the DRP every time the infrastructure changes. A plan written for v1 is wrong for v2. This is exactly our situation now.

> 📝 Notes:

---

## 16. Testing the plan

**A DR plan that has never been tested doesn't work.** Tests reveal forgotten steps, wrong passwords, expired certificates and outdated documentation, and they let you **measure the RTA and RPA**.

From the lightest to the most realistic:

### Checklist test (read-through)

Each team member reads the plan and checks that it is complete and up to date (contacts, steps). No system is touched.

### Tabletop exercise (walkthrough)

The team sits around a table. A facilitator describes a scenario ("10:30, fire on site A") and everyone explains what they would do, step by step. It shows gaps in roles and communication. No system is touched.

### Simulation test

The scenario is played with some real actions (e.g. preparing the DR site, running some commands), but production is not switched.

### Parallel test

The DR site is fully started and checked **while production keeps running** normally. You prove that B can work, without risk for users.

### Full interruption test (cutover test)

Production is **really stopped** and moved to the DR site. It's the most realistic test and the most risky one. It's often done as a planned **switchover**.

### Game day

A planned day where teams deliberately cause failures (shut down a site, cut the tunnel) and practice the response.

### Chaos engineering

Injecting failures **regularly and on purpose**, even in production, to prove the system is resilient (Netflix Chaos Monkey; LitmusChaos or Chaos Mesh for Kubernetes).

### Post-mortem / lessons learned

After each test or real incident: what happened, what worked, what didn't, what we change. Updating the DRP afterwards closes the loop.

> 📝 Notes:

---

## 17. Incident management vocabulary

### Event

Anything observable: a log line, a metric crossing a threshold. Most events are harmless.

### Incident

An **unplanned interruption** or degradation of a service. Example: the website returns errors.

### Disaster

An incident so severe that **normal measures (HA) are not enough** and the DR plan must be activated.

### Severity / priority (SEV1, SEV2, P1...)

The level of impact of an incident. SEV1 = critical (site down for everyone), SEV3 = minor.

### Escalation

Passing the incident to someone with more expertise or authority.

### On-call

The person available (often 24/7, in rotation) to respond to alerts.

### Incident commander

The person who **coordinates** the response during a big incident. They decide and communicate, and don't necessarily type the commands.

### Timeline

The chronology of the incident with exact times. It's used to compute the RTA, MTTD, MTTA...

### RCA: Root Cause Analysis

Finding the **real, deep cause**, not just the symptom. Methods: **5 Whys** (ask "why?" five times), **Ishikawa** (fishbone) diagram.

### Blameless post-mortem

An incident review that focuses on **systems and processes**, not on blaming a person, so people share the truth.

### Problem management

The ITIL process of removing the root cause so the incident doesn't happen again.

### Change management

Controlling changes (reviews, approvals, rollback plans) so they don't cause incidents. Many real outages are caused by changes.

> 📝 Notes:

---

## 18. Types of disasters

| Category | Examples | What protects HAGate |
|---|---|---|
| **Hardware failure** | disk, RAM, server, power supply | HA (Keepalived, k3s), then site B |
| **Software failure** | bug, crash, bad update | k3s restarts pods, rollback, backups |
| **Human error** | `DROP TABLE`, `rm -rf`, wrong firewall rule | **backups + PITR**, delayed replica (replication does NOT help) |
| **Network failure** | internet provider down, IPsec down | DNS failover to B; replication catches up when the tunnel returns |
| **Site / natural disaster** | fire, flood, earthquake, long power cut | **site B** (geo-redundancy) |
| **Cyberattack / ransomware** | data encrypted, backups deleted | **immutable/offline backups**, restore test, network segmentation (OPNsense) |
| **Silent data corruption** | bad migration, disk bit rot | backups with checksums, long retention, PITR |
| **Provider / cloud outage** | data center or cloud region down | multi-site, multi-provider |
| **People unavailable** | pandemic, key person absent | documented runbooks, automation, BCP |

**Note about ransomware:** don't fail over blindly. The attacker may also be on site B, or the encrypted data may already be replicated. First **isolate**, then restore from **clean, immutable** backups.

> 📝 Notes:

---

## 19. Standards and references

### ISO 22301

The international standard for **Business Continuity Management Systems** (BCMS). Companies can be certified against it.

### ISO/IEC 27031

Guidelines for **ICT readiness for business continuity**: how IT supports business continuity. It's the closest standard to "IT disaster recovery".

### ISO/IEC 27001 (2022)

The information security standard. Annex A contains controls about continuity: **5.29** (information security during disruption), **5.30** (ICT readiness for business continuity), **8.13** (information backup), **8.14** (redundancy of information processing facilities).

### NIST SP 800-34

The US *Contingency Planning Guide for Federal Information Systems*. It clearly defines **BIA, MTD, RTO, RPO and WRT**, and is often quoted in courses.

### ITIL: IT Service Continuity Management

The ITIL practice for continuity. It uses terms like MTRS and MTBSI.

### AWS Well-Architected Framework: Reliability pillar

The source of the four DR strategies (Backup & Restore, Pilot Light, Warm Standby, Multi-site Active/Active).

### Google SRE book

The source of the SLI / SLO / error budget vocabulary.

### ANSSI (France)

The French national cybersecurity agency. It publishes guidance on backups and on PCA/PRA.

### DRI and BCI

Professional institutes for disaster recovery and business continuity (certifications like CBCP).

> 📝 Notes:

---

## 20. HAGate: every component, its RTO and RPO

These are **estimates** for our lab. Replace them with your own measurements (see [section 22](#22-how-to-measure-rto-and-rpo-in-the-lab)).

| Component | What fails | What protects it | Auto or manual | Expected RTO | Expected RPO |
|---|---|---|---|---|---|
| HAProxy MASTER | VM or process dies | Keepalived moves the VIP to the BACKUP | auto | ~3 s (3 missed VRRP adverts) | 0 (stateless) |
| Web pod | container crashes | k3s Deployment restarts it | auto | seconds | 0 (stateless) |
| k3s worker | node dies | pods rescheduled on another node | auto | ~5 min (default eviction delay) | 0 |
| k3s control plane | node dies | running pods continue; rebuild with Ansible + restore datastore backup | manual | 10 to 30 min | last datastore backup |
| MySQL primary only | DB or VM dies | promote the replica on B, or restore on A | manual | 5 to 15 min | replication lag (seconds) |
| OPNsense A / internet link A | site unreachable | DNS failover to site B | manual | decision + DNS TTL | replication lag |
| IPsec tunnel | tunnel down | production on A continues; replication pauses, then catches up | auto (renegotiation) | no outage | **RPO grows** while it's down ⚠️ |
| **Whole site A** | fire, power | **failover to site B** | manual | 15 to 60 min | replication lag (seconds) |
| Data deleted or corrupted | human error, ransomware | **restore backup + replay binlogs (PITR)** | manual | 30 min to hours (depends on DB size) | backup interval, or ~0 with binlogs |

### Remaining weaknesses (mentioning them shows you understood)

- **One OPNsense per site**: a firewall failure takes down the whole site. Improvement: a CARP pair of OPNsense.
- **One internet link per site.**
- **One k3s control plane per site.** Improvement: 3 servers with embedded etcd.
- **Asynchronous replication**: the RPO for a site loss is not zero. Improvement: semi-synchronous replication.
- **Manual DNS failover**: the RTO depends on a human and on the TTL. Improvement: low TTL, health-checked DNS (GSLB).
- **Where are the backups stored?** They must be **off-site** and ideally **immutable** (3-2-1-1-0).
- **No protection against human error on the replica.** Improvement: a **delayed replica**.
- **Alerting:** add Prometheus alerts on replication lag, backup age and IPsec status.
- **Regular DR drills** to measure the real RTA and RPA.

> 📝 Notes:

---

## 21. Step-by-step disaster scenarios

### Scenario A: site A is completely lost

1. **Detect.** Prometheus on B (or an external probe) sees that site A doesn't answer and sends an alert. → part of the RTO (MTTD)
2. **Decide.** The person in charge confirms that A is really down (not just the tunnel) and **declares the disaster**. → avoids split-brain
3. **Check the replica** on B: when was the last transaction received? → this gives the **RPA**
4. **Fence site A** if it could come back by itself (keep it isolated, so it doesn't accept writes).
5. **Promote** MySQL on B:
   ```sql
   STOP REPLICA;
   RESET REPLICA ALL;
   SET GLOBAL super_read_only = OFF;
   SET GLOBAL read_only = OFF;
   ```
6. **Applications:** make sure the web pods on B use the local MySQL, and scale them up if needed.
7. **DNS failover:** change the record to the public IP of OPNsense B. Wait for the TTL.
8. **Validate:** open the site, place a test order, check the latest data. → end of the **RTA**
9. **Communicate:** inform users and management.
10. **Later:** rebuild site A with **Ansible**, make it a **replica of B**, then do a planned **switchover** back to A (**failback**).

### Scenario B: someone runs `DROP TABLE orders` on the primary

1. Replication copies the `DROP` to B in milliseconds. **Site B does not help.**
2. Find the exact time of the mistake in the binlog (`mysqlbinlog ... | grep -i "DROP TABLE"`).
3. Restore the **last full backup** (into a separate instance if possible).
4. **Replay the binlogs** up to just before the `DROP` (PITR).
5. Copy the recovered table back into production, or switch production to the recovered instance.
6. RPO ≈ 0 if the binlogs are complete; otherwise = the backup interval. RTO = restore time + replay time (measured by the **restore tests on B**).

### Scenario C: the MASTER HAProxy dies

1. The BACKUP stops receiving VRRP adverts.
2. After about 3 seconds it takes the VIP 10.0.2.100.
3. Users barely notice. RTO ≈ 3 s, RPO = 0.

This is **HA**, not DR: no human, no site change.

### Scenario D: ransomware encrypts site A

1. **Don't fail over blindly**: the attacker may also have access to B, and encrypted data may already be replicated.
2. **Isolate**: cut the IPsec tunnel, block traffic in OPNsense, take the infected machines off the network.
3. Investigate: when did the attack start? Which backups are clean?
4. **Rebuild** clean servers with **Ansible** (don't trust the infected ones).
5. Restore data from a **clean, immutable or offline** backup taken before the infection.
6. RPO = age of the last clean backup. RTO = rebuild + restore + checks (often hours).

### Scenario E: the IPsec tunnel goes down

1. Production on A continues normally.
2. Replication stops and the **replica on B falls behind** → the RPO for a site loss grows every second.
3. Prometheus should alert on the replication lag.
4. When the tunnel comes back, the replica catches up automatically (as long as the binlogs on A haven't been purged).
5. **Don't promote B**: A is alive, so that would create a **split-brain**.

> 📝 Notes:

---

## 22. How to measure RTO and RPO in the lab

The goal is to **prove** your numbers (RTA and RPA) instead of guessing them.

### Measure the downtime (RTA)

On the client, send one request per second and print the time and the HTTP code:

```bash
while true; do
  printf '%s ' "$(date +%T)"
  curl -s -o /dev/null -m 1 -w '%{http_code}\n' http://<public-ip-or-dns>/ || echo "DOWN"
  sleep 1
done
```

Then cause the failure (stop site A's VMs). **RTA = time of the first `200` after the failure − time of the first `DOWN`.**

### Measure the data loss (RPA)

Create a small table and write a timestamp into it every second on the primary:

```sql
CREATE TABLE hagate.heartbeat (id INT AUTO_INCREMENT PRIMARY KEY, ts DATETIME(6));
```

```bash
while true; do
  mysql -e "INSERT INTO hagate.heartbeat(ts) VALUES (NOW(6));"
  sleep 1
done
```

Kill site A. On the promoted replica:

```sql
SELECT MAX(ts) FROM hagate.heartbeat;
```

**RPA = time of the failure − MAX(ts).**

### Watch the replication lag (the live RPO)

```sql
SHOW REPLICA STATUS\G
-- look at: Replica_IO_Running, Replica_SQL_Running, Seconds_Behind_Source
```

### Check the backup age (RPO for corruption)

```bash
ls -lt /backups/ | head -5    # the newest backup must be younger than the RPO
```

### Measure the restore time (part of the RTO for corruption)

```bash
time mysql -u root -p restore_test < /backups/latest.sql
mysql -e "SELECT COUNT(*) FROM restore_test.orders;"   # compare with production
```

### Results table to fill in

| Test | Date | RTO target | RTA measured | RPO target | RPA measured | OK? |
|---|---|---|---|---|---|---|
| HAProxy MASTER stopped | | | | | | |
| Site A stopped (failover to B) | | | | | | |
| Restore of the last backup | | | | | | |
| PITR after `DROP TABLE` | | | | | | |

> 📝 Notes:

---

## 23. Exam / oral questions with answers

**1. What is the difference between RTO and RPO?**
RPO = maximum data loss accepted, measured in time **before** the disaster; it depends on backup/replication frequency. RTO = maximum downtime accepted, measured **after** the disaster; it depends on how fast and how prepared the recovery is.

**2. What are the RTO and RPO of your architecture?**
For a site loss: RPO = replication lag (seconds), RTO = about 15 to 60 minutes (manual decision + promotion + DNS). For data corruption: RPO = backup interval (or ~0 with binlogs), RTO = restore time. For one HAProxy: RTO ≈ 3 s, RPO = 0.

**3. Why isn't MySQL replication enough? Why do you still need backups?**
Because replication copies mistakes too (`DROP TABLE`, corruption, ransomware). Only backups keep the past.

**4. What's the difference between HA and DR?**
HA: automatic, seconds, inside one site, against one component failing. DR: often manual, minutes to hours, between sites, against losing a whole site.

**5. Which DR strategy is HAGate v2?**
Warm standby (active/passive): site B runs the full stack and receives replicated data but no users until failover.

**6. Synchronous or asynchronous replication: which one and why?**
Asynchronous: writes on A stay fast and don't depend on the IPsec link. The price is an RPO equal to the replication lag. Synchronous would give RPO = 0 but slow writes and block A if B is unreachable.

**7. What is split-brain and how do you avoid it?**
Both sites think they are primary after a network cut, and the data diverges. Avoid it with a human decision for site failover, quorum with a witness, fencing, and a replica that stays read_only until promoted.

**8. What are failover and failback? Why is failback harder?**
Failover: moving production to the DR site. Failback: moving it back. Failback is harder because the original site must first receive all the data written during the disaster, and the switch must be planned.

**9. How do you prove your backups work?**
By regular restore tests (site B), which also measure the restore time.

**10. What is the 3-2-1 rule?**
3 copies, 2 different media, 1 off-site. Modern version 3-2-1-1-0: plus 1 offline/immutable copy and 0 errors on verification.

**11. What are the remaining single points of failure?**
One OPNsense per site, one internet link, one k3s control plane, a manual DNS failover.

**12. What's the role of Prometheus/Grafana in DR?**
Faster detection (lower MTTD, so lower RTO), and monitoring of the replication lag and backup age (the real RPO).

**13. What's the role of Ansible in DR?**
Infrastructure as Code: rebuild a lost site quickly and identically, and automate the failover steps. Both lower the RTO.

**14. What is the RTO made of?**
Detection + decision + technical recovery + DNS propagation (TTL) + validation.

**15. What is a BIA and what does it produce?**
Business Impact Analysis: it studies the impact of interrupting each process and produces the MTD, RTO and RPO.

**16. Compute the availability with MTBF = 500 h and MTTR = 2 h.**
500 / 502 = 99.6 %.

**17. How much downtime per year does 99.9 % allow?**
About 8.77 hours (43.8 min per month).

**18. Full vs incremental vs differential?**
Full: everything. Incremental: changes since the last backup of any type (small, but the restore needs the whole chain). Differential: changes since the last full (grows, but the restore needs only 2 files).

**19. What is PITR?**
Point-In-Time Recovery: restore a full backup, then replay the binary logs up to an exact moment (just before the error).

**20. What is a DRP/PRA and what does it contain?**
The documented recovery plan: scope, RTO/RPO, roles, contacts, declaration criteria, runbooks for failover and failback, recovery order, test plan.

**21. PCA vs PRA?**
PCA (continuity): the service never stops (RTO ≈ 0). PRA (recovery): the service stops, then is restored within the RTO.

**22. What types of DR tests exist?**
Checklist, tabletop, simulation, parallel, full interruption. Plus game days and chaos engineering.

**23. What is MTD and how does it relate to RTO?**
Maximum Tolerable Downtime: the business limit. RTO + WRT ≤ MTD.

**24. What happens to the RPO when the IPsec tunnel is down?**
Replication stops, the replica falls further behind every second, so the RPO for a site loss grows until the tunnel comes back.

> 📝 Notes:

---

## 24. A to Z index

Search any term with `Ctrl+F`.

**A**: Active-Active · Active-Passive · Air gap · ALE · Alertmanager · Anycast · Application-consistent · Arbiter · ARO · Asynchronous replication · Automatic failover · Availability
**B**: Backup · Backup & Restore · Backup catalog · Backup window · Bandwidth · Bare-Metal Restore (BMR) · BCI · BCM · BCP · BIA · Binary log (binlog) · Blameless post-mortem · Blast radius · Business Continuity
**C**: Call tree · CDC · CDP · Change management · Chaos engineering · Checklist test · Checksum · Cluster · Cold backup · Cold site · Control plane · Cost of downtime · Crash-consistent · Critical asset · Cutover test
**D**: Data consistency · Data divergence · Decision time · Deduplication · Degraded mode · Delayed replica · Demotion · Dependency map · Detection time · Differential backup · Disaster · Disaster declaration · DNS failover · Downtime · DR · DRaaS · DRI · DRP · Durability
**E**: Encryption at rest / in transit · Error budget · Escalation · etcd snapshot · Event · Eventual consistency
**F**: Failback · Failover · Failure domain · Failure rate · Fault domain · Fault Tolerance · Fencing · Flapping · Full backup · Full interruption test
**G**: Game day · Geo-redundancy · GFS · GitOps · Golden image · Graceful degradation · Grafana · GSLB · GTID
**H**: Health check · Heartbeat · High Availability · Hot backup · Hot site · Hot standby
**I**: IaC · Immutable backup · Immutable infrastructure · Incident · Incident commander · Incremental backup · Ingress · ISO 22301 · ISO 27001 · ISO 27031 · ITIL
**L**: Liveness probe · Log shipping · Logical backup
**M**: Manual failover · MAO · Mirrored site · Mobile site · MTBF · MTBSI · MTD · MTDL · MTPD · MTRS · MTTA · MTTD · MTTF · MTTI · MTTR · Multi-primary · Multi-site
**N**: N+1 / 2N · NIST SP 800-34 · NRO
**O**: Observability · Off-site backup · OLA · On-call
**P**: Parallel test · PCA · Physical backup · Pilot Light · PITR · Planned downtime · Pod · Post-mortem · PRA · Preemption · Primary · Problem management · Prometheus · Promotion · PV / PVC
**Q**: Quorum
**R**: RACI · RAID · RCA · RCO · Readiness probe · Reciprocal agreement · Recovery order · Relay log · Replica · Replication · Replication lag · Residual risk · Resilience · Restore test · Retention · Risk assessment · Risk treatment · RLO · RPA · RPO · RTA · RTO · Runbook
**S**: SDO · Self-healing · Semi-synchronous replication · Severity · Simulation test · SLA · SLE · SLI · SLO · Snapshot · SPOF · Split-brain · STONITH · Storage replication · Switchover · Synchronous replication · Synthetic full
**T**: Tabletop exercise · Timeline · TTL
**U**: Unplanned downtime · Uptime
**V**: Velero · VIP · VRRP
**W**: Warm site · Warm Standby · Witness · Worker node · WORM · WRT
**Numbers**: 3-2-1 rule · 3-2-1-1-0 rule · "nines" (99.9 %, 99.99 %...)

### Diagrams in this folder

| File | Shows |
|---|---|
| [diagrams/01-rpo-rto-timeline.svg](diagrams/01-rpo-rto-timeline.svg) | RPO, RTO, WRT, MTD on a timeline |
| [diagrams/02-ha-dr-backup.svg](diagrams/02-ha-dr-backup.svg) | HA vs DR vs Backup |
| [diagrams/03-sync-async-replication.svg](diagrams/03-sync-async-replication.svg) | Sync vs async vs semi-sync replication |
| [diagrams/04-backup-types.svg](diagrams/04-backup-types.svg) | Full vs incremental vs differential |
| [diagrams/05-dr-strategies.svg](diagrams/05-dr-strategies.svg) | The four DR strategies |
| [diagrams/06-split-brain.svg](diagrams/06-split-brain.svg) | Split-brain and its solutions |
| [diagrams/07-failover-failback.svg](diagrams/07-failover-failback.svg) | Failover, rebuild, failback |
| [diagrams/08-mtbf-mttr.svg](diagrams/08-mtbf-mttr.svg) | MTBF, MTTR and the availability formula |
| [diagrams/09-3-2-1-rule.svg](diagrams/09-3-2-1-rule.svg) | The 3-2-1-1-0 backup rule |
| [diagrams/10-replication-is-not-backup.svg](diagrams/10-replication-is-not-backup.svg) | Why replication is not a backup (PITR) |
| [diagrams/11-rto-breakdown.svg](diagrams/11-rto-breakdown.svg) | What is inside the RTO |
| [diagrams/12-hagate-normal-vs-disaster.svg](diagrams/12-hagate-normal-vs-disaster.svg) | HAGate in normal mode and in disaster mode |

---

## 25. Free notes

> 📝
>
>
>
>
>
>
