"""Generate mikroBUS_gw1nz.kicad_sch (KiCad 9) from design.py.

Connectivity comes from design.PARTS; this file only decides how it is drawn.  Each functional block
is drawn as a real circuit (rails, wired parts); nets that leave a block end in a net label.
tools/check_net.py verifies the drawing against design.PARTS.  Run:  python3 tools/gen_sch.py
"""
import os
from sexpr import Sym
import design
import kisch
from kisch import Schematic

S = Sym
ROOT = kisch.ROOT
CAT, PARTS = design.CAT, design.PARTS
UP, DOWN, LEFT, RIGHT = 90, 270, 180, 0


def fields(ref):
    key, _, desc = PARTS[ref]
    c = CAT[key]
    ds = {"FPGA": "https://www.gowinsemi.com/en/support/database/",
          "LDO": "https://www.ti.com/lit/ds/symlink/tps7a20.pdf",
          "OSC": "https://www.lcsc.com/product-detail/C5203547.html"}.get(key, "~")
    return [("Footprint", c["fp"]), ("Datasheet", ds), ("Description", desc),
            ("LCSC", c.get("lcsc", "")), ("MPN", c.get("mpn", ""))]


def place(s, ref, x, y, rot=0, ref_at=None, val_at=None, stub=2.54, stubs=None, manual=()):
    key, nets, _ = PARTS[ref]
    c = CAT[key]
    value = c["value"]
    if key.startswith("HDR"):
        value = {"J1": "mikroBUS_L", "J2": "mikroBUS_R", "J3": "IO_L", "J4": "IO_R",
                 "J5": "JTAG_Gowin", "J6": "JTAGSEL"}[ref]
    return s.part(c["sym"], ref, value, x, y, rot=rot, nets=dict(nets), fields=fields(ref), stub=stub,
                  in_bom="lcsc" in c, ref_at=ref_at, val_at=val_at, stubs=stubs, manual=manual)


def vert(s, ref, x, y, rot=0, manual="*", side="right"):
    """Vertical R / C / LED / switch (pins at y -+ 3.81 or 5.08), reference and value beside the body."""
    if side == "right":
        ra, va = (x + 2.54, y - 1.27, "left"), (x + 2.54, y + 1.27, "left")
    else:
        ra, va = (x - 3.81, y - 1.27, "right"), (x - 3.81, y + 1.27, "right")
    return place(s, ref, x, y, rot=rot, ref_at=ra, val_at=va, manual=manual)


def gnd(s, x, y):
    s.power("GND", x, y, DOWN)


def pin_notes(s, x, y0, lines):
    """One small text per connector row (2.54 mm pitch), vertically centred on the pin."""
    for i, t in enumerate(lines):
        s.text(t, x, y0 + 2.54 * i - 0.9, size=1.1)


def fpga_pin_note(pin):
    alt = design.FPGA_PINS[pin].split("/")[1:]
    return "pin %d" % pin + ("   " + " / ".join(alt) if alt else "")


# -------------------------------------------------------------------------------------------------
def power_block(s):
    s.box(10.16, 10.16, 124.46, 78.74, "Power: mikroBUS 3V3 -> 1.2 V core")
    ry = 30.48                                    # rail
    s.power("+3V3", 20.32, ry, UP)
    s.wire(20.32, ry, 55.88, ry)
    for ref, x in (("C1", 27.94), ("C2", 40.64)):
        vert(s, ref, x, ry + 3.81)
        gnd(s, x, ry + 7.62)
    u = place(s, "U2", 66.04, ry + 2.54, ref_at=(58.42, ry - 3.81, "left"), val_at=(66.04, ry - 3.81, "left"),
              manual={"1", "2", "3", "5"})
    assert u["1"] == (55.88, ry), u
    s.path(u["3"], (50.8, u["3"][1]), (50.8, ry))  # EN tied to IN
    gnd(s, *u["2"])
    s.wire(u["5"][0], ry, 111.76, ry)
    s.power("+1V2", 111.76, ry, UP)
    for ref, x in (("C3", 88.9), ("C4", 101.6)):
        vert(s, ref, x, ry + 3.81)
        gnd(s, x, ry + 7.62)
    # power LED
    s.power("+3V3", 27.94, 52.07, UP)
    vert(s, "R1", 27.94, 55.88)
    vert(s, "D1", 27.94, 64.77, rot=90)
    s.wire(27.94, 59.69, 27.94, 60.96)
    gnd(s, 27.94, 68.58)
    s.text("PWR", 20.32, 64.01, size=1.1)
    s.pwr_flag(48.26, 58.42, "+3V3")
    s.pwr_flag(48.26, 68.58, "GND")
    s.text("3V3 comes from the mikroBUS socket (J1 pin 7).\n"
           "The 5 V pin is not used.\n"
           "C1 at the mikroBUS 3V3 pin, C2 / C3 at U2.\n"
           "TPS7A20 soft-start 750 us typ: VCC ramp about\n"
           "1.5 mV/us (DS841 Table 3-3: 0.6 .. 6 mV/us).", 68.58, 52.07)


def fpga_block(s):
    s.box(132.08, 10.16, 276.86, 142.24, "FPGA GW1NZ-LV1QN48C6/I5")
    u = place(s, "U1", 204.47, 60.96, ref_at=(176.53, 16.51, "left"), val_at=(181.61, 106.68, "left"),
              manual={"12", "37", "36", "1", "25", "2", "26", "49"})
    bx = 171.45
    for group, net, sx in ((("12", "37"), "+1V2", 166.37), (("36", "1", "25"), "+3V3", 156.21)):
        ys = [u[p][1] for p in group]
        for p in group:
            s.wire(u[p][0], u[p][1], bx, u[p][1])
        s.wire(bx, min(ys), bx, max(ys))
        ym = ys[len(ys) // 2] if len(ys) > 2 else ys[0]
        s.wire(bx, ym, sx, ym)
        s.power(net, sx, ym, UP)
    ys = [u[p][1] for p in ("2", "26", "49")]
    for p in ("2", "26", "49"):
        s.wire(u[p][0], u[p][1], bx, u[p][1])
    s.wire(bx, min(ys), bx, max(ys) + 2.54)
    gnd(s, bx, max(ys) + 2.54)
    # decoupling: one rail per supply
    ty, by = 119.38, 127.0
    s.text("Decoupling: one 100 nF at each supply pin, 10 uF bulk per rail (C4 is drawn at the regulator).",
           139.7, 111.76)
    for net, x0, caps in (("+1V2", 142.24, (("C5", "VCC\npin 12"), ("C6", "VCC\npin 37"))),
                          ("+3V3", 180.34, (("C7", "VCCX\npin 36"), ("C8", "VCCIO0\npin 1"),
                                            ("C9", "VCCIO1\npin 25"), ("C10", "bulk")))):
        xs = [x0 + 7.62 + 12.7 * i for i in range(len(caps))]
        s.power(net, x0, ty, UP)
        s.wire(x0, ty, xs[-1], ty)
        s.wire(xs[0], by, xs[-1], by)
        s.wire(xs[-1], by, xs[-1], by + 2.54)
        gnd(s, xs[-1], by + 2.54)
        for (ref, note), x in zip(caps, xs):
            vert(s, ref, x, ty + 3.81)
            s.text(note, x - 8.89 if x != xs[-1] else x - 8.89, by + 1.27, size=1.1)


def clock_block(s):
    s.box(281.94, 10.16, 405.13, 50.8, "Clock 24.576 MHz")
    x = place(s, "X1", 347.98, 30.48, ref_at=(350.52, 21.59, "left"), val_at=(351.79, 39.37, "left"), manual="*")
    ry = x["4"][1]
    s.power("+3V3", 317.5, ry, UP)
    s.wire(317.5, ry, x["4"][0], ry)
    vert(s, "C11", 325.12, ry + 3.81)
    gnd(s, 325.12, ry + 7.62)
    s.path(x["1"], (335.28, x["1"][1]), (335.28, ry))      # EN tied high: always running
    gnd(s, *x["2"])
    s.wire(x["3"][0], x["3"][1], 359.41, x["3"][1])
    place(s, "R17", 363.22, x["3"][1], rot=90, ref_at=(363.22, x["3"][1] - 2.54, "center"),
          val_at=(363.22, x["3"][1] + 2.54, "center"), manual="*")
    s.wire(367.03, x["3"][1], 372.11, x["3"][1])
    s.label("CLK_24M576", 372.11, x["3"][1], RIGHT)
    s.text("24.576 MHz = 512 x 48 kHz: TDM / I2S and PDM clocks\nby integer division. To pin 33 = GCLKT_2 / RPLL_T_in.\n"
           "R17 at X1: source termination (UG293 Fig 6).", 287.02, 38.1)


def jtag_block(s):
    s.box(281.94, 55.88, 405.13, 142.24, "JTAG (Gowin download cable 2x5)")
    j = place(s, "J5", 373.38, 81.28, ref_at=(370.84, 71.12, "left"), val_at=(370.84, 91.44, "left"),
              stub=5.08, manual={"1", "2", "6", "10"})
    # TMS pull-up (drawn on its own: the TCK pull-down occupies the space beside the connector)
    s.power("+3V3", 304.8, 104.14, UP)
    vert(s, "R16", 304.8, 107.95)
    s.wire(304.8, 111.76, 304.8, 114.3)
    s.wire(304.8, 114.3, 312.42, 114.3)
    s.label("TMS", 312.42, 114.3, RIGHT)
    # TCK with its pull-down
    s.wire(j["1"][0], j["1"][1], 337.82, j["1"][1])
    s.label("TCK", 337.82, j["1"][1], LEFT)
    vert(s, "R2", 347.98, j["1"][1] + 6.35)
    s.wire(347.98, j["1"][1], 347.98, j["1"][1] + 2.54)
    gnd(s, 347.98, j["1"][1] + 10.16)
    # even row: GND, VCC
    gx = 398.78
    s.wire(j["2"][0], j["2"][1], gx, j["2"][1])
    s.wire(j["10"][0], j["10"][1], gx, j["10"][1])
    s.wire(gx, j["2"][1], gx, j["10"][1] + 2.54)
    gnd(s, gx, j["10"][1] + 2.54)
    s.wire(j["6"][0], j["6"][1], j["6"][0] + 5.08, j["6"][1])
    s.power("+3V3", j["6"][0] + 5.08, j["6"][1], RIGHT)
    # JTAGSEL_N recovery jumper
    k = place(s, "J6", 378.46, 114.3, ref_at=(375.92, 109.22, "left"), val_at=(375.92, 121.92, "left"), manual="*")
    s.wire(k["1"][0], k["1"][1], 350.52, k["1"][1])
    s.label("JTAGSEL_N", 350.52, k["1"][1], LEFT)
    s.path(k["2"], (368.3, k["2"][1]), (368.3, k["2"][1] + 2.54))
    gnd(s, 368.3, k["2"][1] + 2.54)
    s.text("J5 = Gowin USB cable pinout (UG112 Table 2-1). Pin 6 VCC is the board 3.3 V (cable reference).\n"
           "Wired as the Gowin reference circuit (UG293 Fig 2): no series resistors, TCK pull-down, TMS pull-up.\n"
           "TDI and JTAGSEL_N have pull-ups inside the FPGA.\n"
           "J6 fitted = JTAGSEL_N low: recovers JTAG if a design made the JTAG pins GPIO.",
           287.02, 125.73)


def config_block(s):
    s.box(10.16, 83.82, 124.46, 177.8, "Configuration (AUTO BOOT from internal flash)")
    # MODE straps
    for ref, x in (("R3", 22.86), ("R4", 38.1)):
        place(s, ref, x, 104.14, ref_at=(x + 2.54, 102.87, "left"), val_at=(x + 2.54, 105.41, "left"))
    # READY pull-up
    s.power("+3V3", 60.96, 97.79, UP)
    vert(s, "R15", 60.96, 101.6)
    s.wire(60.96, 105.41, 60.96, 107.95)
    s.wire(55.88, 107.95, 60.96, 107.95)
    s.label("READY", 55.88, 107.95, LEFT)
    # RELOAD button on RECONFIG_N
    ry, ny = 96.52, 107.95
    s.power("+3V3", 86.36, ry, UP)
    s.wire(86.36, ry, 99.06, ry)
    vert(s, "R5", 86.36, ry + 3.81)
    vert(s, "C12", 99.06, ry + 3.81)
    s.wire(86.36, ry + 7.62, 86.36, ny)
    s.wire(99.06, ry + 7.62, 99.06, ny)
    s.wire(81.28, ny, 111.76, ny)
    s.label("RECONFIG_N", 81.28, ny, LEFT)
    s.wire(111.76, ny, 111.76, ny + 2.54)
    vert(s, "R6", 111.76, ny + 6.35)
    s.wire(111.76, ny + 10.16, 111.76, ny + 12.7)
    vert(s, "SW2", 111.76, ny + 17.78, rot=270, side="left")
    gnd(s, 111.76, ny + 22.86)
    s.text("RELOAD", 114.3, ny + 16.51, size=1.1)
    # DONE: pull-up, RLD LED (lit while DONE is low), DONE LED through Q1
    ry, ny = 127.0, 154.94
    s.power("+3V3", 27.94, ry, UP)
    s.wire(27.94, ry, 71.12, ry)
    for ref, x in (("R7", 35.56), ("R9", 50.8), ("R8", 71.12)):
        vert(s, ref, x, ry + 5.08)
        s.wire(x, ry, x, ry + 1.27)
    for ref, x, name in (("D3", 50.8, "RLD"), ("D2", 71.12, "DONE")):
        vert(s, ref, x, ry + 15.24, rot=90)
        s.wire(x, ry + 8.89, x, ry + 11.43)
        s.text(name, x - 7.62, ry + 14.6, size=1.1)
    s.wire(35.56, ry + 8.89, 35.56, ny)
    s.wire(50.8, ry + 19.05, 50.8, ny)
    q = place(s, "Q1", 68.58, ny, ref_at=(74.93, ny - 1.27, "left"), val_at=(74.93, ny + 1.27, "left"), manual="*")
    s.wire(71.12, ry + 19.05, q["3"][0], q["3"][1])
    gnd(s, *q["2"])
    s.wire(22.86, ny, q["1"][0], ny)
    s.label("DONE", 22.86, ny, LEFT)
    s.text("MODE[2:0] = 000: MODE2 is tied to GND\ninside the QN48 package.\n"
           "READY and DONE are open-drain:\n4.7k pull-ups as UG293 Fig 4.\n"
           "C12 goes to +3V3 (not GND): RECONFIG_N\nfollows the rail at power-up, and the\n"
           "RELOAD button is debounced (about\n10 ms on release). UG290 7.1: no\n"
           "RECONFIG_N pulses while the flash is\nread or programmed.",
           86.36, 142.24, size=1.1)


def reset_block(s):
    s.box(10.16, 180.34, 124.46, 248.92, "User reset button")
    ny = 210.82
    s.power("+3V3", 35.56, ny - 11.43, UP)
    vert(s, "R10", 35.56, ny - 7.62)
    s.wire(35.56, ny - 3.81, 35.56, ny)
    s.wire(20.32, ny, 54.61, ny)
    s.label("USER_RST_N", 20.32, ny, RIGHT)
    s.wire(45.72, ny, 45.72, ny + 2.54)
    vert(s, "C13", 45.72, ny + 6.35)
    gnd(s, 45.72, ny + 10.16)
    place(s, "R11", 58.42, ny, rot=90, ref_at=(58.42, ny - 2.54, "center"), val_at=(58.42, ny + 2.54, "center"),
          manual="*")
    s.wire(62.23, ny, 91.44, ny)
    s.wire(73.66, ny, 73.66, ny + 2.54)
    vert(s, "SW1", 73.66, ny + 7.62, rot=270)
    gnd(s, 73.66, ny + 12.7)
    s.text("RESET", 67.31, ny + 6.35, size=1.1)
    s.power("+3V3", 91.44, ny - 21.59, UP)
    vert(s, "R12", 91.44, ny - 17.78)
    s.wire(91.44, ny - 13.97, 91.44, ny - 11.43)
    vert(s, "D4", 91.44, ny - 7.62, rot=90)
    s.wire(91.44, ny - 3.81, 91.44, ny)
    s.text("RST", 85.09, ny - 8.26, size=1.1)
    s.text("USER_RST_N goes to FPGA pin 6 (IOT9A): an ordinary input, the reset is user logic.\n"
           "Debounce: 10k x 100 nF = 1 ms on release, 1k x 100 nF = 0.1 ms on press. Pressed level 0.3 V.\n"
           "The RST LED is lit while the button is pressed.", 15.24, 236.22)


def mikrobus_block(s):
    s.box(132.08, 147.32, 276.86, 248.92, "mikroBUS (3.3 V only, 5 V pin unused)")
    rows = design.connector_rows()
    note = {}
    for table in (design.MB_LEFT, design.MB_RIGHT):
        for name, p in table:
            note[name] = ("%-5s %s  %s" % (name, design.gowin_io(p), fpga_pin_note(p))) if isinstance(p, int) else \
                         {"AN": "AN     not connected", "5V": "5V     not connected"}.get(name, name)
    j = place(s, "J1", 165.1, 182.88, ref_at=(162.56, 170.18, "left"), val_at=(162.56, 198.12, "left"),
              stub=5.08, manual={"7", "8"})
    s.wire(j["7"][0], j["7"][1], 139.7, j["7"][1])
    s.power("+3V3", 139.7, j["7"][1], UP)
    s.path(j["8"], (154.94, j["8"][1]), (154.94, j["8"][1] + 2.54))
    gnd(s, 154.94, j["8"][1] + 2.54)
    pin_notes(s, 168.91, j["1"][1], [note[n] for n, _ in design.MB_LEFT])
    j = place(s, "J2", 243.84, 182.88, ref_at=(241.3, 170.18, "left"), val_at=(241.3, 198.12, "left"),
              stub=5.08, manual={"5", "6", "8"})
    for pin, ref, x in (("5", "R13", 220.98), ("6", "R14", 213.36)):   # I2C pull-ups
        y = j[pin][1]
        s.wire(j[pin][0], y, x, y)
        s.label(PARTS["J2"][1][pin], 226.06, y, RIGHT)
        vert(s, ref, x, 167.64, side="left" if ref == "R14" else "right")
        s.power("+3V3", x, 163.83, UP)
        s.wire(x, 171.45, x, y)
    s.path(j["8"], (233.68, j["8"][1]), (233.68, j["8"][1] + 2.54))
    gnd(s, 233.68, j["8"][1] + 2.54)
    pin_notes(s, 246.38, j["1"][1], [note[n] for n, _ in design.MB_RIGHT])
    s.text("Pin names as on the socket: MISO and RX are driven by this board, MOSI and TX by the host.\n"
           "SCK is on a global clock input (GCLKT_3) for SPI-slave logic clocked by SCK.\n"
           "MISO, MOSI, SDA, SCL and TX are on pins with I/O registers; IOR6x pins have none (slow signals).\n"
           "Silkscreen: <mikroBUS name>/<Gowin I/O name>, e.g. SCK/IOR7A.", 137.16, 215.9)


def io_block(s):
    s.box(281.94, 147.32, 405.13, 248.92, "User I/O (3.3 V, Gowin I/O names)")
    for ref, x, table in (("J3", 314.96, design.IO_LEFT), ("J4", 373.38, design.IO_RIGHT)):
        j = place(s, ref, x, 187.96, ref_at=(x - 2.54, 172.72, "left"), val_at=(x - 2.54, 205.74, "left"),
                  stub=5.08, manual={"10"})
        s.path(j["10"], (x - 10.16, j["10"][1]), (x - 10.16, j["10"][1] + 2.54))
        gnd(s, x - 10.16, j["10"][1] + 2.54)
        pin_notes(s, x + 3.81, j["1"][1], [fpga_pin_note(p) for p in table])
    s.text("Pin 1 at the top of each column, GND on pin 10. Silkscreen = Gowin I/O name (the name used in the .cst file).\n"
           "IOT10A (J4 pin 1) is a global clock input (GCLKT_0). GCLKC pins are plain I/O for single-ended signals.\n"
           "IOR6A, IOR6B and IOR6D are MSPI pins: user I/O only when packed with --mspi_as_gpio (note 2).",
           287.02, 220.98)


def build():
    s = Schematic()
    power_block(s)
    fpga_block(s)
    clock_block(s)
    jtag_block(s)
    config_block(s)
    reset_block(s)
    mikrobus_block(s)
    io_block(s)
    s.text("Notes\n"
           "1. Pin map and LCSC part numbers: tools/design.py (single source). FPGA constraints: hw/mikroBUS_gw1nz.cst (tools/gen_cst.py).\n"
           "2. Open-source flow: pack with  gowin_pack -d GW1NZ-1 --sspi_as_gpio --mspi_as_gpio  so that the SSPI pins 6/22/24/27/28\n"
           "   (USER_RST_N, SDA, TX, SCK, RX) and the MSPI pins 14/15/29/30/31 (IOR6B, IOR6D, INT, PWM, IOR6A) are plain I/O.\n"
           "3. IOR6A..IOR6J (pins 14-19, 28-31) have no I/O logic (no IDDR/ODDR/IOB registers): use them for slow signals.\n"
           "4. J1-J6 are plated holes only: headers are not assembled (excluded from BOM / CPL).",
           12.7, 254.0, size=1.5)

    tb = [S("title_block"), [S("title"), design.BOARD["title"]], [S("date"), design.BOARD["date"]],
          [S("rev"), design.BOARD["rev"]],
          [S("comment"), 1, "4-layer 1.6 mm, ENIG. LCSC field = JLCPCB part number."],
          [S("comment"), 2, "Connectors J1-J6: plated holes only, not assembled."],
          [S("comment"), 3, design.licence_notice()[0]],
          [S("comment"), 4, design.licence_notice()[1]]]
    return s, tb


def main():
    s, tb = build()
    # every part in design.PARTS must be placed exactly once
    missing = set(PARTS) - s.refs
    assert not missing, missing
    out = os.path.join(ROOT, "mikroBUS_gw1nz.kicad_sch")
    with open(out, "w") as f:
        f.write(s.render(tb))
    print("written", out, "(%d parts)" % len(s.refs))


if __name__ == "__main__":
    main()
