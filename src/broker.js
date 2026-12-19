// Alpaca REST client (paper trading by default). Keys come only from env vars, never the browser.
const KEY = process.env.ALPACA_KEY_ID;
const SECRET = process.env.ALPACA_SECRET_KEY;
const BASE = process.env.ALPACA_BASE_URL || 'https://paper-api.alpaca.markets';
const DATA = process.env.ALPACA_DATA_URL || 'https://data.alpaca.markets';
const FEED = process.env.ALPACA_FEED || 'iex';

export const configured = () => Boolean(KEY && SECRET);
export const isPaper = () => BASE.includes('paper-api');

async function call(base, path, opt = {}) {
  const r = await fetch(base + path, {
    ...opt,
    headers: { 'APCA-API-KEY-ID': KEY, 'APCA-API-SECRET-KEY': SECRET, 'content-type': 'application/json' },
  });
  const txt = await r.text();
  if (!r.ok) {
    const err = new Error(`${opt.method || 'GET'} ${path} -> ${r.status} ${txt.slice(0, 200)}`);
    err.status = r.status;
    throw err;
  }
  return txt ? JSON.parse(txt) : null;
}

export const clock = () => call(BASE, '/v2/clock');
export const equity = async () => Number((await call(BASE, '/v2/account')).equity);
// equity at the previous close: the same value all day, so every restart sizes trades identically
export const lastEquity = async () => Number((await call(BASE, '/v2/account')).last_equity);

const orNull = (p) => p.catch((e) => { if (e.status === 404) return null; throw e; });
export const orderByClientId = (id) => orNull(call(BASE, `/v2/orders:by_client_order_id?client_order_id=${encodeURIComponent(id)}`));
export const position = (symbol) => orNull(call(BASE, `/v2/positions/${encodeURIComponent(symbol)}`));

export async function bars(symbol, start, end) {
  const out = [];
  let token;
  do {
    const q = new URLSearchParams({ timeframe: '1Min', start, end, limit: '10000', adjustment: 'raw', feed: FEED, sort: 'asc' });
    if (token) q.set('page_token', token);
    const j = await call(DATA, `/v2/stocks/${encodeURIComponent(symbol)}/bars?${q}`);
    for (const b of j.bars || []) out.push({ t: b.t, o: b.o, h: b.h, l: b.l, c: b.c });
    token = j.next_page_token;
  } while (token);
  return out;
}

// One market entry with attached take-profit and stop-loss legs; client_order_id makes it idempotent per day.
export const bracket = ({ symbol, side, qty, stop, target, id }) =>
  call(BASE, '/v2/orders', {
    method: 'POST',
    body: JSON.stringify({
      symbol, qty: String(qty), side: side === 'long' ? 'buy' : 'sell', type: 'market', time_in_force: 'gtc', // gtc: stop leg survives if the 15:55 flatten job never runs
      order_class: 'bracket', take_profit: { limit_price: target.toFixed(2) }, stop_loss: { stop_price: stop.toFixed(2) },
      client_order_id: id,
    }),
  });

export async function flatten(symbol) {
  await call(BASE, '/v2/orders', { method: 'DELETE' }); // cancel open legs first
  try {
    await call(BASE, `/v2/positions/${encodeURIComponent(symbol)}`, { method: 'DELETE' });
  } catch (e) {
    if (e.status !== 404) throw e; // 404 = already flat
  }
}
