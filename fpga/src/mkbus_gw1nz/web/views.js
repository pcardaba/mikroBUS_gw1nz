/* mkbus_gw1nz cockpit: design views (schematic, chip map, waveforms).  Uses S, api, esc, toast from app.js. */
"use strict";

// ------------------------------------------------------------------------------------------
// shared pan / zoom for the schematic

function loadScript(src) {
  return new Promise((ok, ko) => {
    if (document.querySelector(`script[src="${src}"]`)) return ok();
    const s = document.createElement("script");
    s.src = src; s.onload = ok; s.onerror = () => ko(new Error("cannot load " + src));
    document.head.appendChild(s);
  });
}

// one set of window listeners, for the pan / zoom area currently shown
const PZ = { cur: null, drag: null };
window.addEventListener("mousemove", (ev) => {
  const d = PZ.drag;
  if (!d) return;
  const dx = ev.clientX - d.x, dy = ev.clientY - d.y;
  if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
  d.pz.state.x = d.sx + dx; d.pz.state.y = d.sy + dy; d.pz.apply();
});
window.addEventListener("mouseup", (ev) => {
  const d = PZ.drag;
  if (!d) return;
  PZ.drag = null; d.pz.wrap.classList.remove("drag");
  if (!d.moved && d.pz.onClick) d.pz.onClick(ev);
});

function panZoom(wrap, inner, state, onClick) {
  const pz = { wrap, inner, state, onClick, apply: () => { inner.style.transform = `translate(${state.x}px, ${state.y}px) scale(${state.k})`; } };
  PZ.cur = pz;
  pz.apply();
  wrap.onwheel = (ev) => {
    ev.preventDefault();
    const r = wrap.getBoundingClientRect(), mx = ev.clientX - r.left, my = ev.clientY - r.top;
    const k = Math.min(8, Math.max(0.05, state.k * Math.exp(-ev.deltaY * 0.0015)));
    state.x = mx - (mx - state.x) * (k / state.k); state.y = my - (my - state.y) * (k / state.k); state.k = k;
    pz.apply();
  };
  wrap.onmousedown = (ev) => {
    PZ.drag = { pz, x: ev.clientX, y: ev.clientY, sx: state.x, sy: state.y, moved: false };
    wrap.classList.add("drag");
  };
  return pz.apply;
}

// The netlistsvg browser bundle (1.0.2) still names ELK options with the old KIELER prefix
// ("de.cau.cs.kieler.portConstraints"), which current ELK ignores: the ports of generic boxes then
// move away from their labels.  Rename those options to "org.eclipse.elk.*" before each layout.
function patchElk() {
  if (!window.ELK || ELK.prototype.__mkbusPatched) return;
  const rename = (o) => {
    if (!o || typeof o !== "object") return;
    if (o.layoutOptions) {
      for (const k of Object.keys(o.layoutOptions)) {
        if (k.startsWith("de.cau.cs.kieler.")) {
          o.layoutOptions["org.eclipse.elk." + k.slice(17)] = o.layoutOptions[k];
          delete o.layoutOptions[k];
        }
      }
    }
    for (const key of ["children", "ports", "edges", "labels"]) (o[key] || []).forEach(rename);
  };
  const layout = ELK.prototype.layout;
  ELK.prototype.layout = function (graph, opts) { rename(graph); return layout.call(this, graph, opts); };
  ELK.prototype.__mkbusPatched = true;
}

function fitTo(wrap, inner, state) {
  const svg = inner.querySelector("svg");
  if (!svg) return;
  const w = parseFloat(svg.getAttribute("width")) || svg.getBBox().width, h = parseFloat(svg.getAttribute("height")) || svg.getBBox().height;
  const W = wrap.clientWidth, H = wrap.clientHeight;
  state.k = Math.min(W / w, H / h, 2) * 0.95;
  state.x = (W - w * state.k) / 2; state.y = (H - h * state.k) / 2;
}

// ------------------------------------------------------------------------------------------
// schematic

S.sch = { data: null, path: [], cache: {}, loading: false, error: "", view: { x: 0, y: 0, k: 1 }, stamp: null };

function viewSchematic() {
  if (!S.project) return needProject();
  const s = S.sch;
  if (s.error) return `<div class="card"><h2>Schematic</h2><div class="msg e">${esc(s.error)}</div>
    <button id="sch_reload">Try again</button></div>`;
  if (s.data && s.data.missing_libs) return `<div class="card"><h2>Schematic</h2>
    <p>The schematic is drawn in the browser by netlistsvg (MIT) with the ELK layout engine (EPL-2.0). They are not installed yet
    (about 2.8 MB, downloaded once from the npm registry and checked).</p>
    <button class="primary" data-run="weblibs">Install the schematic viewer</button></div>`;
  if (!s.data) return '<div class="card"><p class="muted">Reading the design…</p></div>';
  const cur = s.path[s.path.length - 1];
  const crumbs = s.path.map((m, i) => i < s.path.length - 1 ? `<a href="#" data-crumb="${i}">${esc(m)}</a>` : `<b class="mono">${esc(m)}</b>`).join(" › ");
  const opts = Object.keys(s.data.modules).map((m) => `<option${m === cur ? " selected" : ""}>${esc(m)}</option>`).join("");
  const stale = S.chk && s.stamp !== null && S.chk.stamp !== s.stamp;
  return `<div class="viewbar"><span class="crumb">${crumbs}</span><span class="spacer"></span>
      <select id="sch_mod" title="Module">${opts}</select>
      <button class="small" id="sch_fit">Fit</button><button class="small" id="sch_reload"${stale ? ' class="primary"' : ""}>${stale ? "Sources changed: redraw" : "Redraw"}</button></div>
    <div class="canvaswrap" id="sch_wrap"><div class="inner" id="sch_inner"></div></div>
    <p class="small muted">Generic netlist of the sources (before mapping to the FPGA): wheel to zoom, drag to pan, click a sub-module
    (bold box) to open it. Hover a block for its type and name.</p>`;
}

async function loadSchematic() {
  const s = S.sch;
  if (s.loading) return;
  s.loading = true; s.error = "";
  try {
    s.data = await api("/api/schematic");
    s.stamp = S.chk ? S.chk.stamp : null;
    s.cache = {};
    if (!s.data.missing_libs) {
      const keep = s.path.filter((m) => s.data.modules[m]);
      s.path = keep.length && keep[0] === s.data.top ? keep : [s.data.top];
    }
  } catch (e) { s.error = e.message; } finally { s.loading = false; }
  if (S.tab === "schematic") render();
}

async function drawSchematic() {
  const s = S.sch, wrap = $("#sch_wrap"), inner = $("#sch_inner");
  if (!wrap || !s.data || s.data.missing_libs) return;
  const name = s.path[s.path.length - 1], mod = s.data.modules[name];
  if (s.data.too_big.includes(name)) { inner.innerHTML = `<p style="padding:20px">This module has more than 2000 blocks: too large to draw.</p>`; return; }
  inner.innerHTML = '<p style="padding:20px" class="muted">Drawing…</p>';
  try {
    if (!s.cache[name]) {
      await loadScript("/lib/elk.bundled.js");
      patchElk();
      await loadScript("/lib/netlistsvg.bundle.js");
      const one = { modules: {} };
      one.modules[name] = mod;
      s.cache[name] = await netlistsvg.render(netlistsvg.digitalSkin, one);
    }
  } catch (e) { inner.innerHTML = `<div class="msg e" style="margin:20px">${esc(e.message || e)}</div>`; return; }
  inner.innerHTML = s.cache[name];
  // tooltips and sub-module markers
  for (const g of inner.querySelectorAll('g[id^="cell_"]')) {
    const cname = g.id.slice(5), cell = mod.cells[cname];
    if (!cell) continue;
    const t = document.createElementNS("http://www.w3.org/2000/svg", "title");
    t.textContent = `${cell.type}  ${cname}` + (s.data.modules[cell.type] ? "\n(click to open)" : "");
    g.prepend(t);
    if (s.data.modules[cell.type]) {
      g.classList.add("sub");
      for (const r of g.querySelectorAll("rect")) {
        r.setAttribute("stroke-width", "3"); r.setAttribute("stroke", "#1769aa"); r.style.fill = "#e3eefa";
      }
    }
  }
  fitTo(wrap, inner, s.view);
  panZoom(wrap, inner, s.view, (ev) => {
    const g = ev.target.closest && ev.target.closest('g[id^="cell_"]');
    if (!g) return;
    const cell = mod.cells[g.id.slice(5)];
    if (cell && s.data.modules[cell.type]) { s.path.push(cell.type); render(); }
  });
}

// ------------------------------------------------------------------------------------------
// chip map

const GROUP_COLORS = ["#5b7c99", "#e0701b", "#2f9e44", "#8b3fd6", "#d6336c", "#1c7ed6", "#f08c00", "#0ca678", "#ae3ec9", "#5c940d"];
S.chip = { data: null, error: "", loading: false, off: {}, sel: null };

function groupColor(g) {
  if (g === "top") return GROUP_COLORS[0];
  const names = Object.keys(S.chip.data.groups).filter((x) => x !== "top" && x !== "I/O").sort();
  return GROUP_COLORS[1 + (names.indexOf(g) % (GROUP_COLORS.length - 1))];
}

function viewChip() {
  if (!S.project) return needProject();
  const c = S.chip;
  if (c.error) return `<div class="card"><h2>Chip map</h2><div class="msg ${/build the design first/.test(c.error) ? "i" : "e"}">${esc(c.error)}</div>
    <button data-run="build" class="primary">Build</button></div>`;
  if (!c.data) return '<div class="card"><p class="muted">Reading the placement…</p></div>';
  const d = c.data;
  if (d.gowin) {
    return `${resourcesCard(d.resources, null)}<div class="card"><h2>Placement</h2>
      <div class="msg i">The last build was made with Gowin EDA, which gives no placement that can be drawn here: the resources above come
      from its report. Gowin's own reports have the details${reportLinks(S.project.reports, ["pnr_html", "pins_html", "power_html"])}
      The tile-by-tile map is drawn for builds made with the open-source tools (flow chosen on the <a href="#" data-goto="setup">Setup</a> page).</div>
      <p class="small muted">Build of ${esc(new Date(d.built * 1000).toLocaleTimeString())}. <a href="#" id="chip_reload">Reload</a></p></div>`;
  }
  const groups = Object.entries(d.groups).sort((a, b) => b[1] - a[1]).map(([g, n]) =>
    `<div class="grp${c.off[g] ? " off" : ""}" data-grp="${esc(g)}"><i style="background:${g === "I/O" ? "#888" : groupColor(g)}"></i>
     <span class="mono">${esc(g)}</span><span class="spacer"></span><span class="muted">${n}</span></div>`).join("");
  let detail = '<p class="small muted">Click a tile to list what is placed in it.</p>';
  if (c.sel) {
    const [x, y] = c.sel, here = d.cells.filter((k) => k.x === x && k.y === y);
    detail = `<h3>Tile X${x} Y${y} (${esc(d.grid.kinds[y][x])})</h3>` + (here.length ? `<table class="small">${here.map((k) =>
      `<tr><td class="mono">${esc(k.bel)}</td><td class="mono">${esc(k.type)}</td><td class="mono" style="word-break:break-all">${esc(k.port || k.name)}</td></tr>`).join("")}</table>`
      : '<p class="small muted">empty</p>');
  }
  const when = new Date(d.built * 1000).toLocaleTimeString();
  const failed = d.failed ? `<div class="msg e">Place and route failed: nothing is placed. See the Resources card for what the design needs.</div>` : "";
  return `${resourcesCard(d.resources, d.failed)}<div class="chipgrid"><div>${failed}${chipSVG()}</div><div>
    <div class="card"><h2>Modules</h2><p class="small muted">Cells placed by nextpnr, by module instance (click to hide / show).</p>${groups}</div>
    <div class="card">${detail}</div>
    <p class="small muted">${d.failed ? "Synthesis" : "Placement"} of the last build (${esc(when)}). <a href="#" id="chip_reload">Reload</a></p></div></div>`;
}

// Fit assessment: each resource has its own warning / alarm levels (carry chains are stricter)
function resourcesCard(r, failed) {
  if (!r) return "";
  const pct = (x) => (x.total ? Math.round((100 * x.used) / x.total) : 0);
  const level = (x) => (!x.levels ? "" : pct(x) > x.levels[1] ? "bad" : pct(x) > x.levels[0] ? "warn" : "ok");
  const rows = r.rows.map((x, i) => {
    const p = pct(x), l = level(x);
    const head = x.hard && !(r.rows[i - 1] || {}).hard ? '<tr><td colspan="4" style="padding-top:12px"><b>Hard blocks</b> <span class="muted">(Blocks and Memory pages)</span></td></tr>' : "";
    return `${head}<tr title="${esc(x.hint)}${x.levels ? `\nwarning above ${x.levels[0]} %, alarm above ${x.levels[1]} %` : ""}">
      <td>${esc(x.label)}</td><td style="width:34%"><div class="bar${l === "bad" ? " full" : l === "warn" ? " hi" : ""}${x.levels ? "" : " info"}"><div style="width:${Math.min(p, 100)}%"></div></div></td>
      <td class="mono" style="white-space:nowrap">${x.used} / ${x.total}</td><td class="mono ${l}" style="text-align:right">${p} %</td></tr>`;
  }).join("");
  const rated = r.rows.filter((x) => x.levels);
  const rank = { ok: 0, warn: 1, bad: 2 };
  const worst = rated.reduce((a, x) => (rank[level(x)] > rank[level(a)] || (rank[level(x)] === rank[level(a)] && pct(x) - x.levels[0] > pct(a) - a.levels[0]) ? x : a), rated[0]);
  const get = (k) => r.rows.find((x) => x.key === k);
  const logic = get("logic"), dff = get("dff"), alu = get("alu");
  let cls = level(worst), text;
  const what = `${esc(worst.label.toLowerCase())}: ${pct(worst)} %`;
  if (failed) {
    cls = "bad";
    text = `The design does not fit: place and route failed (counts below are from synthesis). ` +
           (cls && level(worst) !== "ok" ? `Most likely cause: ${what}. ` : "") + `<div class="mono small" style="word-break:break-word;margin-top:4px">${esc(failed)}</div>`;
  } else if (cls === "bad") {
    text = `Nearly full (${what}): further additions may not fit or meet timing. ` +
           (worst.key === "alu" ? "Carry chains (adders, counters, comparators) need runs of consecutive tiles: use fewer or narrower counters, or share one adder." :
            "Simplify the logic, share resources, or move large tables into block RAM.");
  } else if (cls === "warn") {
    text = `Fits, but getting tight (${what}): place and route gets harder and the clock may get slower as the chip fills up.`;
  } else if (r.source === "gowin") {
    text = `Fits comfortably: about ${logic.total - logic.used} logic cells (LUT, adder) and ${dff.total - dff.used} registers are still free.`;
  } else {
    text = `Fits comfortably: about ${logic.total - logic.used} LUT positions, ${alu.total - alu.used} adder cells and ${dff.total - dff.used} flip-flops are still free.`;
  }
  const tmin = r.timing.length ? r.timing.reduce((a, t) => (t.margin < a.margin ? t : a)) : null;
  if (!failed && tmin && tmin.margin !== null) {
    if (tmin.margin < 0) { cls = "bad"; text += ` Timing fails on ${esc(tmin.clock)}: ${tmin.achieved} MHz reachable, ${tmin.target} MHz needed.`; }
    else if (tmin.margin < 15) { if (cls === "ok") cls = "warn"; text += ` Timing is tight on ${esc(tmin.clock)} (${tmin.margin} % margin).`; }
  }
  const timing = r.timing.map((t) => `<tr><td>Clock <span class="mono">${esc(t.clock)}</span></td><td colspan="2" class="mono">${t.achieved} MHz max for ${t.target} MHz</td>
    <td class="mono ${t.margin < 0 ? "bad" : t.margin < 15 ? "warn" : "ok"}" style="text-align:right">${t.margin >= 0 ? "+" : ""}${t.margin} %</td></tr>`).join("");
  const box = { ok: "i", warn: "w", bad: "e" }[cls] || "i";
  return `<div class="card"><h2>Resources</h2><div class="msg ${box}">${text}</div>
    <table class="small restable">${rows}${timing}</table>
    <p class="small muted">${r.source === "synthesis" ? "Needed by the design (synthesis); " : r.source === "gowin" ? "From Gowin's place and route report; " : "Used by the placement; "}hover a row for details.
    ${r.mux ? `${r.mux} wide-multiplexer cells (MUX2) are built from pairs of LUTs. ` : ""}${r.source === "gowin" ? "Timing from Gowin's analysis (slow corner)." : "Timing is an estimate: keep a margin."}</p></div>`;
}

function chipSVG() {
  const d = S.chip.data, g = d.grid, T = 40, G = 4, M = 90;
  const W = g.cols * (T + G), H = g.rows * (T + G);
  const byTile = {};
  for (const k of d.cells) (byTile[k.x + "," + k.y] = byTile[k.x + "," + k.y] || []).push(k);
  const out = [`<svg class="chip" viewBox="${-M} ${-M} ${W + 2 * M} ${H + 2 * M}" xmlns="http://www.w3.org/2000/svg" font-family="monospace">`];
  out.push(`<rect x="-8" y="-8" width="${W + 12}" height="${H + 12}" rx="10" fill="#26323d"/>`);
  const bg = { logic: "#e9eef3", io: "#f3ece0", bsram: "#e6e0f5", pll: "#fde3e3", empty: "#3a4754" };
  const labels = [];
  for (let y = 0; y < g.rows; y++) for (let x = 0; x < g.cols; x++) {
    const kind = g.kinds[y][x], X = x * (T + G), Y = y * (T + G), cells = byTile[x + "," + y] || [];
    const tip = `X${x} Y${y} ${kind}` + (cells.length ? "\n" + cells.map((k) => `${k.bel} ${k.type} ${k.port || k.name}`).slice(0, 20).join("\n") : "");
    const sel = S.chip.sel && S.chip.sel[0] === x && S.chip.sel[1] === y;
    out.push(`<g class="tile" data-tile="${x},${y}"><title>${esc(tip)}</title><rect x="${X}" y="${Y}" width="${T}" height="${T}" rx="3" fill="${bg[kind]}"
      stroke="${sel ? "#00a2ff" : "none"}" stroke-width="${sel ? 2.5 : 0}"/>`);
    const visible = cells.filter((k) => !S.chip.off[k.group]);
    if (kind === "logic") {
      for (let i = 0; i < 8; i++) {
        const k = visible.find((c) => /^(LUT|ALU)/.test(c.bel) && Number(c.bel.slice(3)) === i);
        out.push(`<rect x="${X + 3 + (i % 4) * 9}" y="${Y + 3 + Math.floor(i / 4) * 9}" width="7" height="7" fill="${k ? groupColor(k.group) : "#fff"}" stroke="#b8c2cc" stroke-width=".5"/>`);
      }
      for (let i = 0; i < 6; i++) {
        const k = visible.find((c) => c.bel === "DFF" + i);
        out.push(`<circle cx="${X + 7 + (i % 3) * 13}" cy="${Y + 27 + Math.floor(i / 3) * 8}" r="3" fill="${k ? groupColor(k.group) : "#fff"}" stroke="#b8c2cc" stroke-width=".5"/>`);
      }
    } else if (kind === "io") {
      const ios = visible.filter((c) => c.bel.startsWith("IOB"));
      ios.forEach((k, i) => {
        const col = k.dir === "input" ? COL.input : k.dir === "output" ? COL.output : COL.inout;
        out.push(`<rect x="${X + 4 + (i % 3) * 12}" y="${Y + 4 + Math.floor(i / 3) * 12}" width="10" height="10" rx="2" fill="${col}"/>`);
        if (k.port) labels.push({ x, y, k, col });
      });
    } else if ((kind === "bsram" || kind === "pll") && visible.length) {
      out.push(`<rect x="${X + 4}" y="${Y + 4}" width="${T - 8}" height="${T - 8}" rx="2" fill="${groupColor(visible[0].group)}"/>`);
    }
    out.push("</g>");
  }
  // I/O port labels outside the chip, with the board pin
  for (const { x, y, k, col } of labels) {
    const pin = S.chip.data.pins[k.port], text = k.port + (pin ? ` ${pin.pin}` : "");
    const cx = x * (T + G) + T / 2, cy = y * (T + G) + T / 2;
    let tx, ty, anchor = "start", rot = "";
    if (y === 0) { tx = cx; ty = -14; anchor = "start"; rot = `rotate(-45 ${tx} ${ty})`; }
    else if (y === g.rows - 1) { tx = cx; ty = H + 14; anchor = "end"; rot = `rotate(-45 ${tx} ${ty})`; }
    else if (x === 0) { tx = -14; ty = cy + 4; anchor = "end"; }
    else { tx = W + 10; ty = cy + 4; }
    out.push(`<text x="${tx}" y="${ty}" font-size="11" font-weight="700" fill="${col}" text-anchor="${anchor}" transform="${rot}">${esc(text)}</text>`);
  }
  out.push(`<text x="${W / 2}" y="${H + 70}" font-size="12" fill="#687280" text-anchor="middle">GW1NZ-1: ${g.cols} × ${g.rows} tiles · squares: LUTs (8 per tile) · dots: flip-flops · coloured: used</text>`);
  out.push("</svg>");
  return out.join("");
}

async function loadChip() {
  const c = S.chip;
  if (c.loading) return;
  c.loading = true; c.error = "";
  try { c.data = await api("/api/chip"); } catch (e) { c.error = e.message; c.data = null; } finally { c.loading = false; }
  if (S.tab === "chip") render();
}

// ------------------------------------------------------------------------------------------
// waveforms

S.wv = null;   // {file, files, signals, end, timescale, sel, t0, t1, cursor, data, fmt, req}

function wavesCard() {
  return `<div class="card" id="wvcard"><div class="viewbar"><h2 style="margin:0">Waveforms</h2><span class="spacer"></span>
    <span id="wv_files"></span>
    <select id="wv_fmt" title="Bus values"><option value="hex">hex</option><option value="dec">decimal</option><option value="bin">binary</option></select>
    <button class="small" id="wv_fit">Fit</button><button class="small" id="wv_in">Zoom in</button><button class="small" id="wv_out">Zoom out</button></div>
    <div id="wv_body"><p class="muted small">${S.wvLoading ? "Reading the waveform file…" : "Run the simulation to see the waveforms here."}</p></div></div>`;
}

async function loadWaves(file) {
  if (S.wvLoading) return;                       // a long simulation takes seconds to read: one request at a time
  S.wvLoading = true;
  const body = $("#wv_body");
  if (body && S.project && S.project.waves.length) body.innerHTML = '<p class="muted small">Reading the waveform file…</p>';
  try {
    const r = await api("/api/waves/list" + (file ? "?file=" + encodeURIComponent(file) : ""));
    if (!r.files.length) { if (body) body.innerHTML = '<p class="muted small">Run the simulation to see the waveforms here.</p>'; return; }
    const old = S.wv && S.wv.file === r.file ? S.wv : null;
    const top = r.signals.filter((s) => s.scope === r.tb_top).slice(0, 16).map((s) => s.id);
    S.wv = Object.assign({ fmt: "hex", cursor: null, data: {}, req: 0 }, old || {}, {
      file: r.file, files: r.files, signals: r.signals, end: r.end, timescale: r.timescale,
      sel: old ? old.sel.filter((i) => r.signals[i]) : (top.length ? top : r.signals.slice(0, 12).map((s) => s.id)),
      t0: old ? old.t0 : 0, t1: old ? Math.min(old.t1, r.end) || r.end : r.end, data: {},
    });
    drawWavesPanel();
    fetchWaves();
  } catch (e) { const b = $("#wv_body"); if (b) b.innerHTML = `<div class="msg e">${esc(e.message)}</div>`; }
  finally { S.wvLoading = false; }
}

function drawWavesPanel() {
  const w = S.wv, body = $("#wv_body");
  if (!w || !body) return;
  $("#wv_fmt").value = w.fmt;
  $("#wv_files").innerHTML = w.files.length > 1 ? `<select id="wv_file">${w.files.map((f) => `<option${f === w.file ? " selected" : ""}>${esc(f)}</option>`).join("")}</select>` : `<span class="mono small">${esc(w.file)}</span>`;
  const scopes = {};
  for (const s of w.signals) (scopes[s.scope] = scopes[s.scope] || []).push(s);
  const list = Object.entries(scopes).map(([sc, sigs]) => `<div class="scope">${esc(sc)}</div>` + sigs.map((s) =>
    `<label style="display:block;margin:0;color:var(--ink);font-size:12px"><input type="checkbox" data-sig="${s.id}"${w.sel.includes(s.id) ? " checked" : ""}> ${esc(s.name)}</label>`).join("")).join("");
  body.innerHTML = `<div class="wv"><div class="siglist">${list}</div><div><canvas id="wv_canvas"></canvas>
    <p class="small muted">Wheel to zoom, drag to pan, click to place the cursor (values shown next to the names). Grey blocks: too many changes to show at this zoom.</p></div></div>`;
  wireCanvas();
  paintWaves();
}

let wvTimer = null;
function fetchWaves() {
  clearTimeout(wvTimer);
  wvTimer = setTimeout(async () => {
    const w = S.wv, cv = $("#wv_canvas");
    if (!w || !cv || !w.sel.length) { paintWaves(); return; }
    const req = ++w.req, px = Math.max(200, cv.clientWidth - 200);
    try {
      const d = await api(`/api/waves/data?file=${encodeURIComponent(w.file)}&ids=${w.sel.join(",")}&t0=${Math.floor(w.t0)}&t1=${Math.ceil(w.t1)}&px=${px}`);
      if (req === w.req) { w.data = d; paintWaves(); }
    } catch (e) { toast(e.message, "e"); }
  }, 80);
}

function tsSeconds(ts) {
  const m = /^(\d+)\s*(s|ms|us|ns|ps|fs)$/.exec(ts) || [0, 1, "ns"];
  return Number(m[1]) * { s: 1, ms: 1e-3, us: 1e-6, ns: 1e-9, ps: 1e-12, fs: 1e-15 }[m[2]];
}
function fmtTime(ticks) {
  const t = ticks * tsSeconds(S.wv.timescale), a = Math.abs(t);
  const [u, k] = a >= 1 ? ["s", 1] : a >= 1e-3 ? ["ms", 1e3] : a >= 1e-6 ? ["µs", 1e6] : a >= 1e-9 ? ["ns", 1e9] : ["ps", 1e12];
  return (t * k).toFixed(3).replace(/\.?0+$/, "") + " " + u;
}
function fmtVal(v, width) {
  if (width === 1 || v.length === 0) return v;
  if (/[xz]/.test(v)) return /^[x]+$/.test(v) ? "x" : /^[z]+$/.test(v) ? "z" : v;
  const fmt = S.wv.fmt;
  if (fmt === "bin") return v;
  const n = BigInt("0b" + v);
  return fmt === "dec" ? n.toString(10) : n.toString(16);
}
function valueAt(sig, t) {
  const pts = (S.wv.data[sig] || { points: [] }).points;
  let v = null;
  for (const [pt, pv] of pts) { if (pt <= t) v = pv; else break; }
  return v;
}

function paintWaves() {
  const w = S.wv, cv = $("#wv_canvas");
  if (!w || !cv) return;
  const NAMEW = 200, ROW = 24, AX = 26, dpr = window.devicePixelRatio || 1;
  const Wd = cv.clientWidth, Hd = AX + w.sel.length * ROW + 6;
  cv.style.height = Hd + "px"; cv.width = Wd * dpr; cv.height = Hd * dpr;
  const c = cv.getContext("2d"); c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, Wd, Hd); c.font = "12px ui-monospace, monospace"; c.textBaseline = "middle";
  const span = Math.max(w.t1 - w.t0, 1), X = (t) => NAMEW + ((t - w.t0) / span) * (Wd - NAMEW - 4);
  // axis
  const raw = span / 8, p10 = Math.pow(10, Math.floor(Math.log10(raw))), step = [1, 2, 5, 10].map((m) => m * p10).find((s) => s >= raw);
  c.fillStyle = "#687280"; c.strokeStyle = "#e3e7eb";
  for (let t = Math.ceil(w.t0 / step) * step; t <= w.t1; t += step) {
    const x = X(t); c.beginPath(); c.moveTo(x, AX - 6); c.lineTo(x, Hd); c.stroke(); c.fillText(fmtTime(t), x + 3, 10);
  }
  w.sel.forEach((sid, r) => {
    const sig = w.signals[sid], y0 = AX + r * ROW, yt = y0 + 4, yb = y0 + ROW - 4, ym = (yt + yb) / 2;
    const cur = w.cursor !== null ? valueAt(sid, w.cursor) : null;
    c.fillStyle = "#1d232b"; c.fillText((sig.name.length > 18 ? sig.name.slice(0, 17) + "…" : sig.name), 6, ym);
    if (cur !== null) { c.fillStyle = "#1769aa"; c.fillText(fmtVal(cur, sig.width), 140, ym); }
    const d = w.data[sid];
    if (!d) return;
    const pts = d.points;
    for (let i = 0; i < pts.length; i++) {
      const [t, v] = pts[i], tn = i + 1 < pts.length ? pts[i + 1][0] : w.t1;
      const x1 = Math.max(X(t), NAMEW), x2 = Math.min(X(tn), Wd - 4);
      if (x2 < NAMEW) continue;
      const bad = /x/.test(v) ? "#d32f2f" : /z/.test(v) ? "#f0a500" : null;
      c.strokeStyle = bad || "#2e9d56"; c.lineWidth = 1.5;
      if (sig.width === 1) {
        const y = v === "1" ? yt : v === "0" ? yb : ym;
        c.beginPath();
        if (i > 0 && x1 > NAMEW) { const pv = pts[i - 1][1]; c.moveTo(x1, pv === "1" ? yt : pv === "0" ? yb : ym); }
        else c.moveTo(x1, y);
        c.lineTo(x1, y); c.lineTo(x2, y); c.stroke();
        if (bad) { c.fillStyle = bad + "33"; c.fillRect(x1, yt, x2 - x1, yb - yt); }
      } else {
        const e = Math.min(3, (x2 - x1) / 2);
        c.beginPath(); c.moveTo(x1, ym); c.lineTo(x1 + e, yt); c.lineTo(x2 - e, yt); c.lineTo(x2, ym); c.lineTo(x2 - e, yb); c.lineTo(x1 + e, yb); c.closePath(); c.stroke();
        const txt = fmtVal(v, sig.width);
        if (x2 - x1 > c.measureText(txt).width + 8) { c.fillStyle = bad || "#1d232b"; c.fillText(txt, x1 + 5, ym); }
      }
    }
    c.fillStyle = "rgba(120,130,140,.55)";
    for (const [a, b] of d.dense) { const x1 = Math.max(X(a), NAMEW), x2 = Math.min(X(b), Wd - 4); if (x2 >= NAMEW) c.fillRect(x1, yt, Math.max(x2 - x1, 1.5), yb - yt); }
    c.strokeStyle = "#eef1f4"; c.lineWidth = 1; c.beginPath(); c.moveTo(0, y0 + ROW); c.lineTo(Wd, y0 + ROW); c.stroke();
  });
  if (w.cursor !== null && w.cursor >= w.t0 && w.cursor <= w.t1) {
    const x = X(w.cursor); c.strokeStyle = "#1769aa"; c.lineWidth = 1; c.beginPath(); c.moveTo(x, AX - 8); c.lineTo(x, Hd); c.stroke();
    c.fillStyle = "#1769aa"; c.fillText(fmtTime(w.cursor), Math.min(x + 4, Wd - 90), AX - 2);
  }
}

function wireCanvas() {
  const cv = $("#wv_canvas"), w = S.wv;
  const NAMEW = 200;
  const tAt = (ev) => { const r = cv.getBoundingClientRect(); return w.t0 + ((ev.clientX - r.left - NAMEW) / (r.width - NAMEW - 4)) * (w.t1 - w.t0); };
  cv.onwheel = (ev) => {
    ev.preventDefault();
    const t = Math.min(Math.max(tAt(ev), w.t0), w.t1), f = Math.exp(ev.deltaY * 0.002);
    zoomWaves(f, t);
  };
  let drag = null;
  cv.onmousedown = (ev) => { drag = { x: ev.clientX, t0: w.t0, t1: w.t1, moved: false }; };
  cv.onmousemove = (ev) => {
    if (!drag) return;
    const r = cv.getBoundingClientRect(), dt = ((ev.clientX - drag.x) / (r.width - NAMEW - 4)) * (drag.t1 - drag.t0);
    if (Math.abs(ev.clientX - drag.x) > 3) drag.moved = true;
    if (drag.moved) { w.t0 = drag.t0 - dt; w.t1 = drag.t1 - dt; clampWaves(); paintWaves(); fetchWaves(); }
  };
  cv.onmouseup = (ev) => { if (drag && !drag.moved) { w.cursor = Math.round(tAt(ev)); paintWaves(); } drag = null; };
  cv.onmouseleave = () => { drag = null; };
}

function clampWaves() {
  const w = S.wv, span = Math.min(Math.max(w.t1 - w.t0, 10), w.end || 10);
  if (w.t0 < 0) w.t0 = 0;
  w.t1 = w.t0 + span;
  if (w.t1 > w.end) { w.t1 = w.end; w.t0 = Math.max(0, w.end - span); }
}

function zoomWaves(f, around) {
  const w = S.wv;
  if (!w) return;
  around = around ?? (w.cursor !== null && w.cursor >= w.t0 && w.cursor <= w.t1 ? w.cursor : (w.t0 + w.t1) / 2);
  w.t0 = around - (around - w.t0) * f; w.t1 = around + (w.t1 - around) * f;
  clampWaves(); paintWaves(); fetchWaves();
}
