// GitHub Actions bot. Runs the paper loop for one window of the session and publishes the day's
// events to the bot-data branch (a git worktree at BOTDATA_DIR) for the GitHub Pages site to read.
//   node src/runner.js            trade the current window (09:29-12:58 or 12:58-15:57 ET)
//   node src/runner.js --kill     flatten now and write live/KILL (bot stays off)
//   node src/runner.js --rearm    remove live/KILL
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { etDate, etHHMM } from './strategy.js';
import { paperTick } from './paper.js';
import * as broker from './broker.js';

const DIR = path.resolve(process.env.BOTDATA_DIR || 'botdata');
const LIVE = path.join(DIR, 'live');
const KILL = path.join(LIVE, 'KILL');
const SYMBOL = (process.env.SYMBOL || 'SPY').toUpperCase();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const et = () => etHHMM(Date.now());
const git = (...args) => execFileSync('git', args, { cwd: DIR, stdio: 'pipe' }).toString().trim();

fs.mkdirSync(LIVE, { recursive: true });
const events = [];
const ctx = {};
const emit = (e) => { events.push({ ts: new Date().toISOString(), ...e }); if (e.type !== 'job' && e.type !== 'bar') console.log(e.type, JSON.stringify(e)); };

function remoteKilled() {
  try { git('fetch', '-q', 'origin', 'bot-data'); git('cat-file', '-e', 'origin/bot-data:live/KILL'); return true; } catch { return fs.existsSync(KILL); }
}

// One commit on an orphan branch, force-pushed: the branch never grows a long history.
function publish() {
  if (!ctx.date) return;
  const doc = JSON.stringify({ updated: new Date().toISOString(), mode: 'PAPER', symbol: SYMBOL, date: ctx.date, killed: fs.existsSync(KILL), events });
  fs.writeFileSync(path.join(LIVE, 'today.json'), doc);
  fs.writeFileSync(path.join(LIVE, `${ctx.date}.json`), doc);
  try { git('branch', '-D', 'next'); } catch { /* first publish */ }
  git('checkout', '-q', '--orphan', 'next');
  git('add', '-A');
  git('commit', '-qm', `bot data ${ctx.date} ${et()} ET`);
  git('push', '-qf', 'origin', 'next:bot-data');
}

const arg = process.argv[2];
if (!broker.configured()) { console.error('ALPACA_KEY_ID / ALPACA_SECRET_KEY secrets are not set'); process.exit(1); }
if (!broker.isPaper() && process.env.LIVE_TRADING !== 'I_ACCEPT_THE_RISK') { console.error('Refusing: not the paper endpoint'); process.exit(1); }

if (arg === '--kill' || arg === '--rearm') {
  ctx.date = etDate(Date.now());
  const prev = path.join(LIVE, 'today.json');
  if (fs.existsSync(prev)) { const d = JSON.parse(fs.readFileSync(prev, 'utf8')); if (d.date === ctx.date) events.push(...d.events); }
  if (arg === '--kill') {
    await broker.flatten(SYMBOL);
    fs.writeFileSync(KILL, `${new Date().toISOString()} manual kill switch (GitHub Actions)\n`);
    emit({ type: 'kill', reason: 'manual kill switch (GitHub Actions)' });
  } else {
    fs.rmSync(KILL, { force: true });
    emit({ type: 'error', message: 'kill switch cleared: bot re-armed for the next session' });
  }
  publish();
  process.exit(0);
}

const clk = await broker.clock();
if (!clk.is_open && etDate(clk.next_open) !== etDate(Date.now())) { console.log('market closed today'); process.exit(0); }
const until = et() < '12:50' ? '12:58' : '15:57';
console.log(`window until ${until} ET`);
while (et() < '09:29') await sleep(30e3);

let failures = 0, lastPub = 0;
while (et() < until) {
  if (remoteKilled()) { emit({ type: 'kill', reason: 'live/KILL present on bot-data' }); break; }
  try {
    await paperTick({ broker, symbol: SYMBOL, ctx, emit });
    failures = 0;
  } catch (e) {
    failures++;
    emit({ type: 'error', message: e.message });
    if (failures >= 3) {
      try { await broker.flatten(SYMBOL); } catch (f) { emit({ type: 'error', message: `flatten failed: ${f.message}` }); }
      fs.writeFileSync(KILL, `${new Date().toISOString()} three consecutive broker/data errors\n`);
      emit({ type: 'kill', reason: 'three consecutive broker/data errors' });
      publish();
      process.exit(1);
    }
  }
  if (Date.now() - lastPub > 120e3) { publish(); lastPub = Date.now(); }
  await sleep(20e3);
}
publish();
