// One paper-trading tick. Stateless by design: each tick rebuilds today's engine from all of today's
// completed bars, so a restarted server or a fresh GitHub Actions job lands in exactly the same state.
// Only events from bars not seen before in this process are acted on, and orders are idempotent per day.
import { createDay, etDate } from './strategy.js';
import { stepBar } from './pipeline.js';

export const orderId = (date) => `orb-${date}`;

export async function paperTick({ broker, symbol, ctx, emit, now = Date.now() }) {
  const clk = await broker.clock();
  const today = etDate(clk.timestamp);
  if (ctx.date !== today) {
    Object.assign(ctx, { date: today, seen: 0, day: null, equity: await broker.lastEquity() });
    emit({ type: 'day', date: today, equity: ctx.equity, symbol, mode: 'PAPER' });
    // a position with no order from today is left over from an earlier session (missed 15:55 job): close it
    const pos = await broker.position(symbol);
    if (pos && !(await broker.orderByClientId(orderId(today)))) {
      await broker.flatten(symbol);
      emit({ type: 'error', message: `closed a leftover ${symbol} position (${pos.qty}) from an earlier session` });
    }
  }
  if (!clk.is_open) return false;

  const all = await broker.bars(symbol, new Date(now - 8 * 3600e3).toISOString(), new Date(now).toISOString());
  const bars = all.filter((b) => etDate(b.t) === today && Date.parse(b.t) + 60e3 <= now);
  const day = createDay({ equity: ctx.equity });
  const quiet = () => {};
  for (let i = 0; i < bars.length; i++) {
    const fresh = i >= ctx.seen;
    const evs = stepBar(day, bars[i], fresh ? emit : quiet);
    if (!fresh) continue;
    for (const e of evs) {
      if (e.type === 'signal') {
        const existing = await broker.orderByClientId(orderId(today));
        const o = existing ?? await broker.bracket({ symbol, side: e.side, qty: e.qty, stop: e.stop, target: e.target, id: orderId(today) });
        emit({ type: 'order', id: o.id, status: o.status, side: e.side, qty: e.qty, existing: Boolean(existing) });
      }
      // stop and target are bracket legs held at the broker; time and safety exits are sent from here
      if (e.type === 'exit' && (e.reason === 'eod' || e.reason === 'maxloss')) await broker.flatten(symbol);
    }
  }
  ctx.seen = bars.length;
  ctx.day = day;
  return true;
}
