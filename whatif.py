#!/usr/bin/env python3
""""What if" Shorts: fully animated 3D shots (whatif_scene.py, Blender/Cycles) + narration + punchy captions.

Called from make_short.py when story["style"] == "whatif". See guides/whatif.md for the story JSON.
Pipeline: speak every beat (Kokoro, voice.py) -> beat lengths -> shot frame counts -> Blender renders each shot
at 540x960 (RGBA, cached per shot) -> this file upscales to 1080x1920, paints the background, adds bloom, flashes,
zoom punches, pop-up labels and word-by-word captions -> ffmpeg with voice, music and sound effects.
"""
import json, math, os, random, re, subprocess, sys, tempfile
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageChops

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sfx
import voice as V

W, H, FPS = 1080, 1920, 24
SR_V = 24000
FONTS = os.path.join(HERE, "fonts")
_fc = {}


def font(name, size):
    k = (name, size)
    if k not in _fc:
        p = {"anton": "Anton-Regular.ttf", "mont": "Montserrat[wght].ttf"}[name]
        f = ImageFont.truetype(os.path.join(FONTS, p), size)
        if name == "mont":
            try:
                f.set_variation_by_axes([850])
            except Exception:
                pass
        _fc[k] = f
    return _fc[k]


def ease_out(p):
    p = max(0.0, min(1.0, p)); return 1 - (1 - p) ** 3


def back_out(p):
    p = max(0.0, min(1.0, p)); c = 2.0
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


def hexc(s):
    s = s.lstrip("#"); return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


# ------------------------------------------------------------------ backgrounds
ENVS = {  # top, bottom gradient
    "space": ("#04050d", "#0e1130"), "night": ("#03050e", "#1a2442"), "sky": ("#2f7fd9", "#bfe2ff"),
    "sunset": ("#26164a", "#ff8a4a"), "dawn": ("#1d2a5a", "#f6b38a"), "underwater": ("#01121f", "#0b6a86"),
    "red": ("#160000", "#6e0808"), "inferno": ("#120300", "#c23a00"), "studio": ("#101218", "#2a2e3a"),
    "white": ("#d9dee6", "#f6f8fb"), "toxic": ("#071405", "#3f7a12"), "ice": ("#0a1a2e", "#9fd2f0"),
}


def make_bg(env, seed):
    rng = np.random.default_rng(seed)
    BW, BH = int(W * 1.25), int(H * 1.25)
    top, bot = (np.array(hexc(c), float) for c in ENVS.get(env, ENVS["space"]))
    t = np.linspace(0, 1, BH)[:, None, None] ** 1.2
    g = top * (1 - t) + bot * t
    img = Image.fromarray(np.repeat(g, BW, axis=1).astype(np.uint8)).convert("RGBA")
    d = ImageDraw.Draw(img, "RGBA")
    if env in ("space", "night", "ice"):
        # nebula blobs
        neb = Image.new("RGBA", (BW // 4, BH // 4), (0, 0, 0, 0)); nd = ImageDraw.Draw(neb)
        cols = [(90, 60, 200), (40, 120, 220), (200, 60, 140), (30, 160, 170)]
        for _ in range(6 if env == "space" else 2):
            cx, cy = rng.uniform(0, BW // 4), rng.uniform(0, BH // 4); r = rng.uniform(40, 140)
            c = cols[rng.integers(len(cols))]
            nd.ellipse([cx - r, cy - r * 0.6, cx + r, cy + r * 0.6], fill=(*c, int(rng.uniform(25, 55))))
        neb = neb.filter(ImageFilter.GaussianBlur(40)).resize((BW, BH), Image.BICUBIC)
        img.alpha_composite(neb)
        n = 900 if env == "space" else 260
        for _ in range(n):
            x, y = rng.uniform(0, BW), rng.uniform(0, BH * (1.0 if env == "space" else 0.7))
            b = rng.uniform(0.25, 1.0) ** 2; r = 1.0 + 2.2 * b
            a = int(80 + 175 * b)
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, a))
            if b > 0.8:
                d.line([x - r * 4, y, x + r * 4, y], fill=(255, 255, 255, a // 3), width=1)
                d.line([x, y - r * 4, x, y + r * 4], fill=(255, 255, 255, a // 3), width=1)
    elif env in ("sky", "dawn", "sunset"):
        cl = Image.new("RGBA", (BW // 4, BH // 4), (0, 0, 0, 0)); cd = ImageDraw.Draw(cl)
        for _ in range(14):
            cx, cy = rng.uniform(0, BW // 4), rng.uniform(0, BH // 8)
            for k in range(5):
                r = rng.uniform(14, 34)
                cd.ellipse([cx + k * 16 - r, cy - r * 0.6, cx + k * 16 + r, cy + r * 0.6], fill=(255, 255, 255, 90))
        img.alpha_composite(cl.filter(ImageFilter.GaussianBlur(6)).resize((BW, BH), Image.BICUBIC))
    elif env == "underwater":
        rays = Image.new("RGBA", (BW, BH), (0, 0, 0, 0)); rd = ImageDraw.Draw(rays)
        for _ in range(9):
            x = rng.uniform(0, BW); w = rng.uniform(40, 120)
            rd.polygon([(x, 0), (x + w, 0), (x + w * 3 - 200, BH), (x - 200, BH)], fill=(180, 230, 255, 22))
        img.alpha_composite(rays.filter(ImageFilter.GaussianBlur(20)))
    # vignette
    vg = Image.new("L", (BW, BH), 0); vd = ImageDraw.Draw(vg)
    vd.ellipse([-BW * 0.25, -BH * 0.15, BW * 1.25, BH * 1.15], fill=255)
    vg = vg.filter(ImageFilter.GaussianBlur(160))
    dark = Image.new("RGBA", (BW, BH), (0, 0, 0, 255))
    img = Image.composite(img, dark, vg.point(lambda v: int(90 + v * 165 / 255)))
    return img.convert("RGB")


# ------------------------------------------------------------------ audio
def tone(f, d, decay=6.0, amp=0.1):
    t = np.arange(int(sfx.SR * d)) / sfx.SR
    return (np.sin(2 * np.pi * f * t) * np.exp(-t * decay) * amp).astype(np.float32)


def music_wonder(dur, seed=1):
    """Slow documentary bed: warm pad chords + soft plucked arpeggio + sub pulse."""
    SR = sfx.SR; t = np.arange(int(SR * dur)) / SR; x = np.zeros(len(t), np.float32)
    rng = np.random.default_rng(seed)
    roots = [[110, 130.8, 164.8], [87.3, 110, 130.8], [98, 123.5, 146.8], [82.4, 98, 123.5]]
    bar = 3.2
    for i in range(int(dur / bar) + 1):
        o = int(i * bar * SR); ch = roots[i % 4]; L = min(len(t) - o, int(SR * (bar + 0.6)))
        if L <= 0:
            break
        tt = np.arange(L) / SR
        env = np.minimum(1, tt / 0.8) * np.minimum(1, (bar + 0.6 - tt) / 0.8)
        pad = sum(np.sin(2 * np.pi * f * tt) + 0.5 * np.sin(2 * np.pi * f * 2.003 * tt) for f in ch) * 0.014 * env
        x[o:o + L] += pad
        for k in range(8):
            oo = o + int(k * bar / 8 * SR)
            f = ch[(k * 2) % 3] * (4 if k % 4 == 3 else 2)
            p = tone(f, 0.6, 7, 0.035)
            x[oo:oo + len(p)] += p[:max(0, len(x) - oo)]
        sub = tone(ch[0] / 2, 0.5, 5, 0.12)
        x[o:o + len(sub)] += sub[:max(0, len(x) - o)]
    fade = int(SR * 1.2); x[:fade] *= np.linspace(0, 1, fade); x[-fade:] *= np.linspace(1, 0, fade)
    return x


def music_tense(dur, seed=1):
    SR = sfx.SR; t = np.arange(int(SR * dur)) / SR
    pulse = np.sin(2 * np.pi * 55 * t) * (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 2.0 * t))) * 0.06
    pad = sum(np.sin(2 * np.pi * f * t + 2 * np.sin(2 * np.pi * 0.07 * t + f)) for f in (110, 130.8, 155.6)) * 0.022
    tick = np.zeros(len(t))
    for k in range(int(dur * 4)):
        o = int(k * SR / 4); p = tone(2400, 0.03, 120, 0.05); tick[o:o + len(p)] += p[:max(0, len(t) - o)]
    x = (pulse + pad + tick).astype(np.float32)
    fade = int(SR * 1.0); x[:fade] *= np.linspace(0, 1, fade); x[-fade:] *= np.linspace(1, 0, fade)
    return x


def music_epic(dur, seed=1):
    """Driving: low toms on the beat, string-ish swell, rising every 4 bars."""
    SR = sfx.SR; t = np.arange(int(SR * dur)) / SR; x = np.zeros(len(t), np.float32)
    bpm = 100; beat = 60 / bpm
    for k in range(int(dur / beat)):
        o = int(k * beat * SR); L = int(SR * 0.4); tt = np.arange(L) / SR
        tom = np.sin(2 * np.pi * np.cumsum(70 + 80 * np.exp(-tt * 25)) / SR) * np.exp(-tt * 9) * (0.16 if k % 2 == 0 else 0.09)
        x[o:o + L] += tom[:max(0, len(x) - o)]
    sw = sum(np.sin(2 * np.pi * f * t + 0.8 * np.sin(2 * np.pi * 5 * t)) for f in (146.8, 174.6, 220)) * 0.016
    x += (sw * (0.5 + 0.5 * np.sin(2 * np.pi * t / (beat * 16) - 1.5))).astype(np.float32)
    fade = int(SR * 1.0); x[:fade] *= np.linspace(0, 1, fade); x[-fade:] *= np.linspace(1, 0, fade)
    return x


MUSIC = {"wonder": music_wonder, "tense": music_tense, "epic": music_epic}


def snd(name):
    t = np.arange(int(sfx.SR * 0.12)) / sfx.SR
    if name == "pop":
        f = 400 + 900 * t / 0.12
        return (np.sin(2 * np.pi * np.cumsum(f) / sfx.SR) * np.exp(-t * 35) * 0.3).astype(np.float32)
    if name == "swish":
        return (sfx.BANK["whoosh"](0.45) * 0.16).astype(np.float32)
    if name == "impact":
        return (sfx.BANK["boom"](1.6) * 0.75).astype(np.float32)
    if name == "riser":
        return (sfx.BANK["riser"](1.5) * 0.35).astype(np.float32)
    if name == "ding":
        return (sfx.BANK["ding"]() * 0.4).astype(np.float32)
    return (sfx.BANK[name]() * sfx.GAIN.get(name, 0.5)).astype(np.float32)


# ------------------------------------------------------------------ text
def words_timed(text, t0, models, voice, speed, rng):
    """Speak `text` sentence by sentence; return (audio, [(word, start, end)]) with times from t0."""
    out, words, t = [], [], t0
    ss = V.sentences(text)
    for i, s in enumerate(ss):
        a = V.say_sentence(models, s, voice, speed, rng)
        d = len(a) / SR_V
        ws = s.split()
        tot = sum(len(w) + 2 for w in ws)
        c = t + 0.04
        for w in ws:
            wd = (d - 0.08) * (len(w) + 2) / tot
            words.append((w, c, c + wd)); c += wd
        out.append(a); t += d
        if i < len(ss) - 1:
            p = V.pause_after(s, rng) * 0.8
            out.append(np.zeros(int(SR_V * p), np.float32)); t += p
    return (np.concatenate(out) if out else np.zeros(1, np.float32)), words


def chunk_words(words, maxn=3):
    """Group words into 1-3 word caption chunks, breaking after punctuation."""
    out, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= maxn or re.search(r"[.,!?;:…]$", w[0]):
            out.append(cur); cur = []
    if cur:
        out.append(cur)
    return out


def stroke_text(d, xy, txt, f, fill, sw=10, anchor="mm"):
    d.text(xy, txt, font=f, fill=fill, anchor=anchor, stroke_width=sw, stroke_fill=(0, 0, 0))


def draw_caption(img, chunk, t, emph):
    """Chunk of words; the word being spoken is yellow (or the emphasis colour) and slightly bigger."""
    start = chunk[0][1]
    pop = back_out((t - start) / 0.16)
    f = font("anton", int(118 * (0.75 + 0.25 * pop)))
    fb = font("anton", int(132 * (0.75 + 0.25 * pop)))
    clean = [re.sub(r"[\"“”]", "", w[0]).upper() for w in chunk]
    d = ImageDraw.Draw(img)
    gap = 30
    widths = [d.textlength(c, font=(fb if w[1] <= t < w[2] + 0.05 else f)) + gap for c, w in zip(clean, chunk)]
    total = sum(widths)
    lines = [list(range(len(chunk)))]
    if total > W * 0.88 and len(chunk) > 1:
        lines = [list(range(len(chunk) - 1)), [len(chunk) - 1]]
    y0 = int(H * 0.69) - (len(lines) - 1) * 70
    for li, idx in enumerate(lines):
        lw = sum(widths[i] for i in idx) - gap
        x = (W - lw) / 2
        for i in idx:
            w = chunk[i]; active = w[1] <= t < w[2] + 0.05
            key = re.sub(r"[^A-Za-z0-9%°]", "", w[0]).upper()
            col = (255, 214, 0) if active else (255, 255, 255)
            if key in emph:
                col = (255, 80, 60) if not active else (255, 140, 40)
            stroke_text(d, (x, y0 + li * 140), clean[i], fb if active else f, col, sw=11, anchor="lm")
            x += widths[i]


def draw_label(img, lab, t_rel):
    """Big pop-up label (numbers, units, warnings), e.g. {"text":"-270°C","t":0.3,"color":"#5ad1ff","y":0.3}."""
    if t_rel < 0:
        return
    p = back_out(t_rel / 0.3)
    size = int(lab.get("size", 150) * p)
    if size < 8:
        return
    f = font("anton", size)
    d = ImageDraw.Draw(img)
    y = int(H * (1 - lab.get("y", 0.75)) / 2 + H * 0.0) if False else int(H * (0.5 - lab.get("y", 0.35) * 0.5))
    stroke_text(d, (W // 2 + int(lab.get("x", 0) * W * 0.4), y), lab["text"], f, hexc(lab.get("color", "#ffd24a")), sw=12)


def draw_hook(img, text, t, dur):
    a = min(1.0, (dur - t) / 0.25) if t > dur - 0.25 else 1.0
    if a <= 0:
        return
    f = font("anton", 96)
    d0 = ImageDraw.Draw(img)
    words = text.upper().split(); lines, cur = [], ""
    for w in words:
        if d0.textlength((cur + " " + w).strip(), font=f) > W * 0.86:
            lines.append(cur); cur = w
        else:
            cur = (cur + " " + w).strip()
    lines.append(cur)
    lay = Image.new("RGBA", img.size, (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
    y = int(H * 0.13)
    for i, l in enumerate(lines):
        stroke_text(d, (W // 2, y + i * 112), l, f, (255, 255, 255, int(255 * a)), sw=10)
    img.alpha_composite(lay)


# ------------------------------------------------------------------ render
def render(story, out, models, preview=None):
    rng = random.Random(story.get("seed", 1))
    voice, speed = story.get("voice", "narrator"), story.get("speed", 1.06)
    work = tempfile.mkdtemp(prefix="whatif_")
    cache = os.path.join(HERE, ".whatif_cache", os.path.splitext(os.path.basename(out))[0])
    os.makedirs(cache, exist_ok=True)
    # 1) voice + timing
    lead = 0.2
    pieces, words, beats_t, t = [np.zeros(int(SR_V * lead), np.float32)], [], [], lead
    for bi, b in enumerate(story["beats"]):
        a, ws = words_timed(b["text"], t, models, voice, speed, rng)
        gap = b.get("gap", 0.18)
        start = t
        pieces.append(a); t += len(a) / SR_V
        pieces.append(np.zeros(int(SR_V * gap), np.float32)); t += gap
        beats_t.append((start if bi else 0.0, t))
        words += [(w, s, e, bi) for (w, s, e) in ws]
    tail = story.get("tail", 0.6)
    pieces.append(np.zeros(int(SR_V * tail), np.float32)); t += tail
    beats_t[-1] = (beats_t[-1][0], t)
    total = t
    # 2) shots -> frame counts
    shots, shot_meta = [], []
    fcur = 0
    for bi, b in enumerate(story["beats"]):
        bs, be = beats_t[bi]
        nb = int(round(be * FPS)) - int(round(bs * FPS))
        sl = b.get("shots") or [b.get("shot", {})]
        wts = [s.get("weight", 1.0) for s in sl]
        alloc = [int(nb * w / sum(wts)) for w in wts]; alloc[-1] = nb - sum(alloc[:-1])
        for s, n in zip(sl, alloc):
            sh = {k: v for k, v in s.items() if k not in ("env", "label", "weight", "sfx", "labels")}
            sh["frames"] = max(2, n)
            sh.setdefault("seed", rng.randint(1, 9999))
            shots.append(sh)
            shot_meta.append(dict(start=fcur, n=max(2, n), env=s.get("env", b.get("env", story.get("env", "space"))),
                                  labels=s.get("labels", [s["label"]] if s.get("label") else []), beat=bi,
                                  sfx=s.get("sfx", []), spec=s))
            fcur += max(2, n)
    nframes = fcur
    # 3) Blender
    jp = os.path.join(work, "shots.json"); json.dump({"shots": shots}, open(jp, "w"))
    env = dict(os.environ)
    r = subprocess.run([sys.executable, os.path.join(HERE, "whatif_scene.py"), jp, cache], env=env)
    if r.returncode != 0:
        sys.exit("blender render failed")
    # 4) events (flashes + sfx)
    events, flashes = [], []
    for i, m in enumerate(shot_meta):
        t0 = m["start"] / FPS; dur = m["n"] / FPS
        if i > 0 and m["beat"] != shot_meta[i - 1]["beat"]:
            events.append(("swish", max(0, t0 - 0.12), 1.0))
        hits = list(m["spec"].get("hits", []))
        for o in m["spec"].get("objects", []):
            for st in o.get("anim", []):
                tt = st.get("t", 0); tt = tt[0] if isinstance(tt, list) else tt
                if st["do"] == "explode":
                    hits.append(tt)
                if st["do"] == "pop":
                    events.append(("pop", t0 + tt * dur, 0.8))
                if st["do"] == "pose":
                    events.append(("swish", t0 + tt * dur, 0.5))
            if o["type"] == "explosion":
                hits.append(o.get("t", 0))
        for h in hits:
            events.append(("impact", t0 + h * dur, 1.0)); flashes.append(t0 + h * dur)
        for lab in m["labels"]:
            events.append(("pop", t0 + lab.get("t", 0.2) * dur, 0.9))
        for s in m["sfx"]:
            nm, at = (s, 0.0) if isinstance(s, str) else (s["name"], s.get("t", 0.0))
            events.append((nm, t0 + at * dur, 1.0))
    # 5) audio
    import soundfile as sf
    vw = os.path.join(work, "voice.wav"); sf.write(vw, np.concatenate(pieces), SR_V)
    SR = sfx.SR
    dur = nframes / FPS
    x = np.zeros(int(SR * (dur + 1)), np.float32)
    mus = MUSIC.get(story.get("music", "wonder"), music_wonder)(dur, story.get("seed", 1))
    x[:len(mus)] += mus * story.get("music_gain", 0.9)
    for nm, at, g in events:
        s = snd(nm) * g; o = int(at * SR)
        if 0 <= o < len(x):
            seg = x[o:o + len(s)]; seg += s[:len(seg)]
    aw = os.path.join(work, "bed.wav"); sf.write(aw, x[:int(SR * dur)], SR)
    # 6) frames
    bgs = {}
    chunks = chunk_words([(w, s, e) for (w, s, e, _) in words])
    emph = {re.sub(r"[^A-Za-z0-9%°]", "", e).upper() for e in story.get("emph", [])}
    hook = story.get("hook")
    hook_dur = beats_t[0][1] - 0.1 if len(beats_t) else 2.0

    def frame(fi):
        tsec = fi / FPS
        si = max(i for i, m in enumerate(shot_meta) if m["start"] <= fi)
        m = shot_meta[si]; lf = fi - m["start"]; u = lf / max(1, m["n"] - 1)
        key = (m["env"], si)
        if key not in bgs:
            bgs.clear(); bgs[key] = make_bg(m["env"], 1000 + si)
        bg = bgs[key]
        cam = m["spec"].get("cam", {})
        # background parallax (approximate the 3D camera move)
        BW, BH = bg.size
        z = 1.0 + 0.06 * (u if cam.get("move", "push") == "push" else (1 - u) if cam.get("move") == "pull" else 0.3)
        ox = cam.get("orbit", 0) * 6 * (u - 0.5)
        cw, ch = int(W * 1.18 / z), int(H * 1.18 / z)
        cx, cy = BW / 2 + ox, BH / 2 + cam.get("rise", 0) * 4 * u
        img = bg.crop((int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2))).resize((W, H), Image.BILINEAR).convert("RGBA")
        p = os.path.join(cache, f"shot{si:02d}", f"{lf + 1:04d}.png")
        if os.path.exists(p):
            fg = Image.open(p).convert("RGBA").resize((W, H), Image.LANCZOS)
            fg = fg.filter(ImageFilter.UnsharpMask(2, 60, 2))
            img.alpha_composite(fg)
        rgb = img.convert("RGB")
        # bloom
        small = rgb.resize((W // 4, H // 4), Image.BILINEAR)
        lum = small.convert("L").point(lambda v: 0 if v < 175 else int((v - 175) * 3.1))
        glow = Image.composite(small, Image.new("RGB", small.size), lum)
        g1 = glow.filter(ImageFilter.GaussianBlur(6)); g2 = glow.filter(ImageFilter.GaussianBlur(22))
        bloom = ImageChops.add(g1, g2).resize((W, H), Image.BILINEAR)
        rgb = ImageChops.screen(rgb, bloom)
        # zoom punch at each cut
        if lf < 6:
            k = 1 + 0.05 * (1 - ease_out(lf / 6))
            cw2, ch2 = int(W / k), int(H / k)
            rgb = rgb.crop(((W - cw2) // 2, (H - ch2) // 2, (W + cw2) // 2, (H + ch2) // 2)).resize((W, H), Image.BILINEAR)
        img = rgb.convert("RGBA")
        # flashes
        for ft in flashes:
            dt = tsec - ft
            if 0 <= dt < 0.25:
                a = int(200 * (1 - dt / 0.25) ** 2)
                img.alpha_composite(Image.new("RGBA", (W, H), (255, 240, 220, a)))
        for lab in m["labels"]:
            draw_label(img, lab, (u - lab.get("t", 0.2)) * m["n"] / FPS)
        if hook and tsec < hook_dur:
            draw_hook(img, hook, tsec, hook_dur)
        cur = None
        for c in chunks:
            if c[0][1] - 0.02 <= tsec:
                cur = c
        if cur and tsec <= cur[-1][2] + 0.6:
            draw_caption(img, cur, tsec, emph)
        return img.convert("RGB")

    if preview:
        os.makedirs(preview, exist_ok=True)
        ps = []
        for i, fr in enumerate(np.linspace(0, nframes - 1, 6).astype(int)):
            pth = os.path.join(preview, f"p{i:02d}.png"); frame(int(fr)).save(pth); ps.append(pth)
        return ps, dur
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = out[:-4] + ".part.mp4"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-i", vw, "-i", aw, "-filter_complex",
           f"[1:a]adelay=0|0,aresample=48000{V.VOICE_FX}[vo];[2:a]volume=0.55[am];"
           "[vo][am]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]",
           "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", tmp]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for fi in range(nframes):
        pr.stdin.write(frame(fi).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        sys.exit("ffmpeg failed")
    os.replace(tmp, out)
    return out, dur
