// ORB Ops server: runs the rule engine on a loop, sends paper orders, streams agent events to the 3D office.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createDay, etDate, RULES } from './strategy.js';
import { stepBar } from './pipeline.js';
import { paperTick } from './paper.js';
import { simDay } from './sim.js';
import * as broker from './broker.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DATA_DIR = path.join(ROOT, 'data');
const KILL_FILE = path.join(DATA_DIR, 'KILL');
const PORT = Number(process.env.PORT) || 8787;
const SYMBOL = (process.env.SYMBOL || 'SPY').toUpperCase();
const MODE = broker.configured() ? 'PAPER' : 'SIM';
fs.mkdirSync(DATA_DIR, { recursive: true });

if (MODE === 'PAPER' && !broker.isPaper() && process.env.LIVE_TRADING !== 'I_ACCEPT_THE_RISK') {
  console.error('Refusing to start: ALPACA_BASE_URL is not the paper endpoint and LIVE_TRADING is not set. See README.');
  process.exit(1);
}

let killed = fs.existsSync(KILL_FILE);
let day = null, dayDate = null, equity = 100000, failures = 0;
const clients = new Set();
const history = [];

function emit(e) {
  const ev = { ts: new Date().toISOString(), ...e };
  history.push(ev);
  if (history.length > 800) history.shift();
  const line = `data: ${JSON.stringify(ev)}\n\n`;
  for (const res of clients) res.write(line);
  if (!['job', 'bar'].includes(ev.type)) {
    fs.appendFileSync(path.join(DATA_DIR, `journal-${(dayDate || etDate(Date.now()))}.jsonl`), JSON.stringify(ev) + '\n');
  }
}

async function kill(reason) {
  if (!killed) fs.writeFileSync(KILL_FILE, `${new Date().toISOString()} ${reason}\n`);
  killed = true; // stays killed across restarts until data/KILL is deleted
  // flatten runs on every press: it is idempotent and covers a restart while a position was open
  if (day) for (const e of day.kill()) emit(e);
  emit({ type: 'kill', reason });
  if (MODE === 'PAPER') {
    try { await broker.flatten(SYMBOL); } catch (e) { emit({ type: 'error', message: `flatten failed: ${e.message}` }); }
  }
}

function newDay(date, eq) {
  day = createDay({ equity: eq });
  dayDate = date;
  emit({ type: 'day', date, equity: eq, symbol: MODE === 'SIM' ? 'SIM' : SYMBOL, mode: MODE });
}

// PAPER: poll completed 1-min bars every 20 s. src/paper.js rebuilds the day each tick (restart-safe).
const ctx = {};
async function paperLoop() {
  if (killed) return;
  try {
    await paperTick({ broker, symbol: SYMBOL, ctx, emit });
    day = ctx.day; dayDate = ctx.date;
    failures = 0;
  } catch (e) {
    failures++;
    emit({ type: 'error', message: e.message });
    if (failures >= 2) await kill('two consecutive broker/data errors');
  }
}

// SIM: replay synthetic sessions fast so the office has something to show without keys.
let simSeed = 1, simBars = [], simI = 0;
function simTick() {
  if (killed) return;
  if (simI >= simBars.length) {
    if (day?.state.trade) equity += day.state.trade.pnl;
    simBars = simDay(simSeed++); simI = 0;
    newDay(`sim-${simSeed - 1}`, Math.round(equity * 100) / 100);
  }
  stepBar(day, simBars[simI++], emit);
}

const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.glb': 'model/gltf-binary', '.json': 'application/json' };
const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://x');
  if (url.pathname === '/events') {
    res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' });
    for (const ev of history.filter((h) => h.type !== 'job')) res.write(`data: ${JSON.stringify(ev)}\n\n`);
    clients.add(res);
    req.on('close', () => clients.delete(res));
    return;
  }
  if (url.pathname === '/api/status') {
    res.writeHead(200, { 'content-type': 'application/json' });
    return res.end(JSON.stringify({ mode: MODE, symbol: MODE === 'SIM' ? 'SIM' : SYMBOL, killed, rules: RULES, day: dayDate }));
  }
  if (url.pathname === '/api/kill' && req.method === 'POST') {
    await kill('manual kill switch');
    res.writeHead(200, { 'content-type': 'application/json' });
    return res.end(JSON.stringify({ killed: true }));
  }
  // static: public/ and the shared engine modules in src/
  const rel = url.pathname === '/' ? '/index.html' : url.pathname;
  const base = rel.startsWith('/src/') ? ROOT : path.join(ROOT, 'public');
  const file = path.normalize(path.join(base, rel));
  if (!file.startsWith(base) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); return res.end('not found'); }
  res.writeHead(200, { 'content-type': TYPES[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(res);
});

server.listen(PORT, () => {
  console.log(`ORB Ops ${MODE} on http://localhost:${PORT}${killed ? '  [KILLED: delete data/KILL to re-arm]' : ''}`);
  if (MODE === 'PAPER') { paperLoop(); setInterval(paperLoop, 20e3); }
  else setInterval(simTick, Number(process.env.SIM_MS) || 250);
});
