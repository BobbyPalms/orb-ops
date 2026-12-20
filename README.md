# ORB Ops

An automated day-trading web app that runs **one** technique, the 15-minute Opening Range Breakout (ORB), with no discretion. The UI is a 3D sci-fi command office: each agent is a station that lights up while its job runs.

> **Not financial advice. No profit guarantee.** The rules are executed exactly the same way every time; that does not make them profitable. The app runs on simulated data or an Alpaca **paper** account by default.

## Quick start

Live site (once Pages is on): https://bobbypalms.github.io/orb-ops/

Requires Node 20+. No dependencies to install.

```bash
npm test          # rule-compliance self-test (2,000 replay days + edge cases)
npm start         # http://localhost:8787  — SIM mode (synthetic prices) when no keys are set
```

Paper trading with live market data:

```bash
cp .env.example .env        # fill in your Alpaca *paper* keys
node --env-file=.env src/server.js
```

Backtest on real historical 1-minute bars (needs the same keys):

```bash
node --env-file=.env src/backtest.js SPY 2026-11-02 2026-11-27
```

## Running it on GitHub (no computer needed)

The site is static and served by GitHub Pages. The bot runs in GitHub Actions on a schedule and writes the day's events to the `bot-data` branch, which the site reads.

1. **Pages:** Settings → Pages → Source: **GitHub Actions**. Every push to `main` runs the self-test, then deploys (`.github/workflows/pages.yml`).
2. **Keys:** Settings → Secrets and variables → Actions → New repository secret: `ALPACA_KEY_ID` and `ALPACA_SECRET_KEY` from your Alpaca **paper** account. Use a paper account that runs nothing else: the bot cancels all open orders when it flattens.
3. **Bot:** `.github/workflows/bot.yml` runs every weekday in two windows, 09:29–12:58 and 12:58–15:57 ET, because GitHub stops a job after 6 hours. Each run rebuilds the day from Alpaca's bars, so the second window picks up exactly where the first stopped. The bracket's stop and target sit at Alpaca, with good-till-cancelled, so the position stays protected between runs. A run that finds a leftover position from an earlier day closes it.
4. **Kill switch:** Actions → Kill switch → Run workflow → `kill`. It cancels running bot jobs, flattens SPY and writes `live/KILL` on `bot-data`. Run it again with `rearm` to allow the next session. On the live site the red button opens that page.

GitHub's scheduled runs can start late when GitHub is busy; the windows have slack for that, but a very late start can miss the 09:30 range, and on those days the bot makes no trade.

## The rules (src/strategy.js)

All times are US/Eastern. One trade per day at most.

| # | Rule |
|---|------|
| 1 | Opening range = high and low of the 1-min bars 09:30–09:44. |
| 2 | Signal = first bar from 09:45 to 11:29 that **closes** above the range high (long) or below the range low (short). |
| 3 | Stop = the opposite side of the range. Risk = \|signal close − stop\|. Target = signal close ± 2 × risk. |
| 4 | Size = floor(min(0.5 % of start-of-day equity ÷ risk, 50 % of equity ÷ price)). Under 1 share → no trade. |
| 5 | Entry = market order, filled at the next bar's open. If that open is already past the stop or target → no trade. |
| 6 | Exit at stop or target (if one bar touches both, the stop counts first), or at 15:55, or if the open loss exceeds 1.5 × planned risk, or on kill. |

The values live in `RULES` at the top of `src/strategy.js`. Change them there and nowhere else.

## Risk limits and kill switch

- **Per trade:** 0.5 % of equity at risk, position capped at 50 % of equity, no leverage.
- **Daily:** one trade per day, so a day can lose at most one planned risk, plus the 1.5R safety net if a stop gaps or fails.
- **Kill switch:** the red button, or two broker/data errors in a row. It flattens the position, cancels open orders and writes `data/KILL`. The bot stays off, even after a restart, until you delete `data/KILL` yourself.
- **Live trading is blocked:** the server refuses to start against a non-paper Alpaca URL unless `LIVE_TRADING=I_ACCEPT_THE_RISK` is set. Run paper for weeks before you consider changing that.

## How it runs

```
COMMAND (orchestrator, src/server.js)
 ├─ FEED     pull completed 1-min bars every 20 s    (src/broker.js → Alpaca data API)
 ├─ RANGE    build the 09:30–09:44 range              (src/strategy.js)
 ├─ TRIGGER  detect the breakout close                (src/strategy.js)
 ├─ RISK     size the trade, enforce limits           (src/strategy.js)
 ├─ EXEC     bracket order: market + stop + target    (src/broker.js → Alpaca paper API)
 └─ LEDGER   journal every event                      (data/journal-YYYY-MM-DD.jsonl)
```

`src/pipeline.js` maps each step to its station and streams it to the browser over Server-Sent Events (`/events`). With no server (for example the published demo page), `public/app.js` runs the same engine in the browser on synthetic prices.

In PAPER mode the stop and target are bracket legs held at Alpaca. The server sends only the 15:55 flatten, the 1.5R flatten and kill. The HUD shows the rule engine's view; real fills can differ by slippage.

## The office

The office is a converted steel depot under sodium work lamps. The room is modelled and light-baked in Blender: `blender/depot.py` builds it, bakes Cycles lighting (bounce light, AO, grime) into 8 textures (4096 px for floor, walls, structure, desks and wardens), and exports `public/depot.glb`: 204k triangles, 6.7 MB after meshopt. The six operators are original "depot wardens": welder-style faceplates, exposed exo-frames and power cells, painted in their agent's color. The site draws the baked room unlit and adds bloom. It lowers render resolution to hold 60 fps on slower GPUs; the fps counter shows the current resolution. The live parts (LED wall, shutters, job boards, beacons) are drawn in code on top. Walk collision comes from the depot's own geometry.

Rebuild the room: `python3 blender/depot.py`, or `blender --background --python blender/depot.py`, then `npx @gltf-transform/cli meshopt public/depot.glb public/depot.glb`.

- **Range wall:** the back wall is an LED board of the session, one column per minute from 09:30 to 16:00. Two steel shutters slide onto the opening range high and low when it locks at 09:45. The stop shows as a red dotted line and the target as a white one.
- **Command table:** the orchestrator (COMMAND) sits at the centre.
- **Agent desks:** six desks around the table: FEED, RANGE, TRIGGER, RISK, EXEC and LEDGER. Each desk has a green job board above its operator, which shows what that agent is doing now and its last few actions. A beacon turns while the agent works. It goes amber on an alert and strobes red when killed. Every state is also written as text.

**Walk the floor** (or press F) puts you in first person at the door:

- W A S D or the arrow keys to move, Shift to run.
- Mouse to look (drag if the browser refuses pointer lock).
- Walk up to a desk and look at it to open that agent's full readout.
- Esc or F to leave.
- On a phone: drag to look, hold ▲ ▼ to walk.

Sounds are synthesized in the browser and stay off until you press Sound. Art direction and the QA checklist are in `docs/OFFICE_DESIGN.md`.

## Reference

| Path | What |
|------|------|
| `src/strategy.js` | Pure rule engine: `createDay({ equity }) → { onBar(bar), kill(), state }` |
| `src/pipeline.js` | `stepBar(day, bar, emit)`: runs one bar and emits station jobs |
| `src/broker.js` | Alpaca REST: `clock`, `equity`, `bars`, `bracket`, `flatten` |
| `src/server.js` | Local HTTP + SSE server, PAPER/SIM loops, kill switch, journal |
| `src/paper.js` | One restart-safe paper tick: replays today's bars, places the day's single bracket order, flattens on time exits |
| `src/runner.js` | GitHub Actions bot: one session window, publishes `live/today.json` to `bot-data` |
| `scripts/build-site.js` | Builds the static site into `_site/` |
| `src/backtest.js` | Backtest CLI on real bars |
| `src/sim.js` | Seeded synthetic sessions (SIM mode only) |
| `test/selftest.js` | Engine vs an independent re-implementation of the rules, plus paper-loop restart tests |
| `GET /api/status` | `{ mode, symbol, killed, rules, day }` |
| `GET /events` | SSE stream of `day`, `bar`, `job`, `range`, `signal`, `fill`, `exit`, `skip`, `order`, `error`, `kill` |
| `POST /api/kill` | Trip the kill switch |

| Env var | Default |
|---------|---------|
| `ALPACA_KEY_ID`, `ALPACA_SECRET_KEY` | unset → SIM mode |
| `ALPACA_BASE_URL` | `https://paper-api.alpaca.markets` |
| `ALPACA_FEED` | `iex` (free); `sip` needs an Alpaca data subscription |
| `SYMBOL` | `SPY` |
| `PORT` | `8787` |
| `SIM_MS` | `250` ms per synthetic bar |

The backtest model fills entries at the next bar's open, checks the stop before the target, and leaves out commissions and slippage. Treat its results as optimistic.
