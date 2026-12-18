# Format: "What if…" 3D scenario Shorts (`"style": "whatif"`)

Built 2026-12-18 at the owner's request (goes live once the owner approves the sample): animated 3D "what if / what happens if" explainers, modelled on Zack D. Films (30 M subscribers, ~19 M average views per video): one question in the first second, answered in ~30 s, then it ends (people rewatch). Renderer: `whatif.py` + `whatif_scene.py` (Blender `bpy`, Cycles on CPU), run through `make_short.py`. **A render takes ~35–45 min** for 28–35 s: start it in the background (`nohup … &`), poll the log, keep working.

Setup in a fresh session (after `bash setup.sh`): `pip install --break-system-packages -q bpy` (Blender 5.x as a Python module, ~35 s).

## Topic rules
- One clear question a 12-year-old would click: space ("What if the Sun disappeared?", "What if you fell into a black hole?", "What if Earth stopped spinning?"), the body ("What happens if you don't sleep for 3 days?"), Earth/nature ("What if all the ice melted?"), everyday physics ("What if you jumped from a plane into the ocean?").
- **Every fact must be web-verified in the same run** (WebSearch + WebFetch of a NASA / university / major-science-outlet page). Use round numbers the source supports ("about a third", "minus 270 °C"). No invented statistics. Log the source URLs in the posted.md line.
- Never repeat a question that's in posted.md. Avoid gore, real people, brands, and medical advice beyond common facts.
- Disclosure: keep `isAiGeneratedContent: false` (stylised 3D, nothing realistic or deceptive).

## Script shape (28–40 s, 70–110 words, 6–9 beats)
1. Beat 1 = the question only ("What if the Moon vanished tonight?"). Also set it as `hook` (shown big at the top).
2. Beats 2–7 = escalating consequences, each ONE short punchy sentence (or two very short ones), second person ("you"), concrete images. Biggest/most shocking consequence near the end.
3. Last beat = a loop line that leads back into the question ("…before it's gone." → "What if the Moon vanished tonight?").
4. `emph`: 4–8 key words (shown in red/orange in the captions).

## Shots (this is what makes it entertaining; never one static shot per beat)
- Every beat has 1–3 `shots`; a cut every ~1.5–3 s. Give every shot a `cam` move (`push`, `pull`, `whip`) plus `orbit`/`rise` on most.
- Something must MOVE or CHANGE in every shot: `move`, `pop`, `grow`, `shrink`, `explode`, `crack`, `pose` switch, `shake`, `spin`, `wobble`, `orbit`. Use `explode`/`hits` for the big moment (flash + boom + camera shake).
- Use `label` pop-ups for numbers ("-270°C", "TIDES ÷ 3", "WRONG WAY!").
- Mix environments (`env`): space, night, sky, sunset, dawn, underwater, red, inferno, ice, toxic, studio, white.
- Keep the main subject in the middle 70 % of the frame (captions sit at ~69 % height, the hook at the top).

### Objects (`whatif_scene.py` header has the full list)
`planet` (earth, moon, mars, sun, jupiter, venus, neptune, ice, lava, rocky; `rot` tilts it), `blackhole`, `asteroid` (`fire`, `dir`), `person` (poses: stand, wave, scared, float, point, sit, run, shrug; `color`, `skin`, `face`), `crowd`, `turtle`, `city` (`night`), `ground` (grass, sand, rock, snow, mars, moon or `color`), `ocean`, `text` (3D text), `explosion`, `ring`, `tree`, `rocket`, `cube` / `sphere` / `cylinder` / `cone` (`color`, `glow`, `glass`, `metal`, `scale`, `rot`).
Coordinates: x -1..1 left→right, y -1..1 bottom→top, `size` = fraction of frame width, `z` = depth (negative = closer).
Anim steps (t = fraction of the shot): move, pop, grow, scale, shrink, hide, show, spin, shake, bob, wobble, orbit, crack, explode, pose.

## JSON
```json
{"style":"whatif","title":"What If the Moon Vanished Tonight? #shorts",
 "description":"One teaser line.\n\n#whatif #space #science #shorts",
 "tags":["what if","space","science","3d animation","shorts"],
 "hook":"What if the Moon vanished tonight?","voice":"narrator","speed":1.07,"music":"epic","seed":4711,
 "emph":["darker","third"],
 "beats":[{"text":"What if the Moon vanished tonight?",
   "shots":[{"env":"space","cam":{"move":"push","amount":0.25,"orbit":12},
     "objects":[{"type":"planet","kind":"moon","size":0.9,"anim":[{"do":"shrink","t":[0.78,0.9]}]}],"hits":[0.8]}]}]}
```
Full worked example: `stories/sample-whatif-moon.json`. Voices: narrator, narrator_f, male, male2, british_m, british_f (vary them). Music: epic, tense, wonder.

## Titles
"What If …? #shorts" or "What Happens If …? #shorts", ≤ 70 chars. Description: one teaser line + `#whatif #science #shorts` + 1–2 topic tags. Tags: what if, the topic phrase, science, 3d animation, shorts.

## Checks (before posting)
- Duration 20–58 s, file < 90 MB.
- Extract 6 frames and LOOK at them: subjects visible and not cut off, captions readable and not overlapping, labels on screen, the big moment (explosion/flash) happened, no black or empty frames.
- If a shot looks empty or wrong, fix its objects/coordinates and re-render (only changed shots re-render; the cache is `.whatif_cache/<name>/`).
