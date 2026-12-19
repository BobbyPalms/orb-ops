// Opening Range Breakout (ORB) rule engine. Pure: no I/O, no clock, no randomness.
// Shared by the server, the backtest CLI, the self-test and the browser demo.

export const RULES = Object.freeze({
  rangeStart: '09:30',   // opening range = 1-min bars with rangeStart <= ET time < rangeEnd
  rangeEnd: '09:45',
  entryCutoff: '11:30',  // no new signal at or after this ET time
  flatAt: '15:55',       // any open position is closed at the open of the first bar at/after this
  targetR: 2,            // target = signal close +/- targetR * risk
  riskPerTrade: 0.005,   // 0.5% of start-of-day equity at risk per trade
  maxPositionPct: 0.5,   // position notional never above 50% of equity (no leverage)
  maxLossR: 1.5,         // safety net: flatten if open loss exceeds 1.5x planned risk (gaps, failed stops)
});

const etFmt = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const etDateFmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' });
export const etHHMM = (t) => etFmt.format(new Date(t));     // "09:30"
export const etDate = (t) => etDateFmt.format(new Date(t)); // "2026-12-18"

const r2 = (x) => Math.round(x * 100) / 100;

/**
 * One trading day. Feed completed 1-min bars in time order: {t, o, h, l, c}.
 * Returns events: range | signal | fill | exit | skip.
 * Rules (no judgment anywhere):
 *  1. Range = high/low of bars 09:30-09:44 ET.
 *  2. First bar closing above range high (long) or below range low (short), before 11:30 ET, is the signal.
 *  3. Stop = opposite side of the range. Risk = |signal close - stop|. Target = close +/- 2R.
 *  4. Qty = floor(min(equity*0.5% / risk, equity*50% / close)). Qty < 1 -> skip.
 *  5. Fill at next bar open. If that open is already past the stop or target -> skip.
 *  6. Exit at stop or target (stop first if one bar touches both; gap = exit at the open),
 *     at the open of the 15:55 bar, on the 1.5R loss net, or on kill. One trade per day.
 */
export function createDay({ equity, rules = RULES }) {
  const s = { phase: 'RANGE', hi: -Infinity, lo: Infinity, plan: null, pos: null, trade: null, last: null };

  function exit(ev, price, reason, t) {
    const p = s.pos;
    const pnl = r2((p.side === 'long' ? price - p.entry : p.entry - price) * p.qty);
    s.trade = { ...p, exit: r2(price), exitT: t, reason, pnl };
    s.pos = null;
    s.phase = 'DONE';
    ev.push({ type: 'exit', ...s.trade });
  }

  function onBar(bar) {
    const ev = [];
    if (s.phase === 'DONE') return ev;
    const hm = etHHMM(bar.t);
    if (hm < rules.rangeStart) return ev;
    s.last = bar;

    if (s.phase === 'RANGE') {
      if (hm < rules.rangeEnd) {
        s.hi = Math.max(s.hi, bar.h);
        s.lo = Math.min(s.lo, bar.l);
        return ev;
      }
      if (!Number.isFinite(s.hi)) { s.phase = 'DONE'; ev.push({ type: 'skip', reason: 'no range bars' }); return ev; }
      s.phase = 'WATCH';
      ev.push({ type: 'range', hi: s.hi, lo: s.lo, t: bar.t });
    }

    if (s.phase === 'ENTRY') {
      const p = s.plan;
      s.plan = null;
      if (hm >= rules.flatAt) { s.phase = 'DONE'; ev.push({ type: 'skip', reason: 'fill after flat time' }); return ev; }
      const past = p.side === 'long' ? (bar.o <= p.stop || bar.o >= p.target) : (bar.o >= p.stop || bar.o <= p.target);
      if (past) { s.phase = 'DONE'; ev.push({ type: 'skip', reason: 'open gapped past stop/target' }); return ev; }
      s.pos = { ...p, entry: r2(bar.o), entryT: bar.t };
      s.phase = 'IN';
      ev.push({ type: 'fill', ...s.pos });
    }

    if (s.phase === 'IN') {
      const p = s.pos;
      if (hm >= rules.flatAt) { exit(ev, bar.o, 'eod', bar.t); return ev; }
      const long = p.side === 'long';
      const hitStop = long ? bar.l <= p.stop : bar.h >= p.stop;
      const hitTgt = long ? bar.h >= p.target : bar.l <= p.target;
      if (hitStop) { exit(ev, long ? Math.min(bar.o, p.stop) : Math.max(bar.o, p.stop), 'stop', bar.t); return ev; }
      if (hitTgt) { exit(ev, long ? Math.max(bar.o, p.target) : Math.min(bar.o, p.target), 'target', bar.t); return ev; }
      const openLoss = (long ? p.entry - bar.c : bar.c - p.entry) * p.qty;
      if (openLoss > rules.maxLossR * p.risk * p.qty) exit(ev, bar.c, 'maxloss', bar.t);
      return ev;
    }

    if (s.phase === 'WATCH') {
      if (hm >= rules.entryCutoff) { s.phase = 'DONE'; ev.push({ type: 'skip', reason: 'no breakout before cutoff' }); return ev; }
      const side = bar.c > s.hi ? 'long' : bar.c < s.lo ? 'short' : null;
      if (!side) return ev;
      const stop = side === 'long' ? s.lo : s.hi;
      const risk = Math.abs(bar.c - stop);
      const qty = Math.floor(Math.min((equity * rules.riskPerTrade) / risk, (equity * rules.maxPositionPct) / bar.c));
      if (!(qty >= 1)) { s.phase = 'DONE'; ev.push({ type: 'skip', reason: 'size below 1 share' }); return ev; }
      const target = r2(side === 'long' ? bar.c + rules.targetR * risk : bar.c - rules.targetR * risk);
      s.plan = { side, qty, stop: r2(stop), target, risk, signal: bar.c, signalT: bar.t };
      s.phase = 'ENTRY';
      ev.push({ type: 'signal', ...s.plan });
    }
    return ev;
  }

  function kill() {
    const ev = [];
    if (s.pos && s.last) exit(ev, s.last.c, 'kill', s.last.t);
    s.plan = null;
    s.phase = 'DONE';
    return ev;
  }

  return { onBar, kill, state: s };
}
