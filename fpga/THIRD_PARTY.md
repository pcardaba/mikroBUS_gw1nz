# Third-party software, licences and trademarks

## No third-party tool is stored in this repository

The FPGA tools are **downloaded from their upstream projects when you run `fpga/install.py`**, into
`fpga/.venv` and `fpga/.tools` (both ignored by git).  `fpga/` contains only this project's own code
(Apache-2.0, see `LICENSE`), which runs the tools as separate programs.  (The board design itself is
under CERN-OHL-P-2.0: see "License" in the main [README](../README.md#license).)

| Tool | Used for | Licence | Source | When |
|---|---|---|---|---|
| Yosys (YoWASP build) | synthesis | ISC | github.com/YosysHQ/yosys, pypi.org/project/yowasp-yosys | core |
| nextpnr-himbaechel, Gowin (YoWASP build) | place and route | ISC | github.com/YosysHQ/nextpnr, pypi.org/project/yowasp-nextpnr-himbaechel-gowin | core |
| slang, yosys-slang (inside the Yosys builds above and of the OSS CAD Suite) | SystemVerilog reader (`read_slang`) | MIT (slang), ISC (yosys-slang) | github.com/MikePopoloski/slang, github.com/povik/yosys-slang | core |
| Project Apicula (Apycula) | bitstream, PLL calculator | MIT | github.com/YosysHQ/apicula | core |
| YoWASP runtime, wasmtime-py | run the WebAssembly tools | ISC; Apache-2.0 WITH LLVM-exception | pypi.org | core |
| netlistsvg (browser bundle, including lodash, ajv, sax, uri-js and Node shims: MIT, ISC, BSD-2-Clause) | schematic drawing in the cockpit | MIT | github.com/nturley/netlistsvg, npm package netlistsvg | core |
| ELK (elkjs) | schematic layout in the cockpit | EPL-2.0 OR GPL-3.0-or-later | github.com/kieler/elkjs, npm package elkjs | core |
| OSS CAD Suite | native tools, programmer, simulator, viewers | collection: each program keeps its own licence (listed in its `license/` folder) | github.com/YosysHQ/oss-cad-suite-build | `--full` |
| openFPGALoader | programming | Apache-2.0 | github.com/trabucayre/openFPGALoader | `--full` or system |
| Icarus Verilog | simulation | GPL-2.0-or-later | github.com/steveicarus/iverilog | `--full` or system |
| GTKWave / Surfer | waveforms | GPL-2.0-or-later / EUPL-1.2 | gtkwave.github.io, surfer-project.org | `--full` or system |

pip also installs the Python libraries these packages depend on (each under its own licence).

The cockpit (`mkbus_gw1nz gui`) is this project's own code: Python standard library on the server side,
plain HTML / CSS / JavaScript in the browser.  Only its schematic view uses third-party code: the
netlistsvg and elkjs files, downloaded from the npm registry by the install (pinned versions, checked
with the SHA-512 published by npm) into `fpga/.tools/web` with their licence files, and loaded
unmodified by the page.

## No vendor software, IP or documents

* Gowin's own design software (Gowin EDA) is **not required and not distributed**: the default flow
  uses the open-source tools only.  If you have installed Gowin EDA yourself, under the licence Gowin
  gave you, `mkbus_gw1nz` can run its command-line shell (`gw_sh`) as a separate program to build a
  design ("Gowin flow"): you tell where it is (a setup script or its folder).  Nothing of Gowin EDA is
  downloaded, copied or modified, and its outputs stay in your project's `build/gowin/` folder.
  The IP cores page works the same way: it reads the catalogue of your installation and asks `gw_sh`
  to generate a core into your project; no core, description or plug-in of Gowin is in this repository.
  The same holds for its simulation library (`simlib/gw1n/prim_sim.v`): when you choose it, Icarus
  Verilog reads the file where your installation has it.
* **No Gowin IP cores** are used or distributed.  Designs instantiate hardware primitives (e.g. `rPLL`)
  through the open-source Yosys models, and the constraint files use the `.cst` and `.sdc` text
  formats, for interoperability.  Your own project may add Gowin files to the Gowin flow
  (`[gowin] files`): they stay yours.
* **No vendor documents** are distributed: datasheets and user guides are referenced by name and
  link only (`docs/` holds only this project's own documentation; see the reference list in
  `docs/README.md`).  `fpga/tests/data/` has two short excerpts of reports
  that Gowin EDA wrote for a test design of this project, to test the report reader.

## Trademarks

GOWIN and GW1NZ are trademarks of GOWIN Semiconductor Corporation.  mikroBUS is a trademark of
MikroElektronika.  Waveshare is a trademark of Waveshare Electronics.  WCH and CH347 are trademarks of
Nanjing Qinheng Microelectronics.  Other names are trademarks of their owners.  They are used only to
identify the hardware the tools work with.  This project is independent: it is not affiliated with,
sponsored or endorsed by any of these companies.  The name `mkbus_gw1nz` refers to the board
(mikroBUS-compatible, GW1NZ FPGA), not to a product of these companies.
