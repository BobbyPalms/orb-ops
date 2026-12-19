# ORB-OPS Command Office: Design Doc and Art Bible

This doc describes a 3D "agent command office" that shows the trading bot's agents at work. Each agent has a station that lights up while its job runs. The style mixes sci-fi cyberpunk neon with heavy industrial-military armor. All designs here are original. Use no franchise IP, logos, emblems or character likenesses.

## 1. Pillars

- **Readable at a glance.** You can tell what every agent is doing in under 1 second, from any camera angle.
- **Armored and alive.** The room is heavy, scarred steel, with clean neon running through it. Grime frames the scene and light shows the data.
- **Honest signal.** A light comes on only for a real job event. Nothing glows for decoration where it could be mistaken for status.

## 2. Palette and materials

| Token | Hex | Use |
|---|---|---|
| Background | `#0b0d10` | Void, ceiling fog, far walls |
| Gunmetal | `#2a2d31` | Base albedo for all armor, bulkheads, desks |
| Teal neon | `#19e3d6` | Status: idle (dim) and working (full). Also the only ambient trim color |
| Amber | `#ffb000` | Status: alert. Also hazard stripes (unlit, low saturation) |
| Blood red | `#c1272d` | Status: error/kill only. Never used as decoration |

Material rules (budget 40 materials total, shared across the scene):
- **Armor plate:** gunmetal, metallic 0.9, roughness 0.55. A shared grime/edge-wear mask in the AO channel picks out chunky beveled edges. Bevel radius is 2-4 cm at world scale, so silhouettes read as thick and cast.
- **Hazard stripe:** 45-degree amber/gunmetal decal on floor edges and door frames. Use roughness 0.8 and no emission, so it never reads as status.
- **Neon strip:** one emissive material per station. Drive the color and intensity from code, not from separate materials.
- **Glass/holo screen:** additive, unlit, teal-tinted. It carries the station's text label.
- **Grime/decals:** use one trim sheet atlas (rivets, vents, scorch, stencil numerals). Use no text that resembles real brands.
- Textures: 2K maximum for hero pieces and 1K for props. Use KTX2/Basis for Three.js.

## 3. Lighting and mood

- Mood: a night shift in a fortified bunker. It is calm, cold and ready.
- **Key:** a single cool overhead spot on the COMMAND dais, at roughly 4000 K, with soft shadow. This is the only real-time shadow caster.
- **Fill:** baked lightmap, very low intensity, plus a teal-tinted hemisphere light. Keep the room at about 15% average luminance.
- **Status light:** station neon is emissive plus bloom. Use no extra real-time lights per station, which keeps fps stable.
- **Atmosphere:** thin height fog in the background color. Add slow dust motes, which are disabled under reduced motion.
- **State shift:** when any station goes to kill, the dais key light shifts to red at 30% intensity until the user clears it.
- Bloom threshold: tune it so only emission above about 0.8 blooms. Idle stations (15%) must not bloom.

## 4. Layout and camera

- **COMMAND dais:** a raised hexagonal armored platform at the center, with the orchestrator console on top.
- **Arc of six stations**, in pipeline order from left to right: FEED, RANGE, TRIGGER, RISK, EXEC, LEDGER. They sit on a 120-degree arc of radius about 6 m, facing the dais. Data flows visibly from left to right along a floor conduit.
- Each station is a desk-bulkhead unit with a neon strip, a holo screen (name, state text, last event time) and a stencil number 01-06.
- **Default camera:** behind and above the dais, 35-degree pitch, 50 mm equivalent. The full arc fits in a 16:9 frame with 10% margin.
- **Focus camera:** click a station to dolly in over 0.6 s (instant cut under reduced motion). Press Esc to return.
- Use no camera shake, at any time.

## 5. Station map

| Station | Agent job | Event that lights it | Sound cue |
|---|---|---|---|
| COMMAND | Orchestrates the run and hands jobs to sub-agents | Session start / any job dispatch | `sfx_idle_hum` (bed) |
| FEED | Streams market data | Stream connects / first tick received | `sfx_idle_hum` |
| RANGE | Builds the 09:30-09:45 ET opening range | 09:30:00 ET range build begins | `sfx_idle_hum` |
| TRIGGER | Detects the breakout signal | Price closes outside the range | `sfx_signal` |
| RISK | Position sizing, daily loss stop, kill switch | Signal received for sizing / loss limit hit / kill pressed | `sfx_kill` (on kill) |
| EXEC | Sends bracket orders to the broker paper API | Order submitted / fill confirmed / stop or target hit | `sfx_fill`, `sfx_stop` |
| LEDGER | Writes the audit journal | Any journal write | none (silent by design) |

State rules for every station:
- **Idle:** teal at 15% emission, static. The label reads `IDLE`.
- **Working:** full teal with a 2 Hz pulse. The label reads `WORKING`.
- **Alert:** amber, static. The label reads `ALERT` plus a reason.
- **Error/kill:** red strobe. The label reads `ERROR` or `KILLED`.
- **Strobe limit:** the strobe stays at or below 3 flashes per second, per the WCAG 2.3.1 photosensitivity threshold. Use 2 Hz, matching the pulse.
- **Timing:** the light must come on within 1 s of the job-start event. It must dim back to idle within 1 s of the job-end event.

## 6. Sound cues

Sound files are made separately. These are mood targets only.

- `sfx_signal`: a sharp rising synth chirp, like a sonar lock.
- `sfx_fill`: a heavy mechanical clunk, then a short bright confirm tone.
- `sfx_stop`: a low descending tone with a muffled hydraulic release.
- `sfx_kill`: a hard alarm klaxon burst, then blast doors slamming shut.
- `sfx_idle_hum`: a deep, steady server-room drone with faint electrical buzz.

## 7. QA plan

Run every check on the reference machine: a mid-range laptop with integrated or entry-level GPU, Chrome stable, 1080p. Record the result and evidence (screenshot, log, capture) per row.

| # | Check | Method | Pass | Fail |
|---|---|---|---|---|
| 1 | Frame rate | 60 s scripted session, all states cycling, stats panel | Average 30 fps or higher, 1% low 24 or higher | Average below 30 |
| 2 | Scene budget | Blender stats + `renderer.info` | Below 150k tris, 40 materials or fewer | Either over |
| 3 | Light-on latency | Log event time vs first frame at the new emission | Below 1 s for 20/20 events per station | Any event 1 s or more |
| 4 | Light-off latency | Same, on job-end event | Back to idle in below 1 s, 20/20 | Any stuck or late |
| 5 | Idle color | Sample pixel / material value | Teal `#19e3d6` at 15% emission, no bloom | Wrong hue, or blooms |
| 6 | Working color | Sample + frame timing | Full teal, pulse 2 Hz (plus or minus 0.2) | Off-rate or wrong hue |
| 7 | Alert color | Force alert state | Amber `#ffb000`, static | Any other hue |
| 8 | Error/kill color | Force kill | Red `#c1272d` strobe, 3 Hz or lower | Above 3 Hz, or wrong hue |
| 9 | Red exclusivity | Visual sweep of scene | Red appears only on error/kill | Red used anywhere as decor |
| 10 | Text labels | Force each state on each station | Label shows `IDLE`/`WORKING`/`ALERT`/`ERROR`/`KILLED`, readable at the default camera | Any state shown by color only |
| 11 | Label contrast | Contrast checker on label vs screen backing | 4.5:1 or higher | Below 4.5:1 |
| 12 | Reduced motion | OS `prefers-reduced-motion: reduce` | Pulse and strobe off (static full color), dust off, camera cuts instead of dollying | Any pulse, strobe or dolly remains |
| 13 | Color-vision sim | Protanopia/deuteranopia filter | All states distinguishable by label alone | Alert vs error ambiguous without label |
| 14 | Honest signal | Replay a recorded event log | Each light matches a logged event; no light without an event | Phantom or missed light |
| 15 | IP check | Art review of all assets | No franchise logos, emblems, likenesses or brand text | Any found |

Ship rule: all 15 rows pass. Rows 3, 4, 8, 10 and 12 block release on their own.
