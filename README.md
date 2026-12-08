# mikroBUS_gw1nz
Gowin GW1NZ-LV1 FPGA add-on board (size L) for the open mikroBUS™ standard
(mikroBUS standard specifications v2.00, MikroElektronika, 2015).

<p align="center"><img src="docs/board_top.png" alt="Board, top side (3D render)" width="260"></p>

## Board

* Gowin GW1NZ-LV1 FPGA (QFN48, internal configuration flash), 24.576 MHz oscillator (audio clocks)
* 29 user I/O at 3.3 V: the mikroBUS signals (SPI, I2C, UART, PWM, INT, RST) and two 10-pin headers
* Programmed over JTAG with the open-source openFPGALoader: **no vendor cable, programmer or
  software needed**. Any generic USB-JTAG adapter it supports works (FT2232H / FT232H, CH347,
  CMSIS-DAP, ...), with five flying wires; the 2x5 header also takes the Gowin USB cable directly
* RESET and RELOAD buttons, power / reload / done / reset LEDs; 3.3 V only, 4-layer PCB

User documentation: **[docs/](docs/README.md)** (user guide, [pinout](docs/pinout.md),
[schematic](docs/schematic.pdf), [bill of materials](docs/bom.md)).
The KiCad 9 project is at the repository root; `tools/` holds the scripts that generate it.

## FPGA design

`fpga/` holds `mkbus_gw1nz`, an open-source toolchain set up for this board's FPGA (Yosys, nextpnr,
Apicula, openFPGALoader), installed with one command on Linux, Windows or macOS, with board-aware pin
assignment and project templates:

    python3 fpga/install.py --full       # Windows: python fpga\install.py --full
    fpga/mkbus_gw1nz gui                 # Windows: fpga\mkbus_gw1nz.cmd gui

`gui` opens the cockpit, a graphical interface in your web browser (create a project from a template,
assign pins on a picture of the board, build, simulate, program); stop it with Ctrl+C in the terminal.
Everything is also available from the command line (`fpga/mkbus_gw1nz new my_blinky`, `build`, ...).
`--full` adds the programmer and the simulator; without it you get the core tools only.

See [fpga/README.md](fpga/README.md).

## License

Copyright 2026 pcardaba.

| Part of the repository | Licence | Text |
|---|---|---|
| **Hardware**: the KiCad design (`mikroBUS_gw1nz.kicad_pro` / `.kicad_sch` / `.kicad_pcb`, `sym-lib-table`), `lib/`, `hw/`, and its documentation in `docs/` | [CERN-OHL-P-2.0](https://spdx.org/licenses/CERN-OHL-P-2.0.html) (CERN Open Hardware Licence v2, permissive) | [LICENSE-HARDWARE](LICENSE-HARDWARE) |
| **Software**: `tools/` (design generators), `fpga/` (FPGA tools, templates, tests), `.github/` | [Apache-2.0](https://spdx.org/licenses/Apache-2.0.html) | [LICENSE](LICENSE) |

Hardware notice: this source describes Open Hardware and is licensed under the CERN-OHL-P v2. You may
redistribute and modify this source and make products using it under the terms of the CERN-OHL-P v2.
This source is distributed WITHOUT ANY EXPRESS OR IMPLIED WARRANTY, INCLUDING OF MERCHANTABILITY,
SATISFACTORY QUALITY AND FITNESS FOR A PARTICULAR PURPOSE. Please see the CERN-OHL-P v2 for applicable
conditions. Source location: https://github.com/pcardaba/mikroBUS_gw1nz

Both licences are permissive: you may use, modify and sell boards and code based on this project,
keeping the copyright and licence notices. Your own FPGA designs made with the tools and templates are
yours.

The design uses symbols, footprints and 3D models of the [KiCad libraries](https://www.kicad.org/libraries/license/)
(CC-BY-SA-4.0, with an exception that leaves designs using them free of that licence). Third-party
FPGA tools are downloaded at install time, not stored here: [fpga/THIRD_PARTY.md](fpga/THIRD_PARTY.md).

## Trademarks

mikroBUS is a trademark of MikroElektronika. GOWIN and GW1NZ are trademarks of GOWIN Semiconductor
Corporation, named only to identify the FPGA (see [fpga/THIRD_PARTY.md](fpga/THIRD_PARTY.md)). This is an independent design, not a product of MikroElektronika or GOWIN.
