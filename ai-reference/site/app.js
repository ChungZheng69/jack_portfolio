/* KitaPay Fraud Ops dashboard.
 *
 * Reads data/kitapay.json: pre-aggregated "cubes" of counts and sums at the grain of the
 * five global filters (month, fraud type, channel, state, risk band) plus one breakdown per
 * chart. Every number on the page is a sum over the cube rows that pass the filters, so the
 * page agrees with the SQL and the Power BI model.
 *
 * One modelling rule worth knowing: the fraud-type filter narrows the FRAUD being counted,
 * not the population. Rates (fraud rate, precision) keep the full denominator, otherwise
 * picking a fraud type would always show 100%. The Power BI measures do the same.
 */
"use strict";

const C = {
  ink: "#E6EDF7", muted: "#8DA2C0", line: "#1E2E4A", page: "#0B1426", panel: "#111D33",
  blue: "#338CED", violet: "#9B7BFF", good: "#4FB3A9", warn: "#FFB84C", bad: "#FF5C5C",
};
// Fraud types in fixed order (validated for colour-blind separation on the dark panel).
const TYPE_COLORS = ["#338CED", "#00A888", "#9B7BFF", "#E24D8B", "#0AAC23"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const FILTER_KEYS = ["typ", "ch", "st", "band"];

let D = null;                       // the data file
const state = { m0: 0, m1: 0, typ: null, ch: null, st: null, band: null, threshold: 30, trend: "rate", ruleSort: { key: "hits", dir: -1 } };
const charts = {};                  // element id -> echarts instance
const tables = {};                  // element id -> { head: [], rows: [] } for the "Table" view
const clickHandlers = {};           // element id -> function(params)

/* ------------------------------------------------------------------ formatting */
const nf0 = new Intl.NumberFormat("en-MY", { maximumFractionDigits: 0 });
const fmtInt = (n) => (n == null || !isFinite(n) ? "–" : nf0.format(n));
const fmtRM = (n) => {
  if (n == null || !isFinite(n)) return "–";
  const a = Math.abs(n);
  if (a >= 1e6) return "RM" + (n / 1e6).toFixed(2) + "M";
  if (a >= 1e4) return "RM" + (n / 1e3).toFixed(0) + "k";
  return "RM" + nf0.format(n);
};
const fmtPct = (x, d = 1) => (x == null || !isFinite(x) ? "–" : (x * 100).toFixed(d) + "%");
const fmt1 = (x) => (x == null || !isFinite(x) ? "–" : x.toFixed(1));
const div = (a, b) => (b ? a / b : null);
const monLabel = (ym) => MON[+ym.slice(5) - 1];
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ------------------------------------------------------------------ cube helpers */
function colIndex(cube) {
  if (!cube._ix) { cube._ix = {}; cube.cols.forEach((c, i) => (cube._ix[c] = i)); }
  return cube._ix;
}

/** Row filter for a cube. opts.ignore: filter keys to skip; opts.all: skip every filter. */
function predicate(cube, opts = {}) {
  const ix = colIndex(cube);
  if (opts.all) return () => true;
  const ignore = new Set(opts.ignore || []);
  const tests = [];
  const m0 = opts.m0 ?? state.m0, m1 = opts.m1 ?? state.m1;
  if ("m" in ix && !ignore.has("m")) { const i = ix.m; tests.push((r) => r[i] >= m0 && r[i] <= m1); }
  for (const k of FILTER_KEYS) {
    if (k in ix && !ignore.has(k) && state[k] != null) { const i = ix[k], v = state[k]; tests.push((r) => r[i] === v); }
  }
  return (r) => tests.every((t) => t(r));
}

/** Sum every measure of a cube over the rows that pass the filters, optionally grouped. */
function sum(name, by = null, opts = {}) {
  const cube = D.cubes[name], ix = colIndex(cube), keep = predicate(cube, opts);
  const meas = cube.cols.filter((c) => !(c in D.dims) && c !== "score");
  const mi = meas.map((m) => ix[m]);
  const zero = () => Object.fromEntries(meas.map((m) => [m, 0]));
  const total = zero(), groups = new Map();
  const bi = by ? ix[by] : null;
  for (const r of cube.rows) {
    if (!keep(r)) continue;
    let g = null;
    if (by) { g = groups.get(r[bi]); if (!g) { g = zero(); groups.set(r[bi], g); } }
    for (let j = 0; j < meas.length; j++) { total[meas[j]] += r[mi[j]]; if (g) g[meas[j]] += r[mi[j]]; }
  }
  return { total, groups };
}

function days(m0 = state.m0, m1 = state.m1) {
  let n = 0;
  for (let i = m0; i <= m1; i++) n += D.meta.days_per_month[D.dims.m[i]] || 0;
  return n;
}

/** Headline numbers for a month window, with typology-safe denominators. */
function core(opts = {}) {
  const w = sum("week", null, opts).total;
  const wAll = sum("week", null, { ...opts, ignore: [...(opts.ignore || []), "typ"] }).total;
  const c = sum("cases", null, opts).total;
  return {
    txns: w.txns, value: w.value, fraud: w.fraud, loss: w.loss, recovered: w.recovered, net: w.loss - w.recovered,
    alerts: w.alerts, rate: div(w.fraud, wAll.txns) * 1e4, precision: div(w.tp, wAll.alerts),
    cases: c.cases, sla: div(c.breached, c.cases), aht: div(c.handle_min, c.cases),
    close_h: div(c.resolution_h, c.cases), recovery: div(c.recovered, c.confirmed_value),
  };
}

/** Comparison windows, mirroring the Power BI logic at month grain:
 *  the selection vs the same number of months before it; if that is outside the data,
 *  the last selected month vs the month before. */
function comparison() {
  const n = state.m1 - state.m0 + 1;
  if (state.m0 - n >= 0) {
    return { cur: [state.m0, state.m1], prev: [state.m0 - n, state.m0 - 1], label: `${rangeLabel(state.m0, state.m1)} vs ${rangeLabel(state.m0 - n, state.m0 - 1)}` };
  }
  if (state.m1 >= 1) {
    return { cur: [state.m1, state.m1], prev: [state.m1 - 1, state.m1 - 1], label: `${rangeLabel(state.m1, state.m1)} vs ${rangeLabel(state.m1 - 1, state.m1 - 1)}` };
  }
  return null;
}
function rangeLabel(a, b) {
  return a === b ? monLabel(D.dims.m[a]) : `${monLabel(D.dims.m[a])}–${monLabel(D.dims.m[b])}`;
}

/* ------------------------------------------------------------------ KPI cards */
/* kind: "rel" = relative %, "pts" = percentage points (for % values), "abs" = absolute units.
   good: "up" | "down" | null (neutral). */
function kpiHTML(label, value, delta) {
  return `<div class="kpi"><div class="l">${esc(label)}</div><div class="v">${value}</div><div class="d">${delta}</div></div>`;
}
function deltaHTML(cur, prev, kind, good, unit = "", label = "") {
  if (cur == null || prev == null || !isFinite(cur) || !isFinite(prev) || (kind === "rel" && !prev)) return "no prior period to compare";
  const d = kind === "rel" ? (cur - prev) / prev : kind === "pts" ? (cur - prev) * 100 : cur - prev;
  const arrow = d > 0.0005 ? "▲" : d < -0.0005 ? "▼" : "●";
  const txt = kind === "rel" ? `${(Math.abs(d) * 100).toFixed(1)}%` : kind === "pts" ? `${Math.abs(d).toFixed(1)} pts` : `${Math.abs(d).toFixed(1)}${unit}`;
  let cls = "", word = "";
  if (good && arrow !== "●") {
    const better = (good === "up") === d > 0;
    cls = better ? "better" : "worse"; word = better ? " better" : " worse";
  }
  return `<span class="${cls}">${arrow} ${txt}${word}</span> · ${esc(label)}`;
}

function renderOverviewKPIs() {
  const all = core();
  const cmp = comparison();
  const cur = cmp ? core({ m0: cmp.cur[0], m1: cmp.cur[1] }) : null;
  const prev = cmp ? core({ m0: cmp.prev[0], m1: cmp.prev[1] }) : null;
  const L = cmp ? cmp.label : "";
  const k = (label, val, key, kind, good, unit) =>
    kpiHTML(label, val, cmp ? deltaHTML(cur[key], prev[key], kind, good, unit, L) : "no prior period to compare");
  document.getElementById("kpis-overview").innerHTML = [
    k("Payment value", fmtRM(all.value), "value", "rel", "up"),
    k("Fraud rate (bps)", fmt1(all.rate), "rate", "abs", "down", " bps"),
    k("Gross fraud loss", fmtRM(all.loss), "loss", "rel", "down"),
    k("Net loss", fmtRM(all.net), "net", "rel", "down"),
    k("Alert precision", fmtPct(all.precision), "precision", "pts", "up"),
    k("SLA breach", fmtPct(all.sla), "sla", "pts", "down"),
  ].join("");

  const byType = sum("week", "typ").groups;
  let top = null, topLoss = 0;
  byType.forEach((g, t) => { if (g.loss > topLoss) { topLoss = g.loss; top = t; } });
  const share = div(topLoss, all.loss);
  const where = describeFilters();
  document.getElementById("headline").textContent = all.loss > 0
    ? `${rangeLabel(state.m0, state.m1)} 2026${where}: fraud cost ${fmtRM(all.net)} net after ${fmtRM(all.recovered)} was held or recovered (gross ${fmtRM(all.loss)}). ` +
      `${D.dims.typ[top]} drove ${fmtPct(share, 0)} of gross loss. Fraud rate ${fmt1(all.rate)} bps; ${fmtInt(all.alerts)} alerts at ${fmtPct(all.precision)} precision.`
    : `${rangeLabel(state.m0, state.m1)} 2026${where}: no fraud loss in this selection. ${fmtInt(all.txns)} transactions, ${fmtInt(all.alerts)} alerts.`;
}

function describeFilters() {
  const parts = [];
  if (state.typ != null) parts.push(D.dims.typ[state.typ]);
  if (state.ch != null) parts.push(D.dims.ch[state.ch]);
  if (state.st != null) parts.push(D.dims.st[state.st]);
  if (state.band != null) parts.push(`${D.dims.band[state.band]} risk`);
  return parts.length ? ` (${parts.join(", ")})` : "";
}

/* ------------------------------------------------------------------ chart plumbing */
const axisStyle = {
  axisLine: { lineStyle: { color: C.line } }, axisTick: { show: false },
  axisLabel: { color: C.muted, fontSize: 11 }, splitLine: { lineStyle: { color: C.line } },
};
function baseOption(extra) {
  return {
    backgroundColor: "transparent", animationDuration: 300,
    textStyle: { color: C.muted, fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif" },
    grid: { left: 8, right: 20, top: 30, bottom: 6, containLabel: true },
    tooltip: {
      trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(141,162,192,0.08)" } },
      backgroundColor: C.page, borderColor: C.line, textStyle: { color: C.ink, fontSize: 12 },
    },
    legend: { show: false, top: 0, right: 0, textStyle: { color: C.muted, fontSize: 11 }, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
    ...extra,
  };
}

/** Draw a chart and remember its data for the table view. */
function draw(id, option, table) {
  tables[id] = table;
  const holder = document.getElementById(id);
  const tbl = holder.parentElement.querySelector(".chart-table");
  if (tbl && !tbl.hidden) tbl.innerHTML = tableHTML(table);
  if (!window.echarts) return;
  if (!charts[id]) {
    charts[id] = echarts.init(holder, null, { renderer: "canvas" });
    charts[id].on("click", (p) => clickHandlers[id] && clickHandlers[id](p));
  }
  charts[id].setOption(option, true);
}

function tableHTML(t) {
  if (!t) return "";
  return `<table class="data"><thead><tr>${t.head.map((h) => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>` +
    t.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("") + "</tbody></table>";
}

/** Add a "Table" toggle to every chart card (accessibility and no-JS-chart fallback). */
function addTableToggles() {
  document.querySelectorAll(".chart").forEach((el) => {
    const fig = el.parentElement;
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "table-toggle"; btn.textContent = "View as table";
    btn.setAttribute("aria-expanded", "false");
    const box = document.createElement("div");
    box.className = "chart-table table-wrap"; box.hidden = true;
    fig.appendChild(box);
    fig.querySelector("figcaption").appendChild(btn);
    btn.addEventListener("click", () => {
      box.hidden = !box.hidden;
      btn.setAttribute("aria-expanded", String(!box.hidden));
      btn.textContent = box.hidden ? "View as table" : "Hide table";
      if (!box.hidden) box.innerHTML = tableHTML(tables[el.id]);
    });
    if (!window.echarts) { el.innerHTML = '<p class="chart-fallback">Chart library not loaded; showing the table.</p>'; el.style.height = "auto"; btn.click(); }
  });
}

const dim = (selected, i) => (selected == null || selected === i ? 1 : 0.3);
const barItem = (value, color, opacity = 1) => ({ value, itemStyle: { color, opacity } });

/* ------------------------------------------------------------------ 1 Overview charts */
const TREND = {
  rate: { label: "Fraud rate (bps)", f: (w, a) => div(w.fraud, a.txns) * 1e4, fmt: fmt1 },
  loss: { label: "Gross loss", f: (w) => w.loss, fmt: fmtRM },
  net: { label: "Net loss", f: (w) => w.loss - w.recovered, fmt: fmtRM },
  alerts: { label: "Alerts", f: (w) => w.alerts, fmt: fmtInt },
  precision: { label: "Alert precision", f: (w, a) => div(w.tp, a.alerts), fmt: (x) => fmtPct(x) },
  value: { label: "Payment value", f: (w) => w.value, fmt: fmtRM },
};

function renderTrend() {
  const g = sum("week", "wk").groups, ga = sum("week", "wk", { ignore: ["typ"] }).groups;
  const keys = [...g.keys()].sort((a, b) => a - b);
  const m = TREND[state.trend];
  const xs = keys.map((k) => D.dims.wk[k].slice(5).replace("-", "/"));
  const ys = keys.map((k) => { const v = m.f(g.get(k), ga.get(k)); return v == null ? null : +v.toFixed(4); });
  draw("ch-trend", baseOption({
    tooltip: { ...baseOption().tooltip, axisPointer: { type: "line", lineStyle: { color: C.muted } }, valueFormatter: m.fmt },
    xAxis: { type: "category", data: xs, ...axisStyle, splitLine: { show: false }, name: "week of", nameTextStyle: { color: C.muted, fontSize: 10 } },
    yAxis: { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: (v) => (state.trend === "precision" ? fmtPct(v, 0) : m.fmt(v)) } },
    series: [{ name: m.label, type: "line", data: ys, smooth: false, showSymbol: false, symbolSize: 8, lineStyle: { width: 2, color: C.blue }, itemStyle: { color: C.blue } }],
  }), { head: ["Week of", m.label], rows: keys.map((k, i) => [D.dims.wk[k], m.fmt(ys[i])]) });
}

function renderLossByType() {
  const g = sum("week", "typ", { ignore: ["typ"] }).groups;
  const rows = [];
  D.dims.typ.forEach((t, i) => { if (i > 0 && g.get(i)) rows.push({ i, t, loss: g.get(i).loss }); });
  rows.sort((a, b) => a.loss - b.loss);
  clickHandlers["ch-loss-type"] = (p) => toggleFilter("typ", rows[p.dataIndex].i);
  draw("ch-loss-type", baseOption({
    tooltip: { ...baseOption().tooltip, valueFormatter: fmtRM },
    xAxis: { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: fmtRM } },
    yAxis: { type: "category", data: rows.map((r) => r.t), ...axisStyle, splitLine: { show: false } },
    series: [{
      type: "bar", name: "Gross loss", barMaxWidth: 22, itemStyle: { borderRadius: [0, 4, 4, 0] },
      data: rows.map((r) => barItem(Math.round(r.loss), TYPE_COLORS[r.i - 1], dim(state.typ, r.i))),
      label: { show: true, position: "right", color: C.ink, fontSize: 11, formatter: (p) => fmtRM(p.value) },
    }],
    grid: { left: 8, right: 56, top: 6, bottom: 6, containLabel: true },
  }), { head: ["Fraud type", "Gross loss"], rows: rows.slice().reverse().map((r) => [r.t, fmtRM(r.loss)]) });
}

function renderLossByMonth() {
  const g = sum("week", "m", { ignore: ["m"] }).groups;
  const ms = D.dims.m.map((_, i) => i);
  const op = (i) => (i >= state.m0 && i <= state.m1 ? 1 : 0.3);
  clickHandlers["ch-loss-month"] = (p) => toggleMonth(p.dataIndex);
  draw("ch-loss-month", baseOption({
    tooltip: { ...baseOption().tooltip, valueFormatter: fmtRM },
    legend: { ...baseOption().legend, show: true },
    xAxis: { type: "category", data: ms.map((i) => monLabel(D.dims.m[i])), ...axisStyle, splitLine: { show: false } },
    yAxis: { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: fmtRM } },
    series: [
      { name: "Gross loss", type: "bar", barGap: "10%", barMaxWidth: 18, itemStyle: { borderRadius: [4, 4, 0, 0], color: C.bad },
        data: ms.map((i) => barItem(Math.round(g.get(i)?.loss || 0), C.bad, op(i))) },
      { name: "Held or recovered", type: "bar", barMaxWidth: 18, itemStyle: { borderRadius: [4, 4, 0, 0], color: C.good },
        data: ms.map((i) => barItem(Math.round(g.get(i)?.recovered || 0), C.good, op(i))) },
    ],
  }), { head: ["Month", "Gross loss", "Held or recovered"], rows: ms.map((i) => [D.dims.m[i], fmtRM(g.get(i)?.loss || 0), fmtRM(g.get(i)?.recovered || 0)]) });
}

/* ------------------------------------------------------------------ 2 Patterns */
function rateBy(cubeName, by) {
  const g = sum(cubeName, by).groups, ga = sum(cubeName, by, { ignore: ["typ"] }).groups;
  return (k) => (ga.get(k) ? div(g.get(k)?.fraud || 0, ga.get(k).txns) * 1e4 : null);
}

function simpleBars(id, cats, values, { horizontal = false, fmt = fmt1, label = "bps", colors = null, opacity = null, markArea = null } = {}) {
  const data = values.map((v, i) => barItem(v == null ? null : +v.toFixed(2), colors ? colors[i] : C.blue, opacity ? opacity[i] : 1));
  const catAxis = { type: "category", data: cats, ...axisStyle, splitLine: { show: false } };
  const valAxis = { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: fmt } };
  const series = {
    type: "bar", name: label, data, barMaxWidth: horizontal ? 18 : 26,
    itemStyle: { borderRadius: horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0] },
  };
  if (markArea) series.markArea = markArea;
  draw(id, baseOption({
    tooltip: { ...baseOption().tooltip, valueFormatter: fmt },
    xAxis: horizontal ? valAxis : catAxis, yAxis: horizontal ? catAxis : valAxis, series: [series],
  }), { head: ["", label], rows: cats.map((c, i) => [c, fmt(values[i])]) });
}

function renderPatterns() {
  const hr = rateBy("hour", "hour");
  const hours = D.dims.hour;
  simpleBars("ch-hour", hours.map((h) => String(h).padStart(2, "0")), hours.map((h, i) => hr(i)), {
    markArea: { silent: true, itemStyle: { color: "rgba(155,123,255,0.08)" }, label: { color: C.muted, fontSize: 10 },
      data: [[{ name: "00:00–05:59", xAxis: "00" }, { xAxis: "05" }]] },
  });
  const ar = rateBy("age", "age");
  simpleBars("ch-age", D.dims.age.map((a) => a.replace(/^\d\.\s*/, "")), D.dims.age.map((_, i) => ar(i)), { horizontal: true });
  const dr = rateBy("dev", "dev");
  simpleBars("ch-device", D.dims.dev, D.dims.dev.map((_, i) => dr(i)), { horizontal: true });

  // Fraud transactions by month, stacked by fraud type (fixed colour per type).
  const cube = D.cubes.week, ix = colIndex(cube), keep = predicate(cube);
  const mat = {};
  for (const r of cube.rows) {
    if (!keep(r) || r[ix.typ] === 0) continue;
    const key = r[ix.m] + ":" + r[ix.typ];
    mat[key] = (mat[key] || 0) + r[ix.fraud];
  }
  const ms = []; for (let i = state.m0; i <= state.m1; i++) ms.push(i);
  const types = D.dims.typ.map((t, i) => i).filter((i) => i > 0);
  clickHandlers["ch-type-month"] = (p) => toggleFilter("typ", types[p.seriesIndex]);
  draw("ch-type-month", baseOption({
    legend: { ...baseOption().legend, show: true, left: 0, right: "auto" },
    grid: { left: 8, right: 16, top: 34, bottom: 6, containLabel: true },
    xAxis: { type: "category", data: ms.map((i) => monLabel(D.dims.m[i])), ...axisStyle, splitLine: { show: false } },
    yAxis: { type: "value", ...axisStyle },
    series: types.map((t) => ({
      name: D.dims.typ[t], type: "bar", stack: "f", barMaxWidth: 46,
      itemStyle: { color: TYPE_COLORS[t - 1], borderColor: C.panel, borderWidth: 1, opacity: dim(state.typ, t) },
      emphasis: { focus: "series" },
      data: ms.map((m) => mat[m + ":" + t] || 0),
    })),
  }), { head: ["Month", ...types.map((t) => D.dims.typ[t])], rows: ms.map((m) => [D.dims.m[m], ...types.map((t) => fmtInt(mat[m + ":" + t] || 0))]) });

  // Fraud rate by state: the state filter is ignored here so the bar you clicked stays visible.
  const g = sum("hour", "st", { ignore: ["st"] }).groups, ga = sum("hour", "st", { ignore: ["st", "typ"] }).groups;
  const rows = D.dims.st.map((s, i) => ({ i, s, v: ga.get(i) ? div(g.get(i)?.fraud || 0, ga.get(i).txns) * 1e4 : null }))
    .filter((r) => r.v != null).sort((a, b) => a.v - b.v);
  clickHandlers["ch-state"] = (p) => toggleFilter("st", rows[p.dataIndex].i);
  simpleBars("ch-state", rows.map((r) => r.s), rows.map((r) => r.v), { horizontal: true, opacity: rows.map((r) => dim(state.st, r.i)) });
}

/* ------------------------------------------------------------------ 3 Detection */
function atThreshold(t) {
  const cube = D.cubes.score, ix = colIndex(cube);
  const keep = predicate(cube), keepAll = predicate(cube, { ignore: ["typ"] });
  let alerts = 0, alertsAll = 0, caught = 0, fraud = 0, lossHit = 0, loss = 0;
  for (const r of cube.rows) {
    const hit = r[ix.score] >= t;
    if (keepAll(r) && hit) alertsAll += r[ix.txns];
    if (!keep(r)) continue;
    fraud += r[ix.fraud]; loss += r[ix.loss];
    if (hit) { alerts += r[ix.txns]; caught += r[ix.fraud]; lossHit += r[ix.loss]; }
  }
  const aht = core().aht || 0;
  const perDay = div(alerts, days());
  return { perDay, precision: div(caught, alertsAll), recall: div(caught, fraud), covered: div(lossHit, loss), hours: perDay == null ? null : (perDay * aht) / 60 };
}

function renderDetection() {
  const t = state.threshold, now = atThreshold(t), base = atThreshold(D.meta.production_threshold);
  const k = (label, v, b, fmt) => kpiHTML(label, fmt(v), `today (${D.meta.production_threshold}): ${fmt(b)}`);
  document.getElementById("kpis-whatif").innerHTML = [
    k("Alerts per day", now.perDay, base.perDay, fmt1),
    k("Precision", now.precision, base.precision, fmtPct),
    k("Fraud caught (recall)", now.recall, base.recall, fmtPct),
    k("Loss covered", now.covered, base.covered, fmtPct),
    k("Analyst hours / day", now.hours, base.hours, fmt1),
  ].join("");

  const ts = []; for (let x = 0; x <= 100; x += 5) ts.push(x);
  const curve = ts.map(atThreshold);
  const mark = (x, color, type, name) => ({ xAxis: String(x), lineStyle: { color, type, width: 1.5 }, label: { formatter: name, color: C.muted, fontSize: 10 } });
  draw("ch-threshold", baseOption({
    tooltip: { ...baseOption().tooltip, axisPointer: { type: "line", lineStyle: { color: C.muted } }, valueFormatter: (v) => fmtPct(v) },
    legend: { ...baseOption().legend, show: true },
    xAxis: { type: "category", data: ts.map(String), ...axisStyle, splitLine: { show: false }, name: "threshold", nameLocation: "middle", nameGap: 22, nameTextStyle: { color: C.muted, fontSize: 10 } },
    yAxis: { type: "value", min: 0, max: 1, ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: (v) => fmtPct(v, 0) } },
    grid: { left: 8, right: 20, top: 30, bottom: 24, containLabel: true },
    series: [
      { name: "Precision", type: "line", data: curve.map((c) => c.precision), showSymbol: false, symbolSize: 8, lineStyle: { width: 2, color: C.blue }, itemStyle: { color: C.blue },
        markLine: { silent: true, symbol: "none", data: [mark(D.meta.production_threshold, C.muted, "dashed", "today"), ...(t !== D.meta.production_threshold ? [mark(t, C.ink, "solid", "what-if")] : [])] } },
      { name: "Recall (fraud caught)", type: "line", data: curve.map((c) => c.recall), showSymbol: false, symbolSize: 8, lineStyle: { width: 2, color: "#00A888" }, itemStyle: { color: "#00A888" } },
    ],
  }), { head: ["Threshold", "Precision", "Recall", "Alerts per day"], rows: ts.map((x, i) => [x, fmtPct(curve[i].precision), fmtPct(curve[i].recall), fmt1(curve[i].perDay)]) });

  renderRules();
}

function ruleStats() {
  const g = sum("rule", "rule").groups, ga = sum("rule", "rule", { ignore: ["typ"] }).groups;
  let total = 0; g.forEach((v) => (total += v.hits));
  return D.rules.map((r, i) => {
    const s = g.get(i) || { hits: 0, fraud_hits: 0, loss: 0 }, a = ga.get(i) || { hits: 0 };
    const precision = div(s.fraud_hits, a.hits);
    return { ...r, hits: s.hits, share: div(s.hits, total), precision, fp: precision == null ? null : 1 - precision, loss: s.loss };
  });
}
const precisionStatus = (p) => (p == null ? null : p < 0.15 ? ["bad", "noisy"] : p < 0.4 ? ["warn", "watch"] : ["good", "sharp"]);

function renderRules() {
  const rows = ruleStats();
  // Bar chart: precision by rule, coloured by status, with the status word on the bar.
  const sorted = rows.slice().sort((a, b) => (a.precision ?? -1) - (b.precision ?? -1));
  draw("ch-rule-precision", baseOption({
    tooltip: { ...baseOption().tooltip, valueFormatter: (v) => fmtPct(v) },
    xAxis: { type: "value", min: 0, max: 1, ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: (v) => fmtPct(v, 0) } },
    yAxis: { type: "category", data: sorted.map((r) => r.label), ...axisStyle, splitLine: { show: false } },
    grid: { left: 8, right: 90, top: 6, bottom: 6, containLabel: true },
    series: [{
      type: "bar", name: "Precision", barMaxWidth: 18, itemStyle: { borderRadius: [0, 4, 4, 0] },
      data: sorted.map((r) => { const s = precisionStatus(r.precision); return barItem(r.precision, s ? C[s[0]] : C.muted); }),
      label: { show: true, position: "right", color: C.ink, fontSize: 11, formatter: (p) => { const s = precisionStatus(p.value); return s ? `${fmtPct(p.value)} · ${s[1]}` : "–"; } },
    }],
  }), { head: ["Rule", "Precision", "Status"], rows: sorted.map((r) => [r.label, fmtPct(r.precision), precisionStatus(r.precision)?.[1] || "–"]) });

  // Sortable scorecard.
  const cols = [
    { key: "label", head: "Rule", fmt: (v) => esc(v) },
    { key: "queue", head: "Queue", fmt: (v) => esc(v) },
    { key: "weight", head: "Weight", fmt: (v) => v },
    { key: "hits", head: "Hits", fmt: fmtInt },
    { key: "share", head: "Share of hits", fmt: (v) => fmtPct(v) },
    { key: "precision", head: "Precision", fmt: (v) => { const s = precisionStatus(v); return fmtPct(v) + (s ? `<span class="tag ${s[0]}">${s[1]}</span>` : ""); } },
    { key: "fp", head: "False-positive rate", fmt: (v) => fmtPct(v) },
    { key: "loss", head: "Fraud loss flagged", fmt: fmtRM },
  ];
  const { key, dir } = state.ruleSort;
  rows.sort((a, b) => {
    const x = a[key], y = b[key];
    if (typeof x === "string") return dir * x.localeCompare(y);
    return dir * ((x ?? -Infinity) - (y ?? -Infinity));
  });
  const tbl = document.getElementById("tbl-rules");
  tbl.innerHTML = `<thead><tr>${cols.map((c) => `<th scope="col" data-key="${c.key}" aria-sort="${c.key === key ? (dir > 0 ? "ascending" : "descending") : "none"}"><button type="button">${c.head}</button></th>`).join("")}</tr></thead>` +
    `<tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td>${c.fmt(r[c.key])}</td>`).join("")}</tr>`).join("")}</tbody>`;
}

/* ------------------------------------------------------------------ 4 Operations */
function renderOps() {
  const all = core(), cmp = comparison();
  const cur = cmp ? core({ m0: cmp.cur[0], m1: cmp.cur[1] }) : null, prev = cmp ? core({ m0: cmp.prev[0], m1: cmp.prev[1] }) : null;
  const shifts = (m0, m1) => { let n = 0; for (const r of D.cubes.shifts.rows) if (r[0] >= m0 && r[0] <= m1) n += r[2]; return n; };
  const cps = (c, m0, m1) => div(c.cases, shifts(m0, m1));
  const L = cmp ? cmp.label : "";
  const k = (label, val, a, b, kind, good, unit) => kpiHTML(label, val, cmp ? deltaHTML(a, b, kind, good, unit, L) : "no prior period to compare");
  document.getElementById("kpis-ops").innerHTML = [
    k("Cases opened", fmtInt(all.cases), cur?.cases, prev?.cases, "rel", null),
    k("SLA breach", fmtPct(all.sla), cur?.sla, prev?.sla, "pts", "down"),
    k("Avg handle time", fmt1(all.aht) + " min", cur?.aht, prev?.aht, "abs", "down", " min"),
    k("Cases / analyst / shift", fmt1(cps(all, state.m0, state.m1)), cmp && cps(cur, ...cmp.cur), cmp && cps(prev, ...cmp.prev), "abs", null),
    k("Case recovery", fmtPct(all.recovery), cur?.recovery, prev?.recovery, "pts", "up"),
    k("Avg time to close", fmt1(all.close_h) + " h", cur?.close_h, prev?.close_h, "abs", "down", " h"),
  ].join("");

  // SLA breach by month and shift (two series, legend + table view).
  const cube = D.cubes.cases, ix = colIndex(cube), keep = predicate(cube);
  const acc = {};
  for (const r of cube.rows) {
    if (!keep(r)) continue;
    const key = r[ix.m] + ":" + r[ix.shift];
    const a = acc[key] || (acc[key] = { cases: 0, breached: 0 });
    a.cases += r[ix.cases]; a.breached += r[ix.breached];
  }
  const ms = []; for (let i = state.m0; i <= state.m1; i++) ms.push(i);
  const shiftColors = [C.blue, C.violet];
  const val = (m, s) => { const a = acc[m + ":" + s]; return a ? div(a.breached, a.cases) : null; };
  draw("ch-sla-month", baseOption({
    tooltip: { ...baseOption().tooltip, valueFormatter: (v) => fmtPct(v) },
    legend: { ...baseOption().legend, show: true },
    xAxis: { type: "category", data: ms.map((i) => monLabel(D.dims.m[i])), ...axisStyle, splitLine: { show: false } },
    yAxis: { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: (v) => fmtPct(v, 0) } },
    series: D.dims.shift.map((s, si) => ({
      name: `${s} shift`, type: "bar", barGap: "10%", barMaxWidth: 20, itemStyle: { color: shiftColors[si], borderRadius: [4, 4, 0, 0] },
      data: ms.map((m) => val(m, si)),
    })),
  }), { head: ["Month", ...D.dims.shift.map((s) => `${s} shift`)], rows: ms.map((m) => [D.dims.m[m], ...D.dims.shift.map((_, si) => fmtPct(val(m, si)))]) });

  const sp = sum("cases", "speed").groups;
  const speeds = D.dims.speed.map((_, i) => i);
  simpleBars("ch-recovery", D.dims.speed.map((s) => s.replace(/^\d\.\s*/, "")), speeds.map((i) => (sp.get(i) ? div(sp.get(i).recovered, sp.get(i).confirmed_value) : null)),
    { fmt: (v) => fmtPct(v, 0), label: "Recovered" });

  const q = sum("cases", "queue").groups;
  const qs = D.dims.queue.map((name, i) => ({ name, v: q.get(i) ? div(q.get(i).handle_min, q.get(i).cases) : null })).filter((r) => r.v != null).sort((a, b) => a.v - b.v);
  simpleBars("ch-queue", qs.map((r) => r.name), qs.map((r) => r.v), { horizontal: true, fmt: (v) => fmt1(v) + " min", label: "Avg handle time" });

  // Tenure table. Analyst shifts are a distinct count, shipped by month x tenure only.
  const tg = sum("cases", "tenure").groups;
  const sh = new Map();
  for (const r of D.cubes.shifts.rows) if (r[0] >= state.m0 && r[0] <= state.m1) sh.set(r[1], (sh.get(r[1]) || 0) + r[2]);
  const trs = D.dims.tenure.map((t, i) => ({ t, g: tg.get(i), s: sh.get(i) })).filter((r) => r.g);
  document.getElementById("tbl-tenure").innerHTML =
    `<thead><tr><th scope="col">Tenure</th><th scope="col">Cases</th><th scope="col">AHT (min)</th><th scope="col">Cases / shift</th><th scope="col">SLA breach</th></tr></thead><tbody>` +
    trs.map((r) => `<tr><td>${esc(r.t)}</td><td>${fmtInt(r.g.cases)}</td><td>${fmt1(div(r.g.handle_min, r.g.cases))}</td><td>${fmt1(div(r.g.cases, r.s))}</td><td>${fmtPct(div(r.g.breached, r.g.cases))}</td></tr>`).join("") +
    "</tbody>";
}

/* ------------------------------------------------------------------ static sections */
const RECS = [
  ["Make velocity (R01) need a partner rule", "R01 is about a quarter of rule hits at ~2% precision. Counting it only when another rule fires cuts alerts from 54 to 34 a day, lifts precision from 12.7% to 20%, keeps fraud caught at ~81% and frees ~2.7 analyst hours a day. Raising the global threshold to 35 instead would drop fraud caught to 39%.", "#detection"],
  ["Close the sub-RM1,500 scam gap", "No scam transfer under the R05 limit was alerted: 148 transfers, about RM144k (9% of scam loss). Test R05 at RM1,000 for customers aged 55+, who are targeted most.", "#detection"],
  ["Staff for campaigns and nights", "SLA breach is under 1% in quiet months but 13% in September and 20% in November (22% on nights). Add temporary night cover in campaign weeks.", "#operations"],
  ["Treat speed as money", "Confirmed fraud closed within 1 hour recovered ~46% of its value; 1–4 hours ~25%; after 12 hours almost nothing. Every false positive removed (action 1) moves a real case up the queue.", "#operations"],
  ["Coach new joiners on the longest queue", "Analysts under 6 months average 21.6 minutes per case vs 14.7 for 18+ months. Pair them on Scam & Mule cases, which take longest.", "#operations"],
  ["Keep device signals at the centre", "An outflow from a new device on a 90+ day account is ~19x riskier than from a known device. Protect the device-link feed: the 3 alerts production missed in the reconciliation had no device ID.", "#patterns"],
];

function renderStatic() {
  document.getElementById("recs").innerHTML = RECS.map(([h, b, link], i) =>
    `<article class="rec"><h3><span class="num">${i + 1}</span>${esc(h)}</h3><p>${esc(b)}</p><a class="link" href="${link}">See the evidence ↑</a></article>`).join("");
  document.getElementById("tbl-rule-defs").innerHTML =
    `<thead><tr><th scope="col">Rule</th><th scope="col">Weight</th></tr></thead><tbody>` +
    D.rules.map((r) => `<tr><td>${esc(r.label)}<br><span class="sub">${esc(r.logic)}</span></td><td>${r.weight}</td></tr>`).join("") + "</tbody>";

  // Hero tiles: full period, no filters, computed from the same data.
  const w = sum("week", "typ", { all: true });
  const scamIdx = D.dims.typ.indexOf("Impersonation scam");
  const sp = sum("cases", "speed", { all: true }).groups.get(0);
  const r01 = (() => { const g = sum("rule", "rule", { all: true }).groups.get(D.dims.rule.indexOf("R01")); return div(g.fraud_hits, g.hits); })();
  const tiles = [
    [fmtRM(w.total.loss), "gross fraud loss in six months"],
    [fmtPct(div(w.groups.get(scamIdx).loss, w.total.loss), 0), "of it from impersonation scams"],
    [fmtPct(div(sp.recovered, sp.confirmed_value), 0), "recovered when a case closes within 1 hour"],
    [fmtPct(r01, 1), "precision of the busiest rule (velocity)"],
  ];
  document.getElementById("hero-stats").innerHTML = tiles.map(([v, l]) => `<div class="stat"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");
}

/* ------------------------------------------------------------------ filters */
function fillSelect(id, values, label = (v) => v, withAll = true) {
  const el = document.getElementById(id);
  el.innerHTML = (withAll ? '<option value="">All</option>' : "") + values.map((v, i) => `<option value="${i}">${esc(label(v))}</option>`).join("");
}

function syncControls() {
  document.getElementById("f-m0").value = state.m0;
  document.getElementById("f-m1").value = state.m1;
  for (const k of FILTER_KEYS) {
    const el = document.getElementById("f-" + k);
    el.value = state[k] == null ? "" : state[k];
    el.classList.toggle("active", state[k] != null);
  }
  const full = state.m0 === 0 && state.m1 === D.dims.m.length - 1;
  document.getElementById("f-m0").classList.toggle("active", !full);
  document.getElementById("f-m1").classList.toggle("active", !full);
}

function toggleFilter(key, value) { state[key] = state[key] === value ? null : value; update(); }
function toggleMonth(i) {
  const last = D.dims.m.length - 1;
  if (state.m0 === i && state.m1 === i) { state.m0 = 0; state.m1 = last; } else { state.m0 = i; state.m1 = i; }
  update();
}

function initControls() {
  const months = D.dims.m.map((m) => `${monLabel(m)} ${m.slice(0, 4)}`);
  fillSelect("f-m0", months, (v) => v, false);
  fillSelect("f-m1", months, (v) => v, false);
  fillSelect("f-typ", D.dims.typ);
  fillSelect("f-ch", D.dims.ch);
  fillSelect("f-st", D.dims.st);
  fillSelect("f-band", D.dims.band);
  document.getElementById("f-m0").addEventListener("change", (e) => { state.m0 = +e.target.value; if (state.m1 < state.m0) state.m1 = state.m0; update(); });
  document.getElementById("f-m1").addEventListener("change", (e) => { state.m1 = +e.target.value; if (state.m0 > state.m1) state.m0 = state.m1; update(); });
  for (const k of FILTER_KEYS) {
    document.getElementById("f-" + k).addEventListener("change", (e) => { state[k] = e.target.value === "" ? null : +e.target.value; update(); });
  }
  document.getElementById("f-reset").addEventListener("click", () => {
    state.m0 = 0; state.m1 = D.dims.m.length - 1; for (const k of FILTER_KEYS) state[k] = null; update();
  });

  const seg = document.getElementById("trend-metric");
  seg.innerHTML = Object.entries(TREND).map(([k, m]) => `<button type="button" data-k="${k}" aria-pressed="${k === state.trend}">${m.label}</button>`).join("");
  seg.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    state.trend = b.dataset.k;
    seg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    renderTrend();
  });

  const slider = document.getElementById("threshold"), out = document.getElementById("threshold-out");
  slider.addEventListener("input", () => { state.threshold = +slider.value; out.textContent = slider.value; renderDetection(); });

  document.getElementById("tbl-rules").addEventListener("click", (e) => {
    const th = e.target.closest("th"); if (!th) return;
    const key = th.dataset.key;
    state.ruleSort = { key, dir: state.ruleSort.key === key ? -state.ruleSort.dir : (key === "label" || key === "queue" ? 1 : -1) };
    renderRules();
  });

  window.addEventListener("resize", () => Object.values(charts).forEach((c) => c.resize()));
}

function update() {
  syncControls();
  renderOverviewKPIs(); renderTrend(); renderLossByType(); renderLossByMonth();
  renderPatterns(); renderDetection(); renderOps();
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  try {
    const res = await fetch("data/kitapay.json");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    D = await res.json();
  } catch (err) {
    const box = document.getElementById("load-error");
    box.hidden = false;
    box.textContent = `Could not load data/kitapay.json (${err.message}). Serve this folder over HTTP: see HOW_TO_RUN.md.`;
    return;
  }
  state.m1 = D.dims.m.length - 1;
  if (!window.echarts) {
    const box = document.getElementById("load-error");
    box.hidden = false;
    box.textContent = "The chart library (ECharts, loaded from cdn.jsdelivr.net) did not load, so charts are shown as tables. Everything else works.";
  }
  addTableToggles();
  initControls();
  renderStatic();
  update();
}

document.addEventListener("DOMContentLoaded", boot);
