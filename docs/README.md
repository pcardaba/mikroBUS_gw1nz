# mikroBUS_gw1nz user guide (board rev 1.2)

A small FPGA board for learning digital design: one Gowin **GW1NZ-LV1** FPGA (GW1NZ-LV1QN48C6/I5) on a
**mikroBUS add-on board, size L** (25.4 x 57.15 mm). It plugs into a mikroBUS socket of a host board
or can be used on its own with flying wires, and is programmed over JTAG with open-source tools.

<!-- Status: fill in once boards are built and tested, e.g. "rev 1.2: 10 boards built, all functions tested". -->

<p align="center">
  <img src="board_top.png" alt="Board, top side (3D render)" width="300">
  &nbsp;&nbsp;
  <img src="board_bottom.png" alt="Board, bottom side (3D render)" width="300">
</p>

(3D renders of the design, as the board comes: plated holes, no pin headers. The FPGA and oscillator
are drawn with the closest stock KiCad models: same size and pins, generic body.)

## Files in this folder

| File | Contents |
|---|---|
| [README.md](README.md) | this guide |
| [pinout.md](pinout.md) | every connector pin, its FPGA pin, Gowin I/O name and constraint-file port |
| [schematic.pdf](schematic.pdf) | full schematic |
| [placement_top.svg](placement_top.svg) | where each part is (reference designators), to follow the schematic on the board |
| [bom.md](bom.md) | bill of materials with JLCPCB / LCSC part numbers, and what each part is for |
| [board_top.png](board_top.png), [board_bottom.png](board_bottom.png) | 3D renders |

Elsewhere in the repository:

* [`hw/mikroBUS_gw1nz.cst`](../hw/mikroBUS_gw1nz.cst): reference constraint file, every user pin with
  its I/O standard and pull-up.
* [`fpga/`](../fpga/README.md): `mkbus_gw1nz`, open-source tools to write, build, simulate and load a
  design for this board, with templates.
* `mikroBUS_gw1nz.kicad_pro` / `.kicad_sch` / `.kicad_pcb` (repository root): the KiCad 9 design.
* [`tools/`](../tools): scripts that generate the design and these files (see "Design files" below).

## Features

* **FPGA**: GW1NZ-LV1, QFN48: 1,152 LUT4, 864 registers, 72 kbit block SRAM, 4 kbit shadow SRAM, 1 PLL,
  64 kbit user flash, on-chip oscillator, internal configuration flash (no external memory needed).
* **Clock**: 24.576 MHz oscillator on a global clock / PLL input pin. 24.576 MHz = 512 x 48 kHz, so
  the usual audio clocks (I2S, TDM, PDM at 48 kHz rates) are exact divisions.
* **29 user I/O at 3.3 V**: 11 on the mikroBUS rows (SPI, I2C, UART, PWM, INT, RST) and 18 on two
  10-pin headers (9 I/O + GND each) at the top of the board.
* **RESET** push button (debounced, to an FPGA input) and **RELOAD** push button (reloads the
  design from the internal flash).
* **4 LEDs**: power, reload / loading, done, reset.
* **JTAG** header (2x5, 2.54 mm, Gowin USB cable pinout), plus a JTAG recovery jumper. **No vendor
  cable or programmer needed**: any generic USB-JTAG adapter supported by the open-source
  openFPGALoader works.
* **Power**: 3.3 V only, from the mikroBUS socket. On-board LDO for the 1.2 V FPGA core.

## Getting started

1. Solder the headers you need (see [Connectors](#connectors-and-headers)): at least J5 for the JTAG
   cable, J1 / J2 to plug into a mikroBUS socket, J3 / J4 for the user I/O.
2. Power the board with 3.3 V: plug it into a mikroBUS socket, or feed 3.3 V to J1 pin 7 (`3V3`) and
   GND to J1 pin 8. The red **PWR** LED lights.
3. Install the FPGA tools and start from a template ([fpga/README.md](../fpga/README.md)):

       python3 fpga/install.py --full
       fpga/mkbus_gw1nz new ~/fpga/blinky
       cd ~/fpga/blinky && <repo>/fpga/mkbus_gw1nz build

4. Connect a JTAG adapter to J5 (any generic one supported by openFPGALoader, see
   [Programming](#programming)) and load the design:
   `mkbus_gw1nz program` (into SRAM, lost at power-off) or `mkbus_gw1nz program --flash` (kept, loaded
   at every power-up). The green **DONE** LED lights when the design runs.

The board has no LED driven by the FPGA: the templates expect an LED with a 330 ohm resistor on a
header pin.

## Power

* The board runs from **3.3 V only**: the mikroBUS `3V3` pin (J1.7). The mikroBUS `5V` pin (J2.7) is
  not connected.
* The FPGA I/O banks (VCCIO0, VCCIO1) and the auxiliary supply (VCCX) are on 3.3 V. The 1.2 V core
  supply (VCC) comes from an LDO (U2, TPS7A2012) on the board.
* **The I/Os are not 5 V tolerant** (absolute maximum 3.75 V, Gowin DS841). Use level shifters with
  5 V devices.
* J5 pin 6 (`VCC`) is the board's 3.3 V, given to the JTAG cable as a level reference. Power the board
  from the mikroBUS `3V3` pin, not through J5.

## Clock

X1 is a 24.576 MHz oscillator (with a 22 ohm series resistor R17) on FPGA pin 33 (`IOR5A`, global
clock input GCLKT_2, PLL input): port `clk_24m576` in the constraint file. The PLL can also take a
clock from any other pin; the header pins `IOT10A` (J4.1) and `IOT10B` (J3.1) are global clock inputs
for an external clock. The FPGA also has an internal oscillator.

## Configuration, LEDs and buttons

At power-up the FPGA loads its design from its **internal flash** (MODE pins pulled low by R3 / R4,
"auto boot"). A design can also be loaded into SRAM over JTAG for a quick test: it runs until the next
power-up or RELOAD.

| LED | Colour | Lit when |
|---|---|---|
| PWR (D1) | red | 3.3 V present |
| RLD (D3) | yellow | DONE is low: the FPGA is loading, being reloaded, or has no valid design |
| DONE (D2) | green | the FPGA is configured and the design runs (DONE high) |
| RST (D4) | red | the RESET button is pressed |

| Button | Effect |
|---|---|
| RESET (SW1) | drives FPGA pin 6 (`IOT9A`, port `user_rst_n`) low while pressed. Active low, 10k pull-up, 1 ms RC debounce. It is an ordinary input: it resets only what your design connects it to. |
| RELOAD (SW2) | pulses `RECONFIG_N`: the FPGA reloads the design from its internal flash, as at power-up (a design loaded in SRAM only is lost). |

The configuration pins (JTAG, MODE, JTAGSEL_N, READY, DONE, RECONFIG_N) are wired for configuration
and are not available to designs, so a design cannot lock you out of JTAG. See the list at the end of
[pinout.md](pinout.md).

## Connectors and headers

All connectors are plated through-holes on the 2.54 mm grid (1.0 mm drill), **no header is soldered**
at the factory. Pin 1 is the square pad. Full tables: [pinout.md](pinout.md).

| Ref | Where | Pins | Use |
|---|---|---|---|
| J1, J2 | long edges, lower part | 1x8 each | mikroBUS rows: AN, RST, CS, SCK, MISO, MOSI, 3V3, GND / PWM, INT, RX, TX, SCL, SDA, 5V, GND |
| J3, J4 | long edges, upper part | 1x10 each | 18 user I/O + 2 GND, labelled with the Gowin I/O names (`IOT10B`, `IOR2A`, ...) |
| J5 | top edge | 2x5 | JTAG, Gowin USB download cable pinout |
| J6 | top left corner | 1x2 | JTAG recovery jumper (`SEL`, `GND`) |

* **mikroBUS rows**: positions follow the mikroBUS standard (v2.00), so the board fits a standard
  socket once two 1x8 male headers are soldered in J1 and J2 (plastic on the bottom side, pins
  pointing down). The silkscreen gives both names: `SCK/IOR7A` is mikroBUS `SCK` on Gowin I/O `IOR7A`.
  AN is not connected (the FPGA has no analog input). SCL and SDA have 4.7k pull-ups to 3.3 V on the
  board (R13, R14).
* **User I/O headers**: a separate group above the mikroBUS rows, so they stay free when the board is
  in a socket. With the board in a socket, headers soldered on the top side (pins up) are easier to
  reach and do not touch the host board.
* Pins with **no I/O logic** (DDR, serializer, deserializer, input delay): the GW1NZ-1 `IOR6x` pins
  (mikroBUS RST, CS, PWM, INT, RX and headers `IOR6A`, `IOR6B`, `IOR6D`, `IOR6F`, `IOR6G`). Use them
  for slow signals. The `mkbus_gw1nz` tools check this when you build.

## Programming

**No vendor cable, programmer or software is needed.** The FPGA is programmed over plain JTAG with
[openFPGALoader](https://github.com/trabucayre/openFPGALoader), an open-source tool that drives many
generic, inexpensive USB-JTAG adapters. Any adapter works if it:

* does JTAG with **3.3 V** signal levels, and
* is in openFPGALoader's cable list (`openFPGALoader --list-cables`, or `mkbus_gw1nz cables --all`).

For example: the Waveshare "USB to UART/I2C/SPI/JTAG" adapter (WCH CH347, in its JTAG mode), FT2232H /
FT232H boards (Tigard, Bus Blaster, ...), CMSIS-DAP probes, J-Link, DirtyJTAG, or the Gowin USB cable.
Connect TCK, TDI, TDO, TMS and GND with five flying wires (and VCC if the adapter needs a reference
voltage).

J5 follows the pinout of the Gowin USB download cable only for convenience, so that cable plugs straight
in:

| J5 pin | Signal | J5 pin | Signal |
|---:|---|---:|---|
| 1 | TCK | 2 | GND |
| 3 | TDI | 4 | NC |
| 5 | TDO | 6 | VCC (3.3 V reference) |
| 7 | NC | 8 | NC |
| 9 | TMS | 10 | GND |

With the board's tools (`fpga/`), `mkbus_gw1nz program` finds the adapter by itself. With
openFPGALoader directly (`-c` names the cable, e.g. `gwu2x` for the Gowin cable, `ch347_jtag` for the
Waveshare adapter):

    openFPGALoader -c gwu2x --detect          # read the FPGA ID: checks the wiring
    openFPGALoader -c gwu2x design.fs         # load into SRAM (lost at power-off)
    openFPGALoader -c gwu2x -f design.fs      # write the internal flash (loaded at every power-up)

Gowin's own programmer (Gowin EDA) also works with the Gowin cable, but neither is required.

On a new computer, the adapter may need a one-time USB permission rule (Linux) or driver (Windows):
`mkbus_gw1nz doctor` tells you, see [fpga/README.md](../fpga/README.md#programming).

**JTAG recovery**: if a design (made with other tools) turns the JTAG pins into user I/O, JTAG no longer
answers. Fit a jumper on J6 (pulls JTAGSEL_N low) and power-cycle the board: the JTAG pins are JTAG
again; load another design, then remove the jumper.

## Writing a design

* Constraint file: start from [`hw/mikroBUS_gw1nz.cst`](../hw/mikroBUS_gw1nz.cst) (delete the ports you
  do not use) or let `mkbus_gw1nz` write it from board names (`SCK`, `TX`, `IOT10A`, `J4.1`).
* Every port needs `IO_TYPE=LVCMOS33`: the open-source tools default to LVCMOS18.
* Device: `GW1NZ-LV1QN48C6/I5` (nextpnr: `--device GW1NZ-LV1QN48C6/I5 --vopt family=GW1NZ-1`). Several
  user pins are dual-purpose configuration pins (SSPI / MSPI): build with `--vopt sspi_as_gpio`
  (nextpnr) and `--sspi_as_gpio --mspi_as_gpio` (gowin_pack). The `mkbus_gw1nz` tools do all this.

## Mechanical and PCB

* mikroBUS add-on board **size L**: 25.4 x 57.15 mm, mikroBUS standard specifications v2.00 (2015).
* 4-layer FR4, 1.6 mm, ENIG finish. Layers: top signals, GND plane, 3.3 V plane (with a 1.2 V island),
  bottom signals.
* All parts are on the top side ([placement_top.svg](placement_top.svg)).

## Design files

The schematic, the board and the files in this folder come from scripts in [`tools/`](../tools)
(Python, KiCad 9). `tools/design.py` is the single source of the pin map and the parts list.

| Command | Writes |
|---|---|
| `python3 tools/gen_docs.py` | this folder's generated files: schematic PDF, renders, placement drawing, pinout, BOM |
| `python3 tools/gen_cst.py` | `hw/mikroBUS_gw1nz.cst` and the board data of the `fpga/` tools |
| `python3 tools/gen_fab.py` | `production/`: Gerbers, BOM and placement (CPL) files for JLCPCB PCB + assembly |

The manufacturing files of each revision are also attached to the GitHub release of that revision.

## Reference documents

Vendor documents are not copied in this repository; download them from their publishers:

| Document | Topic |
|---|---|
| [Gowin DS841](https://cdn.gowinsemi.com.cn/DS841E.pdf) | GW1NZ series datasheet |
| [Gowin UG842](https://cdn.gowinsemi.com.cn/UG842E.pdf) | GW1NZ-1 pinout |
| [Gowin UG843](https://cdn.gowinsemi.com.cn/UG843E.pdf) | GW1NZ package and pin assignments |
| [Gowin UG290](https://cdn.gowinsemi.com.cn/UG290E.pdf) | FPGA configuration (boot modes, JTAG, RECONFIG_N, DONE) |
| [Gowin UG293](https://cdn.gowinsemi.com.cn/UG293E.pdf) | GW1NZ schematic guide |
| [Gowin UG286](https://cdn.gowinsemi.com.cn/UG286E.pdf) | clock resources and PLL |
| [Gowin UG112](https://cdn.gowinsemi.com.cn/UG112E.pdf) | Gowin USB download cable (J5 pinout) |
| [TI TPS7A20](https://www.ti.com/lit/ds/symlink/tps7a20.pdf) | 1.2 V LDO (U2) |
| [mikroBUS standard](https://www.mikroe.com/mikrobus) | mikroBUS socket and add-on board specification (v2.00) |

## Revision history

| Rev | Date | Changes |
|---|---|---|
| 1.2 | 2026-11-25 | first published revision: 4 layers, size L |

## License

Copyright 2026 pcardaba. The board design and this documentation are licensed under the
CERN-OHL-P-2.0 ([LICENSE-HARDWARE](../LICENSE-HARDWARE)); the software (`tools/`, `fpga/`) under
Apache-2.0 ([LICENSE](../LICENSE)). Details: [README](../README.md#license).

mikroBUS is a trademark of MikroElektronika; GOWIN and GW1NZ are trademarks of GOWIN Semiconductor
Corporation. This is an independent design (see the [README](../README.md#trademarks)).
