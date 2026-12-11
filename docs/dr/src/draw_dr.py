"""Draw the Disaster Recovery diagrams of the README in a hand-drawn (Excalidraw) style.

Writes docs/dr/*.png (rendered with headless Firefox). Uses only the standard library;
the random strokes use a fixed seed, so the output is always the same.

Run from the repository root:
    python3 docs/dr/src/draw_dr.py
"""

from __future__ import annotations

import base64
import math
import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
SCALE = 1.25  # PNG resolution multiplier

INK = "#1e1e1e"
RED = "#e03131"
DARK_RED = "#c92a2a"
BLUE_INK = "#1971c2"
GREY = "#868e96"
# light fills, as in Excalidraw
BLUE, GREEN, ORANGE = "#a5d8ff", "#b2f2bb", "#ffd8a8"
VIOLET, YELLOW, PINK, TEAL = "#d0bfff", "#ffec99", "#ffc9c9", "#96f2d7"
GREY_FILL = "#e9ecef"

rng = random.Random(7)
parts: list[str] = []
clip_id = 0


# ------------------------------------------------------------------ primitives
def j(amount: float = 1.6) -> float:
    return rng.uniform(-amount, amount)


def stroke_attrs(color=INK, width=2.2, dash=None) -> str:
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'fill="none" stroke="{color}" stroke-width="{width}" '
        f'stroke-linecap="round" stroke-linejoin="round"{extra}'
    )


def line_d(x1, y1, x2, y2, rough=1.6) -> str:
    """One hand-drawn pass: a cubic with jittered ends and a slight bow."""
    length = math.hypot(x2 - x1, y2 - y1) or 1
    bow = min(length * 0.012, 2.4)
    nx, ny = -(y2 - y1) / length, (x2 - x1) / length
    sx, sy = x1 + j(rough), y1 + j(rough)
    ex, ey = x2 + j(rough), y2 + j(rough)
    b1, b2 = rng.uniform(-bow, bow), rng.uniform(-bow, bow)
    c1 = (sx + (ex - sx) / 3 + nx * b1, sy + (ey - sy) / 3 + ny * b1)
    c2 = (sx + 2 * (ex - sx) / 3 + nx * b2, sy + 2 * (ey - sy) / 3 + ny * b2)
    return f"M{sx:.1f},{sy:.1f} C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {ex:.1f},{ey:.1f}"


def line(x1, y1, x2, y2, color=INK, width=2.2, passes=2, dash=None) -> None:
    d = " ".join(line_d(x1, y1, x2, y2) for _ in range(passes))
    parts.append(f'<path d="{d}" {stroke_attrs(color, width, dash)}/>')


def hachure(clip_shape, x, y, w, h, color, gap=8, width=1.8) -> None:
    """Diagonal hand-drawn fill lines, clipped to an exact shape."""
    global clip_id
    clip_id += 1
    cid = f"c{clip_id}"
    parts.append(f'<clipPath id="{cid}">{clip_shape}</clipPath>')
    d = []
    t = -h
    while t < w + h:
        d.append(line_d(x + t, y + h + 4, x + t + h * 0.85, y - 4, rough=1.2))
        t += gap
    parts.append(
        f'<g clip-path="url(#{cid})"><path d="{" ".join(d)}" '
        f'{stroke_attrs(color, width)}/></g>'
    )


def rect(x, y, w, h, color=INK, width=2.2, fill=None, dash=None, gap=8) -> None:
    if fill:
        hachure(f'<rect x="{x}" y="{y}" width="{w}" height="{h}"/>', x, y, w, h, fill, gap)
    o = 3  # overshoot, as a quick pen stroke does
    for ax, ay, bx, by in (
        (x - o, y, x + w + o, y),
        (x + w, y - o, x + w, y + h + o),
        (x + w + o, y + h, x - o, y + h),
        (x, y + h + o, x, y - o),
    ):
        line(ax, ay, bx, by, color, width, dash=dash)


def ellipse_d(cx, cy, rx, ry, start=0.0, end=2 * math.pi, steps=28) -> str:
    pts = []
    for i in range(steps + 1):
        a = start + (end - start) * i / steps
        pts.append((cx + (rx + j(1.0)) * math.cos(a), cy + (ry + j(0.6)) * math.sin(a)))
    d = f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"
    for i in range(1, len(pts)):  # Catmull-Rom to cubic
        p0, p1 = pts[max(i - 2, 0)], pts[i - 1]
        p2, p3 = pts[i], pts[min(i + 1, len(pts) - 1)]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d += f" C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}"
    return d


def ellipse(cx, cy, rx, ry, color=INK, width=2.2, start=0.0, end=2 * math.pi) -> None:
    overshoot = 0.25 if end - start >= 2 * math.pi else 0
    d = " ".join(ellipse_d(cx, cy, rx, ry, start + j(0.15), end + overshoot) for _ in range(2))
    parts.append(f'<path d="{d}" {stroke_attrs(color, width)}/>')


def dot(cx, cy, r, fill) -> None:
    parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}"/>')
    ellipse(cx, cy, r, r)


def cylinder(cx, top, w, h, fill, label=None) -> None:
    """A database. The label, if any, is written above it."""
    rx, ry = w / 2, w * 0.14
    body = (
        f'<path d="M{cx - rx},{top} A{rx},{ry} 0 0 0 {cx + rx},{top} L{cx + rx},{top + h} '
        f'A{rx},{ry} 0 0 1 {cx - rx},{top + h} Z"/>'
        f'<ellipse cx="{cx}" cy="{top}" rx="{rx}" ry="{ry}"/>'
    )
    hachure(body, cx - rx, top - ry, w, h + 2 * ry, fill, gap=7, width=2)
    ellipse(cx, top, rx, ry)
    ellipse(cx, top + h * 0.5, rx, ry, start=0, end=math.pi, width=1.6)
    ellipse(cx, top + h, rx, ry, start=0, end=math.pi)
    line(cx - rx, top, cx - rx, top + h)
    line(cx + rx, top, cx + rx, top + h)
    if label:
        text(cx, top - ry - 14, label, size=26, anchor="middle", weight="bold")


def arrow(x1, y1, x2, y2, color=INK, width=2.4, dash=None, label=None, label_dy=-12,
          label_color=INK, label_size=20, both=False) -> None:
    line(x1, y1, x2, y2, color, width, dash=dash)
    angle = math.atan2(y2 - y1, x2 - x1)
    heads = [(x2, y2, angle)] + ([(x1, y1, angle + math.pi)] if both else [])
    for hx, hy, a0 in heads:
        for side in (-1, 1):
            a = a0 + math.pi - side * math.radians(26)
            line(hx, hy, hx + 17 * math.cos(a), hy + 17 * math.sin(a), color, width, passes=1)
    if label:
        text((x1 + x2) / 2, (y1 + y2) / 2 + label_dy, label, size=label_size,
             anchor="middle", color=label_color)


def text(x, y, content, size=22, anchor="start", color=INK, weight="normal") -> None:
    lines = content.split("\n")
    spans = "".join(
        f'<tspan x="{x}" dy="{0 if i == 0 else size * 1.2:.1f}">{escape(t)}</tspan>'
        for i, t in enumerate(lines)
    )
    parts.append(
        f'<text x="{x}" y="{y}" font-family="Virgil" font-size="{size}" fill="{color}" '
        f'text-anchor="{anchor}" font-weight="{weight}">{spans}</text>'
    )


def box(x, y, w, h, fill, title, sub=None, title_size=25, sub_size=19, dash=None) -> None:
    """A filled box with a centred title and an optional smaller line under it."""
    rect(x, y, w, h, fill=fill, dash=dash)
    n_sub = len(sub.split("\n")) if sub else 0
    block = title_size + n_sub * sub_size * 1.2 + (8 if sub else 0)
    ty = y + (h - block) / 2 + title_size * 0.8
    text(x + w / 2, ty, title, size=title_size, anchor="middle", weight="bold")
    if sub:
        text(x + w / 2, ty + title_size * 0.5 + sub_size + 4, sub, size=sub_size,
             anchor="middle", color="#343a40")


def tunnel(x, y, w, h, below=False) -> None:
    """The IPsec tunnel: a dashed violet pipe."""
    rect(x, y, w, h, color="#7048e8", fill="#e5dbff", dash="10 8", gap=12)
    text(x + w / 2, y + h + 30 if below else y - 12, "IPsec tunnel", size=21, anchor="middle", color="#7048e8",
         weight="bold")


def title(W, content, sub=None) -> None:
    text(W / 2, 52, content, size=36, anchor="middle", weight="bold")
    if sub:
        text(W / 2, 88, sub, size=21, anchor="middle", color=GREY)


# ------------------------------------------------------------------ diagrams
def rpo_rto() -> tuple[int, int]:
    W, H = 1600, 640
    title(W, "RPO and RTO: the two numbers of Disaster Recovery")
    y = 200
    arrow(100, y, 1500, y, width=2.6)
    text(1500, y + 40, "time", size=22, anchor="end", color=GREY)
    for x, fill, lab, col in (
        (380, "#2f9e44", "last data copied to B", INK),
        (800, RED, "DISASTER: Site A is lost", RED),
        (1240, BLUE_INK, "Site B serves users again", INK),
    ):
        dot(x, y, 12, fill)
        text(x, y - 34, lab, size=23, anchor="middle", color=col, weight="bold")
    # brackets
    for x1, x2, col, lab in (
        (380, 800, RED, "RPO = the data we lose"),
        (800, 1240, BLUE_INK, "RTO = the time the site is down"),
    ):
        line(x1, y + 40, x1, y + 58, col, 2.4)
        line(x2, y + 40, x2, y + 58, col, 2.4)
        line(x1, y + 58, x2, y + 58, col, 2.4)
        text((x1 + x2) / 2, y + 96, lab, size=25, anchor="middle", color=col, weight="bold")
    # lower panels
    rect(80, 360, 620, 240, color=RED, dash="8 7")
    text(390, 402, "RPO: how much data can we lose?", size=25, anchor="middle",
         color=RED, weight="bold")
    text(110, 455, "with replication: a few seconds\nwith backups only: up to 1 hour\n"
                   "our objective: RPO of 1 minute or less", size=24)
    rect(760, 360, 760, 240, color=BLUE_INK, dash="8 7")
    text(1140, 402, "RTO: how long is the site down?", size=25, anchor="middle",
         color=BLUE_INK, weight="bold")
    steps = [("detect", "alert, 30 s", ORANGE), ("decide", "a human", YELLOW),
             ("promote B", "failover.yml", VIOLET), ("switch DNS", "to Site B", GREEN)]
    for i, (t, s, f) in enumerate(steps):
        x = 785 + i * 182
        box(x, 435, 150, 90, f, t, s, title_size=21, sub_size=17)
        if i < 3:
            arrow(x + 152, 480, x + 180, 480, width=2)
    text(1140, 570, "our objective: RTO of 15 minutes or less", size=22, anchor="middle")
    return W, H


def replication() -> tuple[int, int]:
    W, H = 1600, 720
    title(W, "MySQL replication: Site B keeps a live copy",
          "every change on A is sent to B a moment later")
    rect(60, 130, 560, 500, fill="#e7f5ff", gap=14)
    text(85, 168, "Site A: primary", size=26, weight="bold", color=BLUE_INK)
    rect(980, 130, 560, 500, fill="#f3f0ff", gap=14)
    text(1005, 168, "Site B: replica", size=26, weight="bold", color="#7048e8")
    tunnel(650, 330, 300, 100)

    box(110, 200, 240, 80, GREEN, "website (k3s)", "users add employees", title_size=22)
    arrow(230, 282, 230, 345)
    text(245, 322, "writes", size=19)
    cylinder(230, 375, 170, 110, BLUE)
    text(230, 540, "MySQL primary\n10.0.2.8", size=21, anchor="middle", weight="bold")
    box(400, 330, 190, 100, YELLOW, "binlog", "each change has\nan ID (GTID)", title_size=22,
        sub_size=17)
    arrow(318, 420, 398, 400)

    arrow(592, 380, 1012, 380, width=2.8)
    text(800, 470, "B pulls the changes\nTCP 3306, user repl", size=20, anchor="middle",
         color="#7048e8")

    box(1015, 335, 150, 90, ORANGE, "IO thread", "receives", title_size=21, sub_size=17)
    arrow(1167, 380, 1197, 380, width=2)
    box(1200, 335, 150, 90, YELLOW, "relay log", "waiting list", title_size=21, sub_size=17)
    arrow(1352, 380, 1382, 380, width=2)
    box(1385, 335, 135, 90, ORANGE, "SQL thread", "applies", title_size=21, sub_size=17)
    arrow(1450, 428, 1340, 470)
    cylinder(1270, 485, 150, 65, VIOLET)
    text(1270, 610, "MySQL replica 10.15.15.8", size=20, anchor="middle", weight="bold")
    text(1030, 220, "super_read_only = ON", size=22, color=RED, weight="bold")
    text(1030, 252, "users can NOT write on B", size=20, color=RED)
    text(1030, 280, "(no split-brain)", size=20, color=RED)

    text(800, 685, "Asynchronous: A does not wait for B, so the last seconds can be lost "
                   "(RPO of a few seconds)", size=22, anchor="middle")
    return W, H


def backup() -> tuple[int, int]:
    W, H = 1600, 700
    title(W, "Backups: copies we can go back to", "every hour, copied to the other site")
    rect(50, 130, 870, 250, fill="#e7f5ff", gap=14)
    text(70, 165, "Site A", size=26, weight="bold", color=BLUE_INK)
    rect(1060, 130, 490, 510, fill="#f3f0ff", gap=14)
    text(1080, 165, "Site B", size=26, weight="bold", color="#7048e8")

    cylinder(160, 225, 140, 90, BLUE)
    text(160, 365, "MySQL A", size=21, anchor="middle", weight="bold")
    arrow(235, 270, 285, 270)
    box(290, 215, 270, 110, ORANGE, "mysqldump + gzip", "every hour (cron)\n"
        "--single-transaction", title_size=22, sub_size=17)
    arrow(562, 270, 612, 270)
    box(615, 215, 290, 110, YELLOW, "/var/backups/mysql", "one .sql.gz per hour\n"
        "kept 7 days", title_size=21, sub_size=17)

    tunnel(945, 240, 90, 60, below=True)
    arrow(907, 270, 1093, 270, width=2.8)
    text(990, 360, "rsync over SSH\n(ed25519 key)", size=17, anchor="middle", color="#7048e8")

    box(1095, 215, 420, 110, YELLOW, "/var/backups/from-site-a", "the same files, on B",
        title_size=21, sub_size=17)
    arrow(1305, 327, 1305, 410)
    box(1095, 415, 420, 130, TEAL, "restore test", "load the newest file into a\n"
        "separate DB, count the rows", title_size=22, sub_size=17)
    text(1305, 590, "a backup is only good\nif it can be restored", size=20, anchor="middle",
         color=GREY)

    rect(50, 440, 900, 200, color=RED, fill="#fff5f5", gap=14, dash="8 7")
    text(500, 485, "Why backups, if we already have replication?", size=25,
         anchor="middle", color=RED, weight="bold")
    text(80, 535, "A mistake (DROP TABLE) on A is copied to B one second later.\n"
                  "Replication protects from a lost SITE, not from a lost TABLE.\n"
                  "A backup lets us go back to BEFORE the mistake.", size=22)
    return W, H


def failover() -> tuple[int, int]:
    W, H = 1600, 690
    title(W, "Failover: Site A is lost, Site B takes over",
          "decided by a human, done by Ansible")
    bw, bh = 420, 160
    xs = [80, 590, 1100]
    r1, r2 = 140, 410
    steps = [
        (xs[0], r1, PINK, "T0", "Site A is lost", "all Site A VMs\npowered off"),
        (xs[1], r1, ORANGE, "T1", "Alert SiteDown", "Prometheus on B\nfires after 30 s"),
        (xs[2], r1, YELLOW, "T2", "A human decides", "A is dead\nand stays off"),
        (xs[2], r2, VIOLET, "T3", "Promote B: failover.yml",
         "checks A is dead,\nstops replication, unlocks B"),
        (xs[1], r2, GREEN, "T4", "Switch the DNS", "OPNsense B:\nwww -> 192.168.1.50"),
        (xs[0], r2, TEAL, "T5", "Users on Site B", "they can read\nand write again"),
    ]
    for i, (x, y, f, t, ti, sub) in enumerate(steps, 1):
        box(x, y, bw, bh, f, ti, sub, title_size=25, sub_size=19)
        text(x + 14, y + 32, f"{i}", size=26, weight="bold", color=GREY)
        text(x + bw - 14, y + 32, t, size=24, anchor="end", weight="bold", color=RED)
    arrow(xs[0] + bw + 4, r1 + bh / 2, xs[1] - 4, r1 + bh / 2)
    arrow(xs[1] + bw + 4, r1 + bh / 2, xs[2] - 4, r1 + bh / 2)
    arrow(xs[2] + bw / 2, r1 + bh + 4, xs[2] + bw / 2, r2 - 4)
    arrow(xs[2] - 4, r2 + bh / 2, xs[1] + bw + 4, r2 + bh / 2)
    arrow(xs[1] - 4, r2 + bh / 2, xs[0] + bw + 4, r2 + bh / 2)
    text(500, 640, "RTO = T5 - T0", size=26, anchor="middle", weight="bold", color=BLUE_INK)
    text(1100, 640, "RPO = T0 - last heartbeat received by B", size=26, anchor="middle",
         weight="bold", color=RED)
    return W, H


def failback() -> tuple[int, int]:
    W, H = 1600, 700
    title(W, "Failback: bring production back to Site A",
          "A's data is old, so A must copy from B first")
    panels = [
        ("1. A catches up", "A", "replica, locked", BLUE, "B", "primary", VIOLET, "left",
         "A copies everything\nwritten during the disaster"),
        ("2. Switch roles", "A", "promoted", BLUE, "B", "locked", VIOLET, None,
         "lock B first, wait for lag 0,\nthen promote A (seconds)"),
        ("3. Back to normal", "A", "primary", BLUE, "B", "replica, locked", VIOLET, "right",
         "B copies from A again\nDNS back to 192.168.1.11"),
    ]
    pw, ph, py = 460, 470, 130
    for i, (t, a, a_state, a_fill, b, b_state, b_fill, flow, note) in enumerate(panels):
        px = 60 + i * 510
        rect(px, py, pw, ph, fill=GREY_FILL, gap=16)
        text(px + pw / 2, py + 45, t, size=27, anchor="middle", weight="bold")
        ax, bx = px + 115, px + 345
        cylinder(ax, 255, 130, 90, a_fill, f"Site {a}")
        cylinder(bx, 255, 130, 90, b_fill, f"Site {b}")
        for cx, state in ((ax, a_state), (bx, b_state)):
            col = RED if "locked" in state else ("#2f9e44" if state in ("primary", "promoted")
                                                 else INK)
            text(cx, 410, state, size=21, anchor="middle", color=col, weight="bold")
        if flow == "left":
            arrow(bx - 72, 300, ax + 72, 300, width=2.6, label="copy", label_dy=-14)
        elif flow == "right":
            arrow(ax + 72, 300, bx - 72, 300, width=2.6, label="copy", label_dy=-14)
        else:
            text(px + pw / 2, 290, "no copy", size=16, anchor="middle", color=GREY)
        text(px + pw / 2, 490, note, size=20, anchor="middle")
        if i < 2:
            arrow(px + pw + 6, py + ph / 2, px + 504, py + ph / 2, width=2.6)
    text(800, 655, "Never start Site A as primary first: it would miss the data written on B.",
         size=23, anchor="middle", color=RED, weight="bold")
    return W, H


DIAGRAMS = {
    "rpo-rto": rpo_rto,
    "replication": replication,
    "backup": backup,
    "failover": failover,
    "failback": failback,
}


# ------------------------------------------------------------------ output
def build_svg(draw) -> tuple[str, int, int]:
    global parts, rng, clip_id
    parts, rng, clip_id = [], random.Random(7), 0
    W, H = draw()
    font = base64.b64encode((HERE / "fonts" / "Virgil.woff2").read_bytes()).decode()
    style = (
        "<style>@font-face{font-family:'Virgil';"
        f"src:url(data:font/woff2;base64,{font}) format('woff2');}}</style>"
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * SCALE:.0f}" '
        f'height="{H * SCALE:.0f}" viewBox="0 0 {W} {H}">{style}'
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>{"".join(parts)}</svg>'
    )
    return svg, W, H


def render_png(svg: str, name: str, W: int, H: int) -> None:
    firefox = shutil.which("firefox")
    if not firefox:
        raise SystemExit("firefox not found")
    # Firefox from a snap cannot read /tmp or hidden folders: work under the home directory.
    work = Path(tempfile.mkdtemp(prefix="dr-render-", dir=Path.home()))
    try:
        (work / "d.svg").write_text(svg, encoding="utf-8")
        subprocess.run(
            [firefox, "--headless", "--screenshot", str(work / "d.png"),
             f"--window-size={W * SCALE:.0f},{H * SCALE:.0f}", f"file://{work / 'd.svg'}"],
            check=True, capture_output=True, timeout=120,
        )
        shutil.copy(work / "d.png", OUT / f"{name}.png")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    for name, draw in DIAGRAMS.items():
        svg, W, H = build_svg(draw)
        render_png(svg, name, W, H)
        print(f"wrote docs/dr/{name}.png")


if __name__ == "__main__":
    main()
