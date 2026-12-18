# Format: physics simulation Shorts (`"style": "sim"`)

Owner decision 2026-12-04: the channel now posts ONLY physics simulations and marble races (research: "satisfying" simulations and marble races are among the most-watched faceless Shorts formats; they need no story, hold attention until the payoff, and every bounce makes a musical note). Renderer: `sim.py`, run through `make_short.py`. A render takes 20 s–3 min.

## Variants (rotate; never the same variant twice in a row)
| variant | What happens | Payoff that keeps people watching |
|---|---|---|
| `escape` | Balls bounce inside spinning ring(s) with a gap; every escape spawns `spawn` new balls | Counter explodes from 1 to 100s of balls |
| `grow` | One ball grows a little every bounce | Does it fill the whole circle? "IT FILLED THE CIRCLE!" |
| `race` | Named marbles race down a peg board with spinning bars; the last marble each heat is eliminated | Winner screen + "Who did you pick?" (drives comments) |

## Make every video clearly different (YouTube demonetizes template-looking channels)
Before writing, read the last 6 lines of posted.md and change at least 4 of these:
- **variant** (see the rotation rule above)
- **palette**: neon, sunset, ice, candy, mono
- **scale** (the melody the bounces play): pentatonic, minor, major, lydian
- **numbers**: escape `rings` 1–3, `gap_deg` 35–70, `spin` 0.6–1.6, `spawn` 2–3, `start_balls` 1–3, `gravity` 450–900; grow `grow_px` 2.5–5, `start_r` 8–20, `gravity` 800–1400; race 5–9 `racers`
- **race theme**: countries, US states, planets, colors, animals, football clubs (club NAMES only, no logos), pizza toppings, zodiac signs, video-game classes, months, famous landmarks… (text names only, no logos or real people)
- **seconds**: use the whole 20–58 range
- **hook** text and **voice_hook** (spoken; ~1 in 2 videos, otherwise omit)
- **seed** (always new)

## Hook rules
- `hook` = the challenge in ≤ 9 words, readable at a glance, shown from frame 0: "Every time a ball escapes, 2 more spawn", "Can 1 ball fill the entire circle?", "Pick your country before they start", "3 rings. 1 ball. Can it escape?"
- `voice_hook` (optional) = one short spoken line saying the same challenge.
- Titles: ≤ 70 chars + `#shorts`, curiosity or challenge ("Can This Ball Escape 3 Spinning Rings? #shorts #satisfying"). For races, title the theme ("Planet Marble Race: Last One Out Each Round #shorts"). Description: one teaser line + "Pick your winner in the comments!" (races) + hashtags `#satisfying #physics #simulation #marblerace #shorts`.
- Tags: ["satisfying", "physics simulation", "ball escape", "marble race", "satisfying video", "shorts"] adjusted to the variant.

## JSON example
```json
{"style":"sim","variant":"escape","title":"Can This Ball Escape 2 Spinning Rings? #shorts #satisfying",
 "description":"Every escape spawns 2 more. How many by the end?\n\n#satisfying #physics #simulation #shorts",
 "tags":["satisfying","physics simulation","ball escape","satisfying video","shorts"],
 "hook":"Every time a ball escapes, 2 more spawn","voice_hook":"Every time a ball escapes, two more spawn.",
 "seconds":38,"seed":4127,"palette":"ice","scale":"minor","rings":2,"gap_deg":50,"spin":1.2,"spawn":2,"start_balls":1,"gravity":600}
```

## Checks
- Duration 20–58 s; file under 90 MB.
- Look at 4 frames: the hook text is readable, the counter or leaderboard is visible, and the ending (counter high / circle filled / winner screen) happened. If an escape run ends with fewer than 30 balls, raise `gap_deg` or `spin` (or lower `gravity`) and re-render. If a grow run never fills, raise `grow_px` or `seconds`.
- Race: the run stops at `seconds`, and if heats are left it crowns a winner early with several marbles still in. Check that the last heat shown is HEAT (racers − 1) with 2 marbles; if not, use fewer racers or another seed (rough guide: ~6–7 s per heat).
