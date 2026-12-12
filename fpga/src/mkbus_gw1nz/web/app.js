/* mkbus_gw1nz cockpit (plain JavaScript, no build step).  Talks to gui.py through /api/*. */
"use strict";

const TOKEN = document.querySelector('meta[name="mkbus-token"]').content;
const S = {
  tab: "project", board: null, project: null, recent: [], platform: "",
  bits: null, bitsError: "", draft: {}, dirty: false, sel: null, check: null,
  job: null, since: 0, polling: false, build: null, sim: null, prog: null,
  cables: null, cable: null, doctor: null, templates: null, editors: null, chk: null, lint: null,
  flow: "oss", flows: {}, gowin: null,          // build flow (open-source tools or Gowin EDA) and the Gowin setup
  topt: { open: false, draft: null },           // Tool options of the Build page: [oss] in project.toml (draft: edited, not saved)
};
const isGowin = () => S.flow === "gowin";
const FLOW_SHORT = { oss: "open-source tools", gowin: "Gowin EDA" };

// links to the HTML reports Gowin writes (opened in the system's browser)
const REPORT_NAMES = { synthesis_html: "synthesis", pnr_html: "place and route", pins_html: "pins", timing_html: "timing", power_html: "power" };
function reportLinks(reports, keys) {
  const links = (keys || Object.keys(REPORT_NAMES)).filter((k) => reports && reports[k])
    .map((k) => `<a href="#" data-report="${esc(reports[k])}">${REPORT_NAMES[k]}</a>`);
  return links.length ? ` (${links.join(", ")}).` : ".";
}
const COL = { input: "#2f6fde", output: "#e0701b", inout: "#8b3fd6", none: "#2e9d56" };
const OPTS = {
  pull: { values: ["up", "down", "none", "keeper"], dirs: ["input", "output", "inout"], label: "Pull" },
  drive: { values: [4, 8, 12, 16, 24], dirs: ["output", "inout"], label: "Drive (mA)", def: "8" },
  slew: { values: ["fast", "slow"], dirs: ["output", "inout"], label: "Slew rate", def: "fast" },
  hysteresis: { values: ["none", "l2h", "h2l", "high"], dirs: ["input", "inout"], label: "Hysteresis", def: "none" },
  open_drain: { values: [true, false], dirs: ["output", "inout"], label: "Open drain", def: "false" },
};

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(path, body) {
  const opt = { method: body === undefined ? "GET" : "POST", headers: { "X-Token": TOKEN } };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let data = null;
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error((data && data.error) || "HTTP " + r.status);
  return data;
}

function toast(text, kind = "i") {
  let box = $("#toasts");
  if (!box) {
    box = document.createElement("div");
    box.id = "toasts";
    box.style.cssText = "position:fixed;right:16px;top:60px;z-index:20;display:flex;flex-direction:column;gap:6px;max-width:460px";
    document.body.appendChild(box);
  }
  const d = document.createElement("div");
  d.className = "msg " + kind;
  d.style.boxShadow = "0 2px 8px rgba(0,0,0,.15)";
  d.textContent = text;
  box.appendChild(d);
  setTimeout(() => d.remove(), kind === "e" ? 9000 : 4000);
}

// ------------------------------------------------------------------------------------------
// console and jobs

function appendLines(lines) {
  const pre = $("#conlog");
  const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 4;
  const frag = document.createDocumentFragment();
  for (const l of lines) {
    const span = document.createElement("span");
    if (/error|FAIL|failed/i.test(l)) span.className = "e";
    else if (/warning/i.test(l)) span.className = "w";
    else if (/PASS|OK\b|all OK/.test(l)) span.className = "ok";
    else if (/^\[\d\/\d\]|^\$ /.test(l)) span.className = "h";
    span.textContent = l + "\n";
    frag.appendChild(span);
  }
  pre.appendChild(frag);
  if (atEnd) pre.scrollTop = pre.scrollHeight;
}

function setStatus() {
  const j = S.job;
  const el = $("#jobstatus");
  if (!j) { el.textContent = "idle"; $("#jobstop").hidden = true; return; }
  if (j.running) el.innerHTML = `<b>${esc(j.action)}</b> running… ${j.seconds}s`;
  else el.innerHTML = `<b>${esc(j.action)}</b> ${j.ok ? '<span class="ok">done</span>' : '<span class="bad">failed</span>'} (${j.seconds}s)`;
  for (const b of document.querySelectorAll("button[data-run], #qbuild, #qprog")) b.disabled = !!j.running;
  $("#jobstop").hidden = !(j.running && j.can_stop);
}

async function run(action, extra = {}) {
  try {
    if (S.dirty && ["build", "program", "flash"].includes(action)) {
      if (!confirm("The pin map has unsaved changes. Save them before " + action + "?")) return;
      await savePins();
    }
    if (["program", "flash"].includes(action) && S.project && S.project.timing_ok === false &&
        !confirm("This bitstream FAILED timing: some logic is slower than its clock, so the design may not work. " + action + " anyway?")) return;
    if (action === "build" && !isGowin() && toolOptsDirty()) {
      if (!confirm("The tool options have unsaved changes. Save them before the build?")) return;
      if (!(await saveToolOpts())) return;
    }
    if (S.tim && S.tim.dirty && action === "build") {
      if (!confirm("The timing constraints (SDC file) have unsaved changes. Save them before the build?")) return;
      await saveTiming();
    }
    const pre = $("#conlog");
    appendLines(["", "──── " + action + " ────"]);
    pre.scrollTop = pre.scrollHeight;
    S.job = await api("/api/run", Object.assign({ action }, extra));
    S.since = 0;
    setStatus();
    poll();
  } catch (e) { toast(e.message, "e"); }
}

async function poll() {
  if (S.polling) return;
  S.polling = true;
  try {
    for (;;) {
      const j = await api("/api/job?since=" + S.since);
      if (!j) break;
      appendLines(j.lines);
      S.since = j.total;
      S.job = j;
      setStatus();
      if (!j.running) { await jobDone(j); break; }
      await sleep(350);
    }
  } catch (e) { toast(e.message, "e"); } finally { S.polling = false; }
}

async function jobDone(j) {
  if (j.action === "build") S.build = j;
  if (j.action === "sim") S.sim = j;
  if (["program", "flash", "erase", "detect"].includes(j.action)) S.prog = j;
  if (j.action === "setup_full") S.doctor = null;
  if (j.action === "lint") S.lint = j;
  if (j.action === "build") { S.trep.data = null; S.trep.error = ""; S.chip.data = null; S.chip.error = ""; S.blk.data = null; S.mem.est = null; }
  if (j.action === "weblibs") { S.sch.data = null; S.sch.error = ""; }
  if (j.action === "sim" && j.ok) setTimeout(() => S.tab === "sim" && loadWaves(S.wv && S.wv.file), 50);
  toast(j.ok ? j.action + " finished" : j.action + " failed: " + j.error, j.ok ? "i" : "e");
  await refresh();
}

// ------------------------------------------------------------------------------------------
// state

async function refresh() {
  const st = await api("/api/state");
  S.board = st.board;
  S.recent = st.recent;
  S.platform = st.platform;
  S.flows = st.flows || {};
  if (S.flow !== st.flow) {                     // other tools: what the pages say about constraints and results changes
    S.flow = st.flow;
    if (S.tim) resetTiming();
    if (S.trep) S.trep = { data: null, error: "", loading: false, open: {} };
    if (S.ip) resetIp();
    lastStamp = -1;
  }
  const changed = !S.project || !st.project || S.project.root !== st.project.root;
  S.project = st.project;
  if (changed) {
    S.bits = null; S.bitsError = ""; S.sel = null; S.build = null; S.sim = null; S.chk = null; S.lint = null; lastStamp = -1;
    S.sch.data = null; S.sch.error = ""; S.sch.path = []; S.chip.data = null; S.chip.error = ""; S.chip.sel = null; S.wv = null;
    S.blk.data = null; S.blk.out = null; S.blk.list = []; S.mem.out = null; S.mem.est = null; S.mem.list = []; S.mem.listLoaded = false;
    if (S.ip) resetIp();
    resetTiming();
    S.trep = { data: null, error: "", loading: false, open: {} };
    S.topt = { open: false, draft: null };
  }
  if (changed || !S.dirty) await loadDraft();
  renderTop();
  render();
  renderCheckStatus();
  return st;
}

async function loadDraft() {
  S.draft = {};
  S.dirty = false;
  if (!S.project) return;
  try {
    const res = await api("/api/pins/check", { pins: S.project.pins });
    for (const a of res.assignments) S.draft[a.bit] = { pin: a.pin, opts: a.options || {} };
    for (const t of res.ties || []) S.draft[t.bit] = { tie: t.value };
    S.check = res;
  } catch (e) { toast(e.message, "e"); }
  validate();
}

function draftPins() {
  const out = {};
  for (const [bit, a] of Object.entries(S.draft)) {
    if (a.tie !== undefined) out[bit] = { tie: a.tie };        // input without a pin, fixed at 0 or 1
    else out[bit] = Object.keys(a.opts).length ? Object.assign({ pin: a.pin }, a.opts) : a.pin;
  }
  return out;
}

let vTimer = null;
function validate() {
  clearTimeout(vTimer);
  vTimer = setTimeout(async () => {
    try {
      S.check = await api("/api/pins/check", { pins: draftPins(), bits: S.bits });
    } catch (e) { S.check = { errors: [e.message], warnings: [] }; }
    if (S.tab === "pins") renderPinsSide();
  }, 150);
}

async function savePins() {
  try {
    S.project = await api("/api/project/save", { pins: draftPins() });
    await loadDraft();
    toast("Pin map saved to project.toml");
    render();
  } catch (e) { toast(e.message, "e"); throw e; }
}

async function loadPorts() {
  try {
    S.bits = (await api("/api/ports")).bits;
    S.bitsError = "";
  } catch (e) { S.bits = null; S.bitsError = e.message; }
  validate();
  render();
}

// ------------------------------------------------------------------------------------------
// rendering

function renderTop() {
  const p = S.project;
  $("#projbar").innerHTML = p ? `<b>${esc(p.name)}</b> &nbsp; ${esc(p.root)}` : "no project open";
  const ipTab = document.querySelector('nav#tabs button[data-tab="ip"]');
  ipTab.hidden = !isGowin();                    // Gowin's IP cores: only with the Gowin flow
  if (ipTab.hidden && S.tab === "ip") S.tab = "project";
  const fp = $("#flowpill");
  fp.textContent = "builds with: " + (FLOW_SHORT[S.flow] || S.flow);
  fp.className = S.flow;
  $("#qbuild").disabled = !p;
  $("#qprog").disabled = !p;
  for (const b of document.querySelectorAll("nav#tabs button")) b.classList.toggle("on", b.dataset.tab === S.tab);
}

function render() {
  renderTop();
  const v = $("#view");
  const fn = { project: viewProject, pins: viewPins, constraints: viewConstraints, build: viewBuild, timing: viewTiming, schematic: viewSchematic, chip: viewChip, blocks: viewBlocks, memory: viewMemory, ip: viewIp, sim: viewSim,
               program: viewProgram, setup: viewSetup }[S.tab];
  v.innerHTML = fn();
  if (S.tab === "pins") renderPinsSide();
  if (S.tab === "constraints") drawTimingSide();
  if (S.tab === "setup" && !S.doctor) loadDoctor();
  if (S.tab === "setup" && !S.editors) loadEditors();
  if ((S.tab === "setup" || S.tab === "sim") && !S.gowin) loadGowin();
  if (S.tab === "program" && !S.cables) loadCables();
  if (S.tab === "project" && !S.templates) loadTemplates();
  if ((S.tab === "pins" || S.tab === "constraints") && S.project && S.bits === null && !S.bitsError) loadPorts();
  if (S.tab === "schematic" && S.project) { if (!S.sch.data && !S.sch.error) loadSchematic(); else drawSchematic(); }
  if (S.tab === "chip" && S.project && !S.chip.data && !S.chip.error) loadChip();
  if (S.tab === "blocks" && S.project && !S.blk.data && !S.blk.error) loadBlocks();
  if (S.tab === "ip" && S.project && !S.ip.data && !S.ip.error && !S.ip.loading) loadIp();
  if (S.tab === "memory" && S.project) {
    if (!S.mem.out && !S.mem.error && !S.mem.pending) generateMemory();
    if (!S.mem.listLoaded) loadMemoryList();
  }
  if (S.tab === "sim" && S.project) { if (S.wv) drawWavesPanel(); else loadWaves(); }
  setStatus();
}

function needProject() {
  return `<div class="card"><h2>No project open</h2><p class="muted">Open or create a project in the
    <a href="#" data-goto="project">Project</a> tab.</p></div>`;
}

// ---------------- project
function viewProject() {
  const p = S.project;
  const recent = S.recent.map((r) => `<div class="row"><a href="#" data-open="${esc(r)}" class="mono">${esc(r)}</a></div>`).join("") ||
    '<span class="muted small">none yet</span>';
  const tpl = (S.templates || []).map((t) => `<option value="${esc(t.name)}">${esc(t.name)}: ${esc(t.title)}</option>`).join("");
  let cur = "";
  if (p) {
    cur = `<div class="card"><h2>Project ${esc(p.name)}</h2>
      <div class="row"><span class="mono muted">${esc(p.root)}</span><span class="spacer"></span>
        <button class="small" data-openfile=".">Open folder</button></div>
      <div id="checkcard">${checkCard()}</div>
      <h3>Settings</h3>
      <div class="opts">
        <div><label>Name</label><input id="p_name" value="${esc(p.name)}"></div>
        <div><label>Top module</label><input id="p_top" value="${esc(p.top)}"></div>
        <div><label>Clocks</label><div style="padding:6px 0"><a href="#" data-goto="constraints">Constraints page</a>
          <span class="small muted">(${esc(p.sdc)})</span></div></div>
        <div><label>Testbench top module</label><input id="p_tbtop" value="${esc(p.tb_top)}"></div>
        <div><label>SystemVerilog reader</label><select id="p_reader" style="width:100%" title="How Yosys reads the sources (live check, schematic, open-source build).
slang: full SystemVerilog (packages, imports, interfaces, structs), files in any order.
built-in: Yosys read_verilog, Verilog and a subset of SystemVerilog.
auto: slang when a source is a .sv file, else built-in.">${
          [["auto", `auto (${p.reader_used === "slang" ? "slang" : "built-in"})`], ["slang", "slang"], ["yosys", "built-in"]]
            .map(([k, l]) => `<option value="${k}"${p.reader === k ? " selected" : ""}>${esc(l)}</option>`).join("")}</select></div>
      </div>
      <div class="row" style="margin-top:8px"><label style="margin:0;flex:1">Sources (one file or glob per line, relative to the project folder or absolute:
        files outside the project folder are fine, e.g. <span class="mono">../common/uart.v</span>)</label><span class="spacer"></span>
        <button class="small" data-addfiles="p_src" title="Choose a file, or a folder (all its Verilog / VHDL files)">Add files…</button></div>
      <textarea id="p_src" rows="3" style="width:100%" placeholder="e.g. rtl/*.v">${esc(p.sources.join("\n"))}</textarea>
      <div class="row" style="margin-top:8px"><label style="margin:0;flex:1">Testbench files (optional: without a testbench the simulation is skipped)</label><span class="spacer"></span>
        <button class="small" data-addfiles="p_tb" title="Choose a file, or a folder (all its Verilog files)">Add files…</button></div>
      <textarea id="p_tb" rows="2" style="width:100%" placeholder="none (e.g. sim/tb.v)">${esc(p.testbench.join("\n"))}</textarea>
      <label>Excluded files (one file or glob per line; they stay on disk but are not part of the project)</label>
      <textarea id="p_excl" rows="2" style="width:100%" placeholder="e.g. rtl/old_*.v">${esc(p.exclude.join("\n"))}</textarea>
      <label>Files for the Gowin flow only (extra constraints .cst, IP cores, netlists; given to Gowin EDA as they are)</label>
      <textarea id="p_gwfiles" rows="2" style="width:100%" placeholder="e.g. constraints/extra.cst or ip/**/*.v">${esc((p.gowin_files || []).join("\n"))}</textarea>
      <p class="small muted" style="margin:4px 0 0">VHDL sources (.vhd) go in the sources list: they are built by the Gowin flow only.
        Gowin options: <span class="mono">[gowin] options = { ... }</span> in project.toml.</p>
      <div class="row" style="margin-top:10px"><button class="primary" id="p_save">Save settings</button></div>
    </div>`;
  }
  return `<div class="grid2"><div>${cur || needProjectIntro()}</div><div>
    <div class="card"><h2>Open a project</h2>
      <div class="row"><input type="text" id="o_path" placeholder="project folder" value=""><button data-browse="o_path">Browse…</button>
      <button class="primary" id="o_go">Open</button></div>
      <h3>Recent</h3>${recent}</div>
    <div class="card"><h2>New project</h2>
      <label>Start from</label><select id="n_tpl" style="width:100%">${tpl}</select>
      <p class="small muted" style="margin:4px 0 0">The empty project writes only <span class="mono">project.toml</span>: list your sources
        afterwards (they may be anywhere). It can also go into an existing folder that already holds your design files.</p>
      <label>Location (parent folder)</label>
      <div class="row"><input type="text" id="n_loc" value="${esc(p ? p.root.replace(/[\\/][^\\/]*$/, "") : "")}"><button data-browse="n_loc">Browse…</button></div>
      <label>Folder name (also the project name; an existing folder for the empty project)</label><input type="text" id="n_name" style="width:100%" placeholder="my_design">
      <div class="row" style="margin-top:10px"><button class="primary" id="n_go">Create</button></div>
    </div></div></div>`;
}

function msgLine(m) {
  const where = m.file ? `${m.file}${m.line ? ":" + m.line : ""}: ` : "";
  return `<div class="msgline ${m.kind}"${m.file ? ` data-openfile="${esc(m.file)}" data-line="${m.line || ""}" title="Open in the editor"` : ""}>${esc(where + m.text)}</div>`;
}

const ROLE_PILL = { testbench: "testbench", vhdl: "VHDL · Gowin flow", gowin: "Gowin flow only" };

function checkCard() {
  const p = S.project, c = S.chk, r = c && c.result;
  const byFile = {};
  if (r) for (const f of r.files) byFile[f.file] = f;
  const list = r ? r.files.map((f) => f.file) : p.files;          // the check sees new files at once
  const rows = list.map((f) => {
    const st = byFile[f];
    const icon = !st || st.note ? '<span class="st muted">·</span>' : !st.ok ? '<span class="st bad">✗</span>'
      : st.messages.length ? '<span class="st warn">!</span>' : '<span class="st ok">✓</span>';
    const msgs = st ? st.messages.map(msgLine).join("") + (st.note ? `<div class="small muted" style="padding-left:26px">${esc(st.note)}</div>` : "") : "";
    return `<tr><td><input type="checkbox" checked data-toggle="${esc(f)}" title="In the project: untick to leave it out (the file stays on disk)"> ${icon} <span class="mono">${esc(f)}</span> ${st && ROLE_PILL[st.role] ? `<span class="pill">${ROLE_PILL[st.role]}</span>` : ""}${msgs}</td>
      <td style="width:1%;vertical-align:top;white-space:nowrap"><button class="small" data-openfile="${esc(f)}">Open</button></td></tr>`;
  }).join("") + (r ? r.excluded : p.excluded).map((x) => {
    const byPattern = x.pattern !== x.file;
    return `<tr class="excl"><td><input type="checkbox" data-toggle="${esc(x.file)}" data-pattern="${byPattern ? esc(x.pattern) : ""}" title="Excluded: tick to put it back in the project">
      <span class="st muted">–</span> <span class="mono muted" style="text-decoration:line-through">${esc(x.file)}</span>
      <span class="pill">excluded${byPattern ? " by " + esc(x.pattern) : ""}</span></td>
      <td style="width:1%;white-space:nowrap"><button class="small" data-openfile="${esc(x.file)}">Open</button></td></tr>`;
  }).join("");
  const problems = (r ? r.problems.map((m) => m.text) : p.problems) || [];
  const notes = (r ? (r.notes || []).map((m) => m.text) : p.warnings) || [];
  const probHtml = problems.map((t) => `<div class="msg e">${esc(t)}</div>`).join("") + notes.map((t) => `<div class="msg w">${esc(t)}</div>`).join("");
  let elab = "";
  if (c && c.error) elab = `<div class="msg e">${esc(c.error)}</div>`;
  else if (r) {
    elab = r.elab.skipped ? `<div class="small muted">Design (top module <span class="mono">${esc(p.top)}</span>): checked once the ${problems.length ? "problems above are" : "syntax errors are"} fixed.</div>`
      : `<div><span class="st ${r.elab.ok ? "ok" : "bad"}">${r.elab.ok ? "✓" : "✗"}</span> Design, top module <span class="mono">${esc(p.top)}</span>${r.elab.note ? ": " + esc(r.elab.note) : r.elab.ok ? ": all modules found" : ""}</div>${r.elab.messages.map(msgLine).join("")}`;
  }
  const lint = S.lint && !S.lint.running ? (S.lint.ok
    ? `<h3>Deeper check (Verilator)</h3>${(S.lint.result.messages || []).map(msgLine).join("") || '<div class="small ok">no remark</div>'}`
    : `<div class="msg e">${esc(S.lint.error)}</div>`) : "";
  const state = !c || c.checking ? '<span class="small muted">checking…</span>' : r ? `<span class="small muted">checked automatically when a file is saved</span>` : "";
  return `<div class="row"><h3 style="margin:0">Source files</h3><span class="spacer"></span>${state}
      ${c && c.lint_available ? '<button class="small" data-run="lint" title="Verilator lint: undeclared signals, width mismatches, unused signals, ...">Deeper check (Verilator)</button>' : ""}</div>
    ${probHtml}<table>${rows}</table>${elab}${lint}
    <p class="small muted">Click a message to open the file at that line. Add files in the sources / testbench lists below (globs such as rtl/*.v pick up new files).</p>`;
}

function renderCheckStatus() {
  const el = $("#srcstat"), c = S.chk;
  if (!S.project || !c) { el.textContent = ""; return; }
  const r = c.result;
  if (c.error) { el.className = "bad"; el.textContent = "✗ project file"; return; }
  if (!r) { el.className = "busy"; el.textContent = "checking sources…"; return; }
  if (r.errors) { el.className = "bad"; el.textContent = `✗ ${r.errors} error${r.errors > 1 ? "s" : ""}${r.warnings ? `, ${r.warnings} warning${r.warnings > 1 ? "s" : ""}` : ""}`; }
  else if (r.warnings) { el.className = "warn"; el.textContent = `! ${r.warnings} warning${r.warnings > 1 ? "s" : ""}`; }
  else { el.className = "ok"; el.textContent = "✓ sources OK"; }
  if (c.checking) el.textContent += " …";
}

let lastStamp = -1, lastChecking = null;
async function pollCheck() {
  for (;;) {
    try {
      if (S.project) {
        const c = await api("/api/check");
        if (c.stamp !== lastStamp || c.checking !== lastChecking) {
          lastStamp = c.stamp; lastChecking = c.checking;
          S.chk = c;
          renderCheckStatus();
          const card = $("#checkcard");
          if (card) card.innerHTML = checkCard();
          const bits = c.result && c.result.bits;
          if (bits && JSON.stringify(bits) !== JSON.stringify(S.bits)) {     // ports changed: update the pin editor
            S.bits = bits; S.bitsError = "";
            validate();
          }
          if (S.tab === "constraints" && S.tim.view && !c.checking) timingRecheck(0);   // names checked against the new design
        }
      }
    } catch (e) { /* server stopped: keep quiet */ }
    await sleep(1200);
  }
}

function needProjectIntro() {
  return `<div class="card"><h2>Welcome</h2><p>Create a project (empty, or from a template: right), or open an existing
    project folder (one with a <span class="mono">project.toml</span>).</p>
    <p class="muted small">Then: <b>Pins</b> to place your ports on the board, <b>Build</b> to make the bitstream,
    <b>Program</b> to load it into the FPGA. <b>Setup</b> checks the tools.</p></div>`;
}

async function loadTemplates() {
  try { S.templates = await api("/api/templates"); if (S.tab === "project") render(); } catch (e) { toast(e.message, "e"); }
}

// ---------------- pins
function userPin(name) { return S.board.pins.find((p) => p.name === name); }
function bitOfPin() { const m = {}; for (const [b, a] of Object.entries(S.draft)) if (a.pin) m[a.pin] = b; return m; }
function dirOf(bit) { return (S.bits && S.bits[bit]) || "none"; }

function boardSVG() {
  const g = S.board.geometry, W = g.width, H = g.height, M = 12;
  const used = bitOfPin();
  const out = [`<svg class="board" viewBox="${-M} -1.5 ${W + 2 * M} ${H + 3}" xmlns="http://www.w3.org/2000/svg">`];
  // arrowheads: input points at the pin (into the FPGA), output away from it, inout both ways
  out.push("<defs>" + ["input", "output", "inout"].map((d) => `<marker id="ar-${d}" viewBox="0 0 10 10" refX="9" refY="5"
    markerWidth="1.2" markerHeight="1.2" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
    <path d="M0,0 L10,5 L0,10 z" fill="${COL[d]}"/></marker>`).join("") + "</defs>");
  out.push(`<path d="${g.outline}" fill="#1f5d3b" stroke="#123824" stroke-width=".3"/>`);
  out.push(`<text x="${W / 2}" y="${H - 1.6}" font-size="1.1" fill="#f3f3ee" text-anchor="middle">GW1NZ FPGA</text>`);
  const ledCol = { PWR: "#e53935", DONE: "#43a047", RLD: "#fdd835", RST: "#e53935" };
  for (const p of g.parts) {
    let fill = "#1b1b1b", tcol = "#e8e8e8", fs = 0.55;
    if (p.ref === "X1") { fill = "#b9bec4"; tcol = "#222"; fs = 0.5; }
    if (p.ref.startsWith("SW")) { fill = "#d8d2c2"; tcol = "#333"; }
    if (p.ref.startsWith("D")) fill = ledCol[p.label] || "#888";
    if (p.ref === "U1") fs = 0.8;
    out.push(`<g><title>${esc(p.ref + ": " + p.description)}</title><rect x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx=".25" fill="${fill}"/>`);
    if (p.ref.startsWith("SW")) out.push(`<circle cx="${p.x + p.w / 2}" cy="${p.y + p.h / 2}" r=".7" fill="#555"/>`);
    if (p.ref === "SW2") {
      out.push(`<text x="${p.x - .5}" y="${p.y + p.h / 2 + .25}" font-size=".7" fill="#f3f3ee" text-anchor="end">${esc(p.label)}</text>`);
    } else if (p.ref.startsWith("D") || p.ref.startsWith("SW")) {
      out.push(`<text x="${p.x + p.w / 2}" y="${p.y + p.h + (p.ref === "SW1" ? 1.5 : 1.0)}" font-size=".7" fill="#f3f3ee" text-anchor="middle">${esc(p.label)}</text>`);
    } else {
      out.push(`<text x="${p.x + p.w / 2}" y="${p.y + p.h / 2 + fs / 3}" font-size="${fs}" fill="${tcol}" text-anchor="middle">${esc(p.label)}</text>`);
    }
    out.push("</g>");
  }
  // CLK / RESET: on-board pins drawn as clickable parts
  for (const [name, ref] of [["CLK", "X1"], ["RESET", "SW1"]]) {
    const p = g.parts.find((x) => x.ref === ref), pin = userPin(name), bit = used[name];
    const can = S.hl ? (pin.features || {})[S.hl] : null;
    const col = bit ? COL[dirOf(bit)] : can && can[0] ? "#00c853" : "rgba(255,255,255,.0)";
    const sel = S.sel === name;
    out.push(`<g class="partsel" data-pin="${name}"><title>${esc(pinTitle(pin, bit))}</title>
      <rect x="${p.x - .5}" y="${p.y - .5}" width="${p.w + 1}" height="${p.h + 1}" rx=".5" fill="rgba(255,255,255,.04)"
        stroke="${sel ? "#00e5ff" : col}" stroke-width="${sel || bit || (can && can[0]) ? .35 : 0}" stroke-dasharray="${bit || sel ? "" : ".4 .3"}"/></g>`);
    if (bit) {
      // label above the part, leader down to it
      const cx = p.x + p.w / 2;
      out.push(`<line x1="${cx}" y1="${p.y - 2.3}" x2="${cx}" y2="${p.y - 0.6}" stroke="${COL[dirOf(bit)]}" stroke-width=".18" ${arrows(dirOf(bit))}/>`);
      const [x, y, anchor] = [cx, p.y - 2.6, "middle"];
      out.push(`<text x="${x}" y="${y}" font-size=".9" font-weight="700" fill="#fff" text-anchor="${anchor}"
        stroke="${COL[dirOf(bit)]}" stroke-width=".18" paint-order="stroke">${esc(bit)}</text>`);
    }
  }
  for (const p of g.pads) {
    const user = p.user_pin, bit = user ? used[user] : null;
    const left = p.x < W / 2;
    const ring = bit ? COL[dirOf(bit)] : user ? "#d6aa52" : "#b59550";
    const shape = p.shape === "rect"
      ? `<rect class="ring" x="${p.x - .85}" y="${p.y - .85}" width="1.7" height="1.7" fill="${user ? "#d6aa52" : "#a89060"}" stroke="${ring}" stroke-width="${bit ? .45 : .1}"/>`
      : `<circle class="ring" cx="${p.x}" cy="${p.y}" r=".85" fill="${user ? "#d6aa52" : "#a89060"}" stroke="${ring}" stroke-width="${bit ? .45 : .1}"/>`;
    const supply = !user && ["J1", "J2", "J3", "J4"].includes(p.ref) && SUPPLY[p.net];
    const title = user ? pinTitle(userPin(user), bit) : supply ? `${p.ref}.${p.pin} ${p.label}: ${supply.hint}`
      : `${p.ref}.${p.pin}: ${p.label}${p.net ? " (" + p.net + ")" : " (not connected)"}`;
    const can = S.hl && user ? (userPin(user).features || {})[S.hl] : null;
    out.push(`<g class="pad${user ? " user" : ""}"${user ? ` data-pin="${esc(user)}"` : ""}${S.hl && !(can && can[0]) ? ' opacity=".35"' : ""}><title>${esc(title)}</title>${shape}
      <circle cx="${p.x}" cy="${p.y}" r=".5" fill="#2a2a2a"/>`);
    if (can && can[0]) out.push(`<circle cx="${p.x}" cy="${p.y}" r="1.25" fill="none" stroke="#00c853" stroke-width=".28" pointer-events="none"/>`);
    if (S.sel && S.sel === user) out.push(`<circle cx="${p.x}" cy="${p.y}" r="1.45" fill="none" stroke="#00e5ff" stroke-width=".3"/>`);
    out.push("</g>");
    // silkscreen label
    if (p.ref === "J5") {
      const y = p.pin % 2 ? p.y + 1.9 : p.y - 1.15;
      out.push(`<text x="${p.x}" y="${y}" font-size=".55" fill="#f3f3ee" text-anchor="middle">${esc(p.label)}</text>`);
    } else if (p.ref === "J6") {
      out.push(`<text x="${p.x - 1.2}" y="${p.y + .2}" font-size=".55" fill="#f3f3ee" text-anchor="end">${esc(p.label)}</text>`);
    } else {
      out.push(`<text x="${left ? p.x + 1.4 : p.x - 1.4}" y="${p.y + .3}" font-size=".8" fill="#f3f3ee" text-anchor="${left ? "start" : "end"}">${esc(p.label)}</text>`);
    }
    if (supply) {
      // supply pin to wire: line ending with a bar, then GND / 3.3V
      const xb = left ? -3.4 : W + 3.4;
      out.push(`<g><title>${esc(title)}</title><line x1="${xb}" y1="${p.y}" x2="${left ? p.x - 1.05 : p.x + 1.05}" y2="${p.y}" stroke="${supply.color}" stroke-width=".18"/>
        <line x1="${xb}" y1="${p.y - .6}" x2="${xb}" y2="${p.y + .6}" stroke="${supply.color}" stroke-width=".3"/>
        <text x="${left ? xb - .4 : xb + .4}" y="${p.y + .35}" font-size=".95" font-weight="700" fill="${supply.color}" text-anchor="${left ? "end" : "start"}">${supply.text}</text></g>`);
    }
    if (bit) {
      const x = left ? -3.9 : W + 3.9;
      out.push(`<line x1="${left ? -3.6 : W + 3.6}" y1="${p.y}" x2="${left ? p.x - 1.05 : p.x + 1.05}" y2="${p.y}" stroke="${COL[dirOf(bit)]}" stroke-width=".18" ${arrows(dirOf(bit))}/>`);
      out.push(`<text x="${x}" y="${p.y + .35}" font-size=".95" font-weight="700" fill="${COL[dirOf(bit)]}" text-anchor="${left ? "end" : "start"}">${esc(bit)}</text>`);
    }
  }
  for (const ref of ["J1", "J2", "J3", "J4", "J5"]) {
    const p1 = g.pads.find((p) => p.ref === ref && p.pin === 1);
    const pos = { J1: [p1.x, p1.y - 1.6], J2: [p1.x, p1.y - 1.6], J3: [p1.x, p1.y - 1.6], J4: [p1.x, p1.y - 1.6], J5: [p1.x - 1.7, p1.y + .3] }[ref];
    out.push(`<text x="${pos[0]}" y="${pos[1]}" font-size=".6" fill="#b8d8c4" text-anchor="middle">${ref}</text>`);
  }
  out.push("</svg>");
  return out.join("");
}

// Supply pins of the edge connectors that the user wires (5V and AN are not connected on this board)
const SUPPLY = {
  "+3V3": { text: "3.3V", color: "#c62828", hint: "3.3 V supply input: wire your 3.3 V supply here (or plug the board into a mikroBUS socket)" },
  GND: { text: "GND", color: "#37474f", hint: "ground: wire your supply's ground (all GND pins are connected together)" },
};

function arrows(dir) {
  if (dir === "input") return 'marker-end="url(#ar-input)"';
  if (dir === "output") return 'marker-start="url(#ar-output)"';
  if (dir === "inout") return 'marker-start="url(#ar-inout)" marker-end="url(#ar-inout)"';
  return "";                                                   // direction unknown: plain line
}

function pinTitle(pin, bit) {
  let t = `${pin.name} (${pin.gowin}, package pin ${pin.fpga_pin})`;
  if (pin.connector) t += `, ${pin.connector}.${pin.conn_pin}`;
  if (pin.notes.length) t += "\n" + pin.notes.join("\n");
  const f = pin.features || {};
  const no = Object.entries(S.board.features || {}).filter(([k]) => k !== "gclk" && k !== "pll" && f[k] && !f[k][0]).map(([, l]) => l);
  if (no.length) t += `\nnot possible: ${no.join(", ")}`;
  if (S.hl && f[S.hl]) t += `\n${S.board.features[S.hl]}: ${f[S.hl][0] ? "yes" : "no (" + f[S.hl][1] + ")"}`;
  t += bit ? `\nport: ${bit}` : "\nfree: click to assign";
  return t;
}

// what a pin can do (from the server: constraints.io_features), with the reason when it cannot
function featuresHtml(pin) {
  const f = pin.features || {};
  const rows = Object.entries(S.board.features || {}).filter(([k]) => f[k]).map(([k, l]) =>
    `<div class="feat ${f[k][0] ? "yes" : "no"}" title="${esc(f[k][1])}"><span>${f[k][0] ? "✓" : "✗"}</span> ${esc(l)}${f[k][0] ? "" : ` <span class="muted">— ${esc(f[k][1])}</span>`}</div>`);
  return rows.length ? `<div class="feats"><div class="small muted" style="margin-top:8px">I/O possibilities (plain input${pin.direction === "in" ? "" : " / output"}: always)</div>${rows.join("")}
    <div class="small muted">DDR, serializers and delays: <a href="#" data-goto="blocks">Blocks page</a>.</div></div>` : "";
}

function viewPins() {
  if (!S.project) return needProject();
  return `<div class="pins">
    <div class="boardwrap"><div id="boardsvg">${boardSVG()}</div>
      <div class="legend"><span><b style="color:${COL.input}">→●</b> input</span><span><b style="color:${COL.output}">●→</b> output</span>
      <span><b style="color:${COL.inout}">↔●</b> inout</span><span><b style="color:${COL.none}">—●</b> direction unknown</span>
      <span><b style="color:#c62828">|—</b><b style="color:#37474f">|—</b> supply to wire (3.3V, GND)</span>
      <span><i style="background:#d6aa52"></i>free user pin</span><span><i style="background:#a89060"></i>power / JTAG</span></div>
      <div class="row hlrow"><label for="pin_hl" style="margin:0;color:var(--ink)">Show the pins that can do:</label>
        <select id="pin_hl"><option value="">(nothing highlighted)</option>${Object.entries(S.board.features || {}).map(([k, l]) =>
          `<option value="${k}"${S.hl === k ? " selected" : ""}>${esc(l)}</option>`).join("")}</select>
        ${S.hl ? `<span class="small"><b style="color:#00c853">◯</b> can · dimmed: cannot</span>` : ""}</div></div>
    <div id="pinside"></div></div>`;
}

function optControls(bit) {
  const a = S.draft[bit], dir = dirOf(bit), pin = userPin(a.pin);
  const html = [];
  for (const [k, o] of Object.entries(OPTS)) {
    const applies = dir === "none" || o.dirs.includes(dir);
    const def = k === "pull" ? pin.default_pull : o.def;
    const cur = a.opts[k];
    const opts = [`<option value="">default (${esc(def)})</option>`].concat(
      o.values.map((v) => `<option value="${esc(v)}"${cur !== undefined && String(cur) === String(v) ? " selected" : ""}>${esc(v)}</option>`));
    html.push(`<div><label>${o.label}${applies ? "" : " <span class=\"small\">(n/a)</span>"}</label>
      <select data-opt="${k}" data-bit="${esc(bit)}"${applies ? "" : " disabled"}>${opts.join("")}</select></div>`);
  }
  return `<div class="opts">${html.join("")}</div>`;
}

function renderPinsSide() {
  const side = $("#pinside");
  if (!side) return;
  const used = bitOfPin();
  const parts = [];
  // selected pin
  if (S.sel) {
    const pin = userPin(S.sel), bit = used[S.sel];
    const notes = pin.notes.map((n) => `<li>${esc(n)}</li>`).join("");
    let body;
    if (bit) {
      body = `<div class="row"><span>Port</span> <b class="mono">${esc(bit)}</b> <span class="pill ${({ input: "in", output: "out", inout: "inout" })[dirOf(bit)] || ""}">${esc(dirOf(bit) === "none" ? "direction unknown" : dirOf(bit))}</span>
        <span class="spacer"></span><button class="small danger" data-unassign="${esc(bit)}">Unassign</button></div>${optControls(bit)}`;
    } else {
      const free = S.bits ? Object.keys(S.bits).filter((b) => !S.draft[b] || S.draft[b].tie !== undefined) : [];
      const choice = S.bits
        ? `<select id="as_bit">${free.map((b) => `<option>${esc(b)}</option>`).join("")}</select>`
        : `<input type="text" id="as_bit" placeholder="port name, e.g. led or data[0]">`;
      body = (S.bits && !free.length) ? `<p class="muted">Every port of the design already has a pin.</p>`
        : `<div class="row"><span>Assign port</span>${choice}<button class="primary" id="as_go">Assign</button></div>`;
    }
    parts.push(`<div class="card"><h2>${esc(pin.name)} <span class="muted small">${esc(pin.silk || "")} · ${esc(pin.connector ? pin.connector + "." + pin.conn_pin : (pin.name === "CLK" ? "oscillator X1" : "button SW1"))}</span></h2>
      <div class="small muted">${esc(pin.gowin)} · package pin ${pin.fpga_pin} · bank ${pin.bank} · default pull ${esc(pin.default_pull)}${pin.direction === "in" ? " · <b>input only</b>" : ""}</div>
      ${notes ? `<ul class="small" style="margin:6px 0 0 0;padding-left:18px">${notes}</ul>` : ""}
      ${featuresHtml(pin)}
      <div style="margin-top:10px">${body}</div></div>`);
  } else {
    parts.push(`<div class="card"><p class="muted" style="margin:0">Click a pin on the board (gold pads, the oscillator or the RESET button) to assign a port and set its I/O options.</p></div>`);
  }
  // ports table
  const rows = [];
  const names = S.bits ? Object.keys(S.bits) : [];
  for (const b of Object.keys(S.draft)) if (!names.includes(b)) names.push(b);
  // no pin: an output (inout) is not connected (the build removes it); an input needs a pin or a fixed value
  const pinOpts = (cur, d) => {
    const input = !["output", "inout"].includes(d);
    const none = input ? "—" : "— not connected";
    const ties = input ? [0, 1].map((v) => `<option value="tie${v}"${cur === "tie" + v ? " selected" : ""}>tie ${v} (fixed logic ${v}, no pin)</option>`) : [];
    return [`<option value="">${none}</option>`].concat(ties, S.board.pins.map((p) => {
      const by = used[p.name];
      return `<option value="${esc(p.name)}"${p.name === cur ? " selected" : ""}${by && p.name !== cur ? " disabled" : ""}>${esc(p.name)}${p.connector ? " (" + p.connector + "." + p.conn_pin + ")" : ""}${by && p.name !== cur ? " — " + esc(by) : ""}</option>`;
    })).join("");
  };
  for (const b of names) {
    const a = S.draft[b], d = S.bits ? (S.bits[b] || "missing") : "?";
    const tied = a && a.tie !== undefined;
    const opts = tied ? `tie = ${a.tie}` : a ? Object.entries(a.opts).map(([k, v]) => `${k}=${v}`).join(" ") : (d === "output" || d === "inout") ? "not connected" : "";
    const cls = d === "missing" ? "warn" : !a ? (d === "output" || d === "inout" ? "muted" : "bad") : "";
    const cur = tied ? "tie" + a.tie : a ? a.pin : "";
    rows.push(`<tr class="click${a && a.pin && S.sel === a.pin ? " sel" : ""}" data-selbit="${esc(b)}"><td class="mono ${cls}">${esc(b)}</td>
      <td>${d === "missing" ? '<span class="warn small">not in design</span>' : `<span class="small muted">${esc(d)}</span>`}</td>
      <td><select data-pinfor="${esc(b)}">${pinOpts(cur, d)}</select></td><td class="small mono${a ? "" : " muted"}">${esc(opts)}</td></tr>`);
  }
  const portsMsg = S.bitsError ? `<div class="msg e">${esc(S.bitsError)}</div>`
    : S.bits === null ? '<p class="muted small">Reading the ports of the design…</p>' : "";
  parts.push(`<div class="card"><div class="row"><h2 style="margin:0">Ports of ${esc(S.project.top)}</h2><span class="spacer"></span>
      <button class="small" id="reload_ports" title="Read the top-level ports again from the Verilog sources">Reload ports</button></div>
    ${portsMsg}<table><tr><th>port</th><th>direction</th><th>board pin</th><th>options</th></tr>${rows.join("") || '<tr><td colspan="4" class="muted">no ports</td></tr>'}</table></div>`);
  // validation + save
  const c = S.check || { errors: [], warnings: [] };
  const msgs = c.errors.map((e) => `<div class="msg e">${esc(e)}</div>`).join("") + c.warnings.map((w) => `<div class="msg w">${esc(w)}</div>`).join("");
  parts.push(`<div class="card"><div class="row">${S.dirty ? '<span class="dirty">unsaved changes</span>' : '<span class="muted small">saved in project.toml</span>'}
      <span class="spacer"></span><button id="pins_revert"${S.dirty ? "" : " disabled"}>Revert</button>
      <button class="primary" id="pins_save"${S.dirty ? "" : " disabled"}>Save</button></div>
    ${msgs || (S.bits ? '<div class="msg i">Pin map OK for this design.</div>' : "")}
    ${c.cst ? `<details><summary class="small muted">Constraint file that the build will use</summary><pre class="box">${esc(c.cst)}</pre></details>` : ""}</div>`);
  side.innerHTML = parts.join("");
  const svg = $("#boardsvg");
  if (svg) svg.innerHTML = boardSVG();
}

function changed() { S.dirty = true; validate(); renderPinsSide(); }

// ---------------- build
function viewBuild() {
  if (!S.project) return needProject();
  const j = S.build;
  let res = "";
  if (j && !j.running) {
    if (j.ok) {
      const u = j.result.utilization || {};
      const order = ["LUT4", "ALU", "DFF", "IOB", "BSRAM", "rPLL"];
      const keys = order.filter((k) => u[k]).concat(Object.keys(u).filter((k) => !order.includes(k) && u[k][0] > 0 && !["GND", "VCC", "GSR", "BANDGAP"].includes(k)));
      const bars = keys.map((k) => {
        const [used, av] = u[k], pct = av ? Math.round((100 * used) / av) : 0;
        return `<tr><td class="mono">${esc(k)}</td><td style="width:50%"><div class="bar${pct > 90 ? " full" : pct > 70 ? " hi" : ""}"><div style="width:${Math.min(pct, 100)}%"></div></div></td>
          <td class="mono">${used} / ${av}</td><td class="mono">${pct} %</td></tr>`;
      }).join("");
      const tim = Object.entries(j.result.fmax || {}).map(([clk, [got, want]]) =>
        `<tr><td class="mono">${esc(clk)}</td><td class="mono">${got.toFixed(1)} MHz</td>
          <td class="mono">${want ? want.toFixed(3) + " MHz" : '<a href="#" data-goto="constraints">none</a>'}</td>
          <td>${!want ? '<span class="pill bad" title="No timing constraint reached this clock: nextpnr checked it against its 12 MHz default only">no constraint</span>'
            : got >= want ? '<span class="pill ok">OK</span>' : '<span class="pill bad">too slow</span>'}</td></tr>`).join("") +
        (j.result.unconstrained || []).filter((n) => !(n in (j.result.fmax || {}))).map((n) =>
          `<tr><td class="mono">${esc(n)}</td><td class="muted">not timed</td><td><a href="#" data-goto="constraints">none</a></td>
            <td><span class="pill bad" title="A net used as a clock that no constraint reaches: nextpnr does not time this logic">no constraint</span></td></tr>`).join("");
      const warn = (j.result.warnings || []).map((w) => `<div class="msg w">${esc(w)}</div>`).join("");
      const gw = j.result.flow === "gowin";
      res = `<div class="card"><h2 class="${j.result.timing_ok === false ? "bad" : "ok"}">${j.result.timing_ok === false ? "Built, but timing FAILED" : "Build OK"} <span class="muted small">(${j.result.seconds} s, ${esc(FLOW_SHORT[j.result.flow] || "")})</span></h2>
        <div class="row"><span>Bitstream</span><span class="mono">${esc(j.result.bitstream)}</span><span class="spacer"></span>
        <button data-run="program">Program (SRAM)</button><button data-run="flash">Write flash</button></div>${warn}
        <h3>Resources</h3><table>${bars}</table>
        <p class="small"><a href="#" data-goto="chip">Chip map</a>: fit assessment (how much room is left)${gw ? ". Gowin's reports" + reportLinks(S.project.reports) : " and where the design was placed."}</p>
        ${j.result.timing_ok === false ? '<div class="msg e">Timing FAILED: the bitstream may not work at this clock frequency. <a href="#" data-goto="timing">Timing page</a>: critical path and advice.</div>' : ""}
        <h3>${gw ? "Timing (Gowin's analysis: setup, hold, I/O delays)" : "Timing (estimate, keep a margin)"} · <a href="#" data-goto="timing" style="text-transform:none">details</a></h3><table><tr><th>clock</th><th>max</th><th>needed</th><th></th></tr>${tim || '<tr><td colspan="4" class="muted">no clock</td></tr>'}</table></div>`;
    } else {
      res = `<div class="card"><h2 class="bad">Build failed</h2><div class="msg e">${esc(j.error)}</div>
        ${/place and route/.test(j.error) ? '<p class="small">The design may be too large: the <a href="#" data-goto="chip">Chip map</a> shows what it needs against what the FPGA has.</p>' : ""}
        <p class="small muted">The console below shows the messages; logs are in the project's build/ folder.</p></div>`;
    }
  } else if (S.project.bitstream) {
    res = `<div class="card"><p class="muted">Last bitstream: <span class="mono">${esc(S.project.bitstream)}</span>${S.project.built_flow ? ` (built with ${esc(FLOW_SHORT[S.project.built_flow] || S.project.built_flow)})` : ""}</p></div>`;
  }
  const flowSel = Object.keys(S.flows).length > 1 ? `<label style="margin:0">with</label><select id="flow_sel" style="width:auto;flex:0 1 auto" title="Tools that build the design. Gowin EDA must be set up on the Setup page.">${
    Object.entries(S.flows).map(([k, l]) => `<option value="${k}"${k === S.flow ? " selected" : ""}>${esc(l)}</option>`).join("")}</select>` : "";
  const steps = isGowin()
    ? "Constraints (pins, timing) → synthesis (GowinSynthesis) → place and route, timing analysis (Gowin) → bitstream. Gowin applies the whole SDC file (I/O delays, false paths, …), checks hold times and reads VHDL."
    : "Synthesis (Yosys) → constraints (pins, timing) → place and route (nextpnr) → bitstream (Apicula).";
  return `<div class="card"><h2>Build</h2><p class="muted small">${steps}</p>
    <div class="row"><button class="primary" data-run="build">Build</button>${flowSel}
    ${isGowin() ? "" : '<label style="margin:0">seed</label><input id="seed" type="number" style="width:90px" placeholder="auto" title="Another placement seed can help when timing fails">'}
    <span class="spacer"></span><button class="small" data-openfile="build">Open build folder</button></div>
    ${isGowin() ? '<p class="small muted">Gowin <code>set_option</code> values: <code>[gowin] options</code> in project.toml (e.g. <code>{ place_option = 2 }</code>).</p>' : toolOptsHTML()}</div>${res}`;
}

// Tool options: extra command-line options of each open-source tool, saved in project.toml [oss]
const toolOptsSaved = () => (S.project && S.project.oss_options) || {};
function toolOptsDraft() {
  if (!S.topt.draft) S.topt.draft = Object.assign({}, toolOptsSaved());
  return S.topt.draft;
}
function toolOptsDirty() {
  if (!S.project || !S.topt.draft) return false;
  const a = S.topt.draft, b = toolOptsSaved();
  return (S.project.tools || []).some((t) => (a[t.key] || "").trim() !== (b[t.key] || "").trim());
}
function toolOptsHTML() {
  const tools = S.project.tools || [], d = toolOptsDraft();
  const used = tools.filter((t) => (toolOptsSaved()[t.key] || "").trim()).length;
  const rows = tools.map((t, i) => `<div class="toolopt">
      <label for="topt_${t.key}">[${[1, 3, 4][i] || "?"}/4] ${esc(t.step)}: <b>${esc(t.label)}</b></label>
      <div class="row"><input type="text" id="topt_${t.key}" data-topt="${t.key}" class="mono" spellcheck="false" autocomplete="off"
        value="${esc(d[t.key] || "")}" placeholder="e.g. ${esc(t.example)}">
        <button class="small ghost" data-run="toolhelp" data-tool="${t.key}" title="Print the options of ${esc(t.label)} in the console">Options…</button></div>
      <div class="small muted mono given" title="What the build gives this tool; your options are added after the build's own">${esc(t.given)}</div></div>`).join("");
  return `<details class="doc" id="topt_d"${S.topt.open || used ? " open" : ""}>
    <summary>Tool options${used ? ` <span class="pill">${used} set</span>` : ""} <span class="muted small" style="font-weight:normal">(advanced: extra command-line options for each tool)</span></summary>
    <p class="small muted">Added to the options the build gives each tool (shown under each field), for this project
      (<code>[oss]</code> in project.toml; <code>mkbus_gw1nz build</code> uses them too). Quote a value that has spaces.
      Options that the build sets itself, that another setting owns (seed, clocks, pins), or that would disable a pin the
      board needs (JTAG, DONE, RECONFIG_N) are refused when you save.</p>
    ${rows}
    <div class="row"><button id="topt_save"${toolOptsDirty() ? "" : " disabled"}>Save tool options</button>
      <button id="topt_reset" class="ghost"${toolOptsDirty() ? "" : " disabled"}>Undo changes</button>
      <span class="muted small">${toolOptsDirty() ? "unsaved changes" : ""}</span></div>
  </details>`;
}
async function saveToolOpts() {
  try {
    S.project = await api("/api/project/save", { oss_options: S.topt.draft || {} });
    S.topt.draft = null;
    toast("Tool options saved: used by the next build");
    render();
    return true;
  } catch (e) { toast(e.message, "e"); return false; }
}

// ---------------- simulate
function viewSim() {
  if (!S.project) return needProject();
  const p = S.project, j = S.sim;
  let res = "";
  if (j && !j.running) {
    if (j.ok) {
      const v = j.result.verdict || "simulation finished";
      const cls = /PASS/.test(v) ? "pass" : /FAIL/.test(v) ? "fail" : "";
      res = `<div class="card"><div class="verdict ${cls}">${esc(v)}</div>
        ${j.result.vcd ? `<div class="row" style="margin-top:10px"><span class="mono">${esc(j.result.vcd)}</span><span class="spacer"></span>
        <button data-waves="${esc(j.result.vcd)}">Open waveforms</button></div>` : ""}</div>`;
    } else res = `<div class="card"><div class="msg e">${esc(j.error)}</div></div>`;
  }
  const tb = p.testbench.length ? p.testbench.map((t) => `<span class="mono">${esc(t)}</span>`).join(", ")
    : `<span class="muted">none: the simulation is skipped (add testbench files in the <a href="#" data-goto="project">Project</a> tab to simulate)</span>
       ${(p.warnings || []).map((t) => `<div class="msg w">${esc(t)}</div>`).join("")}`;
  return `<div class="card"><h2>Simulate</h2><p class="small muted">Icarus Verilog runs the testbench (top module <span class="mono">${esc(p.tb_top)}</span>) with your sources;
    waveforms open in GTKWave or Surfer.</p><div>Testbench: ${tb}</div>${simModelsRow()}
    <div class="row" style="margin-top:10px"><button class="primary" data-run="sim"${p.testbench.length ? "" : " disabled"}>Run simulation</button>
    ${p.waves.length ? `<span class="spacer"></span><button data-waves="${esc(p.waves[p.waves.length - 1])}" title="Open in GTKWave / Surfer">Open in GTKWave</button>` : ""}</div></div>${res}${wavesCard()}`;
}

// Models of the FPGA primitives (rPLL, OSCZ, block RAM...) that the simulation uses
function simModelsRow() {
  const g = S.gowin;
  if (!g || !g.sim_models_all) return "";
  const opts = Object.entries(g.sim_models_all).map(([k, l]) => `<option value="${k}"${k === g.sim_models ? " selected" : ""}>${esc(k === "auto" ? "automatic: " + l : l)}</option>`).join("");
  const now = g.sim_error ? `<div class="msg e">${esc(g.sim_error)}</div>`
    : g.sim_kind === "gowin" ? `<div class="small muted">Now: <b>Gowin's simulation library</b> (<span class="mono">${esc(g.simlib)}</span>, used where it is). The rPLL, the oscillator,
        the clock dividers, selectors and enables, the block RAM and the user flash simulate as Gowin models them; no <span class="mono">GSR</span> instance is needed in the testbench.</div>`
    : `<div class="small muted">Now: <b>open-source models</b> (Yosys). The rPLL, OSCZ, CLKDIV, DCS, DQCE and DHCEN are empty boxes there: their outputs stay
        undefined, so use the wrappers of the Blocks page (they carry a simulation model)${g.simlib ? ", or choose Gowin's library" : g.ok ? "" : ", or set up Gowin EDA (Setup page) for its simulation library"}.</div>`;
  return `<div class="row" style="margin-top:10px"><label style="margin:0">Models of the FPGA primitives</label>
    <select id="sim_models" style="width:auto;flex:0 1 auto"${g.sim_models_fixed ? " disabled" : ""}>${opts}</select></div>${now}`;
}

// ---------------- program
function viewProgram() {
  if (!S.project) return needProject();
  const c = S.cables;
  let adapters = '<p class="muted small">Scanning…</p>';
  if (c && c.error) adapters = `<div class="msg e">${esc(c.error)}</div>`;
  else if (c) {
    adapters = c.found.length ? `<table>${c.found.map((a) => `<tr><td class="mono">${esc(a.describe)}</td><td>cable <b class="mono">${esc(a.cable)}</b></td></tr>
        ${a.accessible ? "" : `<tr><td colspan="2"><div class="msg w">${esc(a.hint)}</div></td></tr>`}`).join("")}</table>`
      : `<div class="msg w">No JTAG adapter found. Plug it in. ${esc(c.hint)}</div>`;
    if (c.udev && c.found.some((a) => !a.accessible)) {
      adapters += `<p class="small">Run once in a terminal, then unplug / replug the adapter:</p><pre class="box">sudo tee /etc/udev/rules.d/60-mkbus-gw1nz-jtag.rules &gt;/dev/null &lt;&lt;'EOF'
${esc(c.udev)}EOF
sudo udevadm control --reload-rules &amp;&amp; sudo udevadm trigger</pre>`;
    }
  }
  const cur = S.cable ?? S.project.cable;
  const list = c ? Array.from(new Set(c.found.map((a) => a.cable).concat(c.common))) : [];
  const all = c ? c.all.map((n) => `<option value="${esc(n)}">`).join("") : "";
  const p = S.project;
  const res = S.prog && !S.prog.running ? `<div class="msg ${S.prog.ok ? "i" : "e"}">${esc(S.prog.action)}: ${S.prog.ok ? "done" : esc(S.prog.error)}</div>` : "";
  return `<div class="grid2"><div>
    <div class="card"><h2>Program the FPGA</h2>
      <div class="row"><span>Bitstream</span><span class="mono">${esc(p.bitstream || "none: build first")}</span></div>
      <div class="row" style="margin-top:10px">
        <button class="primary" data-run="program"${p.bitstream ? "" : " disabled"} title="Fast; lost at power-off">Program SRAM</button>
        <button data-run="flash"${p.bitstream ? "" : " disabled"} title="Kept after power-off and loaded by the RELOAD button">Write flash</button>
        <button data-run="erase" title="Erase SRAM and flash: blank at power-up, back to SRAM-only work">Erase flash</button>
        <button data-run="detect" title="Read the FPGA ID over JTAG (checks the wiring)">Detect FPGA</button></div>
      ${res}
      <p class="small muted">SRAM: loaded at once, lost at power-off. Flash: loaded at every power-up and by the RELOAD button.
      Erase flash: clears both, the FPGA stays blank at power-up (DONE LED off); then work with Program SRAM only.
      If a design ever blocks JTAG, fit the J6 jumper and power-cycle.</p></div>
    <div class="card"><h2>Wiring (J5)</h2>
      <p class="small">J5 has the Gowin download cable pinout (2x5, 2.54 mm); other adapters connect with flying wires, 3.3 V I/O:</p>
      <table class="small"><tr><th>signal</th><th>J5 pin</th></tr><tr><td>TCK</td><td>1</td></tr><tr><td>TDI</td><td>3</td></tr>
      <tr><td>TDO</td><td>5</td></tr><tr><td>TMS</td><td>9</td></tr><tr><td>GND</td><td>2, 10</td></tr><tr><td>3.3 V reference (VCC)</td><td>6</td></tr></table>
      <p class="small muted">Power the board from the mikroBUS socket or with 3.3 V on J1.7 (3V3) / J1.8 (GND).</p></div>
    </div><div>
    <div class="card"><div class="row"><h2 style="margin:0">JTAG adapter</h2><span class="spacer"></span><button class="small" id="scan">Scan USB</button></div>
      ${adapters}
      <label>Cable used (openFPGALoader name; "auto" detects the adapter plugged in)</label>
      <div class="row"><input type="text" id="cable" list="cablelist" value="${esc(cur)}"><datalist id="cablelist"><option value="auto">${all}</datalist>
      <button id="cable_save" title="Store in project.toml">Save for this project</button></div>
      <div class="row small" style="margin-top:6px">${["auto"].concat(list).map((n) => `<a href="#" data-cable="${esc(n)}" class="mono">${esc(n)}</a>`).join(" · ")}</div>
      <p class="small muted">Any adapter supported by openFPGALoader works (FT2232/FT232H boards, CH347, Gowin GWU2X, J-Link, CMSIS-DAP, ...).
      FTDI adapters with JTAG on the second interface: choose the "_b" cable (e.g. ft2232_b).</p></div></div></div>`;
}

async function loadCables() {
  try { S.cables = await api("/api/cables"); } catch (e) { S.cables = { error: e.message, found: [], common: [], all: [] }; }
  if (S.tab === "program") render();
}

// ---------------- setup
function viewSetup() {
  const d = S.doctor;
  if (!d) return '<div class="card"><p class="muted">Checking the tools…</p></div>';
  const tools = Object.entries(d.tools || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="mono small">${esc(v)}</td></tr>`).join("");
  const why = { openFPGALoader: "programming", iverilog: "simulation", gtkwave: "waveforms", surfer: "waveforms" };
  const progs = Object.entries(d.programs || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v ? '<span class="pill ok">found</span>' : '<span class="pill bad">missing</span>'}</td>
    <td class="mono small">${esc(v || why[k])}</td></tr>`).join("");
  return `<div class="grid2"><div>
    <div class="card"><h2>Toolchain</h2>${d.error ? `<div class="msg e">${esc(d.error)}</div>` : ""}
      <p class="small">mkbus_gw1nz ${esc(d.version)} · Python ${esc(d.python)} · ${esc(d.platform)} · tools: <b>${esc(d.provider || "?")}</b></p>
      <table>${tools}</table></div>
    <div class="card"><h2>Programs</h2><table>${progs}</table>
      ${d.oss ? `<p class="small muted">OSS CAD Suite ${esc(d.oss_cad_date)} in <span class="mono">${esc(d.oss)}</span></p>` : ""}</div>
    </div><div>
    ${gowinCard()}
    ${editorCard()}
    <div class="card"><h2>OSS CAD Suite</h2>
      <p class="small">Adds the programmer (openFPGALoader), the simulator (Icarus Verilog), waveform viewers (GTKWave, Surfer) and native,
      faster synthesis tools. Download 0.6–0.75 GB (checked with SHA-256), about 2.5 GB on disk, no administrator rights.</p>
      ${d.oss ? '<p class="ok">Installed.</p>' : `<button class="primary" data-run="setup_full">Install OSS CAD Suite ${esc(d.oss_cad_date)}</button>`}
      ${S.platform.startsWith("linux") ? '<p class="small muted">On Debian/Ubuntu you can instead: <span class="mono">sudo apt install openfpgaloader iverilog gtkwave</span> (untested versions: Debian 13\'s openFPGALoader 0.13.1 makes flash writes with the CH347 adapter take a random 20 s to 1.5 min instead of about 3 s)</p>' : ""}</div>
    <div class="card"><h2>About</h2><p class="small">Open-source tools: Yosys, nextpnr, Project Apicula, openFPGALoader, Icarus Verilog.
      Nothing else is needed. Gowin EDA is optional: it is the vendor's own software, installed by you under its own licence, never
      downloaded nor distributed by mkbus_gw1nz. Licences and trademark notes: <span class="mono">fpga/THIRD_PARTY.md</span>.</p></div></div></div>`;
}

// Gowin EDA (vendor tools): the setup script that gives access to them, and the flow used by Build
function gowinCard() {
  const g = S.gowin;
  if (!g) return '<div class="card"><h2>Gowin EDA (vendor tools, optional)</h2><p class="muted small">Looking for the Gowin tools…</p></div>';
  const state = !g.setup ? '<p class="small muted">Not set up: the open-source tools build the design.</p>'
    : g.ok ? `<table class="small"><tr><td>gw_sh</td><td><span class="pill ok">found</span></td><td class="mono">${esc(g.gw_sh)}</td></tr>
        <tr><td>device</td><td><span class="pill ok">known</span></td><td class="mono">${esc(g.device)}</td></tr>
        <tr><td>simulation library</td><td>${g.simlib ? '<span class="pill ok">found</span>' : '<span class="pill">not found</span>'}</td>
          <td class="mono">${esc(g.simlib || "simlib/gw1n/prim_sim.v")}</td></tr></table>`
    : `<div class="msg e">${esc(g.error)}</div>`;
  const flows = Object.entries(g.flows).map(([k, l]) =>
    `<label class="radio"><input type="radio" name="gw_flow" value="${k}"${g.flow === k ? " checked" : ""}${(k === "gowin" && !g.ok) || g.flow_fixed ? " disabled" : ""}> ${esc(l)}</label>`).join("");
  return `<div class="card"><h2>Gowin EDA (vendor tools, optional)</h2>
    <p class="small">If Gowin EDA is installed on this computer, the design can be built with it instead of the open-source tools: it applies the
      whole SDC file (I/O delays, false and multicycle paths, clock groups), checks hold times, reads VHDL and Gowin's own files (IP cores, extra
      constraints). Give the <b>setup script</b> that prepares its environment (the script is <i>sourced</i>: it must put Gowin's
      <span class="mono">gw_sh</span> on the PATH), or the Gowin installation folder.</p>
    <div class="row"><input type="text" id="gw_setup" placeholder="${S.platform === "win32" ? "e.g. C:\\Gowin\\Gowin_V1.9.11.03" : "e.g. ~/mytools/setup/setup_gowin.bsh"}" value="${esc(g.setup)}"${g.from_env ? " disabled" : ""}>
      <button data-browsefile="gw_setup"${g.from_env ? " disabled" : ""}>Browse…</button><button class="primary" id="gw_save"${g.from_env ? " disabled" : ""}>Save and check</button></div>
    ${g.from_env ? '<p class="small muted">Set by the environment variable MKBUS_GOWIN_SETUP.</p>' : ""}
    ${state}
    <h3>Build with</h3><div class="flows">${flows}</div>
    <p class="small muted">${g.flow_fixed ? "Fixed for this session (--flow or MKBUS_FLOW). " : ""}Saved for your user. Everything else stays the same with both: pins, live source
      check, schematic and simulation (open-source tools), programming (openFPGALoader).</p></div>`;
}

async function loadGowin() {
  try { S.gowin = await api("/api/gowin"); } catch (e) { S.gowin = { setup: "", ok: false, error: e.message, flows: S.flows, flow: S.flow }; }
  if (S.tab === "setup" || S.tab === "sim") render();
}

async function setFlow(flow) {
  try {
    S.gowin = await api("/api/gowin", { flow });
    toast("Builds now use: " + (FLOW_SHORT[S.gowin.flow] || S.gowin.flow));
  } catch (e) { toast(e.message, "e"); }
  await refresh();
}

function editorCard() {
  const e = S.editors;
  if (!e) return '<div class="card"><h2>Editor</h2><p class="muted small">Looking for editors…</p></div>';
  const cur = e.current || {};
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  let selected = "auto";
  e.options.forEach((o, i) => { if (cur.argv && same(o.argv, cur.argv)) selected = String(i); });
  if (cur.argv && selected === "auto") selected = "custom";
  const opts = [`<option value="auto"${selected === "auto" ? " selected" : ""}>Automatic (now: ${esc(e.automatic)})</option>`]
    .concat(e.options.map((o, i) => `<option value="${i}"${selected === String(i) ? " selected" : ""}>${esc(o.label)}</option>`))
    .concat([`<option value="custom"${selected === "custom" ? " selected" : ""}>Other command…</option>`]);
  return `<div class="card"><h2>Editor</h2>
    <p class="small">Used by the <b>Open</b> buttons of the source files. Automatic: <span class="mono">$EDITOR</span> if set,
    else Visual Studio Code, else a text editor of the system.</p>
    <div class="row"><select id="ed_sel">${opts.join("")}</select><button class="primary" id="ed_save">Save</button></div>
    <div id="ed_custom_row" class="row" style="margin-top:6px"${selected === "custom" ? "" : " hidden"}>
      <input type="text" id="ed_custom" placeholder="${S.platform === "win32" ? "e.g. C:\\Tools\\editor.exe" : "e.g. geany, or subl -n"}" value="${esc(selected === "custom" ? cur.label : "")}"></div>
    <p class="small muted">Current: <b>${esc(cur.label || "automatic")}</b>. Terminal editors (nano, vim, ...) open in a terminal window.
    Saved for your user, for every project.</p></div>`;
}

async function loadEditors() {
  try { S.editors = await api("/api/editors"); } catch (e) { S.editors = { current: {}, automatic: "?", options: [] }; toast(e.message, "e"); }
  if (S.tab === "setup") render();
}

async function loadDoctor() {
  try { S.doctor = await api("/api/doctor"); } catch (e) { S.doctor = { error: e.message }; }
  if (S.tab === "setup") render();
}

// ------------------------------------------------------------------------------------------
// folder browser

// onPick(refs): "Add files" of the source lists (a file, or the HDL files of a folder, as project.toml writes them)
async function browse(targetId, files = false, onPick = null) {
  const start = onPick ? (S.project ? S.project.root : "") : $("#" + targetId).value;
  const modal = $("#modal");
  async function show(path) {
    let r;
    try { r = await api("/api/browse?path=" + encodeURIComponent(path) + (files ? "&files=1" : "")); } catch (e) { toast(e.message, "e"); return; }
    modal.innerHTML = `<div class="dialog"><header>${files ? "Choose a file (or a folder)" : "Choose a folder"}</header><div class="body">
      <div class="row"><button class="small" data-go="${esc(r.parent)}">↑ Up</button><span class="mono small">${esc(r.path)}</span>
      ${r.is_project ? '<span class="pill ok">project</span>' : ""}</div>
      <div class="row small" style="margin:6px 0">${r.roots.map((x) => `<a href="#" data-go="${esc(x)}">${esc(x)}</a>`).join(" · ")}</div>
      <div class="dirlist">${r.entries.map((e) => e.file ? `<div data-pick="${esc(e.path)}" data-ref="${esc(e.ref || e.path)}">📄 ${esc(e.name)}</div>`
        : `<div data-go="${esc(e.path)}">📁 ${esc(e.name)} ${e.project ? '<span class="pill ok">project</span>' : ""}</div>`).join("") || '<p class="muted small">empty</p>'}</div>
      </div><footer><button id="b_cancel">Cancel</button><button class="primary" id="b_ok">${onPick ? "Add the Verilog / VHDL files of this folder" : "Select this folder"}</button></footer></div>`;
    modal.hidden = false;
    modal.onclick = (ev) => {
      const go = ev.target.closest("[data-go]");
      if (go) { ev.preventDefault(); show(go.dataset.go); return; }
      const pick = ev.target.closest("[data-pick]");
      if (pick) {
        if (onPick) onPick([pick.dataset.ref]); else $("#" + targetId).value = pick.dataset.pick;
        modal.hidden = true; return;
      }
      if (ev.target.id === "b_cancel" || ev.target === modal) modal.hidden = true;
      if (ev.target.id === "b_ok" && onPick) {
        const exts = [...new Set(r.entries.filter((e) => e.file).map((e) => (e.name.match(/\.(v|sv|vhd|vhdl)$/i) || [])[1]).filter(Boolean).map((x) => x.toLowerCase()))];
        if (!exts.length) { toast("No Verilog / VHDL file in this folder", "w"); return; }
        const dir = r.ref && r.ref !== "." ? r.ref.replace(/[\\/]$/, "") + "/" : "";
        onPick(exts.map((x) => dir + "*." + x)); modal.hidden = true;
      } else if (ev.target.id === "b_ok") { $("#" + targetId).value = r.path; modal.hidden = true; }
    };
  }
  show(start);
}

// ------------------------------------------------------------------------------------------
// events

document.addEventListener("click", async (ev) => {
  const t = ev.target;
  const tab = t.closest("nav#tabs button");
  if (tab) { S.tab = tab.dataset.tab; render(); return; }
  const goto = t.closest("[data-goto]");
  if (goto) { ev.preventDefault(); if (goto.dataset.hl !== undefined) S.hl = goto.dataset.hl; S.tab = goto.dataset.goto; render(); return; }
  const r = t.closest("[data-run]");
  if (r) {
    const a = r.dataset.run;
    if (a === "flash" && !confirm("Write the bitstream to the FPGA's internal flash?")) return;
    if (a === "erase" && !confirm("Erase the FPGA's SRAM and internal flash? The design stored on the board is lost; the FPGA stays blank at power-up.")) return;
    if (a === "setup_full" && !confirm("Download and install the OSS CAD Suite (0.6–0.75 GB)?")) return;
    const extra = {};
    if (a === "build" && $("#seed")) extra.seed = $("#seed").value;
    if (a === "toolhelp") extra.tool = r.dataset.tool;
    if (["program", "flash", "erase", "detect"].includes(a)) extra.cable = ($("#cable") && $("#cable").value) || S.cable || "";
    run(a, extra);
    return;
  }
  if (t.id === "qbuild") { S.tab = "build"; render(); run("build"); return; }
  if (t.id === "topt_save") { saveToolOpts(); return; }
  if (t.id === "topt_reset") { S.topt.draft = null; render(); return; }
  if (t.id === "qprog") { run("program", { cable: S.cable || "" }); return; }
  if (t.id === "quit") {
    if (!confirm("Stop the cockpit?")) return;
    try { await api("/api/shutdown", {}); } catch (e) { /* server gone */ }
    document.body.innerHTML = '<p style="padding:40px">The cockpit is stopped. Start it again with <code>mkbus_gw1nz gui</code>.</p>';
    return;
  }
  if (t.id === "conclear") { $("#conlog").textContent = ""; return; }
  if (t.id === "contoggle") { const c = $("#console"); c.classList.toggle("hidden"); t.textContent = c.classList.contains("hidden") ? "Show" : "Hide"; return; }
  const br = t.closest("[data-browse]");
  if (br) { browse(br.dataset.browse); return; }
  const bf = t.closest("[data-browsefile]");
  if (bf) { browse(bf.dataset.browsefile, true); return; }
  const af = t.closest("[data-addfiles]");
  if (af) {
    const ta = $("#" + af.dataset.addfiles);
    browse(af.dataset.addfiles, true, (refs) => {
      const have = ta.value.split("\n").map((s) => s.trim()).filter(Boolean);
      ta.value = have.concat(refs.filter((x) => !have.includes(x))).join("\n");
      toast("Added: " + refs.join(", ") + ". Save settings to keep it");
    });
    return;
  }
  if (t.id === "jobstop") {
    try { await api("/api/stop", {}); toast("Stopping…"); } catch (e) { toast(e.message, "e"); }
    return;
  }
  if (t.id === "gw_save") {
    t.disabled = true;
    toast("Checking the Gowin tools…");
    try {
      S.gowin = await api("/api/gowin", { setup: $("#gw_setup").value.trim() });
      toast(!S.gowin.setup ? "Gowin setup removed" : S.gowin.ok ? "Gowin EDA found: choose it under \"Build with\"" : "Saved, but the Gowin tools do not run yet", S.gowin.ok || !S.gowin.setup ? "i" : "e");
    } catch (e) { toast(e.message, "e"); }
    S.doctor = null;
    await refresh();
    return;
  }
  const rp = t.closest("[data-report]");
  if (rp) {
    ev.preventDefault();
    try { await api("/api/open", { path: rp.dataset.report, external: true }); } catch (e) { toast(e.message, "e"); }
    return;
  }
  const op = t.closest("[data-open]");
  if (op) { ev.preventDefault(); return openProject(op.dataset.open); }
  if (t.id === "o_go") return openProject($("#o_path").value);
  if (t.id === "n_go") {
    const loc = $("#n_loc").value.trim(), name = $("#n_name").value.trim();
    if (!loc || !name) { toast("Choose a location and a folder name", "w"); return; }
    try {
      const tpl = $("#n_tpl").value;
      await api("/api/project/new", { path: loc.replace(/[\\/]$/, "") + "/" + name, template: tpl });
      toast(tpl === "empty" ? "Empty project created: list your sources and the top module" : "Project created");
      S.tab = tpl === "empty" ? "project" : "pins";
      await refresh();
    } catch (e) { toast(e.message, "e"); }
    return;
  }
  if (t.id === "p_save") {
    const lines = (id) => $(id).value.split("\n").map((s) => s.trim()).filter(Boolean);
    try {
      await api("/api/project/save", { name: $("#p_name").value.trim(), top: $("#p_top").value.trim(),
        tb_top: $("#p_tbtop").value.trim(), sources: lines("#p_src"), testbench: lines("#p_tb"), exclude: lines("#p_excl"),
        reader: $("#p_reader").value,
        gowin_files: lines("#p_gwfiles") });
      toast("Settings saved");
      S.bits = null; S.bitsError = "";
      await refresh();
    } catch (e) { toast(e.message, "e"); }
    return;
  }
  const of = t.closest("[data-openfile]");
  if (of) {
    try {
      const r = await api("/api/open", { path: of.dataset.openfile, line: of.dataset.line || null });
      toast("Opened in " + r.opened + (of.dataset.line ? " (line " + of.dataset.line + ")" : ""));
    } catch (e) { toast(e.message, "e"); }
    return;
  }
  const wv = t.closest("[data-waves]");
  if (wv) { try { await api("/api/open", { path: wv.dataset.waves, waves: true }); } catch (e) { toast(e.message, "e"); } return; }
  // design views
  if (t.id === "sch_fit") { fitTo($("#sch_wrap"), $("#sch_inner"), S.sch.view); $("#sch_inner").style.transform = `translate(${S.sch.view.x}px, ${S.sch.view.y}px) scale(${S.sch.view.k})`; return; }
  if (t.id === "sch_reload") { S.sch.data = null; S.sch.error = ""; render(); return; }
  const cr = t.closest("[data-crumb]");
  if (cr) { ev.preventDefault(); S.sch.path = S.sch.path.slice(0, Number(cr.dataset.crumb) + 1); render(); return; }
  const grp = t.closest("[data-grp]");
  if (grp) { const g = grp.dataset.grp; S.chip.off[g] = !S.chip.off[g]; render(); return; }
  const tile = t.closest("[data-tile]");
  if (tile) { S.chip.sel = tile.dataset.tile.split(",").map(Number); render(); return; }
  if (t.id === "chip_reload") { ev.preventDefault(); S.chip.data = null; S.chip.error = ""; render(); return; }
  if (t.id === "wv_fit" && S.wv) { S.wv.t0 = 0; S.wv.t1 = S.wv.end; paintWaves(); fetchWaves(); return; }
  if (t.id === "wv_in") { zoomWaves(0.5); return; }
  if (t.id === "wv_out") { zoomWaves(2); return; }
  // pins
  const pad = t.closest("[data-pin]");
  if (pad) { S.sel = pad.dataset.pin; renderPinsSide(); return; }
  if (t.id === "as_go") {
    const bit = $("#as_bit").value.trim();
    if (!bit) return;
    for (const [b, a] of Object.entries(S.draft)) if (a.pin === S.sel) delete S.draft[b];
    S.draft[bit] = { pin: S.sel, opts: {} };
    changed();
    return;
  }
  const un = t.closest("[data-unassign]");
  if (un) { delete S.draft[un.dataset.unassign]; changed(); return; }
  const sb = t.closest("[data-selbit]");
  if (sb && !t.closest("select")) { const a = S.draft[sb.dataset.selbit]; if (a && a.pin) { S.sel = a.pin; renderPinsSide(); } return; }
  if (t.id === "pins_save") { try { await savePins(); } catch (e) { /* toast shown */ } return; }
  if (t.id === "pins_revert") { await loadDraft(); render(); return; }
  if (t.id === "reload_ports") { S.bits = null; S.bitsError = ""; renderPinsSide(); loadPorts(); return; }
  // program
  if (t.id === "scan") { S.cables = null; render(); loadCables(); return; }
  const cb = t.closest("[data-cable]");
  if (cb) { ev.preventDefault(); S.cable = cb.dataset.cable; $("#cable").value = S.cable; return; }
  if (t.id === "ed_save") {
    const v = $("#ed_sel").value;
    let body = {};
    if (v === "custom") body = { custom: $("#ed_custom").value.trim() };
    else if (v !== "auto") body = S.editors.options[Number(v)];
    if (v === "custom" && !body.custom) { toast("Type the editor's command", "w"); return; }
    try { await api("/api/editor", body); toast("Editor saved"); S.editors = null; render(); } catch (e) { toast(e.message, "e"); }
    return;
  }
  if (t.id === "cable_save") {
    try { S.project = await api("/api/project/save", { cable: $("#cable").value.trim() || "auto" }); S.cable = null; toast("Cable saved"); render(); } catch (e) { toast(e.message, "e"); }
  }
});

document.addEventListener("change", async (ev) => {
  const t = ev.target;
  if (t.id === "pin_hl") { S.hl = t.value; render(); return; }
  if (t.id === "flow_sel" || t.name === "gw_flow") { await setFlow(t.value); return; }
  if (t.id === "sim_models") {
    try { S.gowin = await api("/api/gowin", { sim_models: t.value }); lastStamp = -1; } catch (e) { toast(e.message, "e"); }
    render();
    return;
  }
  if (t.dataset.toggle !== undefined && t.type === "checkbox") {
    const file = t.dataset.toggle, include = t.checked, pattern = t.dataset.pattern || "";
    const body = { file, exclude: !include };
    if (include && pattern) {
      if (!confirm(`${file} is excluded by the pattern "${pattern}".\n\nInclude it by replacing the pattern with the files it matches today (except this one)? ` +
                   `New files matching "${pattern}" will then no longer be excluded automatically.`)) { t.checked = false; return; }
      body.expand = true;
    }
    t.disabled = true;
    try {
      await api("/api/project/exclude", body);
      toast((include ? "Included " : "Excluded ") + file);
      await refresh();
    } catch (e) { t.checked = !include; t.disabled = false; toast(e.message, "e"); }
    return;
  }
  if (t.dataset.opt) {
    const a = S.draft[t.dataset.bit];
    let v = t.value;
    if (v === "") delete a.opts[t.dataset.opt];
    else {
      if (t.dataset.opt === "drive") v = Number(v);
      if (t.dataset.opt === "open_drain") v = v === "true";
      a.opts[t.dataset.opt] = v;
    }
    changed();
    return;
  }
  if (t.dataset.pinfor) {
    const bit = t.dataset.pinfor;
    if (!t.value) delete S.draft[bit];
    else if (t.value === "tie0" || t.value === "tie1") S.draft[bit] = { tie: Number(t.value.slice(3)) };
    else {
      for (const [b, a] of Object.entries(S.draft)) if (a.pin === t.value && b !== bit) delete S.draft[b];
      S.draft[bit] = { pin: t.value, opts: (S.draft[bit] && S.draft[bit].opts) || {} };
      S.sel = t.value;
    }
    changed();
    return;
  }
  if (t.id === "cable") S.cable = t.value.trim();
  if (t.id === "ed_sel") $("#ed_custom_row").hidden = t.value !== "custom";
  if (t.id === "sch_mod") { S.sch.path = t.value === S.sch.data.top ? [t.value] : [S.sch.data.top, t.value]; render(); }
  if (t.dataset.sig !== undefined && S.wv) {
    const id = Number(t.dataset.sig);
    S.wv.sel = t.checked ? S.wv.sel.concat([id]) : S.wv.sel.filter((x) => x !== id);
    paintWaves(); fetchWaves();
  }
  if (t.id === "wv_fmt" && S.wv) { S.wv.fmt = t.value; paintWaves(); }
  if (t.id === "wv_file") loadWaves(t.value);
});

async function openProject(path) {
  if (!path) return;
  if ((S.dirty || S.tim.dirty) && !confirm("Discard the unsaved pin / timing constraint changes?")) return;
  try {
    await api("/api/project/open", { path });
    S.dirty = false;
    S.tab = "pins";
    await refresh();
  } catch (e) { toast(e.message, "e"); }
}

window.addEventListener("resize", () => { if (S.tab === "sim" && S.wv) paintWaves(); });
window.addEventListener("beforeunload", (ev) => { if (S.dirty || S.tim.dirty) { ev.preventDefault(); ev.returnValue = ""; } });

window.addEventListener("DOMContentLoaded", async () => {
  try {
    const st = await refresh();
    if (st.project) S.tab = "pins";
    render();
    if (st.job && st.job.running) { S.job = st.job; S.since = 0; poll(); }
    pollCheck();
  } catch (e) {
    $("#view").innerHTML = `<div class="card"><div class="msg e">${esc(e.message)}</div></div>`;
  }
});

// Tool options (Build page): keep the draft across page updates, enable Save on the first change
document.addEventListener("input", (ev) => {
  const k = ev.target.dataset && ev.target.dataset.topt;
  if (k === undefined) return;
  const was = toolOptsDirty();
  toolOptsDraft()[k] = ev.target.value;
  if (was !== toolOptsDirty()) {
    $("#topt_save").disabled = $("#topt_reset").disabled = !toolOptsDirty();
    $("#topt_save").parentElement.querySelector("span").textContent = toolOptsDirty() ? "unsaved changes" : "";
  }
});
document.addEventListener("toggle", (ev) => { if (ev.target.id === "topt_d") S.topt.open = ev.target.open; }, true);
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && ev.target.dataset && ev.target.dataset.topt !== undefined && toolOptsDirty()) saveToolOpts();
});
