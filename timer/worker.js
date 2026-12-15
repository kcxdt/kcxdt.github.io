// KCDT outside timer (Cloudflare Worker, free plan).
// GitHub's own schedule often starts hours late or skips a run, so this Worker asks GitHub to start the
// update on time. It passes if_due=true, so the workflow itself decides: it stops in seconds on a holiday,
// outside the time window, or when today's update is already done. Extra calls are harmless.
//
// Setup (see timer/README.md): secret GH_TOKEN = fine-grained GitHub token for kcxdt/kcxdt.github.io with
// "Actions: Read and write" only. Cron triggers (UTC):
//   5 10,11,13 * * MON-FRI   pre-market brief (06:05 New York summer / winter, plus one retry)
//   40 20,21,23 * * MON-FRI  close update (16:40 New York summer / winter, plus one retry)
//   35 17,19 * * MON-FRI     midday fundamentals refresh (warm.yml; the second one is a retry), plus the
//                            economic data and news refresh (econ.yml), after the 08:30 / 10:00 / 14:00 releases
//   50 13,15 * * MON-FRI     optional: economic data refresh soon after the 08:30 and 10:00 New York releases
// The minute of each trigger says which update it is for, so the hours can change without touching this file.
const REPO = "kcxdt/kcxdt.github.io";

async function start(env, workflow) {
  const res = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${workflow}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "kcdt-timer",
    },
    body: JSON.stringify({ ref: "main", inputs: { if_due: "true" } }),
  });
  if (!res.ok) throw new Error(`${workflow}: GitHub answered ${res.status} ${await res.text()}`);
  console.log(`${workflow}: asked GitHub to start`);
}

export default {
  async scheduled(event, env, ctx) {
    const minute = new Date(event.scheduledTime).getUTCMinutes();
    const workflows = { 5: ["premarket.yml"], 40: ["daily.yml"], 35: ["warm.yml", "econ.yml"], 50: ["econ.yml"] }[minute];
    if (!workflows) {
      console.log(`no update is set for minute ${minute}`);
      return;
    }
    ctx.waitUntil(Promise.all(workflows.map((w) => start(env, w))));
  },
  // Opening the Worker's address never starts an update, so nobody else can start one.
  // /quotes?s=AAPL,MSFT gives prices that are at least 15 minutes old, for the site to show (see quotes()).
  // Add &x=1 for the stock page's 日內交易資訊 (pre-market high/low, open and gap, VWAP, relative volume; see dayFigures()).
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/quotes") return quotes(request, url, ctx);
    return new Response("KCDT timer is running.");
  },
};

// ---------- delayed prices ----------
// Yahoo's 5-minute bars, but only bars that ended 15 or more minutes ago are used, so every price shown is
// delayed by at least 15 minutes (15 to 20). Daily signals on the site still come from the closing prices.
const SITES = ["https://kcxdt.github.io", "http://127.0.0.1:4318", "http://localhost:4318"];
const MAX_SYMBOLS = 25; // the free plan allows 50 outside calls per request; the site asks in groups of 25
const DELAY = 15 * 60;
const MEM = new Map();

async function quotes(request, url, ctx) {
  const origin = request.headers.get("Origin") || "";
  const cors = {
    "Access-Control-Allow-Origin": SITES.includes(origin) ? origin : SITES[0],
    Vary: "Origin",
    "Content-Type": "application/json; charset=utf-8",
  };
  if (request.method === "OPTIONS") return new Response(null, { headers: { ...cors, "Access-Control-Allow-Methods": "GET" } });
  const syms = [...new Set((url.searchParams.get("s") || "").toUpperCase().split(",").map((x) => x.trim())
    .filter((x) => /^[A-Z0-9.^=-]{1,12}$/.test(x)))].sort().slice(0, MAX_SYMBOLS);
  if (!syms.length) return new Response(JSON.stringify({ error: "no symbols" }), { status: 400, headers: cors });
  // Each symbol is kept for a minute in this Worker's memory, so many visitors cause few calls to Yahoo.
  // (Cloudflare's own cache does not work on a workers.dev address, so memory is used instead.)
  const now = Math.floor(Date.now() / 1000);
  const q = {};
  await Promise.all(syms.map(async (s) => {
    const m = MEM.get(s);
    if (m && now - m.t < 60) { q[s] = m.v; return; }
    try {
      const item = await delayed(s, now), last = MEM.get(s);
      if (last?.v && item && (last.v.at > item.at || (last.v.at === item.at && last.t > now))) q[s] = last.v;
      else if (item) { q[s] = item; MEM.set(s, { t: now, v: item }); }
    } catch (e) { console.log(`${s}: ${e.message}`); }
  }));
  // the day figures only when asked for (one stock page), so the watchlist's answer stays small
  if (url.searchParams.get("x") !== "1") for (const s in q) if (q[s] && q[s].x) q[s] = { ...q[s], x: undefined };
  if (MEM.size > 2000) MEM.clear();
  const body = JSON.stringify({ t: now, delay: DELAY, q });
  return new Response(body, { headers: cors });
}

async function delayed(sym, now) {
  const ysym = sym.replace(/\./g, "-"); // BRK.B on the site is BRK-B on Yahoo
  const res = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ysym)}?range=5d&interval=5m&includePrePost=true`,
    { headers: { "User-Agent": "Mozilla/5.0 (compatible; kcdt-quotes)" } });
  if (!res.ok) throw new Error(`Yahoo answered ${res.status}`);
  return pick((await res.json()).chart.result[0], now);
}

// Same equity calendar as kcdt/mkt.py (checked by tests/test_audit.py).
const CLOSED = new Set([
  "2026-01-01","2026-01-19","2026-02-16","2026-04-03","2026-05-25","2026-06-19","2026-07-03",
  "2026-09-07","2026-11-26","2026-12-25","2027-01-01","2027-01-18","2027-02-15","2027-03-26",
  "2027-05-31","2027-06-18","2027-07-05","2027-09-06","2027-11-25","2027-12-24"
]);
const SHORT = new Set(["2026-11-27","2026-12-24","2027-11-26"]);
const nyHour = new Intl.DateTimeFormat("en-GB", {timeZone:"America/New_York", hour:"2-digit",hourCycle:"h23"});
const dayName = d => new Date(d * 86400000).toISOString().slice(0,10);
function previousDay(d) {
  do { --d; } while ([0,6].includes(new Date(d * 86400000).getUTCDay()) || CLOSED.has(dayName(d)));
  return d;
}

// The last bar that ended at least DELAY seconds ago, the regular-session close before it, and which session it was in.
// Exported for the test in tests/test_worker_quotes.mjs.
export function pick(r, now) {
  const source = r?.timestamp, input = r?.indicators?.quote?.[0], gran = 300;
  if (!Array.isArray(source) || !input || !Number.isFinite(now)) return null;
  const barEnd = t => t % gran ? t : t + gran;
  // Keep all fields of a bar together. No future or duplicate bar may enter any aggregate.
  const rows = new Map();
  for (let k=0; k<source.length; k++) {
    const t=source[k], price=input.close?.[k];
    if (!Number.isSafeInteger(t) || t<=0 || barEnd(t)>now-DELAY || !Number.isFinite(price) || price<=0) continue;
    rows.set(t,k);
  }
  if (!rows.size) return null;
  const ts=[...rows.keys()].sort((a,b)=>a-b);
  const fields={};
  for (const key of ["open","high","low","close","volume"]) {
    fields[key]=ts.map(t=>{
      const x=input[key]?.[rows.get(t)];
      return Number.isFinite(x) && (key==="volume" ? x>=0 : x>0) ? x : null;
    });
  }
  const c=fields.close, i=ts.length-1, end=k=>barEnd(ts[k]);
  r={timestamp:ts, indicators:{quote:[fields]}, meta:r.meta};
  // Cache by UTC hour within this response. DST can change between two adjacent sessions.
  const offsets = new Map();
  function local(t) {
    const h = Math.floor(t/3600);
    if (!offsets.has(h)) offsets.set(h, ((Number(nyHour.format(t*1000))-h%24+12)%24-12)*3600);
    return t+offsets.get(h);
  }
  const day = t => Math.floor(local(t)/86400), tod = t => local(t)%86400;
  const reg = r.meta?.currentTradingPeriod?.regular;
  const open = 34200, ends = new Map();
  function closing(t) {
    const date = day(t);
    if (!ends.has(date)) {
      const end = reg && Number.isFinite(reg.start) && Number.isFinite(reg.end) && day(reg.start)===date ? tod(reg.end) : 57600;
      ends.set(date, SHORT.has(dayName(date)) ? 46800 : end);
    }
    return ends.get(date);
  }
  const inReg = t => tod(t)>=open && tod(t)<closing(t);
  const d = day(ts[i]);
  let sess = inReg(ts[i]) ? "reg" : tod(ts[i]) < open ? "pre" : "post";
  // Previous close = last regular-session bar on an earlier day than the price, for pre-market and regular hours;
  // after the close, it is that day's own regular close (so after-hours moves are measured from 16:00).
  const expected = sess === "post" ? d : previousDay(d);
  let base = null;
  for (let j = i; j >= 0; j--) {
    if (c[j] == null || !inReg(ts[j])) continue;
    if (day(ts[j]) === expected && tod(end(j)) === closing(ts[j])) { base = c[j]; break; }
  }
  return { p: round(c[i]), at: end(i), sess, prev: base == null ? null : round(base),
    prevDay: base == null ? null : dayName(expected),
    x: dayFigures(r, i, { day, tod, inReg, open, end }) };
}

// The stock page's 日內交易資訊, from the same 15-minute-old bars as the price (bar i is the last one used):
// pre: [high, low] of the day's pre-market bars (04:00 to 09:30 New York)
// o, hi, lo: regular session open and high / low so far; vwap: volume-weighted average price of the regular session
//   so far, from each bar's (high + low + close) / 3; vol: its volume so far
// rv: vol divided by the average volume of the earlier days in Yahoo's 5 days up to the same time of day (rvn days)
// Yahoo's 5-minute bars miss a few odd-lot and auction trades, so these are close to, not exactly, the exchange's.
function dayFigures(r, i, { day: dayOf, tod, inReg, open, end }) {
  const ts = r.timestamp, Q = r.indicators.quote[0] || {}, d = dayOf(ts[i]);
  const H = Q.high || [], L = Q.low || [], C = Q.close || [], O = Q.open || [], V = Q.volume || [];
  let pre = null, o = null, hi = null, lo = null, pv = 0, vol = 0, missingVolume = false;
  for (let k = 0; k <= i; k++) {
    if (dayOf(ts[k]) !== d || C[k] == null) continue;
    const h = H[k] ?? C[k], l = L[k] ?? C[k];
    if (tod(ts[k]) >= 14400 && tod(ts[k]) < open) {
      pre = pre ? [Math.max(pre[0], h), Math.min(pre[1], l)] : [h, l];
    } else if (inReg(ts[k])) {
      if (tod(ts[k]) === open) o = O[k] ?? null;
      hi = hi == null ? h : Math.max(hi, h); lo = lo == null ? l : Math.min(lo, l);
      if (V[k] == null) missingVolume = true;
      vol += V[k] || 0; pv += ((h + l + C[k]) / 3) * (V[k] || 0);
    }
  }
  // relative volume: earlier days' regular volume up to the same time of day as the last bar used
  let rv = null, rvn = 0;
  if (o != null && !missingVolume) {
    const upto = inReg(ts[i]) ? tod(end(i)) : Infinity, by = new Map();
    for (let k = 0; k < ts.length; k++) {
      const dk = dayOf(ts[k]);
      if (dk >= d || !inReg(ts[k]) || tod(end(k)) > upto) continue;
      by.set(dk, (by.get(dk) ?? 0) + (V[k] ?? NaN));
    }
    const past = [...by.values()].filter((x) => x > 0);
    rvn = past.length;
    if (rvn) rv = vol / (past.reduce((a, b) => a + b, 0) / rvn);
  }
  const R = (x) => Number.isFinite(x) ? round(x) : null;
  return { pre: pre && [R(pre[0]), R(pre[1])], o: R(o), hi: R(hi), lo: R(lo), vwap: vol && !missingVolume ? R(pv / vol) : null, vol: missingVolume ? null : vol,
    rv: Number.isFinite(rv) ? Math.round(rv * 100) / 100 : null, rvn };
}
const round = (x) => Math.round(x * 10000) / 10000;
