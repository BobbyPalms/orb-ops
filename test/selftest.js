// Self-test: every trade the engine makes must match an independent re-implementation of the rules.
// Run: npm test
import assert from 'node:assert/strict';
import { createDay, RULES, etHHMM } from '../src/strategy.js';
import { simDay } from '../src/sim.js';

const r2 = (x) => Math.round(x * 100) / 100;

// Reference: one array pass, deliberately not sharing code with the engine.
function reference(bars, equity, R = RULES) {
  const day = bars.filter((b) => etHHMM(b.t) >= R.rangeStart);
  const rng = day.filter((b) => etHHMM(b.t) < R.rangeEnd);
  if (!rng.length) return null;
  const hi = Math.max(...rng.map((b) => b.h)), lo = Math.min(...rng.map((b) => b.l));
  const i = day.findIndex((b) => { const m = etHHMM(b.t); return m >= R.rangeEnd && m < R.entryCutoff && (b.c > hi || b.c < lo); });
  if (i < 0 || i + 1 >= day.length) return null;
  const sig = day[i], long = sig.c > hi, stop = long ? lo : hi, risk = Math.abs(sig.c - stop);
  const qty = Math.floor(Math.min(equity * R.riskPerTrade / risk, equity * R.maxPositionPct / sig.c));
  if (qty < 1) return null;
  const target = r2(long ? sig.c + R.targetR * risk : sig.c - R.targetR * risk), st = r2(stop);
  const f = day[i + 1];
  if (etHHMM(f.t) >= R.flatAt) return null;
  if (long ? (f.o <= st || f.o >= target) : (f.o >= st || f.o <= target)) return null;
  const entry = r2(f.o);
  for (let j = i + 1; j < day.length; j++) {
    const b = day[j];
    const out = (px, reason) => ({ side: long ? 'long' : 'short', qty, entry, stop: st, target, exit: r2(px), reason });
    if (j > i + 1 && etHHMM(b.t) >= R.flatAt) return out(b.o, 'eod');
    if (long ? b.l <= st : b.h >= st) return out(long ? Math.min(b.o, st) : Math.max(b.o, st), 'stop');
    if (long ? b.h >= target : b.l <= target) return out(long ? Math.max(b.o, target) : Math.min(b.o, target), 'target');
    if ((long ? entry - b.c : b.c - entry) > R.maxLossR * risk) return out(b.c, 'maxloss');
  }
  return null;
}

function run(bars, equity) {
  const d = createDay({ equity });
  const orders = [];
  for (const b of bars) for (const e of d.onBar(b)) if (e.type === 'signal' || e.type === 'exit') orders.push(e);
  return { trade: d.state.trade, orders };
}

// 1) Replay 2,000 synthetic days: 100% of engine trades must equal the reference.
let trades = 0;
for (let seed = 1; seed <= 2000; seed++) {
  const bars = simDay(seed);
  const { trade, orders } = run(bars, 100000);
  const ref = reference(bars, 100000);
  const pick = (t) => t && { side: t.side, qty: t.qty, entry: t.entry, stop: t.stop, target: t.target, exit: t.exit, reason: t.reason };
  assert.deepEqual(pick(trade), ref, `seed ${seed}: engine trade differs from rules`);
  assert.ok(orders.filter((o) => o.type === 'signal').length <= 1, `seed ${seed}: more than one entry`);
  if (trade) trades++;
}
assert.ok(trades > 200, `too few trades exercised (${trades})`);

// 2) Hand-built edge cases. Date 2027-01-04 is EST, so ET = UTC-5.
const mk = (min, o, h, l, c) => ({ t: new Date(Date.UTC(2027, 0, 4, 5) + min * 60e3).toISOString(), o, h, l, c }); // min = minutes after 00:00 ET
const flat = (from, to, px) => { const out = []; for (let m = from; m < to; m++) out.push(mk(m, px, px + 0.05, px - 0.05, px)); return out; };
const T = (hm) => +hm.slice(0, 2) * 60 + +hm.slice(3);
assert.equal(etHHMM(mk(T('09:30'), 1, 1, 1, 1).t), '09:30');
assert.equal(etHHMM(mk(T('15:55'), 1, 1, 1, 1).t), '15:55');

// Range 99.95-100.05; long signal close 100.20; next bar touches both stop and target -> stop first.
{
  const bars = [...flat(T('09:30'), T('09:45'), 100), mk(T('09:45'), 100, 100.2, 100, 100.2), mk(T('09:46'), 100.21, 100.9, 99.9, 100.5)];
  const { trade } = run(bars, 100000);
  assert.equal(trade.side, 'long'); assert.equal(trade.reason, 'stop'); assert.equal(trade.exit, 99.95);
}
// Still open at 15:55 -> flat at that bar's open.
{
  const bars = [...flat(T('09:30'), T('09:45'), 100), mk(T('09:45'), 100, 100.2, 100, 100.2), ...flat(T('09:46'), T('15:55'), 100.25), mk(T('15:55'), 100.3, 100.31, 100.29, 100.3)];
  const { trade } = run(bars, 100000);
  assert.equal(trade.reason, 'eod'); assert.equal(trade.exit, 100.3);
}
// No breakout before 11:30 -> no trade.
assert.equal(run(flat(T('09:30'), T('12:00'), 100), 100000).trade, null);
// Kill switch closes the open position at last close and blocks further trading.
{
  const d = createDay({ equity: 100000 });
  for (const b of [...flat(T('09:30'), T('09:45'), 100), mk(T('09:45'), 100, 100.2, 100, 100.2), mk(T('09:46'), 100.21, 100.25, 100.15, 100.22)]) d.onBar(b);
  const ev = d.kill();
  assert.equal(ev[0].reason, 'kill'); assert.equal(d.state.phase, 'DONE');
  assert.deepEqual(d.onBar(mk(T('09:47'), 101, 102, 100, 101.5)), []);
}
// Sizing never exceeds risk budget or position cap.
for (let seed = 1; seed <= 300; seed++) {
  const t = run(simDay(seed), 25000).trade;
  if (!t) continue;
  assert.ok(t.qty * t.risk <= 25000 * RULES.riskPerTrade + 1e-9);
  assert.ok(t.qty * t.signal <= 25000 * RULES.maxPositionPct + 1e-9);
}

// 3) Paper loop (src/paper.js) with a fake broker: a mid-day restart never sends a second order,
//    and a time/safety exit always sends a flatten.
const { paperTick } = await import('../src/paper.js');
function fakeBroker(bars) {
  const calls = { bracket: 0, flatten: 0 };
  let order = null, nowT = 0;
  return {
    calls, setNow: (t) => { nowT = t; },
    clock: async () => ({ timestamp: new Date(nowT).toISOString(), is_open: true }),
    lastEquity: async () => 100000,
    position: async () => null,
    orderByClientId: async () => order,
    bracket: async (o) => { calls.bracket++; order = { id: 'fake', status: 'accepted', ...o }; return order; },
    flatten: async () => { calls.flatten++; },
    bars: async () => bars.filter((b) => Date.parse(b.t) + 60e3 <= nowT),
  };
}
let timeExits = 0;
for (let seed = 1; seed <= 200; seed++) {
  const bars = simDay(seed);
  const expect = run(bars, 100000).trade;
  const br = fakeBroker(bars);
  let ctx = {};
  const ticks = [];
  for (let i = 0; i < bars.length; i += 7) ticks.push(i);
  ticks.push(bars.length - 1);
  for (const i of ticks) {
    if (i === 203) ctx = {}; // simulated restart (new Actions job)
    const now = Date.parse(bars[i].t) + 60e3;
    br.setNow(now);
    await paperTick({ broker: br, symbol: 'SPY', ctx, emit: () => {}, now });
  }
  assert.equal(br.calls.bracket, expect ? 1 : 0, `seed ${seed}: wrong order count`);
  if (expect && ['eod', 'maxloss'].includes(expect.reason)) {
    assert.ok(br.calls.flatten >= 1, `seed ${seed}: time exit without flatten`);
    timeExits++;
  }
}
assert.ok(timeExits > 0, 'no time-exit day exercised');

console.log(`selftest OK: 2000 replay days, ${trades} trades, 100% matched the rules; edge cases passed; paper loop restart-safe (${timeExits} time exits)`);
