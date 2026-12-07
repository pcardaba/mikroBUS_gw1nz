"""Generate the project symbol library lib/mikroBUS_gw1nz.kicad_sym.

  GW1NZ-LV1QN48   Gowin GW1NZ-LV1 FPGA, QFN-48 (pin names from design.FPGA_PINS, Gowin UG842 v1.6.8E)
  TPS7A2012PDBVR  TI 300 mA low-noise LDO, fixed 1.2 V, SOT-23-5 (1 IN, 2 GND, 3 EN, 4 NC, 5 OUT)

All other symbols come from the KiCad 9 standard libraries.
"""
import os
from sexpr import Sym, dump
import design

S = Sym
FONT = [S("font"), [S("size"), 1.27, 1.27]]


def prop(name, value, x=0.0, y=0.0, hide=False, justify=None):
    eff = [S("effects"), FONT]
    if justify:
        eff.append([S("justify")] + [S(j) for j in justify.split()])
    if hide:
        eff.append([S("hide"), S("yes")])
    return [S("property"), name, value, [S("at"), x, y, 0], eff]


def pin(num, name, etype, x, y, ang, length=2.54, hidden=False):
    p = [S("pin"), S(etype), S("line"), [S("at"), x, y, ang], [S("length"), length]]
    if hidden:
        p.append(S("hide"))
    p += [[S("name"), name, [S("effects"), FONT]], [S("number"), str(num), [S("effects"), FONT]]]
    return p


def rect(x1, y1, x2, y2):
    return [S("rectangle"), [S("start"), x1, y1], [S("end"), x2, y2],
            [S("stroke"), [S("width"), 0.254], [S("type"), S("default")]], [S("fill"), [S("type"), S("background")]]]


def text(s, x, y):
    return [S("text"), s, [S("at"), x, y, 0], [S("effects"), FONT, [S("justify"), S("left")]]]


def symbol(name, props, graphics, pins):
    s = [S("symbol"), name, [S("pin_names"), [S("offset"), 1.016]],
         [S("exclude_from_sim"), S("no")], [S("in_bom"), S("yes")], [S("on_board"), S("yes")]]
    s += props
    s.append([S("symbol"), name + "_0_1"] + graphics)
    s.append([S("symbol"), name + "_1_1"] + pins)
    s.append([S("embedded_fonts"), S("no")])
    return s


# ---------------------------------------------------------------------------
# FPGA symbol layout: left = power / configuration / JTAG, right = user I/O by bank.
FPGA_LEFT = [  # (slot, pin) ; slot 0 = top ; None = gap
    (0, 12), (1, 37), (2, 36), (3, 1), (4, 25),
    (6, 3), (7, 4), (8, 5), (9, 7), (10, 44),
    (12, 48), (13, 45), (14, 46), (15, 43), (16, 42),
    (30, 2), (31, 26), (32, 49),
]
BANK0 = [6, 47, 8, 41, 40, 39, 38, 35]
BANK1 = [9, 10, 11, 34, 33, 32, 31, 14, 30, 15, 29, 16, 17, 18, 28, 19, 27, 21, 24, 23, 22, 20, 13]
W = 25.4          # half body width
TOP = 40.64       # y of slot 0


def _etype(p):
    n = design.FPGA_PINS[p]
    if n in ("VCC", "VCCX", "VCCIO0", "VCCIO1", "VSS", "EPAD"):
        return "power_in"
    return "bidirectional"


def fpga_symbol():
    pins = []
    for slot, p in FPGA_LEFT:
        pins.append(pin(p, design.FPGA_PINS[p], _etype(p), -(W + 2.54), TOP - 2.54 * slot, 0))
    slot = 0
    g = []
    for bank, plist in ((0, BANK0), (1, BANK1)):
        g.append(text("Bank %d (VCCIO%d)" % (bank, bank), -7.62, TOP - 2.54 * slot))
        for p in plist:
            pins.append(pin(p, design.FPGA_PINS[p], "bidirectional", W + 2.54, TOP - 2.54 * slot, 180))
            slot += 1
        slot += 1
    top, bot = TOP + 2.54, TOP - 2.54 * 33
    assert len(FPGA_LEFT) + len(BANK0) + len(BANK1) == 49
    g = [rect(-W, top, W, bot)] + g
    props = [
        prop("Reference", "U", -W, top + 1.27, justify="left bottom"),
        prop("Value", "GW1NZ-LV1QN48C6/I5", -W, bot - 1.27, justify="left top"),
        prop("Footprint", design.CAT["FPGA"]["fp"], 0, 0, hide=True),
        prop("Datasheet", "https://www.gowinsemi.com/en/support/database/ (DS841, UG842, UG843, UG290)", 0, 0, hide=True),
        prop("Description", "Gowin LittleBee GW1NZ-1 FPGA, 1152 LUT4, 1.2 V core, QFN-48 6x6 mm 0.4 mm pitch", 0, 0, hide=True),
        prop("ki_keywords", "FPGA Gowin GW1NZ LittleBee", 0, 0, hide=True),
        prop("ki_fp_filters", "QFN*48*6x6mm*P0.4mm*", 0, 0, hide=True),
    ]
    return symbol("GW1NZ-LV1QN48", props, g, pins)


def ldo_symbol():
    g = [rect(-7.62, 5.08, 7.62, -5.08)]
    pins = [
        pin(1, "IN", "power_in", -10.16, 2.54, 0),
        pin(3, "EN", "input", -10.16, -2.54, 0),
        pin(2, "GND", "power_in", 0, -7.62, 90),
        pin(5, "OUT", "power_out", 10.16, 2.54, 180),
        pin(4, "NC", "no_connect", 10.16, -2.54, 180),
    ]
    props = [
        prop("Reference", "U", -7.62, 6.35, justify="left bottom"),
        prop("Value", "TPS7A2012PDBVR", 0, 6.35, justify="left bottom"),
        prop("Footprint", design.CAT["LDO"]["fp"], 0, 0, hide=True),
        prop("Datasheet", "https://www.ti.com/lit/ds/symlink/tps7a20.pdf", 0, 0, hide=True),
        prop("Description", "300 mA low-noise LDO, fixed 1.2 V, internal soft-start, enable, SOT-23-5", 0, 0, hide=True),
        prop("ki_keywords", "LDO regulator 1.2V", 0, 0, hide=True),
        prop("ki_fp_filters", "SOT?23*", 0, 0, hide=True),
    ]
    return symbol("TPS7A2012PDBVR", props, g, pins)


def library():
    return [S("kicad_symbol_lib"), [S("version"), 20241209], [S("generator"), "mikroBUS_gw1nz_gen"],
            [S("generator_version"), "1.0"], fpga_symbol(), ldo_symbol()]


if __name__ == "__main__":
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    os.makedirs(os.path.join(root, "lib"), exist_ok=True)
    with open(os.path.join(root, "lib", "mikroBUS_gw1nz.kicad_sym"), "w") as f:
        f.write(dump(library()) + "\n")
    print("written lib/mikroBUS_gw1nz.kicad_sym")
