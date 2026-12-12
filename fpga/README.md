# mkbus_gw1nz: FPGA design tools for the board

`mkbus_gw1nz` gives you everything you need to write a design for the board's FPGA (GW1NZ-LV1QN48C6/I5),
build it and load it, with open-source tools, on Linux, Windows or macOS:

* **one-command install** of a toolchain pinned and tested for this FPGA: Yosys (synthesis),
  nextpnr (place and route), Apicula (bitstream), optionally openFPGALoader (programming),
  Icarus Verilog (simulation) and GTKWave / Surfer (waveforms);
* **pin assignment by board names**: write `SCK`, `TX`, `IOT10A` or `J4.1` instead of package pin
  numbers; the tools check the map and write the constraint file (`.cst`) for you;
* **templates** to start from (LED blinker, UART, PWM, I2S audio, PLL), each with a self-checking
  testbench.

* a **cockpit**: a graphical interface in your web browser, with a picture of the board to place
  your ports and set their I/O options, build reports, simulation and programming (`mkbus_gw1nz gui`).

* optionally, the **vendor's tools**: if Gowin EDA is installed on your computer, the same projects
  build with it instead (one setting), with what only it can do: I/O timing, hold checks, VHDL
  ("Gowin EDA flow" below).  Nothing of it is needed otherwise.

## Quick start

You need Python >= 3.10 ([python.org](https://www.python.org/downloads/); on Windows tick "Add
python.exe to PATH"; on Debian/Ubuntu also `sudo apt install python3-venv`).

Linux / macOS:

    python3 fpga/install.py              # core tools, about 400 MB, no administrator rights
    fpga/mkbus_gw1nz new ~/fpga/blinky   # new project from the blinky template
    cd ~/fpga/blinky
    <repo>/fpga/mkbus_gw1nz build        # bitstream: build/blinky.fs
    <repo>/fpga/mkbus_gw1nz gui          # the same in the graphical interface (cockpit)

Windows (Command Prompt or PowerShell, from the repository folder):

    python fpga\install.py
    fpga\mkbus_gw1nz.cmd new %USERPROFILE%\fpga\blinky
    cd %USERPROFILE%\fpga\blinky
    <repo>\fpga\mkbus_gw1nz.cmd build
    <repo>\fpga\mkbus_gw1nz.cmd gui

If you prefer to start from the graphical interface, run only the first line (install), then
`fpga/mkbus_gw1nz gui` (Windows: `fpga\mkbus_gw1nz.cmd gui`) and create the project from a template on
its Project page: see "Cockpit" below.

Instead of the launcher you can activate the environment (`source fpga/.venv/bin/activate`, or
`fpga\.venv\Scripts\activate` on Windows) and type `mkbus_gw1nz ...` anywhere.

The first build takes a minute longer: the core tools are WebAssembly programs, compiled for your
machine on first use.  Then a small design builds in a few seconds.

To program the board, and to simulate, you need more tools: do the full install below.

### Full install (recommended)

The core install builds bitstreams, but cannot load them into the board or simulate.  The full install
adds the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build): native Yosys, nextpnr and
Apicula (faster than the WebAssembly ones), openFPGALoader (programming), Icarus Verilog (simulation),
GTKWave and Surfer (waveforms).  **Do it unless these tools are already installed on your computer**
(`mkbus_gw1nz doctor` tells you).  The release is pinned (date in `src/mkbus_gw1nz/toolchain.py`,
`OSS_CAD_DATE`) and was tested with this board's flow.  No administrator rights are needed.

Linux / macOS:

    python3 fpga/install.py --full       # download 0.6-0.75 GB, 2.5 GB on disk

Windows:

    python fpga\install.py --full

It installs the core tools first if needed, then the OSS CAD Suite into `fpga/.tools/oss-cad-suite/`
(the `MKBUS_TOOLS_DIR` environment variable chooses another folder).  The download is checked against
the SHA-256 of the release.  Running it again does nothing if the pinned release is already installed;
`fpga/mkbus_gw1nz setup --full --force` reinstalls it.  The cockpit's Setup page has the same
function (button "Install OSS CAD Suite").  Then:

    fpga/mkbus_gw1nz doctor              # what is installed, and whether the JTAG adapter is seen

The suite's openFPGALoader (1.2.0 in release 2026-12-05) is used before any system one, so programming
behaves the same on every machine.  On Linux you can instead `sudo apt install openfpgaloader iverilog
gtkwave` and keep the core install, but these are your distribution's versions, not the tested ones:
Debian 13 ships openFPGALoader 0.13.1, whose CH347 driver (the Waveshare adapter) makes each flash write
last a random 20 s to 1.5 min instead of about 3 s (fixed in openFPGALoader 1.1.0; SRAM loading is not
affected).  `mkbus_gw1nz doctor` and `program` show which openFPGALoader they use, and warn about this one.

#### If the download fails (proxy, firewall)

The installer uses Python's own downloader.  Behind a proxy, first try giving it the proxy address
(Python and pip both read these variables):

    export HTTPS_PROXY=http://proxy.example.com:8080     # Linux / macOS
    set HTTPS_PROXY=http://proxy.example.com:8080        # Windows Command Prompt

If it still fails, download the archive yourself (browser, `curl`, `wget`) and put it in the tools
folder **under its original name**: the installer finds it there, checks its SHA-256 and installs it
without downloading anything.  When the download fails, the error message gives the exact URL and the
exact path for your computer.  For the pinned release 2026-12-05:

| Computer | File |
|---|---|
| Linux x64 | `oss-cad-suite-linux-x64-20261205.tgz` |
| Linux ARM64 | `oss-cad-suite-linux-arm64-20261205.tgz` |
| macOS Apple silicon | `oss-cad-suite-darwin-arm64-20261205.tgz` |
| macOS Intel | `oss-cad-suite-darwin-x64-20261205.tgz` |
| Windows x64 | `oss-cad-suite-windows-x64-20261205.tgz` |

from `https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-05/<file>`.
Example on Linux x64, from the repository folder (`-L` follows GitHub's redirect; add
`--proxy http://proxy.example.com:8080` if needed):

    mkdir -p fpga/.tools
    curl -L -o fpga/.tools/oss-cad-suite-linux-x64-20261205.tgz \
      https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-05/oss-cad-suite-linux-x64-20261205.tgz
    python3 fpga/install.py --full

Windows x64 (Command Prompt; `curl.exe` comes with Windows 10 and 11):

    mkdir fpga\.tools
    curl.exe -L -o fpga\.tools\oss-cad-suite-windows-x64-20261205.tgz https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-05/oss-cad-suite-windows-x64-20261205.tgz
    python fpga\install.py --full

A file with the wrong checksum (download cut short, other release) is refused and left in place:
delete it and download it again.  After a successful install the archive is deleted.  If the core
install itself fails behind the proxy (pip), set `HTTPS_PROXY` as above.

## Cockpit (graphical interface)

Start it from a terminal, in the repository folder (or with the full path of the launcher, from any
folder):

    fpga/mkbus_gw1nz gui                       # Linux / macOS
    fpga\mkbus_gw1nz.cmd gui                   # Windows (Command Prompt or PowerShell)
    mkbus_gw1nz gui                            # if the environment is activated (see Quick start)

It starts a small local server, prints its link and opens it in your default web browser:

    mkbus_gw1nz cockpit: http://127.0.0.1:<port>/?k=<key>   (Ctrl+C to stop)

Keep the terminal open while you work; **Ctrl+C** in it stops the cockpit (closing the browser tab does
not).  Without a project folder it reopens the last project you used; with none yet, it opens on the
Project page, where you create one from a template or open an existing folder.  Options:

    fpga/mkbus_gw1nz gui ~/fpga/blinky         # open this project folder
    fpga/mkbus_gw1nz gui --port 8080           # fixed port (default: any free port)
    fpga/mkbus_gw1nz gui --no-browser          # do not open the browser: open the printed link yourself

If the browser does not open (no default browser, remote session), copy the printed link, key
included, into a browser on the same computer.

The cockpit has these pages:

* **Live source check**: every time a source file is added or saved, the cockpit checks it at once
  (syntax of each file with Yosys, then the whole design from the top module: missing modules,
  ports; testbenches with Icarus Verilog when installed).  The top bar shows "sources OK" or the
  number of errors / warnings; the Project page lists them per file, and a click opens the editor at
  the line.  **Deeper check (Verilator)** adds a lint (undeclared or unused signals, width
  mismatches, ...) when Verilator is installed.  The Pins page follows the design's ports as you
  edit.
* **Project**: create a project from a template, open one, edit its settings, open the sources in
  your editor: the one chosen in **Setup**, or automatically `$EDITOR` if set (terminal editors such
  as vim or nano open in a terminal window), else Visual Studio Code if installed, else a text editor
  of the system (Notepad++ or Notepad on Windows, TextEdit on macOS, gedit / Kate / Mousepad / ... or
  nano on Linux).
* **Pins**: the board as it is made (outline, connectors and silkscreen read from the KiCad PCB).
  Click a pad, the oscillator or the RESET button to give it a port of your design and set pull,
  drive, slew rate, open drain and hysteresis; or pick pins from the port list.  The map is checked as
  you go and saved in `project.toml`.
* **Constraints**: the timing constraints, i.e. the project's SDC file: the clocks (with the ones
  worked out automatically from the board oscillator, rPLL, OSCZ and CLKDIV), the input / output
  delays and the other commands, each with its status (sent to place and route, recorded but not
  checked, error).  Forms add clocks and delays; the file can also be edited in the page, checked
  as you type against the design.  See "Timing constraints" below.
* **Build**: one click, with resource bars, timing and the first error line if something fails.
  A design too slow for its clock is still built (bitstream written), marked "timing FAILED", and
  programming it asks for a confirmation.  A selector chooses the tools (open-source or Gowin EDA)
  when Gowin EDA is set up; the top bar always shows which ones build.  "Tool options" (open-source
  flow) adds your own command-line options to Yosys, nextpnr and gowin_pack (see "Tool options").
* **Stop** (console bar): stops the tool that is running, e.g. a simulation whose testbench never
  calls `$finish`.
* **Timing**: the results of the last build.  A verdict, then per clock the frequency needed and
  reached, the period, the critical path and the margin (slack); clocks that no constraint reaches.
  The slowest path of each clock step by step (clock to output, logic, routing, setup) as a bar
  against the period, with the Verilog lines it goes through (click to open them) and advice when it
  fails (pipeline, carry chain, routing share: another placement seed, or a lower clock).  The slack
  histogram of every flip-flop input.  **Clock domain crossings and asynchronous inputs**, which
  nextpnr does not check: each register taking a signal from another clock, a pin or the PLL lock,
  with a verdict (2-flip-flop synchronizer, single flip-flop, logic before the synchronizer, word
  crossing bit by bit).  "Build with another seed" tries another placement.
* **Schematic**: the design drawn as a circuit (adders, multiplexers, registers, sub-modules...),
  module by module, before it is mapped to the FPGA; wheel to zoom, drag to pan, click a sub-module to
  open it.  Drawn in the browser by netlistsvg and the ELK layout engine (downloaded by the install).
* **Chip map**: a **Resources** assessment (used / available and % for LUT positions, adder cells,
  flip-flops, I/O pins, block RAM, PLL, plus the timing margin) with a verdict: fits comfortably,
  getting tight, nearly full, or does not fit (when place and route fails, the counts come from
  synthesis and the reason is shown).  Below it, the GW1NZ-1 tile by tile (logic, I/O, block RAM, PLL)
  with what the last build placed where, coloured by module instance, and the I/O pins used with
  their port and board names.  Adder cells (carry chains) get stricter levels: they need runs of
  consecutive tiles, and placement fails at about two thirds of them, whereas plain logic places
  up to 95 % and more.
* **Blocks**: the hard blocks of the GW1NZ-1 that the open-source tools support, with how many the
  last build uses: PLL and internal oscillator (ready-made wrapper modules with a simulation model,
  settings computed for the frequency you ask), user flash, DDR / serializer / deserializer I/O
  logic, clock dividers, selectors and enables (instantiation templates with every port and
  parameter commented).  Copy the code or add the file to the project in one click.
  Each block has links to the exact section of Gowin's documents and an expandable practical
  summary: how it works, typical uses, every pin and setting, the board pins that can take it, and
  what was tested with the open-source tools.  Every pin has a **timing class** telling how it may be
  driven: clock, synchronous to a named clock (drive it from flip-flops on that clock),
  asynchronous OK, clean pulse (edge-sensitive: from a flip-flop, a glitch counts), setting (change
  rarely, then reset), or pin; and each block shows its **wiring rules** first (e.g. never generate a
  clock enable in logic clocked by the gated clock; both clocks must run when a DCS switches).  The
  notes say whether a point comes from Gowin's documents or is advice where Gowin publishes nothing.  The **PLL** wrapper exposes the ports you tick: the
  phase-shifted output (phase, duty cycle), the divided outputs (/2..128, /3), lock, reset,
  power-down, and for advanced use the run-time phase / duty / delay and divider inputs (all of the
  rPLL except external feedback, which the open-source tools do not support); the pin table shows
  what each rPLL pin is connected to in your wrapper, and the bare primitive is there too.  The hard I3C controller and SPMI of the chip are not supported by the
  open-source tools; SPI, I2C and UART are made in logic.
  The **user flash** (64 kbit) is separate from the configuration flash holding the bitstream (which
  designs cannot access): the design can erase, program and read it.  Writing a bitstream to the
  configuration flash very likely erases it too (openFPGALoader erases the whole embedded flash), while
  loading into SRAM does not touch it: let the design write its own initial data.
* **Memory**: RAM and ROM generator: single-port, simple dual-port, true dual-port or ROM; depth,
  width, block RAM / LUT RAM / flip-flops or automatic, read latency, output register, write mode,
  clock enable, one or two clocks, initial contents from a hex file.  It writes plain Verilog that Yosys
  maps onto the RAM blocks and that simulates as it is, and shows what it costs (measured by
  synthesizing it, plus what the last build already uses).  Generated memories can be edited later.
* **IP cores** (shown with the Gowin flow): the soft IP cores of your Gowin EDA installation that suit
  this FPGA.  Those that Gowin's command-line tool can generate (the FIFO family, with the version
  tested) get a form with their settings, each with its type, limits and allowed values; "Generate"
  writes the core into `ip/<name>/` of the project, adds it to the build, and shows the instantiation
  template.  The other cores are listed with Gowin's own description, to be configured in Gowin's
  IDE.  See "Gowin EDA flow".
* **Simulate**: run the testbench, see PASS / FAIL and the waveforms in the page (signal list, zoom,
  cursor with values in hex / decimal / binary); GTKWave or Surfer for more.  Long simulations are
  fine: the waveform file is read a piece at a time (about 1 MB of memory and 30 ms per MB of file, up
  to 1 GB) and a zoomed-out view costs the same as a zoomed-in one.  A selector chooses the
  models of the FPGA primitives: the open-source ones, or Gowin's simulation library when Gowin EDA is
  set up (then the bare rPLL, the oscillator and the clock blocks really simulate).
* **Program**: detect the JTAG adapter, program the SRAM or the flash, read the FPGA ID.
* **Setup**: tool versions, choice of the editor (the editors installed on the computer, or any
  command; saved for your user), install of the optional OSS CAD Suite, and the optional **Gowin EDA**:
  the setup script that gives access to it, a check that it runs, and the choice of the tools that
  build.

The cockpit and the command line share the same project files: use either, or both.  It listens on
127.0.0.1 only and every request needs a random per-session key, so other computers and other web
pages cannot use it.  The key is in the link that `gui` prints and opens (`http://127.0.0.1:<port>/?k=...`):
the page is served only with it, so another user of the same computer cannot use your cockpit either;
to open it in another browser, copy that link.  Saving from the cockpit rewrites `project.toml` in a
standard layout (your own comments in it are not kept).

## Commands

| Command | What it does |
|---|---|
| `mkbus_gw1nz gui [project]` | open the cockpit in the web browser |
| `mkbus_gw1nz doctor` | check the tools and look for the JTAG adapter |
| `mkbus_gw1nz setup --full` | download the OSS CAD Suite (programmer, simulator, viewers) |
| `mkbus_gw1nz gowin [--setup <script or folder>] [--use oss\|gowin] [--sim-models auto\|yosys\|gowin] [--clear]` | show or set up the optional Gowin EDA tools, choose the tools that build and the simulation models |
| `mkbus_gw1nz templates` | list the project templates |
| `mkbus_gw1nz new <dir> [-t template]` | create a project (default template: blinky; `-t empty`: `project.toml` only, also in a folder that already holds your design files) |
| `mkbus_gw1nz pins [-p <project>] [--free]` | list the board pins (and which ones a project uses) |
| `mkbus_gw1nz check [--lint]` | check the sources (syntax, design, testbench; `--lint`: Verilator) without building |
| `mkbus_gw1nz build [-v] [--seed N]` | synthesis, pin check, place and route, bitstream |
| `mkbus_gw1nz sim [--view] [--models auto\|yosys\|gowin]` | run the testbench, optionally open the waveforms; `--models gowin`: Gowin's simulation library; skipped (not an error) when the project has no testbench |
| `mkbus_gw1nz program [--flash]` | load the bitstream: SRAM (lost at power-off) or internal flash |
| `mkbus_gw1nz erase [-c cable] [-y]` | erase the FPGA's SRAM and internal flash: blank at power-up, back to SRAM-only work |
| `mkbus_gw1nz detect [-c cable]` | read the FPGA ID over JTAG (checks the wiring) |
| `mkbus_gw1nz cables [--all]` | list the adapters plugged in and the supported cables |
| `mkbus_gw1nz pll <MHz> -o rtl/pll.v` | write a PLL module for an output frequency (experimental) |
| `mkbus_gw1nz udev [vid:pid]` | Linux: print the USB permission rule for the adapter |
| `mkbus_gw1nz selftest` | build and simulate every template (checks the installation) |

Commands that work on a project take its folder as an argument, or use the current folder.
Outputs and logs go to `<project>/build/`.  `mkbus_gw1nz --flow gowin <command>` (or `--flow oss`)
chooses the tools for one command, whatever is saved.

## Project file

Each project folder has a `project.toml`:

```toml
[project]
name = "blinky"
top = "top"                     # top-level module
sources = ["rtl/*.v"]           # Verilog / SystemVerilog files, globs allowed (also outside the folder)
exclude = ["rtl/old_*.v"]       # left out of sources / testbench (files, globs or folders; optional)
testbench = ["sim/tb.v"]        # for `sim` (optional: without one the simulation is skipped)
tb_top = "tb"
reader = "auto"                 # SystemVerilog reader: auto (default), slang or yosys (see below)

[timing]                        # optional: the default is timing.sdc
sdc = "timing.sdc"              # timing constraints (SDC), see "Timing constraints"

[program]
cable = "auto"                  # detect the adapter, or an openFPGALoader cable name

[gowin]                         # optional, Gowin EDA flow only (see "Gowin EDA flow")
files = ["constraints/extra.cst", "ip/**/*.v"]   # given to Gowin as they are
options = { place_option = 2, vhdl_std = "vhd2008" }   # Gowin `set_option` values

[oss]                           # optional, open-source flow only: extra options of each tool (see below)
synth_gowin = "-noalu"
nextpnr = "--placer-heap-alpha 0.2 --tmg-ripup"
gowin_pack = "--compress"

[pins]                          # top-level port = board pin
clk   = "CLK"                   # 24.576 MHz oscillator
rst_n = "RESET"                 # RESET button (active low)
led   = { pin = "IOT10A", drive = 12 }
tx    = "TX"
data  = ["J3.1", "J3.2", "J3.3", "J3.4"]   # bus: data[0], data[1], ...
"bus[7]" = "J4.9"                          # one bit of a bus
mode  = { tie = 1 }                        # input without a pin, fixed at logic 1
sel   = ["J4.2", { tie = 0 }]              # bus: sel[0] on a pin, sel[1] fixed at 0
```

**Ports without a pin.**  A pin constraint file (`.cst`) cannot say "not connected": nextpnr stops on
a port that has no `IO_LOC`, and Gowin places it on a pin of its own choice (which would drive a
random header pin).  So the build changes the top level of the design instead:

* an **output** (or inout) left out of `[pins]` is **not connected**: the build removes the port and
  the logic that only drives it (a warning lists them).  Some bits of a bus may have pins and the
  others not.  What the design reads from an unconnected inout is undefined.
* an **input** needs a pin, or a fixed value: `{ tie = 0 }` or `{ tie = 1 }`.  An input left out
  stops the build, since its value would be unknown.  The constant propagates through the design
  (a reset input tied inactive removes the reset logic, for example).

How: in the open-source flow Yosys deletes these ports (and ties the inputs) before synthesis; a
bus with only some bits on pins is split into one-bit ports (`sel[0]`, `sel[1]`...), which keeps
the names of the pin map.  In the Gowin flow the build generates a top level
(`build/gowin/mkbus_wrapper.v`) that instantiates your design with those ports open or tied, as
instance `mkbus_user_top`: the SDC names of cells, pins and nets get that prefix for Gowin, and the
build and the Timing page show the names without it (Gowin's own report files keep it).  The
simulation is not changed: the testbench drives every input itself.  In the cockpit, the board pin
column of the Pins page offers "tie 0" / "tie 1" for the inputs, and says "not connected" for the
outputs without a pin.

Globs pick up new files automatically (`rtl/**/*.v` also searches sub-folders); `exclude` leaves
files out without deleting them, for example an old version kept for reference.  In the cockpit each
file has an "in the project" checkbox that edits this list; excluded files stay listed (crossed out)
so they can be ticked back.  Ticking a file excluded by a pattern replaces the pattern with the files
it matches at that moment (except the one ticked), after a confirmation.

A project whose file lists have a problem (a glob matching no file, every source excluded) still
opens: the problem is shown as an error, and check / build / simulation wait until it is fixed.
The testbench is optional: a project without one builds normally and `sim` (or Simulate in the
cockpit) is skipped; a testbench entry matching no file is only a warning, it skips the simulation
and does not block the build.

File names are relative to the project folder, or absolute (`~` allowed), and the files may live
outside the project folder: `sources = ["rtl/*.v", "../common/uart.v", "~/ip/fifo/*.v"]`.  The tools
get such files as `../` paths from the project folder (the WebAssembly tools of the core install
cannot read some absolute paths, `/tmp` for example), and the cockpit lists and opens them under
that name.  In the cockpit, "Add files…" next to the sources and testbench lists picks a file, or
every Verilog / VHDL file of a folder (written relative when the file is near the project, up to
`../../../`, absolute otherwise).

### Tool options (open-source flow)

The build gives each open-source tool the options it needs for this board, and they stay.  `[oss]`
adds your own options for the cases where you know a tool and want one of its options for a
reason of your own: a placer setting when timing is tight, `-noalu` to compare resource use, and so on.
In the cockpit: Build page, "Tool options".  It shows the options the build gives under each field,
and an "Options…" button prints the tool's own help in the console.

| key | tool (build step) | your options go |
|---|---|---|
| `synth_gowin` | Yosys `synth_gowin` command (1, synthesis) | after `synth_gowin -nodsp` |
| `nextpnr` | `nextpnr-himbaechel` (3, place and route), `--vopt` included | after the build's options |
| `gowin_pack` | Apicula `gowin_pack` (4, bitstream) | before the output file and the netlist |

Each value is a command-line string (quote a value that has spaces; forward slashes in paths), or a
list with one argument per element.  The build log and `build/build.json` record the options used.
The build checks the options before it starts and refuses, with the reason:

* options the build sets itself (netlist, output and report files, device, `--vopt family/cst`,
  `-top`, `-json`, `-family`);
* options that another setting owns: `--seed` (seed field, `build --seed`), `--sdc` / `--freq`
  (Constraints page), the pins (Pins page);
* options that would leave no bitstream (`--pack-only`, `--no-place`, `-run`...) or hide the messages
  the build reads (`-q`);
* `gowin_pack --jtag_as_gpio`, `--done_as_gpio`, `--ready_as_gpio`, `--reconfign_as_gpio`: these
  pins drive the board's JTAG header, LEDs and RELOAD button.

An abbreviated option name (for example `--out` for `--output`, which both tools accept) is checked
in the same way.  Everything else is passed to the tool as written.  The Gowin flow does not
read `[oss]`: its equivalent is `[gowin] options`.

### SystemVerilog

Yosys reads the sources (live check, schematic, open-source build) with one of two readers, chosen
by `reader` in `[project]` (cockpit: Project tab, "SystemVerilog reader"):

* `slang`: Yosys' `read_slang` ([yosys-slang](https://github.com/povik/yosys-slang), built into the
  Yosys of both toolchains), a complete SystemVerilog 2017 front end: packages and `import pkg::*`
  (in a module header, inside a module or at file level), `pkg::NAME`, typedefs, enums, packed
  structs, interfaces, `always_ff` / `always_comb`, in any file order.
* `yosys`: Yosys' built-in `read_verilog -sv`: Verilog 2005 and a subset of SystemVerilog (no
  `import` in or before a module, no package types).
* `auto` (default): `slang` when a source is a `.sv` file, `yosys` otherwise (the Verilog templates
  and projects keep the reader they were made with; with `slang` they give the same bitstreams).

With `slang` the live check reads all the sources together (a package and its users live in different
files) and reports each message on its file; the Gowin primitives (`rPLL`, `OSCZ`, ...) are given to
slang as black boxes generated from Yosys' cell library (`build/gowin_prims_bb.v`).  The tools that
read the files in the order given (Icarus Verilog, Verilator, Gowin EDA) get the files that declare
packages first, each after the packages it uses, whatever the order of `sources`.  With the Gowin
flow, Gowin's synthesis reads the `.sv` files itself (SystemVerilog 2017 mode).  A SystemVerilog
design that instantiates a VHDL entity or a Gowin IP core (Gowin flow) cannot be elaborated by
slang: the Gowin build is not affected; `reader = "yosys"` checks the rest when the built-in reader
understands the sources.

A new project starts from a template or empty (`mkbus_gw1nz new <dir> -t empty`, or "empty" in the
cockpit's New project card): the empty project is a `project.toml` with no source, no testbench and
no pin, ready for your own files; it can be created in a folder that already holds them.

A board pin can be named by its board name (`SCK`, `TX`, `CLK`, `RESET`, header pins by their
Gowin I/O name `IOT10A`), its connector position (`J1.4`), its Gowin I/O name (`IOR7A`) or its
package pin (`27`).  `mkbus_gw1nz pins` prints the table with the silkscreen labels.  The build
stops with a clear message if a port has no pin, a pin is used twice, an output goes to an input
only pin (CLK, RESET) or an option is misspelled.

I/O options (all pins are 3.3 V LVCMOS33; each option was checked to change the bitstream):

| Option | Values | Default | Applies to |
|---|---|---|---|
| `pull` | `up`, `down`, `none`, `keeper` | `up` (`none` on CLK, SCL, SDA: pulled up on the board) | all |
| `drive` | `4`, `8`, `12`, `16`, `24` (mA) | `8` | outputs |
| `slew` | `fast`, `slow` | `fast` | outputs |
| `open_drain` | `true`, `false` | `false` | outputs |
| `hysteresis` | `none`, `l2h`, `h2l`, `high` | `none` | inputs |

## Timing constraints

Each project has an SDC file, `timing.sdc` (Constraints page of the cockpit), with the standard
timing constraints: clocks, input / output delays, false paths, and so on.  The file is kept
complete, so it stays valid for other tools (the Gowin flow applies all of it: see "Gowin EDA flow"),
but the open-source flow uses only part of it:

* **Synthesis** (Yosys) reads no constraint: it always maps the logic for the smallest depth.
* **Place and route** (nextpnr) checks every path between flip-flops against the **clocks**.  The
  build checks the SDC file, then writes `build/<name>.sdc` for nextpnr with one `create_clock` per
  clock, on the net that really clocks the logic.  Two reasons: nextpnr does not follow a clock
  from an input pin through its input buffer (that clock would stay at nextpnr's 12 MHz default),
  and it does not follow a clock through the rPLL.
* Clocks found **automatically**: the port on pin CLK gets the 24.576 MHz of the oscillator when
  the file does not constrain it, and the outputs of rPLL, OSCZ, CLKDIV, DHCEN / DQCE and DCS get
  the frequency their settings give.  A `create_clock` or `create_generated_clock`
  (`-divide_by` / `-multiply_by`) for them is allowed, and checked against those settings.
* **Input / output delays** (`set_input_delay`, `set_output_delay`) are recorded but **not
  checked**: the open-source timing data has no delay for the I/O buffers (Apicula does not decode
  them), so a path between a pin and a register cannot be timed.
* **Other commands** (`set_false_path`, `set_multicycle_path`, `set_clock_groups`, ...) are kept
  but not applied.  nextpnr parses false paths but ignores them, so a crossing between two clocks
  is still reported.

An unknown command, a name that is not in the design or a wrong value stops the build with the
line number.  A clock that no constraint reaches (a counter output used as a clock, for example)
is reported after place and route as "no constraint".  Old projects with `[clock] mhz` still
build: that value is the target of the clocks the SDC file leaves out, until it is removed on the
Constraints page.

## Gowin EDA flow (optional)

The open-source tools are all you need.  If you also have **Gowin EDA** (Gowin's own software; the
free Education edition supports this FPGA), the same project builds with it, from the cockpit or the
command line.  You install it yourself; `mkbus_gw1nz` only runs its command-line shell `gw_sh`.

Tell where it is, once: on the **Setup** page of the cockpit, or

    mkbus_gw1nz gowin --setup ~/mytools/setup/setup_gowin.bsh     # a script to source, or the Gowin folder
    mkbus_gw1nz gowin --use gowin                                 # build with it from now on (--use oss: back)
    mkbus_gw1nz --flow gowin build                                # or for one command only

The *setup script* is sourced (bash, or `sh`; a `.bat` / `.cmd` file on Windows) and must put the
folder of `gw_sh` (`<Gowin>/IDE/bin`) on the `PATH`; the installation folder itself works too.  The
check starts `gw_sh` and selects the FPGA, so a missing library or an edition that does not know the
device shows at once.  The choice is saved for your user (`MKBUS_GOWIN_SETUP` and `MKBUS_FLOW`
override it, e.g. in scripts).

What changes with the Gowin flow:

| | open-source flow | Gowin flow |
|---|---|---|
| synthesis, place and route, bitstream | Yosys, nextpnr, Apicula | GowinSynthesis, Gowin place and route (`build/gowin/`) |
| pins (`[pins]` -> `.cst`) | same file | same file, plus the `.cst` files of `[gowin] files` |
| clocks of the SDC file | checked (paths between flip-flops) | checked |
| input / output delays | kept, not checked | **checked** on every pin |
| false / multicycle paths, clock groups, max / min delays | kept, not applied | **applied** |
| hold times | not reported | **checked** |
| clocks of the rPLL / internal oscillator | worked out by `mkbus_gw1nz` | made by Gowin itself (`<instance>/CLKOUT.default_gen_clk`) |
| VHDL sources (`.vhd`, `.vhdl` in `sources`) | refused with a clear message | **built** (also mixed with Verilog) |
| `[gowin] files` (IP cores, netlists, extra constraints) | not used | given to Gowin as they are |
| Gowin's soft IP cores (IP cores page) | not available | listed for this FPGA; FIFO cores configured and generated in the page |
| placement seed | `--seed` | none: `[gowin] options = { place_option = 1 }` (0..4) |
| structural check of clock domain crossings | yes | yes, for Verilog designs: the open-source synthesis runs after Gowin's build, only for this |
| chip map (tile by tile) | yes | no: Gowin gives no placement that can be drawn (its reports instead) |
| models of the primitives in simulation | Yosys models: rPLL, OSCZ, CLKDIV, DCS, DQCE, DHCEN are empty boxes | Gowin's simulation library: all of them simulate |
| live source check, schematic, simulator, programming | open-source tools | the same open-source tools |

* **SDC file**: one file serves both flows.  For Gowin the build writes `build/gowin/<name>.sdc`:
  every command Gowin supports (SUG940: clocks, generated clocks, clock latency / uncertainty / groups,
  I/O delays, false and multicycle paths, max / min delays, reports), written the way its reader
  wants it (it is not a Tcl interpreter: names go in braces, variables are replaced), each on the line
  it has in your file, so Gowin's messages point at the right line.  Commands Gowin does not have
  (`set_load`, ...) are left out with a warning.  The clock of the board oscillator is added when the
  file has none for its port.
* **Names**: ports have the same names for every tool.  Nets and cells do not: Gowin names those of
  its own netlist (`clk_d`, `count_0_s0`, `u_pll/u_pll/CLKOUT`; its timing report shows them).  With
  the Gowin flow, a net / cell / pin name that the open-source view of the design does not have is a
  warning, not an error: Gowin says if it is wrong.
* **Pins**: the ports are read before the build (Yosys for Verilog, the entity declaration for a VHDL
  top level) and checked as in the open-source flow; afterwards Gowin's pin report is checked too.
  Outputs without a pin and tied inputs go through a generated top level (see "Ports without a
  pin"); a port that Gowin placed by itself anyway stops the build.  A VHDL top level whose port
  ranges depend on generics cannot be listed: type the port names in the Pins page (then every port
  needs a pin, and `tie` cannot be used).
* **Verilog standard**: Verilog 2001, or SystemVerilog 2017 when the project has a `.sv` file (in
  SystemVerilog mode Gowin warns about the initial value of `output reg q = 1'b1`).  `[gowin] options
  = { verilog_std = "sysv2017" }` forces it.
* **Simulation library**: Icarus Verilog stays the simulator, but with Gowin EDA set up it can take the
  models of the FPGA primitives from Gowin's functional library (`<Gowin>/IDE/simlib/gw1n/prim_sim.v`,
  read where it is, never copied).  A design that instantiates `rPLL`, `OSCZ`, `CLKDIV`, `DCS`, `DQCE`
  or `DHCEN` directly then simulates (the rPLL locks after about 200 us), which the open-source models
  cannot do: there these are empty boxes, and the wrappers of the Blocks page carry their own ideal
  model instead (they keep it with either library).  The choice is "automatic" (Gowin's library with
  the Gowin flow, the open-source models otherwise), or fixed: Simulate page, `mkbus_gw1nz sim --models
  gowin`, `mkbus_gw1nz gowin --sim-models gowin`, or `MKBUS_SIM_MODELS`.  Gowin's models read the
  global set / reset from an instance called `GSR`, which Gowin's guides ask every testbench to have:
  the simulation adds it (held inactive), so the same testbench runs with both libraries.  The
  `pll_clock` template shows it: its testbench passes with Gowin's library and reports SKIPPED with the
  open-source models.
* **Clock domain crossings**: Gowin's timing analysis times the paths it can and warns about unrelated
  clocks, but does not judge how a signal crosses from one clock to another.  So after Gowin's build
  the open-source synthesis (Yosys) reads the same sources, and the Timing page lists each crossing
  with the same verdicts as in the open-source flow (2-flip-flop synchronizer, single flip-flop, logic
  in between, bus); it adds about a second to the build.  The clock and register names in that list are
  those of your sources, not Gowin's.  A design that Yosys cannot read (VHDL, Gowin-only files) still
  builds: the page then says why the check is missing.
* **IP cores**: the IP cores page lists the *soft IP cores* of the installation (`<Gowin>/IDE/ipcore`)
  whose description names this FPGA as supported; the hard blocks (PLL, RAM, ...) are on the Blocks and
  Memory pages.  Nothing about the cores is stored here: the page asks the installation.
  * *What can be configured in the page* is what Gowin's command-line IP flow (`create_ipc`,
    `set_property`, `generate_target` in `gw_sh`) really creates.  With V1.9.11.03 Education that is the
    four FIFO cores (FIFO, FIFO HS, FIFO SC, FIFO SC HS); for the other cores the command accepts the
    request and writes nothing, so they are listed as "Gowin IDE": configure them in the IP Core
    Generator of `gw_ide`, then add the generated netlist to `[gowin] files`.  Another version of Gowin
    EDA may create more: the page offers whatever it does.
  * *Settings*: `gw_sh` tells the names and values of a core's settings, not their types.  They are
    found by asking it (about ten seconds per core, once: the answers are remembered in
    `ipcores.json` next to your settings): yes / no, number with its limits, or choice.  The values of
    a choice are found by trying candidates (numbers; for texts, the words in the core's plug-in
    library) and keeping those Gowin accepts, with the default settings, so a choice may allow more
    once another setting changes: "other value..." lets you type it.  Gowin checks every value again
    when it generates, and its message is shown for a setting it refuses.
  * *Generate* writes `ip/<name>/`: `<name>.v` (encrypted netlist, added to `[gowin] files`),
    `<name>.vo` (simulation netlist), `<name>_tmp.v` (instantiation template), `<name>.ipc` (Gowin's
    record) and `<name>.ip.json` (the settings, to edit the core again from the page).  `<name>` is the
    module you instantiate.
  * The live source check accepts a module that a `[gowin] files` netlist brings (it cannot read it).
    To *simulate* a design with such a core, choose Gowin's simulation library: the `.vo` files are
    added by themselves, and are made of primitives that only Gowin's library models completely.
  * Generated cores are Gowin's IP, under the licence of your Gowin EDA: check it before you publish
    a project that contains them.
* **Results**: resources and timing on the Build page, Gowin's timing analysis on the Timing page
  (clocks, failing paths step by step, I/O delays shown as part of the path, hold verdict), and links
  to Gowin's own HTML reports (synthesis, place and route, pins, timing, power).  The bitstream is
  copied to `build/<name>.fs`: programming is the same (openFPGALoader).
* Checked with Gowin EDA V1.9.11.03 Education on Linux (Debian 13).  The Windows path (a `.bat` setup
  script or the installation folder) is written but not tested.  `gw_sh` is run without a display
  (`QT_QPA_PLATFORM=offscreen`), so it also works over ssh.

## Board pins

* **CLK**: 24.576 MHz oscillator (global clock / PLL input).  24.576 MHz = 512 x 48 kHz, so every
  audio clock (I2S, TDM, PDM) is an exact division.
* **RESET**: push button, active low, debounced on the board.
* **mikroBUS** (J1, J2): RST, CS, SCK, MISO, MOSI, PWM, INT, RX, TX, SCL, SDA (AN is not connected,
  the FPGA has no ADC).  SCL and SDA have 4.7k pull-ups on the board.
* **Headers** J3 and J4 (top of the board): 18 user I/O, GND on pin 10 of each.
* The JTAG pins, DONE, READY, RECONFIG_N and the MODE pins are reserved for configuration and are
  not available to designs, so a design cannot lock you out of JTAG.
* **I/O logic** (DDR registers, serializers, deserializers, input delays) exists on every user pin
  except the IOR6 pins (RST, CS, PWM, INT, RX, IOR6A/B/D/F/G): the GW1NZ-1 has none there.  The
  serializers (OSER4/8/10) also do not route on IOT10A / IOT10B with nextpnr.  The build checks both
  and names the pins you can use.  In the cockpit, the **Pins** page lists what the selected pin can
  do (global clock input, PLL input, DDR / deserializer / delay, DDR output, serializer, with the
  reason when it cannot) and highlights on the board the pins that can do a chosen one; the I/O
  blocks of the **Blocks** page count the pins of this board that can take them.

The board has no LED driven by the FPGA: the templates expect an LED + 330 ohm resistor on a header
pin.  The pin data comes from the board design (`tools/design.py`, via `tools/gen_cst.py`).

## Programming

Any JTAG adapter supported by openFPGALoader works: FT2232H / FT232H boards (Tigard, Bus Blaster, ...),
the Gowin USB cable (GWU2X), the WCH CH347 (e.g. Waveshare "USB to UART/I2C/SPI/JTAG", in its JTAG
mode), J-Link, CMSIS-DAP probes, DirtyJTAG and more (`mkbus_gw1nz cables --all`).  With
`cable = "auto"` (the default) the adapter plugged in is recognised from its USB ID; name the cable
when several are plugged in, or for an FTDI adapter whose JTAG is on the second interface
(e.g. `ft2232_b`).

J5 has the pinout of the Gowin download cable (2x5, 2.54 mm), so that cable plugs straight in; other
adapters connect with flying wires, with 3.3 V I/O levels: TCK to J5.1, TDI to J5.3, TDO to J5.5,
TMS to J5.9, GND to J5.2.  J5.6 is the board's 3.3 V (reference for cables that need one).  Power the
board from the mikroBUS socket, or with 3.3 V on J1.7 (3V3) and J1.8 (GND).

Access to the adapter, once per computer (`mkbus_gw1nz doctor` tells you when it is needed):

* Linux: install the rule printed by `mkbus_gw1nz udev` (it gives your user access to the adapter).
* Windows: install the WinUSB driver with [Zadig](https://zadig.akeo.ie) on the adapter's JTAG
  interface (for FTDI adapters: interface 0).

`program` loads the FPGA's SRAM (fast, lost at power-off); `program --flash` writes the internal
flash, loaded at every power-up and by the RELOAD button.  If a design ever makes JTAG
unreachable, fit the jumper on J6 (JTAGSEL_N) and power-cycle.

`erase` (Program page: "Erase flash") clears the SRAM and the internal flash, in about 2 s: the FPGA
stays blank at power-up (DONE LED off), to go back to working with SRAM loads only.  With an empty
flash the RELOAD button, or a power cycle, also clears a design loaded into SRAM.  openFPGALoader's
`--bulk-erase` does not support the GW1NZ, so `erase` plays an SVF file (written next to its log in
the temporary folder) with the erase steps of openFPGALoader's Gowin driver and checks of the FPGA's
status register; it ends with an error if the FPGA still reports a design.

## Toolchains

| | core (default install) | full (`--full`) |
|---|---|---|
| synthesis, place and route, bitstream | YoWASP Yosys + nextpnr (WebAssembly) + Apicula, pinned in `pyproject.toml` | OSS CAD Suite native binaries, release pinned in `toolchain.py` |
| programming, simulation, waveforms | from the PATH if installed | included |

If the OSS CAD Suite is installed it is used; `--toolchain yowasp` or `--toolchain oss-cad-suite`
(or the `MKBUS_TOOLCHAIN` environment variable) forces one.  The download of the OSS CAD Suite is
checked against the SHA-256 published by its GitHub release.

## Limits

* Languages: Verilog and SystemVerilog (synthesizable SystemVerilog 2017 through slang, see
  "SystemVerilog"; Icarus Verilog simulates a smaller subset: no `unique case` checks, few classes).
  VHDL builds with the Gowin flow only; the simulator (Icarus Verilog), the schematic and the live
  check read Verilog / SystemVerilog.
* The open-source tools come from reverse engineering (Project Apicula).  Logic, block RAM, I/O
  options and the PLL are supported; the PLL on the GW1NZ-1 is marked "untested" upstream, so the
  `pll_clock` template is experimental.  The timing report is an estimate: keep a margin.
  It covers the paths between flip-flops of one clock (setup side); input / output timing and
  crossings between clocks are not timed (the Timing page checks the crossings structurally).
* The GW1NZ-1 has no DSP block: multipliers are built from logic (`synth_gowin -nodsp`), so a wide
  multiplication is slow and large.
* No Gowin IP cores with the open-source flow (they need Gowin's own software: Gowin flow, `[gowin]
  files`).  Hardware primitives such as `rPLL` are used directly; in simulation the clock primitives
  are empty boxes with the open-source models (use the Blocks page wrappers, or Gowin's simulation
  library: "Gowin EDA flow").

## Maintainers

* The pin database `src/mkbus_gw1nz/board/mikroBUS_gw1nz.json` is generated: edit `tools/design.py`
  and run `python3 tools/gen_cst.py`.
* Updating the core tools: change the three pinned versions in `pyproject.toml` together (the YoWASP
  nextpnr package requires one exact Apicula version), reinstall, run `mkbus_gw1nz selftest` and
  `python -m unittest discover -s fpga/tests`.  CI (`.github/workflows/fpga.yml`) does both on Linux and
  Windows; run it by hand with the "full" option to test the OSS CAD Suite too.
* The tests never use your settings (they set `MKBUS_SETTINGS` and the open-source flow).  The Gowin
  flow is tested with a stand-in for `gw_sh` (Linux / macOS) and report excerpts in `tests/data/`; with
  the real tools: `MKBUS_TEST_GOWIN=<setup script> python -m unittest discover -s fpga/tests`.
* Updating the OSS CAD Suite: set `OSS_CAD_DATE` and the five SHA-256 digests in `toolchain.py`
  (from the GitHub release page or `api.github.com/repos/YosysHQ/oss-cad-suite-build/releases/tags/<date>`),
  and the release date in "Full install" / "If the download fails" above (file names, URLs).
  Since 2026-12-08 the releases have no `darwin-x64` (Intel Mac) archive any more.

Licences of the tools and trademark notes: [THIRD_PARTY.md](THIRD_PARTY.md).
