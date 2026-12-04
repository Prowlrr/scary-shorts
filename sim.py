#!/usr/bin/env python3
"""PHYSICS SIMULATION Shorts ("satisfying" format): ball-escape rings and marble races.

Every bounce plays a musical note, balls leave glowing trails, and a counter or leaderboard
keeps viewers watching to the end. No narration needed, but an optional short spoken hook is supported.

story.json
{
  "style": "sim",
  "variant": "escape" | "race" | "grow",
  "title", "description",
  "hook": "Every time a ball escapes, 2 more spawn",   # big text, top of screen for the whole video
  "seconds": 40,                                       # 20-58
  "seed": 7,
  "palette": "neon" | "sunset" | "ice" | "candy" | "mono",
  "scale": "pentatonic" | "minor" | "major" | "lydian",
  "voice_hook": "Can a single ball escape?",           # optional spoken line at the start (Kokoro)
  # escape options
  "rings": 1-4, "gap_deg": 30-70, "spin": 0.4-1.6, "spawn": 2, "max_balls": 400, "start_balls": 1,
  # race options
  "racers": ["Japan", "Brazil", ...] (4-10 names, or emoji-free short labels),
  "rounds": "elimination" | "first"   # elimination: last to finish is out each heat
}
"""
import json, math, os, random, subprocess, sys, tempfile
import numpy as np
import pymunk
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "fonts")
SR = 48000

PALETTES = {
    "neon": [(255, 64, 129), (0, 229, 255), (118, 255, 3), (255, 214, 0), (213, 0, 249), (255, 109, 0)],
    "sunset": [(255, 94, 77), (255, 166, 0), (255, 206, 84), (237, 85, 101), (172, 146, 236), (79, 193, 233)],
    "ice": [(129, 212, 250), (179, 229, 252), (128, 222, 234), (178, 235, 242), (255, 255, 255), (144, 202, 249)],
    "candy": [(255, 138, 216), (255, 214, 102), (130, 229, 180), (140, 180, 255), (255, 160, 122), (205, 160, 255)],
    "mono": [(255, 255, 255), (230, 230, 230), (200, 200, 200), (255, 80, 80)],
}
BG = {"neon": (8, 6, 18), "sunset": (24, 10, 28), "ice": (6, 14, 26), "candy": (22, 14, 32), "mono": (8, 8, 8)}
SCALES = {"pentatonic": [0, 2, 4, 7, 9], "minor": [0, 2, 3, 5, 7, 8, 10], "major": [0, 2, 4, 5, 7, 9, 11], "lydian": [0, 2, 4, 6, 7, 9, 11]}


def font(size, bold=True):
    try:
        f = ImageFont.truetype(os.path.join(FONTS, "Montserrat[wght].ttf"), size)
        f.set_variation_by_axes([800 if bold else 500])
        return f
    except Exception:
        return ImageFont.truetype(os.path.join(FONTS, "Anton-Regular.ttf"), size)


def note(freq, dur=0.35, vol=0.25, kind="pluck"):
    t = np.arange(int(SR * dur)) / SR
    if kind == "pluck":
        x = (np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(2 * np.pi * 2 * freq * t) + 0.12 * np.sin(2 * np.pi * 3 * freq * t)) * np.exp(-t * 9)
    else:  # bell
        x = (np.sin(2 * np.pi * freq * t) + 0.5 * np.sin(2 * np.pi * 2.76 * freq * t) * np.exp(-t * 6)) * np.exp(-t * 4)
    x[: int(SR * 0.004)] *= np.linspace(0, 1, int(SR * 0.004))
    return (x * vol).astype(np.float32)


class Notes:
    def __init__(self, scale, base=261.63):
        self.steps = SCALES.get(scale, SCALES["pentatonic"]); self.base = base; self.i = 0; self.cache = {}

    def next(self):
        k = self.i % (len(self.steps) * 3)
        octv, deg = divmod(k, len(self.steps))
        self.i += 1
        f = self.base * 2 ** ((self.steps[deg] + 12 * octv) / 12)
        if f not in self.cache:
            self.cache[f] = note(f)
        return self.cache[f]


# ------------------------------------------------------------------ ESCAPE
def run_escape(cfg, frame_cb, add_sound):
    rnd = random.Random(cfg.get("seed", 1))
    space = pymunk.Space(); space.gravity = (0, cfg.get('gravity', 650))
    cx, cy = W / 2, H * 0.53
    nr = int(cfg.get("rings", 1)); gap = math.radians(cfg.get("gap_deg", 45)); spin = cfg.get("spin", 0.9)
    radii = [430 - k * 85 for k in range(nr)]
    rings = []
    for k, R in enumerate(radii):
        body = pymunk.Body(body_type=pymunk.Body.KINEMATIC); body.position = (cx, cy)
        body.angular_velocity = spin * (1 if k % 2 == 0 else -1.25)
        segs = []
        n = 72
        for j in range(n):
            a0 = j / n * 2 * math.pi; a1 = (j + 1) / n * 2 * math.pi
            if a0 < gap:
                continue
            s = pymunk.Segment(body, (R * math.cos(a0), R * math.sin(a0)), (R * math.cos(a1), R * math.sin(a1)), 7)
            s.elasticity = 1.02; s.friction = 0.0; s.collision_type = 2
            segs.append(s)
        space.add(body, *segs)
        rings.append({"body": body, "R": R, "alive": True})
    pal = PALETTES[cfg.get("palette", "neon")]
    balls = []
    stats = {"escaped": 0, "max": cfg.get("max_balls", 400)}

    def spawn(n):
        for _ in range(n):
            if len(balls) >= stats["max"]:
                return
            b = pymunk.Body(1, pymunk.moment_for_circle(1, 0, 16)); b.position = (cx + rnd.uniform(-20, 20), cy + rnd.uniform(-20, 20))
            ang = rnd.uniform(0, 2 * math.pi); sp = rnd.uniform(650, 900); b.velocity = (sp * math.cos(ang), sp * math.sin(ang))
            c = pymunk.Circle(b, 16); c.elasticity = 1.0; c.friction = 0; c.collision_type = 1
            space.add(b, c); balls.append({"b": b, "c": c, "col": rnd.choice(pal), "trail": []})

    spawn(int(cfg.get("start_balls", 1)))
    notes = Notes(cfg.get("scale", "pentatonic"))
    t_now = [0.0]
    last_hit = {}

    def hit(arb, sp, data):
        bid = id(arb.shapes[0].body)
        if t_now[0] - last_hit.get(bid, -1) > 0.06 and len(last_hit) < 10000:
            last_hit[bid] = t_now[0]
            if len(balls) < 60 or random.random() < 60 / len(balls):
                add_sound(t_now[0], notes.next())
        return True

    space.on_collision(1, 2, begin=hit)
    total = cfg.get("seconds", 40)
    sub = 4
    for f in range(int(total * FPS)):
        for _ in range(sub):
            space.step(1 / (FPS * sub))
        t_now[0] = f / FPS
        for r in rings:  # outer ring opens when all balls are outside? (simple: rings fixed)
            pass
        for bl in list(balls):
            p = bl["b"].position
            d = math.hypot(p.x - cx, p.y - cy)
            bl["trail"].append((p.x, p.y)); bl["trail"] = bl["trail"][-8:]
            if d > radii[0] + 60 or p.y > H + 50:
                space.remove(bl["b"], bl["c"]); balls.remove(bl)
                stats["escaped"] += 1
                add_sound(t_now[0], note(1046.5 * (1 + (stats["escaped"] % 5) * 0.122), 0.5, 0.2, "bell"))
                spawn(int(cfg.get("spawn", 2)))
        frame_cb(f, {"kind": "escape", "balls": balls, "rings": rings, "radii": radii, "gap": gap, "cx": cx, "cy": cy, "stats": stats, "t": t_now[0]})


# ------------------------------------------------------------------ GROW (one ball grows with every bounce until it fills the ring)
def run_grow(cfg, frame_cb, add_sound):
    rnd = random.Random(cfg.get("seed", 1))
    space = pymunk.Space(); space.gravity = (0, cfg.get("gravity", 1100))
    cx, cy, R = W / 2, H * 0.53, 440
    body = pymunk.Body(body_type=pymunk.Body.STATIC); body.position = (cx, cy)
    n = 96
    segs = []
    for j in range(n):
        a0 = j / n * 2 * math.pi; a1 = (j + 1) / n * 2 * math.pi
        sgm = pymunk.Segment(body, (R * math.cos(a0), R * math.sin(a0)), (R * math.cos(a1), R * math.sin(a1)), 6)
        sgm.elasticity = 1.0; sgm.collision_type = 2; segs.append(sgm)
    space.add(body, *segs)
    pal = PALETTES[cfg.get("palette", "sunset")]
    st = {"r": cfg.get("start_r", 14.0), "bounces": 0, "grow": cfg.get("grow_px", 3.2)}
    b = pymunk.Body(1, pymunk.moment_for_circle(1, 0, st["r"])); b.position = (cx + rnd.uniform(-60, 60), cy - 150)
    b.velocity = (rnd.uniform(-300, 300), 0)
    holder = {"c": None}

    def make_circle(r):
        if holder["c"] is not None:
            space.remove(holder["c"])
        c = pymunk.Circle(b, r); c.elasticity = 1.0; c.friction = 0; c.collision_type = 1
        space.add(c); holder["c"] = c

    space.add(b); make_circle(st["r"])
    notes = Notes(cfg.get("scale", "lydian"), 196.0)
    t_now = [0.0]; pending = [False]; last = [-1.0]

    def hit(arb, sp, data):
        if t_now[0] - last[0] > 0.05:
            last[0] = t_now[0]; pending[0] = True; add_sound(t_now[0], notes.next())
        return True

    space.on_collision(1, 2, begin=hit)
    total = cfg.get("seconds", 40)
    trail = []
    done_at = None
    for f in range(int(total * FPS)):
        for _ in range(4):
            space.step(1 / (FPS * 4))
        t_now[0] = f / FPS
        if pending[0] and done_at is None:
            pending[0] = False; st["bounces"] += 1; st["r"] = min(R - 8, st["r"] + st["grow"])
            v = b.velocity; make_circle(st["r"])
            sp = max(v.length, 900); b.velocity = v.normalized() * sp * 1.01
        p = b.position
        d = math.hypot(p.x - cx, p.y - cy)
        if d + st["r"] > R - 6:  # keep inside after growth
            nx, ny = (p.x - cx) / max(d, 1e-6), (p.y - cy) / max(d, 1e-6)
            b.position = (cx + nx * (R - 6 - st["r"]), cy + ny * (R - 6 - st["r"]))
        trail.append((b.position.x, b.position.y, st["r"])); trail[:] = trail[-6:]
        if st["r"] >= R - 20 and done_at is None:
            done_at = t_now[0]; add_sound(t_now[0], note(523.25, 1.2, 0.35, "bell")); add_sound(t_now[0] + 0.15, note(784, 1.2, 0.3, "bell"))
        frame_cb(f, {"kind": "grow", "cx": cx, "cy": cy, "R": R, "r": st["r"], "trail": list(trail), "bounces": st["bounces"],
                     "pal": pal, "done": done_at, "t": t_now[0]})
        if done_at is not None and t_now[0] - done_at > 2.0:
            break


# ------------------------------------------------------------------ RACE (marble plinko race with elimination)
def run_race(cfg, frame_cb, add_sound):
    rnd = random.Random(cfg.get("seed", 1))
    names = cfg.get("racers", ["Red", "Blue", "Green", "Yellow", "Purple", "Orange"])[:10]
    pal = PALETTES[cfg.get("palette", "candy")]
    notes = Notes(cfg.get("scale", "major"), 329.63)
    total = cfg.get("seconds", 45)
    alive = list(range(len(names)))
    order_out = []
    t_now = [0.0]
    f_global = [0]
    heat = 0
    while len(alive) > 1 and t_now[0] < total - 2:
        heat += 1
        space = pymunk.Space(); space.gravity = (0, 1400)
        static = space.static_body
        walls = [pymunk.Segment(static, (60, 0), (60, H), 6), pymunk.Segment(static, (W - 60, 0), (W - 60, H), 6)]
        for wseg in walls:
            wseg.elasticity = 0.6
        space.add(*walls)
        pegs = []
        rows = 11
        for r in range(rows):
            y = 430 + r * 110
            off = 0 if r % 2 == 0 else 55
            for x in range(110 + off, W - 100, 110):
                if rnd.random() < 0.82:
                    s = pymunk.Circle(static, 11, (x, y)); s.elasticity = 0.55; s.collision_type = 2
                    pegs.append((x, y)); space.add(s)
        spinners = []
        for k in range(2):
            b = pymunk.Body(body_type=pymunk.Body.KINEMATIC); b.position = (W * (0.3 + 0.4 * k), 760 + k * 520)
            b.angular_velocity = (2.2 if k == 0 else -2.6)
            seg = pymunk.Segment(b, (-150, 0), (150, 0), 9); seg.elasticity = 0.8; seg.collision_type = 2
            space.add(b, seg); spinners.append((b, seg))
        marbles = []
        for idx in alive:
            b = pymunk.Body(1, pymunk.moment_for_circle(1, 0, 26)); b.position = (rnd.uniform(200, W - 200), rnd.uniform(160, 300))
            c = pymunk.Circle(b, 26); c.elasticity = 0.5; c.friction = 0.3; c.collision_type = 1
            space.add(b, c); marbles.append({"idx": idx, "b": b, "c": c, "done": None, "trail": []})
        last_hit = {}

        def hit(arb, sp, data):
            bid = id(arb.shapes[0].body)
            if t_now[0] - last_hit.get(bid, -1) > 0.09:
                last_hit[bid] = t_now[0]; add_sound(t_now[0], notes.next())
            return True

        space.on_collision(1, 2, begin=hit)
        finished = []
        heat_start = t_now[0]
        while True:
            for _ in range(4):
                space.step(1 / (FPS * 4))
            t_now[0] = f_global[0] / FPS
            for m in marbles:
                p = m["b"].position
                m["trail"].append((p.x, p.y)); m["trail"] = m["trail"][-10:]
                if m["done"] is None and p.y > H - 170:
                    m["done"] = t_now[0]; finished.append(m["idx"])
                    add_sound(t_now[0], note(880 if len(finished) == 1 else 660, 0.4, 0.22, "bell"))
                    space.remove(m["b"], m["c"])
            frame_cb(f_global[0], {"kind": "race", "marbles": marbles, "pegs": pegs, "spinners": spinners, "names": names,
                                    "pal": pal, "alive": alive, "out": order_out, "heat": heat, "finished": finished, "t": t_now[0]})
            f_global[0] += 1
            stuck = t_now[0] - heat_start > 14
            if len(finished) >= len(alive) - 1 or stuck or t_now[0] >= total:
                break
        loser = [i for i in alive if i not in finished]
        loser = loser[-1] if loser else finished[-1]
        order_out.append(loser); alive = [i for i in alive if i != loser]
        add_sound(t_now[0], note(196, 0.7, 0.3, "bell"))
        for _ in range(int(FPS * 1.2)):  # elimination card
            t_now[0] = f_global[0] / FPS
            frame_cb(f_global[0], {"kind": "race_out", "names": names, "pal": pal, "loser": loser, "alive": alive, "out": order_out, "t": t_now[0]})
            f_global[0] += 1
    for _ in range(int(FPS * 2.5)):
        t_now[0] = f_global[0] / FPS
        frame_cb(f_global[0], {"kind": "race_win", "names": names, "pal": pal, "winner": alive[0], "t": t_now[0]})
        f_global[0] += 1
    return f_global[0]


# ------------------------------------------------------------------ drawing
class Painter:
    def __init__(self, cfg):
        self.cfg = cfg
        self.bg = BG.get(cfg.get("palette", "neon"), (8, 8, 16))
        self.trail = np.zeros((H, W, 3), np.float32)
        self.hookf = font(70); self.bigf = font(150); self.midf = font(56); self.smallf = font(40, False)

    def hook_text(self, d, t):
        txt = self.cfg.get("hook", "")
        if not txt:
            return
        words, lines, cur = txt.split(), [], ""
        for w_ in words:
            if d.textlength((cur + " " + w_).strip(), font=self.hookf) > W - 140:
                lines.append(cur); cur = w_
            else:
                cur = (cur + " " + w_).strip()
        lines.append(cur)
        y = 150
        pop = min(1.0, t / 0.25)
        for l in lines:
            tw = d.textlength(l, font=self.hookf)
            d.text((W / 2 - tw / 2, y), l, font=self.hookf, fill=(255, 255, 255), stroke_width=7, stroke_fill=(0, 0, 0))
            y += 88

    def draw(self, st):
        img = Image.new("RGB", (W, H), self.bg)
        d = ImageDraw.Draw(img)
        k = st["kind"]
        if k == "escape":
            self.trail *= 0.82
            tl = Image.fromarray(np.clip(self.trail, 0, 255).astype(np.uint8))
            td = ImageDraw.Draw(tl)
            for bl in st["balls"]:
                p = bl["b"].position
                td.ellipse([p.x - 15, p.y - 15, p.x + 15, p.y + 15], fill=bl["col"])
            self.trail = np.asarray(tl, np.float32)
            glow = tl.filter(ImageFilter.GaussianBlur(14))
            img = Image.fromarray(np.clip(np.asarray(img, np.float32) + np.asarray(glow, np.float32) * 0.9 + np.asarray(tl, np.float32) * 0.5, 0, 255).astype(np.uint8))
            d = ImageDraw.Draw(img)
            for k2, r in enumerate(st["rings"]):
                R = st["radii"][k2]; ang = math.degrees(r["body"].angle)
                gapd = math.degrees(st["gap"])
                col = PALETTES[self.cfg.get("palette", "neon")][k2 % 6]
                d.arc([st["cx"] - R - 7, st["cy"] - R - 7, st["cx"] + R + 7, st["cy"] + R + 7], ang + gapd, ang + 360, fill=col, width=14)
            for bl in st["balls"]:
                p = bl["b"].position
                d.ellipse([p.x - 16, p.y - 16, p.x + 16, p.y + 16], fill=bl["col"], outline=(255, 255, 255), width=3)
            n = len(st["balls"]); e = st["stats"]["escaped"]
            lab = f"BALLS: {n}"
            d.text((W / 2 - d.textlength(lab, font=self.midf) / 2, H - 330), lab, font=self.midf, fill=(255, 255, 255), stroke_width=5, stroke_fill=(0, 0, 0))
            lab2 = f"ESCAPED: {e}"
            d.text((W / 2 - d.textlength(lab2, font=self.midf) / 2, H - 250), lab2, font=self.midf, fill=(255, 220, 90), stroke_width=5, stroke_fill=(0, 0, 0))
        elif k == "race":
            for (x, y) in st["pegs"]:
                d.ellipse([x - 11, y - 11, x + 11, y + 11], fill=(90, 90, 120))
            for b, seg in st["spinners"]:
                a = b.local_to_world(seg.a); c = b.local_to_world(seg.b)
                d.line([a, c], fill=(255, 255, 255), width=18)
            d.rectangle([60, H - 170, W - 60, H - 160], fill=(255, 220, 90))
            d.text((70, H - 150), "FINISH", font=self.smallf, fill=(255, 220, 90))
            for m in st["marbles"]:
                if m["done"] is not None:
                    continue
                col = st["pal"][m["idx"] % len(st["pal"])]
                for j, (x, y) in enumerate(m["trail"]):
                    rr = 6 + j * 1.5
                    d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=tuple(int(c * (0.25 + j / 14)) for c in col))
                p = m["b"].position
                d.ellipse([p.x - 26, p.y - 26, p.x + 26, p.y + 26], fill=col, outline=(255, 255, 255), width=4)
                nm = st["names"][m["idx"]][:10]
                d.text((p.x - d.textlength(nm, font=self.smallf) / 2, p.y - 78), nm, font=self.smallf, fill=(255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0))
            lab = f"HEAT {st['heat']}  ·  LAST ONE OUT"
            d.text((W / 2 - d.textlength(lab, font=self.smallf) / 2, 345), lab, font=self.smallf, fill=(255, 220, 90), stroke_width=4, stroke_fill=(0, 0, 0))
            y = H - 120
            outs = "OUT: " + ", ".join(st["names"][i] for i in st["out"][-4:])
            if st["out"]:
                d.text((70, y), outs, font=self.smallf, fill=(255, 110, 110), stroke_width=3, stroke_fill=(0, 0, 0))
        elif k == "race_out":
            nm = st["names"][st["loser"]]
            for txt, f_, y, col in (("ELIMINATED", self.midf, H * 0.42, (255, 90, 90)), (nm.upper(), self.bigf, H * 0.47, (255, 255, 255)),
                                    (f"{len(st['alive'])} LEFT", self.midf, H * 0.58, (255, 220, 90))):
                d.text((W / 2 - d.textlength(txt, font=f_) / 2, y), txt, font=f_, fill=col, stroke_width=6, stroke_fill=(0, 0, 0))
        elif k == "race_win":
            nm = st["names"][st["winner"]]
            col = st["pal"][st["winner"] % len(st["pal"])]
            d.ellipse([W / 2 - 160, H * 0.3 - 160, W / 2 + 160, H * 0.3 + 160], fill=col, outline=(255, 255, 255), width=8)
            for txt, f_, y, c in (("WINNER", self.midf, H * 0.45, (255, 220, 90)), (nm.upper(), self.bigf, H * 0.5, (255, 255, 255)),
                                  ("Who did you pick?", self.midf, H * 0.62, (220, 220, 220))):
                d.text((W / 2 - d.textlength(txt, font=f_) / 2, y), txt, font=f_, fill=c, stroke_width=6, stroke_fill=(0, 0, 0))
        if k == "grow":
            d.ellipse([st["cx"] - st["R"] - 6, st["cy"] - st["R"] - 6, st["cx"] + st["R"] + 6, st["cy"] + st["R"] + 6], outline=(255, 255, 255), width=12)
            pal = st["pal"]
            for j, (x, y, r) in enumerate(st["trail"][:-1]):
                col = pal[(st["bounces"] + j) % len(pal)]
                d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(int(c * (0.2 + 0.12 * j)) for c in col))
            x, y, r = st["trail"][-1]
            col = pal[st["bounces"] % len(pal)]
            d.ellipse([x - r, y - r, x + r, y + r], fill=col, outline=(255, 255, 255), width=5)
            pct = min(100, int(100 * (r / (st["R"] - 20)) ** 2))
            for txt, y0, c in ((f"BOUNCES: {st['bounces']}", H - 330, (255, 255, 255)), (f"FILLED: {pct}%", H - 250, (255, 220, 90))):
                d.text((W / 2 - d.textlength(txt, font=self.midf) / 2, y0), txt, font=self.midf, fill=c, stroke_width=5, stroke_fill=(0, 0, 0))
            if st["done"] is not None:
                txt = self.cfg.get("end_text", "IT FILLED THE CIRCLE!")
                d.text((W / 2 - d.textlength(txt, font=self.midf) / 2, H * 0.53 - 30), txt, font=self.midf, fill=(255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0))
        self.hook_text(d, st["t"])
        return img


def render(story, out, models=None, preview_dir=None):
    cfg = story
    total = cfg.get("seconds", 40)
    work = tempfile.mkdtemp(prefix="sim_")
    audio = np.zeros(int(SR * (total + 4)), np.float32)

    def add_sound(t, x):
        o = int(t * SR)
        if o < len(audio):
            seg = audio[o:o + len(x)]; seg += x[:len(seg)]

    painter = Painter(cfg)
    tmp = out[:-4] + ".part.mp4"
    vid = os.path.join(work, "v.mp4")
    pr = None
    previews = []
    if not preview_dir:
        pr = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", "8M", "-bufsize", "16M", "-pix_fmt", "yuv420p", vid],
                              stdin=subprocess.PIPE)
    else:
        os.makedirs(preview_dir, exist_ok=True)
    nframes = [0]

    def frame_cb(f, st):
        nframes[0] = f + 1
        if preview_dir:
            if f in {int(FPS * x) for x in (1, total * 0.35, total * 0.7, total - 1)} or st["kind"] in ("race_out", "race_win") and f % 40 == 0:
                p = os.path.join(preview_dir, f"f{f:05d}.png"); painter.draw(st).save(p); previews.append(p)
            elif st["kind"] in ("escape", "grow"):
                painter.draw(st) if f % 3 == 0 else None
            return
        pr.stdin.write(painter.draw(st).tobytes())

    if cfg.get("variant", "escape") == "race":
        run_race(cfg, frame_cb, add_sound)
    elif cfg.get("variant") == "grow":
        run_grow(cfg, frame_cb, add_sound)
    else:
        run_escape(cfg, frame_cb, add_sound)
    if preview_dir:
        return previews, nframes[0] / FPS
    pr.stdin.close(); pr.wait()
    dur = nframes[0] / FPS
    audio = audio[: int(SR * dur)]
    # optional spoken hook + soft pad
    t = np.arange(len(audio)) / SR
    pad = (np.sin(2 * np.pi * 130.8 * t) + np.sin(2 * np.pi * 196 * t) * 0.7 + np.sin(2 * np.pi * 261.6 * t) * 0.4) * 0.018 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.1 * t))
    audio = audio + pad.astype(np.float32)
    audio = np.tanh(audio * 1.2) * 0.8
    import soundfile as sf
    awav = os.path.join(work, "a.wav"); sf.write(awav, audio, SR)
    inputs = ["-i", vid, "-i", awav]
    filt = "[1:a]loudnorm=I=-14:TP=-1.5[a]"
    if cfg.get("voice_hook") and models:
        try:
            sys.path.insert(0, HERE)
            from kokoro_onnx import Kokoro
            k = Kokoro(os.path.join(models, "kokoro-v1.0.int8.onnx"), os.path.join(models, "voices-v1.0.bin"))
            v, vsr = k.create(cfg["voice_hook"], voice=cfg.get("voice_id", "am_echo"), speed=1.05, lang="en-us")
            vw = os.path.join(work, "v.wav"); sf.write(vw, np.asarray(v, np.float32), vsr)
            inputs += ["-i", vw]
            filt = "[2:a]aresample=48000,adelay=150|150,volume=1.6[vo];[1:a]volume=0.8[bg];[bg][vo]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5[a]"
        except Exception as e:
            print("voice hook skipped:", e)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", filt, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", tmp], check=True)
    os.replace(tmp, out)
    return out, dur


if __name__ == "__main__":
    a = sys.argv[1:]
    story = json.load(open(a[0]))
    print(render(story, a[1], os.path.join(HERE, "models")))
