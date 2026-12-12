/* Static dashboard for saved results. No backend, no live exchange connection, no credentials.
   All text from data files is inserted with textContent (data is untrusted). */
"use strict";

const $page = document.getElementById("page");
const $tip = document.getElementById("tooltip");
const cache = {};
const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)"];
let MANIFEST = null;

/* ---------- utilities ---------- */
async function getJSON(path) {
  if (path in cache) return cache[path];
  try {
    const r = await fetch("data/" + path, { cache: "no-store" });
    cache[path] = r.ok ? await r.json() : null;
  } catch (e) { cache[path] = null; }
  return cache[path];
}
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
}
const isNum = (v) => typeof v === "number" && isFinite(v);
const fmtNum = (v, d = 2) => isNum(v) ? v.toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: Math.min(d, 2) }) : "–";
const fmtPct = (v, d = 2) => isNum(v) ? (v * 100).toFixed(d) + "%" : "–";
const fmtBps = (v) => isNum(v) ? v.toFixed(1) + " bps" : "–";
const fmtTs = (ms) => isNum(ms) ? new Date(ms).toISOString().replace("T", " ").slice(0, 19) + "Z" : (ms || "–");
function age(iso) {
  if (!iso) return "–";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (!isFinite(s)) return "–";
  if (s < 90) return Math.round(s) + " s ago";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 172800) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days ago";
}
function signed(v, f = fmtNum) { return el("span", { class: isNum(v) ? (v > 0 ? "pos" : v < 0 ? "neg" : "") : "" }, f(v)); }
function status(kind, label) {   // status colour always with a label (never colour alone)
  const icon = { good: "✓", warning: "!", serious: "!", critical: "✕", neutral: "·" }[kind] || "·";
  return el("span", { class: "status st-" + kind }, el("span", { class: "dot", "aria-hidden": "true" }), icon + " " + label);
}
const stKind = (s) => ({ connected: "good", ok: "good", PASS: "good", running: "good", partial: "warning", degraded: "warning",
  skipped: "neutral", not_tested: "neutral", not_implemented: "neutral", restricted: "serious", failed: "critical", FAIL: "critical",
  no_data: "neutral", completed: "neutral", halted: "critical" }[s] || "neutral");
function tile(label, value, hint) {
  return el("div", { class: "card tile" }, el("div", { class: "label" }, label), el("div", { class: "value" }, value), hint ? el("div", { class: "hint" }, hint) : null);
}
function empty(msg) { return el("div", { class: "empty" }, msg); }
function table(cols, rows, onClick) {
  if (!rows || !rows.length) return empty("No rows.");
  const thead = el("thead", {}, el("tr", {}, cols.map((c) => el("th", { class: c.num ? "num" : "", scope: "col" }, c.label))));
  const tbody = el("tbody", {}, rows.map((r) => {
    const tr = el("tr", onClick ? { class: "clickable", tabindex: "0", onclick: () => onClick(r), onkeydown: (e) => { if (e.key === "Enter") onClick(r); } } : {},
      cols.map((c) => {
        const v = c.get ? c.get(r) : r[c.key];
        const out = c.fmt ? c.fmt(v, r) : (v == null ? "–" : isNum(v) && !Number.isInteger(v) ? fmtNum(v, 4) : v);
        return el("td", { class: c.num ? "num" : "" }, out instanceof Node ? out : String(out));
      }));
    return tr;
  }));
  return el("div", { class: "table-wrap" }, el("table", {}, thead, tbody));
}
function kv(obj, keys) {
  return table([{ key: "k", label: "Field" }, { key: "v", label: "Value" }],
    (keys || Object.keys(obj || {})).map((k) => ({ k, v: typeof obj[k] === "object" && obj[k] !== null ? JSON.stringify(obj[k]) : (isNum(obj[k]) ? fmtNum(obj[k], 6) : obj[k]) })));
}
function freshness(generated, label) {
  return el("p", { class: "sub" }, `${label || "Saved result"} generated ${generated || "unknown"} (${age(generated)}). Snapshot, not live data.`);
}

/* ---------- line chart: thin 2px lines, recessive grid, crosshair + tooltip, legend for >=2 series ---------- */
function lineChart(series, { yFmt = fmtNum, xFmt = null, height = 240, yLabel = "", zeroLine = false } = {}) {
  series = series.filter((s) => s.points && s.points.length);
  if (!series.length) return empty("No data points for this chart.");
  const W = 900, H = height, m = { l: 64, r: 16, t: 10, b: 28 };
  const xs = series.flatMap((s) => s.points.map((p) => p[0])), ys = series.flatMap((s) => s.points.map((p) => p[1])).filter(isNum);
  let x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (zeroLine) { y0 = Math.min(y0, 0); y1 = Math.max(y1, 0); }
  if (x1 === x0) x1 = x0 + 1; if (y1 === y0) { y1 += Math.abs(y1) * 0.01 + 1e-9; y0 -= Math.abs(y0) * 0.01 + 1e-9; }
  const pad = (y1 - y0) * 0.06; y0 -= pad; y1 += pad;
  const X = (v) => m.l + (v - x0) / (x1 - x0) * (W - m.l - m.r), Y = (v) => H - m.b - (v - y0) / (y1 - y0) * (H - m.t - m.b);
  const NS = "http://www.w3.org/2000/svg";
  const s = (tag, a) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(a)) n.setAttribute(k, v); return n; };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": yLabel || "chart" });
  for (let i = 0; i <= 4; i++) {
    const v = y0 + (y1 - y0) * i / 4, y = Y(v);
    svg.append(s("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, stroke: "var(--grid)", "stroke-width": 1 }));
    const t = s("text", { x: m.l - 6, y: y + 4, "text-anchor": "end", "font-size": 11, fill: "var(--text-secondary)" }); t.textContent = yFmt(v); svg.append(t);
  }
  for (let i = 0; i <= 4; i++) {
    const v = x0 + (x1 - x0) * i / 4;
    const t = s("text", { x: X(v), y: H - 8, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle", "font-size": 11, fill: "var(--text-secondary)" });
    t.textContent = xFmt ? xFmt(v) : new Date(v).toISOString().slice(0, 16).replace("T", " "); svg.append(t);
  }
  if (zeroLine && y0 < 0 && y1 > 0) svg.append(s("line", { x1: m.l, x2: W - m.r, y1: Y(0), y2: Y(0), stroke: "var(--text-secondary)", "stroke-width": 1 }));
  series.forEach((ser, i) => {
    const d = ser.points.filter((p) => isNum(p[1])).map((p, j) => (j ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1)).join("");
    svg.append(s("path", { d, fill: "none", stroke: SERIES[i % 3], "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  });
  const hair = s("line", { y1: m.t, y2: H - m.b, stroke: "var(--text-secondary)", "stroke-width": 1, visibility: "hidden" });
  svg.append(hair);
  const hit = s("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent", tabindex: 0 });
  svg.append(hit);
  const nearest = (pts, x) => { let lo = 0, hi = pts.length - 1; while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (pts[mid][0] < x) lo = mid; else hi = mid; }
    return Math.abs(pts[lo][0] - x) <= Math.abs(pts[hi][0] - x) ? pts[lo] : pts[hi]; };
  const show = (clientX, clientY) => {
    const r = svg.getBoundingClientRect();
    const xv = x0 + ((clientX - r.left) / r.width * W - m.l) / (W - m.l - m.r) * (x1 - x0);
    const p0 = nearest(series[0].points, xv);
    hair.setAttribute("x1", X(p0[0])); hair.setAttribute("x2", X(p0[0])); hair.setAttribute("visibility", "visible");
    $tip.replaceChildren(el("div", {}, xFmt ? xFmt(p0[0]) : fmtTs(p0[0])), ...series.map((ser, i) => {
      const p = nearest(ser.points, p0[0]);
      return el("div", { class: "row" }, el("span", { class: "key", style: `background:${SERIES[i % 3]}` }), el("strong", {}, yFmt(p[1])), " ", ser.name);
    }));
    $tip.hidden = false;
    $tip.style.left = Math.min(clientX + 14, innerWidth - 240) + "px"; $tip.style.top = (clientY + 14) + "px";
  };
  hit.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  hit.addEventListener("pointerleave", () => { $tip.hidden = true; hair.setAttribute("visibility", "hidden"); });
  hit.addEventListener("focus", () => { const r = svg.getBoundingClientRect(); show(r.right - 20, r.top + 20); });
  hit.addEventListener("blur", () => { $tip.hidden = true; hair.setAttribute("visibility", "hidden"); });
  const legend = series.length >= 2 ? el("div", { class: "legend" }, series.map((ser, i) => el("span", {}, el("span", { class: "key", style: `background:${SERIES[i % 3]}` }), ser.name))) : null;
  return el("div", { class: "chart" }, legend, svg);
}
const curvePts = (curve, col = 1) => (curve || []).map((c) => [c[0], c[col]]);
function drawdownPts(curve) { let pk = -Infinity; return (curve || []).map((c) => { pk = Math.max(pk, c[1]); return [c[0], c[1] / pk - 1]; }); }

/* ---------- metrics block shared by research/backtests/paper ---------- */
function metricTiles(m) {
  if (!m) return empty("No metrics.");
  return el("div", { class: "grid" },
    tile("Net PnL", signed(m.net_pnl), "gross " + fmtNum(m.gross_pnl)),
    tile("ROI", signed(m.roi, fmtPct), m.annualized_return != null ? "annualized " + fmtPct(m.annualized_return) : "annualized: period too short"),
    tile("Trades", String(m.trades ?? 0), `${m.wins ?? 0} wins / ${m.losses ?? 0} losses`),
    tile("Win rate", fmtPct(m.win_rate, 1), "profit factor " + fmtNum(m.profit_factor)),
    tile("Max drawdown", fmtPct(m.max_drawdown), "current " + fmtPct(m.current_drawdown)),
    tile("Sharpe / Sortino", `${fmtNum(m.sharpe)} / ${fmtNum(m.sortino)}`, m.sharpe_note || "daily, annualized √365"),
    tile("Fees / slippage", `${fmtNum(m.fees)} / ${fmtNum(m.slippage)}`, "financing " + fmtNum(m.financing)),
    tile("Avg win / loss", `${fmtNum(m.avg_win, 4)} / ${fmtNum(m.avg_loss, 4)}`, "reward:risk " + fmtNum(m.reward_risk)),
    tile("Exposure", fmtPct(m.avg_exposure, 1), "time in market " + fmtPct(m.time_in_market, 1)),
    tile("$100 example", fmtNum(m.capital_examples?.["100"]?.final_equity), "linear scaling; see note"),
    m.arb_net_pnl != null ? tile("Arbitrage PnL", signed(m.arb_net_pnl, (x) => fmtNum(x, 4)), "inventory mark-to-market " + fmtNum(m.inventory_mtm_pnl, 4)) : null);
}

/* ---------- pages ---------- */
const PAGES = {
  async overview() {
    const [con, paper, jobs, plat, cov] = await Promise.all([getJSON("connectivity/connectivity.json"), getJSON("paper/index.json"),
      getJSON("status.json"), getJSON("config/platform.json"), getJSON("history/coverage.json")]);
    const ex = con ? Object.values(con.exchanges || {}) : [];
    const slots = paper ? Object.entries(paper.slots || {}) : [];
    const states = await Promise.all((MANIFEST.paper_slots || []).map((p) => getJSON(p)));
    const eq = states.reduce((a, s) => a + (s?.equity || 0), 0), cap = states.reduce((a, s) => a + (s?.capital || 0), 0);
    const real = states.reduce((a, s) => a + (s?.realized_pnl || 0), 0);
    const unreal = states.reduce((a, s) => a + (s?.unrealized_pnl || 0), 0);
    const dd = Math.min(0, ...states.map((s) => s?.metrics?.current_drawdown ?? 0));
    const out = [el("h1", {}, "Overview"), el("p", { class: "sub" }, MANIFEST.notice + " Built " + MANIFEST.built + ".")];
    out.push(el("div", { class: "grid" },
      tile("System", MANIFEST.paper_running ? status("good", "paper job running") : status("neutral", "no job running"), "per last saved state"),
      tile("Enabled exchanges", String(plat?.universe?.exchanges?.length ?? "–"), "configs/platform.json"),
      tile("Connected (REST)", String(ex.filter((r) => r.status === "connected").length), con ? "tested " + age(con.generated) : "no connectivity run yet"),
      tile("Restricted / failed", String(ex.filter((r) => ["restricted", "failed"].includes(r.status)).length), "see Exchanges"),
      tile("Paper strategies", String(slots.length), slots.map(([k]) => k).join(", ") || "none started"),
      tile("Paper capital", fmtNum(cap), "equity " + fmtNum(eq)),
      tile("Realized / unrealized", `${fmtNum(real, 4)} / ${fmtNum(unreal, 4)}`, "quote currency of each account"),
      tile("Overall ROI", signed(cap ? eq / cap - 1 : null, fmtPct), "current drawdown " + fmtPct(dd)),
      tile("Stored candles", fmtNum(cov?.total_candles, 0), cov ? "updated " + age(cov.generated) : "no history collected yet")));
    out.push(el("h2", {}, "Jobs"));
    out.push(table([{ key: "job", label: "Workflow" }, { key: "state", label: "State", fmt: (v) => status(stKind(v), v) }, { key: "updated", label: "Updated" },
      { key: "age", label: "Age" }], Object.entries(jobs?.jobs || {}).map(([job, j]) => ({ job, ...j, age: age(j.updated) }))));
    const xs = states.find((s) => s?.opportunities);
    out.push(el("h2", {}, "Recent opportunities (saved)"));
    out.push(xs ? oppTable(xs.opportunities.slice(-10).reverse(), paper) : empty("No paper cross-exchange run saved yet."));
    out.push(el("h2", {}, "Recent paper trades"));
    const trades = states.flatMap((s) => (s?.trades || []).map((t) => ({ ...t, slot: s.name }))).sort((a, b) => b.close_ts - a.close_ts).slice(0, 10);
    out.push(tradeTable(trades, true));
    return out;
  },

  async exchanges() {
    const con = await getJSON("connectivity/connectivity.json");
    const paper = await getJSON("paper/index.json");
    if (!con) return [el("h1", {}, "Exchange monitor"), empty("No connectivity report yet. Run the 'Crypto exchange connectivity test' workflow.")];
    const rows = Object.entries(con.exchanges).map(([id, r]) => ({ id, ...r, latency: r.steps?.health?.detail?.latency_ms ?? r.steps?.ticker?.latency_ms,
      errors: Object.entries(r.steps || {}).filter(([, s]) => !s.ok).map(([k, s]) => `${k}: ${s.category}`).join("; ") }));
    const out = [el("h1", {}, "Exchange monitor"), freshness(con.generated, "Connectivity test")];
    out.push(table([
      { key: "id", label: "Exchange" }, { key: "status", label: "REST", fmt: (v) => status(stKind(v), v) },
      { get: (r) => r.ws?.status, label: "WebSocket", fmt: (v) => status(stKind(v), v || "not tested") },
      { key: "latency", label: "API latency ms", num: true, fmt: (v) => fmtNum(v, 0) },
      { key: "total_markets", label: "Markets", num: true, fmt: (v) => fmtNum(v, 0) },
      { key: "spot_pairs", label: "Active spot pairs", num: true, fmt: (v, r) => v == null ? "–" : fmtNum(v, 0) + (r.spot_pairs_unknown_status ? ` (+${r.spot_pairs_unknown_status} status unknown)` : "") },
      { get: () => con.generated, label: "Last successful test", fmt: (v) => v }, { get: () => age(con.generated), label: "Freshness" },
      { key: "errors", label: "Errors", fmt: (v) => v || "none" }], rows));
    if (con.disabled?.length) out.push(el("p", { class: "sub" }, "Disabled in config: " + con.disabled.join(", ")));
    if (paper?.health) {
      out.push(el("h2", {}, "Live data health during the last paper run"), freshness(paper.updated, "Paper run"));
      out.push(table([{ key: "ex", label: "Exchange" }, { key: "source", label: "Source" }, { key: "valid_books", label: "Valid books", num: true },
        { key: "rest_ok", label: "REST ok", num: true }, { key: "rest_errors", label: "REST errors", num: true },
        { key: "latency_ms", label: "Latency ms", num: true }, { get: (r) => r.ws?.status, label: "WS" }, { key: "last_error", label: "Last error" }],
        Object.entries(paper.health).map(([ex, h]) => ({ ex, ...h }))));
    }
    return out;
  },

  async arbitrage() {
    const paper = await getJSON("paper/index.json");
    const xp = (MANIFEST.paper_slots || []).find((p) => p.includes("xarb"));
    const st = xp ? await getJSON(xp) : null;
    const ridx = await getJSON("research/index.json");
    const out = [el("h1", {}, "Arbitrage monitor")];
    out.push(el("p", { class: "sub" }, "Opportunities are only shown as ACTIVE while a paper job is running and the book behind them is fresh. Everything else is a saved, historical record."));
    if (st?.opportunities) { out.push(freshness(st.updated, "Paper cross-exchange state")); out.push(oppTable(st.opportunities.slice().reverse(), paper)); }
    else out.push(empty("No cross-exchange paper run saved yet. Start the 'Paper trading' workflow with strategy xarb."));
    const xr = (ridx?.items || []).find((i) => i.family === "xarb");
    if (xr) {
      const rep = await getJSON(`research/${xr.id}.json`);
      const pairs = rep?.indicative?.pairs || [];
      out.push(el("h2", {}, "Indicative candle divergence (NOT executable)"), el("p", { class: "sub" }, rep?.indicative?.label || ""));
      out.push(table([{ key: "instrument", label: "Instrument" }, { key: "exchange_a", label: "A" }, { key: "exchange_b", label: "B" },
        { key: "bars", label: "Bars", num: true }, { key: "median_abs_gap_bps", label: "Median |gap|", num: true, fmt: fmtBps },
        { key: "p95_abs_gap_bps", label: "p95 |gap|", num: true, fmt: fmtBps }, { key: "round_trip_cost_bps", label: "Cost", num: true, fmt: fmtBps },
        { key: "frac_bars_gap_exceeds_cost", label: "Bars gap > cost", num: true, fmt: (v) => fmtPct(v, 2) }], pairs.slice(0, 50)));
    }
    return out;
  },

  async research(arg) {
    const idx = await getJSON("research/index.json");
    if (arg) return researchDetail(arg);
    const out = [el("h1", {}, "Strategy research"), el("p", { class: "sub" }, "Each run researches one family separately. Every tested configuration, failed ones included, is kept in the report.")];
    if (!idx?.items?.length) return out.concat(empty("No research runs yet. Run the 'Strategy research' workflow after collecting history."));
    out.push(table([{ key: "id", label: "Run" }, { key: "family", label: "Family" }, { key: "status", label: "Status", fmt: (v) => status(stKind(v), v || "–") },
      { key: "verdict", label: "Verdict", fmt: (v) => status(stKind((v || "").split(":")[0].split(" ")[0]), v || "–") },
      { key: "exchange", label: "Exchange" }, { key: "timeframe", label: "TF" }, { key: "candles_available", label: "Candles", num: true, fmt: (v) => fmtNum(v, 0) },
      { key: "generated", label: "Generated" }], idx.items, (r) => { location.hash = "#research/" + r.id; }));
    return out;
  },

  async backtests(arg) {
    if (arg) return backtestDetail(arg);
    const idx = await getJSON("backtests/index.json");
    const out = [el("h1", {}, "Backtesting"), el("p", { class: "sub" }, "Backtests run in GitHub Actions on stored data. Build a run below, then compare saved results.")];
    out.push(runForm());
    out.push(el("h2", {}, "Saved backtests"));
    if (!idx?.items?.length) return out.concat(empty("No backtests saved yet."));
    const chosen = new Set();
    const cmp = el("div", {});
    const doCompare = async () => {
      const docs = await Promise.all([...chosen].slice(0, 3).map((id) => getJSON(`backtests/${id}.json`)));
      // runs can cover different periods, so the x axis is elapsed share of each run's own period (0-100%)
      cmp.replaceChildren(docs.length ? lineChart(docs.map((d) => {
        const c = curvePts(d.equity_curve), t0 = c[0]?.[0], t1 = c[c.length - 1]?.[0];
        return { name: `${d.id} ${d.strategy || ""} (${d.metrics?.start?.slice(0, 10)} → ${d.metrics?.end?.slice(0, 10)})`,
          points: c.map((p) => [t1 > t0 ? (p[0] - t0) / (t1 - t0) * 100 : 0, p[1] / c[0][1] * 100]) };
      }), { yLabel: "Equity indexed to 100", yFmt: (v) => fmtNum(v, 1), xFmt: (v) => v.toFixed(0) + "% of period" })
        : empty("Tick up to 3 backtests to compare (equity indexed to 100, x = elapsed share of each run's period)."));
    };
    out.push(table([{ label: "Compare", get: (r) => r.id, fmt: (id) => el("input", { type: "checkbox", "aria-label": "compare " + id,
        onclick: (e) => { e.stopPropagation(); e.target.checked ? chosen.add(id) : chosen.delete(id); doCompare(); } }) },
      { key: "id", label: "Run" }, { key: "family", label: "Family" }, { key: "strategy", label: "Strategy" }, { key: "data_mode", label: "Data" },
      { key: "trades", label: "Trades", num: true }, { key: "roi", label: "ROI", num: true, fmt: (v) => signed(v, fmtPct) },
      { key: "max_drawdown", label: "Max DD", num: true, fmt: (v) => fmtPct(v) }, { key: "sharpe", label: "Sharpe", num: true, fmt: (v) => fmtNum(v) },
      { key: "status", label: "Status" }], idx.items, (r) => { location.hash = "#backtests/" + r.id; }));
    out.push(el("h2", {}, "Comparison"), cmp);
    doCompare();
    return out;
  },

  async paper() {
    const idx = await getJSON("paper/index.json");
    const out = [el("h1", {}, "Paper trading")];
    if (!idx) return out.concat(empty("No paper run saved yet. Start the 'Paper trading' workflow (bounded runtime)."));
    out.push(freshness(idx.updated, "Paper state"), el("p", { class: "sub" }, `Run started ${idx.started}, runtime limit ${idx.minutes} min, stop reason: ${idx.stop_reason || "still running"}.`));
    if (idx.notes?.length) out.push(el("details", {}, el("summary", {}, "Run notes"), el("pre", {}, idx.notes.join("\n"))));
    for (const p of MANIFEST.paper_slots || []) {
      const s = await getJSON(p);
      if (!s) continue;
      out.push(el("h2", {}, s.name + " "), status(s.risk?.halted ? "critical" : s.running ? "good" : "neutral", s.risk?.halted ? "halted: " + s.risk.halted : s.running ? "running" : "stopped (saved)"),
        el("p", { class: "sub" }, s.mode + (s.validated === false ? " — UNVALIDATED candidate" : "")));
      out.push(el("div", { class: "grid" }, tile("Equity", fmtNum(s.equity, 4), "capital " + fmtNum(s.capital)), tile("Realized PnL", signed(s.realized_pnl)),
        tile("Unrealized PnL", s.unrealized_pnl == null ? "n/a" : signed(s.unrealized_pnl), s.unrealized_pnl == null ? "inventory marked in equity" : ""),
        tile("Fees", fmtNum(s.metrics?.fees, 4)), tile("Drawdown", fmtPct(s.metrics?.current_drawdown), "max " + fmtPct(s.metrics?.max_drawdown)),
        tile("Trades", String(s.metrics?.trades ?? 0), "rejected by risk: " + (s.rejected?.length ?? 0))));
      out.push(el("h3", {}, "Equity"), lineChart([{ name: "equity", points: curvePts(s.equity_history) }], { yLabel: "equity" }));
      out.push(el("h3", {}, "Virtual balances"), table([{ get: (r) => r[0], label: "Exchange" }, { get: (r) => r[1], label: "Asset" },
        { get: (r) => r[2], label: "Balance", num: true, fmt: (v) => fmtNum(v, 8) }], s.balances));
      out.push(el("h3", {}, "Open positions"), table([{ key: "id", label: "Trade" }, { key: "legs", label: "Legs", fmt: (v) => JSON.stringify(v) },
        { key: "open_ts", label: "Opened", fmt: fmtTs }], Object.entries(s.open_positions || {}).map(([id, v]) => ({ id, ...v }))));
      out.push(el("h3", {}, "Pending orders"), table([{ key: "id", label: "Order" }, { key: "exchange", label: "Exchange" }, { key: "symbol", label: "Symbol" },
        { key: "side", label: "Side" }, { key: "qty", label: "Qty", num: true, fmt: (v) => fmtNum(v, 8) }], s.pending_orders));
      out.push(el("h3", {}, "Trade history"), tradeTable((s.trades || []).slice().reverse()));
      if (s.rejected?.length) out.push(el("h3", {}, "Risk rejections"), table([{ key: "ts", label: "Time", fmt: fmtTs }, { key: "symbol", label: "Symbol" },
        { key: "side", label: "Side" }, { key: "reason", label: "Reason" }], s.rejected.slice(-30).reverse()));
    }
    return out;
  },

  async config() {
    const [plat, schema] = await Promise.all([getJSON("config/platform.json"), getJSON("config/schema.json")]);
    const out = [el("h1", {}, "Configuration"), el("p", { class: "sub" },
      "Edit and validate here, then apply by committing configs/platform.json or by passing overrides (key=value) to a workflow's 'set' input. A static page cannot change the repository by itself.")];
    if (!plat || !schema) return out.concat(empty("Configuration files missing from this build."));
    const ta = el("textarea", { "aria-label": "platform.json", spellcheck: "false" });
    ta.value = JSON.stringify(plat, null, 2);
    const res = el("div", { role: "status" });
    const validateNow = () => {
      let cfg; try { cfg = JSON.parse(ta.value); } catch (e) { res.replaceChildren(el("p", { class: "errors" }, "JSON syntax error: " + e.message)); return null; }
      const errs = validate(cfg, schema);
      const diff = diffFlat(flatten(plat, schema), flatten(cfg, schema));
      res.replaceChildren(errs.length ? el("ul", { class: "errors" }, errs.map((e) => el("li", {}, e))) : el("p", { class: "ok" }, "✓ Valid configuration."),
        diff.length ? el("div", {}, el("h3", {}, "Changes as workflow overrides"), el("pre", {}, diff.map(([k, v]) => `${k}=${JSON.stringify(v)}`).join("\n"))) : null);
      return errs.length ? null : cfg;
    };
    const dl = () => { const cfg = validateNow(); if (!cfg) return;
      const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(cfg, null, 2) + "\n"], { type: "application/json" })), download: "platform.json" }); a.click(); };
    out.push(el("div", { class: "filters" }, el("button", { type: "button", onclick: validateNow }, "Validate"), el("button", { type: "button", onclick: dl }, "Download validated file"),
      el("button", { type: "button", onclick: () => { ta.value = JSON.stringify(plat, null, 2); validateNow(); } }, "Reset")), res, ta);
    out.push(el("h2", {}, "Rules"), table([{ key: "k", label: "Key" }, { key: "type", label: "Type" }, { key: "range", label: "Allowed" }],
      Object.entries(schema.rules).map(([k, r]) => ({ k, type: r.type, range: [r.enum ? "one of " + r.enum.join(", ") : "", r.min != null ? "min " + r.min : "", r.max != null ? "max " + r.max : ""].filter(Boolean).join("; ") }))));
    return out;
  },
};

/* ---------- shared tables/details ---------- */
function oppTable(opps, paper) {
  const fresh = (o) => paper && !paper.final && (Date.now() - o.ts) < 60000;
  return table([{ key: "ts", label: "Time", fmt: fmtTs }, { key: "instrument", label: "Asset" }, { key: "buy_exchange", label: "Buy on" }, { key: "sell_exchange", label: "Sell on" },
    { key: "buy_price", label: "Buy (ask)", num: true, fmt: (v) => fmtNum(v, 6) }, { key: "sell_price", label: "Sell (bid)", num: true, fmt: (v) => fmtNum(v, 6) },
    { key: "gross_spread_bps", label: "Gross spread", num: true, fmt: fmtBps }, { key: "fees", label: "Fees", num: true, fmt: (v) => fmtNum(v, 5) },
    { key: "slippage_cost", label: "Slippage", num: true, fmt: (v) => fmtNum(v, 5) }, { key: "net_bps", label: "Net edge", num: true, fmt: fmtBps },
    { key: "liquidity_quote", label: "Liquidity", num: true, fmt: (v) => fmtNum(v, 0) }, { key: "net_profit", label: "Est. profit", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 5)) },
    { label: "Status", get: (o) => o, fmt: (o) => fresh(o) && o.class === "A" ? status("good", "active (A)") : status("neutral", `historical ${o.class}${o.reason ? ": " + o.reason : ""}`) }], opps);
}
function tradeTable(trades, withSlot) {
  const cols = [{ key: "close_ts", label: "Closed", fmt: fmtTs }, { key: "trade_id", label: "Trade" },
    { key: "gross_pnl", label: "Gross", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 5)) }, { key: "fees", label: "Fees", num: true, fmt: (v) => fmtNum(v, 5) },
    { key: "slippage", label: "Slippage", num: true, fmt: (v) => fmtNum(v, 5) }, { key: "net_pnl", label: "Net", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 5)) },
    { key: "exit_reason", label: "Exit" }];
  if (withSlot) cols.splice(1, 0, { key: "slot", label: "Strategy" });
  return table(cols, trades);
}
async function backtestDetail(id) {
  const d = await getJSON(`backtests/${id}.json`);
  if (!d) return [empty("Backtest not found.")];
  const out = [el("p", {}, el("a", { href: "#backtests" }, "← all backtests")), el("h1", {}, `${d.strategy || d.family} — ${id}`), freshness(d.generated, "Backtest")];
  if (d.status === "no_data") return out.concat(empty(d.detail));
  out.push(el("p", { class: "sub" }, `Data: ${d.data_mode}. Execution: ${d.execution_model}.`), metricTiles(d.metrics));
  out.push(el("h2", {}, "Equity"), lineChart([{ name: "equity", points: curvePts(d.equity_curve) }]));
  out.push(el("h2", {}, "Drawdown"), lineChart([{ name: "drawdown", points: drawdownPts(d.equity_curve) }], { yFmt: (v) => fmtPct(v, 1), zeroLine: true }));
  if (d.signals?.length) out.push(el("h2", {}, "Spread z-score"), lineChart([{ name: "z", points: d.signals.map((s) => [s[0], s[2]]).filter((p) => isNum(p[1])) }], { zeroLine: true }));
  if (d.regimes && Object.keys(d.regimes).length) out.push(el("h2", {}, "By market condition (at entry)"), table([{ key: "k", label: "Regime" }, { key: "trades", label: "Trades", num: true },
    { key: "net_pnl", label: "Net PnL", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 4)) }, { key: "win_rate", label: "Win rate", num: true, fmt: (v) => fmtPct(v, 1) }],
    Object.entries(d.regimes).map(([k, v]) => ({ k, ...v }))));
  if (d.monte_carlo) out.push(el("h2", {}, "Monte Carlo (trade bootstrap)"), kv({ ...d.monte_carlo.final_pnl, prob_loss: d.monte_carlo.prob_loss, runs: d.monte_carlo.runs }));
  out.push(el("h2", {}, "Trades"), tradeTable((d.trades || []).slice().reverse()));
  if (d.opportunities?.length) out.push(el("h2", {}, "Opportunities seen"), oppTable(d.opportunities.slice(-100).reverse(), null));
  out.push(el("h2", {}, "Assumptions"), el("ul", {}, (d.assumptions || []).map((a) => el("li", {}, a))));
  out.push(el("details", {}, el("summary", {}, "Parameters, fees, risk"), el("pre", {}, JSON.stringify({ params: d.params, fees: d.fees, risk: d.risk, data_sources: d.data_sources }, null, 1))));
  return out;
}
async function researchDetail(id) {
  const r = await getJSON(`research/${id}.json`);
  if (!r) return [empty("Report not found.")];
  const out = [el("p", {}, el("a", { href: "#research" }, "← all research runs")), el("h1", {}, `${r.family} research — ${id}`), freshness(r.generated, "Research report"),
    el("p", {}, status(stKind((r.verdict || "").split(":")[0].split(" ")[0]), r.verdict || r.status || "–"))];
  if (r.family === "statarb") {
    out.push(el("div", { class: "grid" }, tile("Symbols", String(r.symbols?.length ?? 0), `${r.exchange} ${r.timeframe} ${r.quote || ""}`),
      tile("Candles available", fmtNum(r.candles_available, 0)), tile("Candles processed (search)", fmtNum(r.candles_processed_in_search, 0)),
      tile("Pairs tested", String(r.discovery?.tested_pairs ?? 0), `${r.discovery?.valid ?? 0} valid, ${r.discovery?.selected ?? 0} selected`),
      tile("Configs tested", String(r.search?.tasks ?? 0), r.search?.mode || ""), tile("Runtime", fmtNum(r.runtime_s, 1) + " s")));
    if (r.splits) out.push(el("h2", {}, "Chronological splits"), kv(r.splits));
    if (r.discovery) out.push(el("h2", {}, "Pair discovery (training window only)"), kv(Object.fromEntries(Object.entries(r.discovery.rejection_reasons || {}).map(([k, v]) => [k || "(passed all screens)", v]))),
      table([{ key: "y", label: "Y" }, { key: "x", label: "X" }, { key: "corr", label: "Return corr", num: true }, { key: "eg_p", label: "EG p", num: true, fmt: (v) => fmtNum(v, 4) },
        { key: "fdr_q", label: "FDR q", num: true, fmt: (v) => fmtNum(v, 4) }, { key: "half_life", label: "Half-life", num: true }, { key: "beta", label: "β", num: true },
        { key: "status", label: "Status" }, { key: "reason", label: "Reason" }], (r.discovery.pairs || []).map((p) => ({ ...p, y: p.y || p.a, x: p.x || p.b }))));
    if (r.experiments) out.push(el("h2", {}, `All tested configurations (${r.experiments.length})`), table([{ key: "pair", label: "Pair", fmt: (v) => v.join(" ~ ") },
      { key: "params", label: "Params", fmt: (v) => Object.entries(v).map(([k, x]) => `${k}=${x}`).join(" ") }, { key: "oos_trades", label: "WF trades", num: true },
      { key: "oos_net_pnl", label: "WF net", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 4)) }, { key: "fold_positive_frac", label: "Folds +", num: true, fmt: (v) => fmtPct(v, 0) },
      { key: "mean_sharpe", label: "Mean Sharpe", num: true }, { key: "neighbour_stability", label: "Stability", num: true, fmt: (v) => fmtPct(v, 0) },
      { key: "score", label: "Score", num: true, fmt: (v) => isNum(v) ? fmtNum(v, 3) : "ineligible" }], r.experiments.slice(0, 100)));
  } else {
    out.push(el("h2", {}, "Executable research (recorded order books)"), el("p", { class: "sub" }, r.executable?.verdict || r.executable?.detail || ""));
    if (r.executable?.experiments) out.push(table([{ key: "params", label: "Params", fmt: (v) => Object.entries(v).map(([k, x]) => `${k}=${x}`).join(" ") },
      { key: "trades", label: "Trades", num: true }, { key: "arb_net_pnl", label: "Arb net", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 5)) },
      { key: "fees", label: "Fees", num: true, fmt: (v) => fmtNum(v, 5) }, { key: "classes", label: "Classes", fmt: (v) => JSON.stringify(v) }], r.executable.experiments));
    out.push(el("h2", {}, "Indicative candle divergence (NOT executable)"), el("p", { class: "sub" }, r.indicative?.label || ""));
    out.push(table([{ key: "instrument", label: "Instrument" }, { key: "exchange_a", label: "A" }, { key: "exchange_b", label: "B" }, { key: "bars", label: "Bars", num: true },
      { key: "median_abs_gap_bps", label: "Median |gap|", num: true, fmt: fmtBps }, { key: "round_trip_cost_bps", label: "Cost", num: true, fmt: fmtBps },
      { key: "frac_bars_gap_exceeds_cost", label: "Bars gap > cost", num: true, fmt: (v) => fmtPct(v, 2) }], r.indicative?.pairs || []));
  }
  for (const s of r.strategies || []) {
    out.push(el("h2", {}, `#${s.rank || 1} ${s.name}`), el("p", {}, status(stKind(s.verdict.split(" ")[0].replace(":", "")), s.verdict)));
    out.push(el("p", { class: "sub" }, `Test period ${s.metrics?.start} → ${s.metrics?.end} (${fmtNum(s.metrics?.days, 1)} days). Exchange ${s.exchange || Object.keys(s.fees || {}).join(", ")}. ${s.execution_model}`));
    out.push(metricTiles(s.metrics), el("h3", {}, "Research gates"), table([{ key: "g", label: "Gate" }, { key: "ok", label: "Result", fmt: (v) => status(v ? "good" : "critical", v ? "pass" : "fail") }],
      Object.entries(s.gates || {}).map(([g, ok]) => ({ g, ok }))));
    out.push(el("h3", {}, "Test-period equity"), lineChart([{ name: "equity", points: curvePts(s.equity_curve) }]));
    if (s.sensitivity_net_pnl || s.sensitivity_arb_pnl) out.push(el("h3", {}, "Cost sensitivity (net PnL)"), kv(s.sensitivity_net_pnl || s.sensitivity_arb_pnl));
    if (s.pair_statistics) out.push(el("h3", {}, "Pair statistics"), kv(s.pair_statistics));
    if (s.regimes) out.push(el("h3", {}, "By market condition"), table([{ key: "k", label: "Regime" }, { key: "trades", label: "Trades", num: true },
      { key: "net_pnl", label: "Net", num: true, fmt: (v) => signed(v, (x) => fmtNum(x, 4)) }], Object.entries(s.regimes).map(([k, v]) => ({ k, ...v }))));
    out.push(el("details", {}, el("summary", {}, "Parameters and assumptions"), el("pre", {}, JSON.stringify({ params: s.params, fees: s.fees, assumptions: s.assumptions, walk_forward: s.walk_forward }, null, 1))));
  }
  return out;
}
function runForm() {
  const f = (id, label, input) => el("label", {}, label + " ", input);
  const strat = el("select", { id: "bt-s" }, el("option", { value: "statarb" }, "statarb"), el("option", { value: "xarb" }, "xarb"));
  const inputs = { exchange: el("input", { value: "okx", size: 8 }), pair: el("input", { value: "ETH/USDT,BTC/USDT", size: 18 }), timeframe: el("input", { value: "1h", size: 4 }),
    assets: el("input", { value: "BTC,ETH", size: 10 }), start: el("input", { type: "date" }), end: el("input", { type: "date" }), capital: el("input", { value: "100", size: 6 }),
    fee_mult: el("input", { value: "1", size: 4 }), slippage_bps: el("input", { value: "5", size: 4 }) };
  const outp = el("pre", {});
  const update = () => {
    const v = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value.trim()]));
    const args = [`-f strategy=${strat.value}`, ...Object.entries(v).filter(([, x]) => x).map(([k, x]) => `-f ${k}=${x}`)];
    const repo = MANIFEST.repository || "OWNER/REPO";
    outp.textContent = `gh workflow run backtest.yml --ref ${MANIFEST.ref || "<branch>"} ${args.join(" ")}\n\nor open https://github.com/${repo}/actions/workflows/backtest.yml and press "Run workflow" with the same values.`;
  };
  [strat, ...Object.values(inputs)].forEach((i) => i.addEventListener("input", update));
  update();
  return el("div", { class: "card" }, el("h3", {}, "Run a backtest (GitHub Actions)"),
    el("div", { class: "filters" }, f("s", "Strategy", strat), ...Object.entries(inputs).map(([k, i]) => f(k, k.replace("_", " "), i))), outp);
}

/* ---------- router ---------- */
async function route() {
  const [name, arg] = (location.hash.slice(1) || "overview").split("/").map(decodeURIComponent);
  const page = PAGES[name] ? name : "overview";
  document.querySelectorAll("#nav a").forEach((a) => a.setAttribute("aria-current", a.getAttribute("href") === "#" + page ? "page" : "false"));
  $page.style.opacity = "0.5";
  try { $page.replaceChildren(...(await PAGES[page](arg))); }
  catch (e) { $page.replaceChildren(empty("Could not render this page: " + e.message)); console.error(e); }
  $page.style.opacity = "1";
}
document.getElementById("theme").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
});
(async () => {
  MANIFEST = (await getJSON("manifest.json")) || { files: [], paper_slots: [], notice: "No data bundle found (run the report workflow).", built: "never" };
  document.getElementById("notice").textContent = `${MANIFEST.notice} Built ${MANIFEST.built} (${age(MANIFEST.built)}). ${MANIFEST.paper_running ? "A paper job was running at build time." : "No job was running at build time."}`;
  addEventListener("hashchange", route);
  route();
})();
