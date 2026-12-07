/* mkbus_gw1nz cockpit: Constraints page (timing constraints, the project's SDC file).
   Uses S, api, esc, toast, render from app.js.  The SDC file is the reference: the tables are read
   from it, the forms add lines to it, and the text can be edited directly. */
"use strict";

S.tim = { view: null, text: "", dirty: false, error: "", loading: false, timer: null, req: 0 };

const ORIGIN = {
  board: ["board", "automatic: the board oscillator"],
  sdc: ["SDC", "a create_clock line of the SDC file"],
  generated: ["SDC (generated)", "a create_generated_clock line, converted to a clock for nextpnr"],
  derived: ["automatic", "worked out from the settings of a clock block (rPLL, OSCZ, CLKDIV, clock gate)"],
  virtual: ["virtual", "reference clock of I/O delays only (no net of the design)"],
};
const NOTE_KIND = { error: ["e", "error"], warning: ["w", "warning"], io: ["i", "recorded, not checked"],
                    kept: ["k", "kept, not checked"], applied: ["k", "applied by Gowin"], clock: ["c", "sent to nextpnr"], info: ["n", "info"] };

// what each tool does with the SDC file (card under the editor)
function toolsCard(v) {
  if (v.flow === "gowin") {
    return `<div class="card"><h2>What Gowin EDA checks</h2><ul class="small" style="margin:0;padding-left:18px">
        <li><b>The whole file is applied</b> by Gowin's timing analysis: clocks, generated clocks, <b>input / output delays</b>,
          false paths, multicycle paths, maximum / minimum delays, clock groups, clock latency and uncertainty.</li>
        <li>Setup <b>and hold</b> are checked, at the slow and fast corners of the device, pin-to-register paths included.</li>
        <li>Gowin makes the clocks of the <b>rPLL</b> and of the <b>internal oscillator</b> itself, under its own names
          (<span class="mono">&lt;instance&gt;/CLKOUT.default_gen_clk</span>): the table shows what their settings give.</li>
        <li>The build gives Gowin the file rewritten the way its reader wants it (names in braces, variables replaced), each
          command on its own line number, plus the clock of the board oscillator when the file has none for it.</li>
        <li><b>Names</b>: ports are the same for every tool. Nets and cells are named by Gowin's own synthesis
          (<span class="mono">clk_d</span>, <span class="mono">count_0_s0</span>, …; see its timing report): such a name gives a
          warning here, and Gowin says if it is wrong. Commands that Gowin does not support (<span class="mono">set_load</span>, …)
          are left out with a warning.</li></ul>
        <p class="small muted" style="margin-bottom:0">The same file serves the open-source flow, which uses its clocks only.
        Pin constraints (.cst) come from the <a href="#" data-goto="pins">Pins</a> page; more Gowin constraints: <span class="mono">[gowin] files</span>
        (<a href="#" data-goto="project">Project</a> page).</p></div>`;
  }
  return `<div class="card"><h2>What the open-source tools check</h2><ul class="small" style="margin:0;padding-left:18px">
        <li><b>Synthesis</b> (Yosys) reads no constraint: it always builds the shallowest logic it can.</li>
        <li><b>Place and route</b> (nextpnr) checks every path between flip-flops against the <b>clocks</b>. The build
          gives it one clock per line of the table, on the net that really clocks the logic (after the input buffer:
          nextpnr does not follow a clock from a pin, nor through the rPLL).</li>
        <li>Clocks of the <b>rPLL, OSCZ, CLKDIV</b> and clock gates are worked out from their settings: no line needed.
          A line for them is allowed, and checked against the settings.</li>
        <li><b>Input / output delays</b> are kept but <b>not checked</b>: the open-source timing data has no delay for the
          I/O buffers, so a pin-to-register path cannot be timed.  Keep the I/O simple: one register right at the pin.</li>
        <li><b>Other commands</b> (false paths, multicycle, clock groups, …) are kept for other tools, not applied:
          nextpnr still reports a crossing between two clocks.</li></ul>
        <p class="small muted" style="margin-bottom:0">The whole file stays valid for other tools: with the Gowin flow
        (<a href="#" data-goto="setup">Setup</a> page) every line of it is applied.
        Pin constraints (.cst) come from the <a href="#" data-goto="pins">Pins</a> page.</p></div>`;
}

function resetTiming() { clearTimeout(S.tim.timer); S.tim = { view: null, text: "", dirty: false, error: "", loading: false, timer: null, req: 0 }; }

async function loadTiming() {
  S.tim.loading = true;
  try {
    const v = await api("/api/timing");
    S.tim.view = v; S.tim.text = v.text; S.tim.base = v.text; S.tim.dirty = false; S.tim.error = "";
  } catch (e) { S.tim.error = e.message; }
  S.tim.loading = false;
  if (S.tab === "constraints") render();
}

function timingRecheck(delay = 250) {
  clearTimeout(S.tim.timer);
  S.tim.timer = setTimeout(async () => {
    const req = ++S.tim.req;
    try {
      const v = await api("/api/timing/check", { text: S.tim.text });
      if (req !== S.tim.req) return;                      // a newer check is on its way
      S.tim.view = v; S.tim.error = "";
    } catch (e) { S.tim.error = e.message; }
    if (S.tab === "constraints") drawTimingSide();
  }, delay);
}

function viewConstraints() {
  if (!S.project) return needProject();
  const t = S.tim;
  if (t.error && !t.view) return `<div class="card"><div class="msg e">${esc(t.error)}</div></div>`;
  if (!t.view) { if (!t.loading) loadTiming(); return '<div class="card"><p class="muted">Reading the timing constraints…</p></div>'; }
  const v = t.view;
  return `<div class="tim">
    <div id="tim_side"></div>
    <div>
      <div class="card"><div class="row"><h2 style="margin:0">SDC file <span class="mono">${esc(v.path)}</span></h2><span class="spacer"></span>
          <span id="tim_state"></span>
          ${v.exists ? `<button class="small" data-openfile="${esc(v.path)}" title="Open in your editor (save here first)">Open in editor</button>` : ""}</div>
        <textarea id="tim_text" spellcheck="false" rows="22" style="width:100%;margin-top:8px">${esc(t.text)}</textarea>
        <div class="row" style="margin-top:6px"><span class="small muted">Standard SDC (Tcl syntax). Times in ns.</span><span class="spacer"></span>
          <button id="tim_revert"${t.dirty && v.exists ? "" : " disabled"}>Revert</button>
          <button class="primary" id="tim_save"${t.dirty || !v.exists ? "" : " disabled"}>${v.exists ? "Save" : "Create " + esc(v.path)}</button></div>
        <div id="tim_msgs"></div>
      </div>
      ${toolsCard(v)}
    </div></div>`;
}

function drawTimingSide() {
  const side = $("#tim_side");
  if (!side || !S.tim.view) return;
  const v = S.tim.view, a = v.analysis, parts = [], gw = v.flow === "gowin";
  if (v.legacy_mhz !== null && v.legacy_mhz !== undefined) {
    parts.push(`<div class="msg w">project.toml still has the old setting <span class="mono">[clock] mhz = ${esc(v.legacy_mhz)}</span>:
      nextpnr uses it as the target of every clock not constrained here. <button class="small" id="tim_legacy">Remove it</button></div>`);
  }
  if (v.design) parts.push(`<div class="msg i">${esc(v.design)}</div>`);
  // clocks
  const rows = a.clocks.map((c) => {
    const [label, tip] = originLabel(c, gw);
    const line = c.line ? ` <a href="#" data-timline="${c.line}">line ${c.line}</a>` : "";
    return `<tr><td class="mono"><b>${esc(c.name)}</b></td><td class="mono">${fmtMHz(c.mhz)}</td><td class="mono">${c.period.toFixed(3)} ns</td>
      <td class="mono small">${esc(c.target)}</td>
      <td><span class="pill ${c.source === "derived" || c.source === "board" ? "ok" : ""}" title="${esc(tip)}">${esc(label)}</span>${line}
        ${c.source === "derived" || c.source === "board" ? `<div class="small muted">${esc(c.how)}</div>` : ""}</td>
      <td>${c.line ? `<button class="small danger" data-timdel="${c.line}" title="Remove this line from the SDC file">✕</button>` : ""}</td></tr>`;
  }).join("");
  const ports = Object.entries(S.bits || {});
  const inPorts = ports.filter(([, d]) => d !== "output").map(([b]) => `<option value="${esc(b)}">`).join("");
  parts.push(`<div class="card"><h2>Clocks</h2>
    <table><tr><th>clock</th><th>frequency</th><th>period</th><th>on</th><th>from</th><th></th></tr>
      ${rows || '<tr><td colspan="6" class="muted">no clock: add one below (the port on pin CLK gets the board oscillator automatically)</td></tr>'}</table>
    <h3>Add a clock</h3>
    <div class="opts">
      <div><label>On</label><select id="tc_kind"><option value="ports">input port</option><option value="nets">net (internal signal)</option></select></div>
      <div><label>Port / net name</label><input id="tc_target" list="tc_ports" placeholder="clk"><datalist id="tc_ports">${inPorts}</datalist></div>
      <div><label>Frequency (MHz)</label><input id="tc_mhz" type="number" step="any" min="0" placeholder="24.576"></div>
      <div><label>Clock name (optional)</label><input id="tc_name" placeholder="same as the port / net"></div>
    </div>
    <div class="row" style="margin-top:8px"><button id="tc_add">Add to the SDC file</button>
      <span class="small muted">A clock made by logic (a counter output used as a clock) needs a line on its net;
      better: keep one clock and use a clock enable.</span></div></div>`);
  // I/O delays
  const io = a.io_delays.map((d) => `<tr><td class="mono">${esc(d.ports.join(" "))}</td><td><span class="pill ${d.direction === "input" ? "in" : "out"}">${d.direction}</span></td>
      <td class="mono">${esc(d.clock || "?")}${d.clock_fall ? " (fall)" : ""}</td><td class="mono">${d.delay} ns</td><td class="small">${esc(d.which)}</td>
      <td><a href="#" data-timline="${d.line}">line ${d.line}</a></td>
      <td><button class="small danger" data-timdel="${d.line}" title="Remove this line from the SDC file">✕</button></td></tr>`).join("");
  const clockOpts = a.clocks.map((c) => `<option>${esc(c.name)}</option>`).join("");
  const clockPorts = new Set(a.clocks.filter((c) => c.target.startsWith("port ")).map((c) => c.target.slice(5)));
  const portOpts = ports.filter(([b]) => !clockPorts.has(b)).map(([b, d]) => `<option value="${esc(b)}" data-dir="${esc(d)}">${esc(b)} (${esc(d)})</option>`).join("");
  parts.push(`<div class="card"><h2>Input / output delays <span class="pill${gw ? " ok" : ""}">${gw ? "checked by Gowin" : "not checked"}</span></h2>
    <p class="small muted" style="margin-top:0">The timing of the device on the other side of a pin, relative to a clock: input delay = when the data
      arrives after the clock edge, output delay = how long before the edge the device needs it.  ${gw ? "Gowin's timing analysis checks each pin against them (Timing page)."
      : "Recorded in the SDC file for other tools; the open-source tools cannot check them (no timing data for the I/O buffers)."}</p>
    ${io ? `<table><tr><th>port</th><th></th><th>clock</th><th>delay</th><th></th><th></th><th></th></tr>${io}</table>` : ""}
    <h3>Add a delay</h3>
    ${ports.length ? `<div class="opts">
      <div><label>Port</label><select id="td_port">${portOpts}</select></div>
      <div><label>Clock</label><select id="td_clock">${clockOpts}</select></div>
      <div><label>Max (ns)</label><input id="td_max" type="number" step="any" placeholder="setup side"></div>
      <div><label>Min (ns, optional)</label><input id="td_min" type="number" step="any" placeholder="hold side"></div>
    </div><div class="row" style="margin-top:8px"><button id="td_add"${clockOpts ? "" : " disabled"}>Add to the SDC file</button></div>`
    : '<p class="small muted">The ports of the design are read once the sources have no error.</p>'}</div>`);
  // other commands
  const kept = a.notes.filter((n) => n.kind === "kept" || n.kind === "applied");
  if (kept.length) {
    parts.push(`<div class="card"><h2>Other commands <span class="pill${gw ? " ok" : ""}">${gw ? "applied by Gowin" : "kept, not checked"}</span></h2>
      ${kept.map((n) => `<div class="msgline" data-timline="${n.line}">line ${n.line}: ${esc(n.text)}</div>`).join("")}</div>`);
  }
  side.innerHTML = parts.join("");
  // messages under the editor
  const msgs = a.notes.filter((n) => n.kind === "error" || n.kind === "warning");
  const ok = !msgs.length && !S.tim.error;
  $("#tim_msgs").innerHTML = (S.tim.error ? `<div class="msg e">${esc(S.tim.error)}</div>` : "") +
    msgs.map((n) => `<div class="msgline ${n.kind}"${n.line ? ` data-timline="${n.line}"` : ""}>${n.line ? "line " + n.line + ": " : ""}${esc(n.text)}</div>`).join("") +
    (ok ? `<div class="msg i">No error.${a.design ? "" : " Names are checked once the design elaborates."}</div>` : "") +
    (v.nextpnr ? `<details><summary class="small muted">What the build will give ${gw ? "Gowin" : "nextpnr"}</summary><pre class="box">${esc(v.nextpnr)}</pre>
      <p class="small muted">${gw ? "Each command stays on the line it has in the file above, so Gowin's messages point at the right line."
        : "The build writes it again after synthesis: port clocks then move to the output of their input buffer."}</p></details>` : "");
  const st = $("#tim_state");
  if (st) st.innerHTML = timState();
  for (const [id, on] of [["tim_save", S.tim.dirty || !v.exists], ["tim_revert", S.tim.dirty && v.exists]]) { const b = $("#" + id); if (b) b.disabled = !on; }
}

function timState() {
  if (S.tim.dirty) return '<span class="dirty">unsaved changes</span>';
  return S.tim.view && S.tim.view.exists ? '<span class="small muted">saved</span>'
    : '<span class="small muted">not created yet: the build constrains the board clock alone</span>';
}

function originLabel(c, gw) {
  const o = ORIGIN[c.source] || [c.source, ""];
  return gw && c.source === "derived" ? [o[0], "worked out from the settings of the clock block; Gowin makes this clock itself, under its own name"] : o;
}

function fmtMHz(m) {
  return m >= 1 ? `${+m.toFixed(4)} MHz` : `${+(m * 1000).toFixed(4)} kHz`;
}

function sdcName(n) { return /^[A-Za-z_][A-Za-z0-9_.$]*$/.test(n) ? n : `{${n}}`; }

function appendSdc(lines) {
  let t = S.tim.text;
  if (t && !t.endsWith("\n")) t += "\n";
  S.tim.text = t + lines.join("\n") + "\n";
  const ta = $("#tim_text");
  if (ta) { ta.value = S.tim.text; ta.scrollTop = ta.scrollHeight; }
  S.tim.dirty = S.tim.text !== S.tim.base;
  timingRecheck(0);
  drawTimingSide();
}

function gotoLine(n) {
  const ta = $("#tim_text");
  if (!ta) return;
  const lines = ta.value.split("\n");
  let start = 0;
  for (let i = 0; i < n - 1 && i < lines.length; i++) start += lines[i].length + 1;
  const end = start + (lines[n - 1] || "").length;
  ta.focus();
  ta.setSelectionRange(start, end);
  const lh = parseFloat(getComputedStyle(ta).lineHeight) || 17;
  ta.scrollTop = Math.max(0, (n - 4) * lh);
}

function deleteLine(n) {
  const lines = S.tim.text.split("\n");
  let i = n - 1, j = i;
  while (j < lines.length - 1 && /\\\s*$/.test(lines[j])) j++;     // continued lines
  lines.splice(i, j - i + 1);
  S.tim.text = lines.join("\n");
  $("#tim_text").value = S.tim.text;
  S.tim.dirty = S.tim.text !== S.tim.base;
  timingRecheck(0);
}

async function saveTiming() {
  try {
    S.tim.view = await api("/api/timing/save", { text: S.tim.text });
    S.tim.text = S.tim.view.text;
    S.tim.base = S.tim.text;
    S.tim.dirty = false;
    toast("Saved " + S.tim.view.path);
    render();
  } catch (e) { toast(e.message, "e"); throw e; }
}

document.addEventListener("input", (ev) => {
  if (ev.target.id !== "tim_text") return;
  S.tim.text = ev.target.value;
  S.tim.dirty = S.tim.text !== S.tim.base;
  const st = $("#tim_state");
  if (st) st.innerHTML = timState();
  for (const [id, on] of [["tim_save", S.tim.dirty || !S.tim.view.exists], ["tim_revert", S.tim.dirty && S.tim.view.exists]]) { const b = $("#" + id); if (b) b.disabled = !on; }
  timingRecheck();
});

document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.id === "td_port") {
    const dir = t.selectedOptions[0] && t.selectedOptions[0].dataset.dir;
    $("#td_max").placeholder = dir === "input" ? "latest arrival after the edge" : "setup side";
  }
});

document.addEventListener("click", async (ev) => {
  const t = ev.target;
  const ln = t.closest("[data-timline]");
  if (ln) { ev.preventDefault(); gotoLine(Number(ln.dataset.timline)); return; }
  const del = t.closest("[data-timdel]");
  if (del) { deleteLine(Number(del.dataset.timdel)); return; }
  if (t.id === "tim_save") { try { await saveTiming(); } catch (e) { /* toast shown */ } return; }
  if (t.id === "tim_revert") { S.tim.view = null; await loadTiming(); return; }
  if (t.id === "tim_legacy") {
    if (!confirm("Remove [clock] mhz from project.toml? Clocks without a line in the SDC file are then reported as not constrained.")) return;
    try { S.project = await api("/api/project/save", { clock_mhz: null }); toast("Old [clock] setting removed"); timingRecheck(0); }
    catch (e) { toast(e.message, "e"); }
    return;
  }
  if (t.id === "tc_add") {
    const target = $("#tc_target").value.trim(), mhz = parseFloat($("#tc_mhz").value), name = $("#tc_name").value.trim();
    if (!target) { toast("Type the port or net that carries the clock", "w"); return; }
    if (!(mhz > 0)) { toast("Give the clock frequency in MHz", "w"); return; }
    const kind = $("#tc_kind").value;
    appendSdc([`create_clock -name ${sdcName(name || target.replace(/\[.*$/, ""))} -period ${+(1000 / mhz).toFixed(4)} [get_${kind} {${target}}]`]);
    return;
  }
  if (t.id === "td_add") {
    const sel = $("#td_port"), port = sel.value, dir = sel.selectedOptions[0].dataset.dir;
    const clock = $("#td_clock").value, max = $("#td_max").value.trim(), min = $("#td_min").value.trim();
    if (max === "" && min === "") { toast("Give the max and/or min delay in ns", "w"); return; }
    const cmd = dir === "input" ? "set_input_delay" : dir === "output" ? "set_output_delay"
      : (confirm(`${port} is an inout port. OK = input delay, Cancel = output delay`) ? "set_input_delay" : "set_output_delay");
    const lines = [];
    if (max !== "") lines.push(`${cmd} -clock ${sdcName(clock)} -max ${max} [get_ports {${port}}]`);
    if (min !== "") lines.push(`${cmd} -clock ${sdcName(clock)} -min ${min} [get_ports {${port}}]`);
    appendSdc(lines);
  }
});
