// Backtest the ORB rules on real historical 1-min bars from Alpaca's data API.
// Usage: node src/backtest.js SPY 2026-11-02 2026-11-27   (needs ALPACA_KEY_ID / ALPACA_SECRET_KEY)
import { createDay, etDate } from './strategy.js';
import * as broker from './broker.js';

const [symbol = 'SPY', from, to] = process.argv.slice(2);
if (!from || !to || !broker.configured()) {
  console.error('usage: ALPACA_KEY_ID=.. ALPACA_SECRET_KEY=.. node src/backtest.js SYMBOL YYYY-MM-DD YYYY-MM-DD');
  process.exit(1);
}

const bars = await broker.bars(symbol, `${from}T00:00:00Z`, `${to}T23:59:59Z`);
const byDay = new Map();
for (const b of bars) { const d = etDate(b.t); if (!byDay.has(d)) byDay.set(d, []); byDay.get(d).push(b); }

let equity = Number(process.env.BACKTEST_EQUITY) || 100000;
const start = equity;
let peak = equity, maxDD = 0, wins = 0;
const trades = [];
for (const [date, dayBars] of byDay) {
  const day = createDay({ equity });
  for (const b of dayBars) day.onBar(b);
  const t = day.state.trade;
  if (!t) continue;
  equity += t.pnl; peak = Math.max(peak, equity); maxDD = Math.max(maxDD, (peak - equity) / peak);
  if (t.pnl > 0) wins++;
  trades.push({ date, side: t.side, qty: t.qty, entry: t.entry, stop: t.stop, target: t.target, exit: t.exit, reason: t.reason, pnl: t.pnl });
}
console.table(trades);
console.log({
  symbol, from, to, days: byDay.size, trades: trades.length,
  winRate: trades.length ? +(wins / trades.length * 100).toFixed(1) : 0,
  pnl: +(equity - start).toFixed(2), returnPct: +((equity / start - 1) * 100).toFixed(2), maxDrawdownPct: +(maxDD * 100).toFixed(2),
  note: 'fills at next-bar open, stop checked before target, no commissions or slippage modeled',
});
