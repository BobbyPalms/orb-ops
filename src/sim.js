// SIMULATED market data for demo/offline mode. Not real prices; every bar here is synthetic.
import { etHHMM } from './strategy.js';

export function rng(seed) { // mulberry32
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// One synthetic session (09:30-15:59 ET, 390 one-minute bars) starting at price `start`.
export function simDay(seed, start = 100, dateUTC = Date.UTC(2027, 0, 4)) {
  const rand = rng(seed);
  const gauss = () => Math.sqrt(-2 * Math.log(rand() || 1e-9)) * Math.cos(2 * Math.PI * rand());
  let t0 = dateUTC + 14.5 * 3600e3;            // 14:30Z = 09:30 EST
  if (etHHMM(t0) !== '09:30') t0 -= 3600e3;      // EDT dates
  const drift = (rand() - 0.5) * 0.0006;          // per-day trend so some days break out
  const bars = [];
  let p = start;
  for (let i = 0; i < 390; i++) {
    const o = p;
    const c = Math.max(1, o * (1 + drift + gauss() * 0.0009));
    const h = Math.max(o, c) * (1 + rand() * 0.0006);
    const l = Math.min(o, c) * (1 - rand() * 0.0006);
    const r = (x) => Math.round(x * 100) / 100;
    bars.push({ t: new Date(t0 + i * 60e3).toISOString(), o: r(o), h: r(h), l: r(l), c: r(c) });
    p = c;
  }
  return bars;
}
