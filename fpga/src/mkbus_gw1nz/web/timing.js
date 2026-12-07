/* mkbus_gw1nz cockpit: Timing page (results of the last build: clocks, critical paths, slack
   histogram, clock domain crossings).  Uses S, api, esc, toast, render, run from app.js. */
"use strict";

S.trep = { data: null, error: "", loading: false, open: {} };

async function loadTimingReport() {
  S.trep.loading = true;
  try { S.trep.data = await api("/api/timing/report"); S.trep.error = ""; } catch (e) { S.trep.error = e.message; }
  S.trep.loading = false;
  if (S.tab === "timing") render();
}

const ns = (v, d = 2) => (v === null || v === undefined ? "—" : `${v.toFixed(d)} ns`);
const mhz = (v) => (v ? `${(+v).toFixed(v >= 100 ? 1 : 3)} MHz` : "—");

function srcLinks(list) {
  return (list || []).map((s) => `<a href="#" class="mono small" data-openfile="${esc(s.file)}" data-line="${s.line}" title="Open in the editor">${esc(s.file)}:${s.line}</a>`).join(" ");
}

function shortNet(n) {
  if (!n) return "";
  return n.length > 42 ? `<span title="${esc(n)}">${esc(n.slice(0, 18))}…${esc(n.slice(-14))}</span>` : esc(n);
}

function viewTiming() {
  if (!S.project) return needProject();
  const t = S.trep;
  if (!t.data) {
    if (!t.loading && !t.error) loadTimingReport();
    return t.error ? `<div class="card"><div class="msg e">${esc(t.error)}</div></div>` : '<div class="card"><p class="muted">Reading the timing report…</p></div>';
  }
  const r = t.data;
  if (!r.built) {
    return `<div class="card"><h2>Timing</h2><p>No timing report yet: build the design first.</p>
      ${r.error ? `<div class="msg e">The last place and route failed: ${esc(r.error)}</div>` : ""}
      <div class="row"><button class="primary" data-run="build">Build</button>
      <span class="small muted">Clocks and other constraints: <a href="#" data-goto="constraints">Constraints page</a>.</span></div></div>`;
  }
  return [verdictCard(r), clocksCard(r), pathsCards(r), histogramCard(r), crossingsCard(r), notCheckedCard(r)].join("");
}

function verdictCard(r) {
  const failed = r.clocks.filter((c) => c.ok === false);
  const bad = (r.crossings || []).filter((g) => g.level === "bad");
  const gw = r.flow === "gowin";
  const hold = gw && r.hold && r.hold.violated ? r.hold.violated : 0;
  let head, cls;
  if (failed.length) {
    cls = "fail";
    head = "Timing FAILED: " + failed.map((c) => `${esc(c.name)} needs ${mhz(c.need_mhz)}, reaches ${mhz(c.fmax)}`).join("; ");
  } else if (gw && (r.setup_violated || hold)) {
    cls = "fail";
    head = "Timing FAILED: " + [r.setup_violated ? `${r.setup_violated} endpoint(s) fail the setup check` : "", hold ? `${hold} endpoint(s) fail the hold check` : ""].filter(Boolean).join(", ");
  } else {
    cls = "pass";
    const worst = r.clocks.filter((c) => c.slack !== null).sort((a, b) => a.slack - b.slack)[0];
    head = "Timing met" + (worst ? `: every clock reaches its frequency (smallest margin ${ns(worst.slack)} on ${esc(worst.name)})` : "");
  }
  const notes = [];
  if (r.untimed.length) notes.push(`<div class="msg w">Not timed (no constraint): ${r.untimed.map((n) => `<span class="mono">${esc(n)}</span>`).join(", ")}.
    <a href="#" data-goto="constraints">Add a clock</a>, or better use one clock and a clock enable.</div>`);
  if (bad.length) notes.push(`<div class="msg w">${bad.length} risky clock domain crossing${bad.length > 1 ? "s" : ""}: see below. ${gw ? "Gowin's timing analysis does not judge them." : "nextpnr does not check them."}</div>`);
  if (r.stale) notes.push('<div class="msg i">The sources or the constraints changed after this build: build again to update the report.</div>');
  if (failed.length && !gw) notes.push(`<div class="msg e">The bitstream was written, but it may not work at this frequency: the logic of the paths below is
    slower than the clock. Fix the critical path (advice below), lower the clock, or try another placement seed.</div>`);
  if (gw && cls === "fail") notes.push(`<div class="msg e">The bitstream was written, but it may not work: the paths below are slower than their
    clock allows, or do not meet an I/O delay of the SDC file. Fix the path (advice below), or check the constraint.</div>`);
  if (gw && hold) notes.push(`<div class="msg e">Hold check: ${hold} endpoint(s) fail (worst slack ${ns(r.hold.worst, 3)}): see Gowin's timing report${reportLinks(r.reports, ["timing_html"])}</div>`);
  if (gw) {
    return `<div class="card"><div class="verdict ${cls}">${head}</div>${notes.join("")}
      <div class="row" style="margin-top:10px"><button class="primary" data-run="build">Build again</button>
        <span class="small muted">Gowin EDA ${esc(r.tool || "")} · hold check: ${hold ? '<b class="bad">failed</b>' : `<span class="ok">OK</span>${r.hold && r.hold.worst !== null ? ` (smallest margin ${ns(r.hold.worst, 3)})` : ""}`}
          · ${r.endpoints} endpoints</span><span class="spacer"></span>
        <a href="#" data-goto="constraints" class="small">Constraints page</a></div>
      <p class="small muted" style="margin-bottom:0">Gowin's timing analysis, setup at the slow corner (${esc(r.model || "")}): clocks, input / output delays and
        the exceptions of the SDC file are applied. Full report${reportLinks(r.reports, ["timing_html"])}</p></div>`;
  }
  return `<div class="card"><div class="verdict ${cls}">${head}</div>${notes.join("")}
    <div class="row" style="margin-top:10px"><button class="primary" data-run="build">Build again</button>
      <button id="tr_seed" title="Place and route with another random seed: the placement, so the routing delays, change">Build with another seed</button>
      <span class="small muted">seed ${r.seed === null || r.seed === undefined ? "default" : esc(r.seed)}</span><span class="spacer"></span>
      <a href="#" data-goto="constraints" class="small">Constraints page</a></div>
    <p class="small muted" style="margin-bottom:0">Estimates from the open-source timing model (nextpnr / Apicula), worst case of the device:
      keep a margin. Clock period = budget of every path from one flip-flop to the next.</p></div>`;
}

function clocksCard(r) {
  const rows = r.clocks.map((c) => `<tr><td class="mono"><b>${esc(c.name)}</b></td><td class="mono">${c.need_mhz ? mhz(c.need_mhz) : '<a href="#" data-goto="constraints">none</a>'}</td>
      <td class="mono">${mhz(c.fmax)}</td><td class="mono">${ns(c.period, 3)}</td><td class="mono">${ns(c.crit)}</td>
      <td class="mono ${c.slack === null ? "" : c.slack < 0 ? "bad" : "ok"}">${c.slack === null ? "—" : (c.slack > 0 ? "+" : "") + c.slack.toFixed(2) + " ns"}</td>
      <td>${c.ok === null ? '<span class="pill bad" title="No constraint reached this clock: nextpnr checked it against its 12 MHz default only">no constraint</span>'
        : c.ok ? '<span class="pill ok">OK</span>' : '<span class="pill bad">too slow</span>'}</td>
      <td class="small muted">${esc(c.how)}</td></tr>`).join("") +
    r.untimed.map((n) => `<tr><td class="mono"><b>${esc(n)}</b></td><td><a href="#" data-goto="constraints">none</a></td><td colspan="4" class="muted">not timed</td>
      <td><span class="pill bad">no constraint</span></td><td class="small muted">a net used as a clock</td></tr>`).join("");
  const idle = (r.idle || []).length ? `<p class="small muted" style="margin-bottom:0">Clocks that time no path (e.g. PLL outputs left unused): ${r.idle.map((n) => `<span class="mono">${esc(n)}</span>`).join(", ")}.</p>` : "";
  return `<div class="card"><h2>Clocks</h2><table><tr><th>clock</th><th>needed</th><th>reaches</th><th>period</th><th>critical path</th><th>margin (slack)</th><th></th><th>from</th></tr>${rows}</table>${idle}</div>`;
}

function pathBar(p) {
  const W = 600, H = 18, scale = W / Math.max(p.delay, p.budget || 0) ;
  let x = 0;
  const col = { "clk-to-q": "#7e57c2", logic: "#1769aa", routing: "#9aa5b1", setup: "#e0701b", io: "#2e9d56" };
  const segs = p.steps.map((s) => {
    const w = s.delay * scale, r = `<rect x="${x}" y="0" width="${Math.max(w, 0)}" height="${H}" fill="${col[s.type] || "#888"}" stroke="#fff" stroke-width=".6"><title>${esc(s.type)} ${s.delay.toFixed(3)} ns</title></rect>`;
    x += w;
    return r;
  }).join("");
  const budget = p.budget ? `<line x1="${p.budget * scale}" x2="${p.budget * scale}" y1="-4" y2="${H + 4}" stroke="${p.slack < 0 ? "#c62828" : "#1a7f37"}" stroke-width="2"/>
    <text x="${Math.min(p.budget * scale, W - 2)}" y="${H + 15}" font-size="11" text-anchor="${p.budget * scale > W - 60 ? "end" : "middle"}" fill="#555">${esc(p.budget_label || "period")} ${p.budget.toFixed(2)} ns</text>` : "";
  return `<svg viewBox="-2 -6 ${W + 4} ${H + 24}" style="width:100%;max-width:${W + 4}px;display:block;margin:6px 0">${segs}${budget}</svg>
    <div class="legend" style="padding:0"><span><i style="background:#7e57c2;border-radius:2px"></i>clock to output</span><span><i style="background:#1769aa;border-radius:2px"></i>logic</span>
    <span><i style="background:#9aa5b1;border-radius:2px"></i>routing</span><span><i style="background:#e0701b;border-radius:2px"></i>setup</span>
    ${p.steps.some((s) => s.type === "io") ? '<span><i style="background:#2e9d56;border-radius:2px"></i>I/O delay (constraint)</span>' : ""}</div>`;
}

function pathsCards(r) {
  if (!r.paths.length) return "";
  return `<div class="card"><h2>Critical paths <span class="small muted">(${r.flow === "gowin" ? "the failing paths, and the slowest path between each pair of clocks" : "the slowest path of each clock"})</span></h2>` + r.paths.map((p, i) => {
    const key = p.from_clock + ">" + p.to_clock;
    const open = S.trep.open[key] ?? (p.slack !== null && p.slack < 0);
    const steps = p.steps.filter((s) => !(s.type === "routing" && s.delay < 0.0005)).map((s) => {   // 0 ns: inside a logic slice
      let where;
      if (s.where !== undefined) where = `<span class="mono">${shortNet(s.where)}</span> <span class="small muted">${esc(s.note || s.loc || "")}</span>`;   // Gowin's report
      else if (s.type === "routing") where = `net <span class="mono">${shortNet(s.net)}</span> <span class="small muted">${esc(s.frm)} → ${esc(s.to)}</span>`;
      else if (s.type === "clk-to-q") where = `register <b class="mono">${esc(p.start.name)}</b> <span class="small muted">${esc(s.cell)}.${esc(s.port)}</span>`;
      else if (s.type === "setup") where = `register <b class="mono">${esc(p.end.name)}</b> <span class="small muted">setup time</span>`;
      else where = `<span class="mono">${esc(s.cell)}</span> <span class="small muted">${esc(s.port)}</span>`;
      return `<tr><td class="small">${esc(s.type === "io" ? "I/O delay" : s.type)}</td><td class="mono">${s.delay.toFixed(3)}</td><td class="mono">${s.total.toFixed(3)}</td><td>${where}</td><td>${srcLinks(s.src)}</td></tr>`;
    }).join("");
    const cross = p.from_clock !== p.to_clock;
    return `<details class="doc" data-path="${esc(key)}"${open ? " open" : ""}><summary>
        <span class="mono">${esc(p.to_clock)}</span>${cross ? ` <span class="small muted">(from ${esc(p.from_clock)})</span>` : ""}:
        <span class="mono">${esc(p.start.name)}</span> → <span class="mono">${esc(p.end.name)}</span>
        ${p.steps.some((s) => s.type === "io") ? '<span class="pill">through a pin</span>' : ""}
        ${p.slack === null ? "" : `<span class="pill ${p.slack < 0 ? "bad" : "ok"}">${p.slack < 0 ? "" : "+"}${p.slack.toFixed(2)} ns</span>`}</summary>
      <div class="small">${p.delay.toFixed(2)} ns${p.budget ? (p.budget_label ? ` for ${p.budget.toFixed(2)} ns available (clock period, clock skew and setup counted)` : ` for a period of ${p.budget.toFixed(2)} ns`) : ""}: logic ${p.logic.toFixed(2)} ns, routing ${p.routing.toFixed(2)} ns,
        ${p.levels} logic level${p.levels === 1 ? "" : "s"}.</div>
      ${pathBar(p)}
      ${p.advice.length ? `<div class="rules"><b>How to make it faster</b><ul>${p.advice.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></div>` : ""}
      <div class="small">From <b class="mono">${esc(p.start.name)}</b> ${srcLinks(p.start.src)} to <b class="mono">${esc(p.end.name)}</b> ${srcLinks(p.end.src)}.
        ${r.flow === "gowin" ? "Names are those of Gowin's netlist (count_3_s0: bit 3 of count)." : `Source lines on the path: ${srcLinks(p.lines) || '<span class="muted">none known</span>'}`}</div>
      <table class="small" style="margin-top:6px"><tr><th>step</th><th>delay (ns)</th><th>total</th><th>where</th><th>source</th></tr>${steps}</table></details>`;
  }).join("") + "</div>";
}

function histogramCard(r) {
  const h = r.histogram;
  if (!h.length) return "";
  const W = 640, H = 120, bw = W / h.length, max = Math.max(...h.map((b) => b.count), 1);
  const bars = h.map((b, i) => {
    const bh = b.count ? Math.max(2, (H * b.count) / max) : 0;
    return `<rect x="${i * bw + 1}" y="${H - bh}" width="${bw - 2}" height="${bh}" fill="${b.hi <= 0 ? "#c62828" : b.lo < 0 ? "#e0701b" : "#43a047"}">
      <title>${b.count} endpoint(s) with a slack from ${b.lo.toFixed(2)} to ${b.hi.toFixed(2)} ns</title></rect>`;
  }).join("");
  const lab = (i) => `<text x="${i * bw}" y="${H + 14}" font-size="10" fill="#555" text-anchor="${i === 0 ? "start" : i === h.length ? "end" : "middle"}">${(i < h.length ? h[i].lo : h[h.length - 1].hi).toFixed(1)}</text>`;
  const ticks = [0, Math.floor(h.length / 2), h.length].map(lab).join("");
  const neg = h.filter((b) => b.hi <= 0).reduce((a, b) => a + b.count, 0);
  const lo = h[0].lo, hi = h[h.length - 1].hi;
  const zero = lo < 0 && hi > 0 ? `<line x1="${(W * -lo) / (hi - lo)}" x2="${(W * -lo) / (hi - lo)}" y1="-4" y2="${H + 4}" stroke="#333" stroke-dasharray="3 2"/>
    <text x="${(W * -lo) / (hi - lo) + 3}" y="6" font-size="10" fill="#333">0</text>` : "";
  return `<div class="card"><h2>Slack histogram</h2>
    <p class="small muted" style="margin-top:0">Every flip-flop input (endpoint) by its margin, all clocks together: left of zero = too late.
      ${neg ? `<b class="bad">${neg} endpoint(s) fail.</b>` : "No endpoint fails."}</p>
    <svg viewBox="0 -4 ${W} ${H + 20}" style="width:100%;max-width:${W}px;display:block">${bars}${zero}<line x1="0" x2="${W}" y1="${H}" y2="${H}" stroke="#bbb"/>${ticks}
      <text x="${W}" y="${H + 14}" font-size="10" fill="#555" text-anchor="end" dy="0"></text></svg>
    <div class="small muted">slack in ns</div></div>`;
}

function crossingsCard(r) {
  const gw = r.flow === "gowin";
  const gowinNote = `<p class="small muted" style="margin-bottom:0">Gowin times a path between two clocks when it can relate them (the critical paths above show the clock at
    each end) and warns in the build log when it cannot (TA1117: unrelated clocks, e.g. the board oscillator and the internal one). Once a crossing
    is synchronized, tell Gowin not to time it: <span class="mono">set_clock_groups -asynchronous</span> or <span class="mono">set_false_path</span>
    (Constraints page).</p>`;
  if (gw && !r.crossings) {
    return `<div class="card"><h2>Clock domain crossings and asynchronous inputs</h2>
      <div class="msg w">Not checked for this build: ${esc(r.crossings_note || "the open-source synthesis did not run")}.</div>
      <p class="small" style="margin:8px 0 0">Gowin does not judge crossings, so this check is made on the design as the open-source synthesis (Yosys) reads it.
        A signal that goes from one clock to another must be synchronized: 2 flip-flops in a row for a single bit; a handshake, a FIFO or Gray code for a word.</p>
      ${gowinNote}</div>`;
  }
  const g = r.crossings;
  const pill = { bad: '<span class="pill bad">risk</span>', info: '<span class="pill">check</span>', ok: '<span class="pill ok">OK</span>' };
  const rows = g.map((x) => `<tr><td class="mono">${esc(x.src_kind === "input" ? "pin " + x.src : x.src)}</td><td class="mono">${esc(x.dest)}</td>
      <td class="mono">${esc(x.register)}${x.bits.length > 1 ? ` <span class="small muted">(${x.bits.length} bits)</span>` : ""}</td>
      <td>${pill[x.level]}</td><td class="small">${esc(x.verdict)}</td><td>${srcLinks(x.src_lines)}</td></tr>`).join("");
  return `<div class="card"><h2>Clock domain crossings and asynchronous inputs</h2>
    <p class="small muted" style="margin-top:0">Signals that a flip-flop takes from another clock, from a pin or from the PLL lock. ${gw
      ? "Gowin's timing analysis does not judge them, so they are looked for in the design as the open-source synthesis (Yosys) reads it: the structure is the same, the clock and register names are those of your sources (Constraints page), not Gowin's."
      : "nextpnr does not check them:"}
      ${gw ? "The" : "the"} arrival time of such a signal is unrelated to the clock that samples it, so the flip-flop can go metastable.
      The usual cure: 2 flip-flops in a row for a single bit; a handshake, a FIFO or Gray code for a word.</p>
    ${rows ? `<table><tr><th>from</th><th>to clock</th><th>register</th><th></th><th>verdict</th><th>source</th></tr>${rows}</table>`
      : '<p class="small ok" style="margin:0">None: every flip-flop takes its signals from its own clock domain.</p>'}${gw ? gowinNote : ""}</div>`;
}

function notCheckedCard(r) {
  if (r.flow === "gowin") {
    return `<div class="card"><h2>Checked by Gowin EDA</h2><ul class="small" style="margin:0;padding-left:18px">
      <li><b>Setup and hold</b> of every path between registers, <b>input / output delays</b> on the pins, and the exceptions of
        ${esc(r.sdc)} (false / multicycle paths, clock groups, maximum / minimum delays).</li>
      <li>Also in Gowin's report, not shown here: recovery / removal of asynchronous resets, minimum pulse widths, high fan-out nets,
        and the list of the constraints that were applied.</li></ul>
      <p class="small muted" style="margin-bottom:0">Gowin's reports${reportLinks(r.reports)} Constraints: <a href="#" data-goto="constraints">Constraints page</a>.</p></div>`;
  }
  const n = r.not_checked || {};
  return `<div class="card"><h2>Not checked by the open-source tools</h2><ul class="small" style="margin:0;padding-left:18px">
    <li><b>Input / output timing</b>${n.io ? ` (${n.io} I/O delay line${n.io > 1 ? "s" : ""} in ${esc(r.sdc)})` : ""}: no delay data for the I/O buffers.
      Put a register right at each interface pin to keep the pin timing short and fixed.</li>
    <li><b>Other SDC commands</b>${n.kept ? ` (${n.kept} in ${esc(r.sdc)})` : ""}: false paths, multicycle paths and clock groups are not applied.</li>
    <li><b>Hold times</b>: the report gives the setup side only (maximum frequency).</li></ul>
    <p class="small muted" style="margin-bottom:0">Details: <a href="#" data-goto="constraints">Constraints page</a>, full report in <span class="mono">build/nextpnr.log</span>.</p></div>`;
}

document.addEventListener("toggle", (ev) => {
  const d = ev.target;
  if (d.dataset && d.dataset.path !== undefined) S.trep.open[d.dataset.path] = d.open;
}, true);

document.addEventListener("click", (ev) => {
  if (ev.target.id === "tr_seed") run("build", { seed: String(1 + Math.floor(Math.random() * 99999)) });
});
