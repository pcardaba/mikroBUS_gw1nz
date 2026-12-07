"""Design data for the GW1NZ-LV1 mikroBUS add-on board, rev 1 (size L, 4 layers).

Single source of truth used by gen_lib.py, gen_sch.py, gen_pcb.py, gen_cst.py and check_net.py:
  * FPGA pin table (Gowin UG842 v1.6.8E, QN48 column; cross-checked with UG843 Table 3-6)
  * FPGA pin -> net map (pin assignment)
  * connector pin tables and silkscreen labels
  * bill of materials with JLCPCB/LCSC part numbers (checked 2026-11-25: stock, Basic/Extended, MOQ 1)
  * every part's pin -> net table
"""

# ---------------------------------------------------------------------------
# FPGA: GW1NZ-LV1QN48C6/I5.  pin -> full Gowin pin name.  Pin 49 = exposed pad (GND).
FPGA_PINS = {
    1: "VCCIO0", 2: "VSS", 3: "IOT7B/TCK", 4: "IOT7A/TMS", 5: "IOT8A/TDI", 6: "IOT9A/SCLK",
    7: "IOT8B/TDO", 8: "IOT10B/GCLKC_0", 9: "IOR2A", 10: "IOR2B", 11: "IOR3A", 12: "VCC",
    13: "IOR10B", 14: "IOR6B/MO", 15: "IOR6D/MCLK", 16: "IOR6F", 17: "IOR6G", 18: "IOR6H",
    19: "IOR6J/DOUT", 20: "IOR10A", 21: "IOR7B/GCLKC_3", 22: "IOR9A/SI", 23: "IOR8B", 24: "IOR8A/SO",
    25: "VCCIO1", 26: "VSS", 27: "IOR7A/GCLKT_3/SSPI_CS_N", 28: "IOR6I/CLKHOLD_N", 29: "IOR6E/FASTRD_N",
    30: "IOR6C/MCS_N", 31: "IOR6A/MI", 32: "IOR5B/GCLKC_2", 33: "IOR5A/GCLKT_2/RPLL_T_in", 34: "IOR3B",
    35: "IOT17B", 36: "VCCX", 37: "VCC", 38: "IOT17A", 39: "IOT16B", 40: "IOT16A", 41: "IOT15B",
    42: "IOT14B/MODE1", 43: "IOT14A/MODE0", 44: "IOT13A/JTAGSEL_N", 45: "IOT12B/READY", 46: "IOT12A/DONE",
    47: "IOT10A/GCLKT_0", 48: "IOT9B/RECONFIG_N", 49: "EPAD",
}
# MODE2 is internally grounded on QN48, so MODE[2:0] = 000 (AUTO BOOT from internal flash)
# needs MODE1 and MODE0 pulled low (UG290 5.1: internal weak pull-ups; 1k pull-down recommended).


def gowin_io(pin):
    """Short Gowin I/O name used on silkscreen and in the .cst file (e.g. 'IOR7A')."""
    return FPGA_PINS[pin].split("/")[0]


def fpga_bank(pin):
    n = gowin_io(pin)
    return 0 if n.startswith("IOT") else 1


# ---------------------------------------------------------------------------
# Connectors.  Each entry: (pin, net or None, silkscreen label).
# FPGA user pins reach the connectors through nets named after the function (MB_*, IO_*).

# mikroBUS rows (standard socket order, pin 1 at the top).  Label: <mikroBUS name>/<Gowin I/O>.
#
# Pin map rule (rev 1.1): going counter-clockwise around U1 (pin 1 at the top-left corner, U1 not
# rotated) the user pins are taken in the same order as the connector pins they reach, so every
# signal fans out on the top layer without crossing another one:
#   J3 top->bottom, J1 top->bottom, J2 bottom->top, J4 bottom->top  <-  pins 8-11, 13-24, 28-32, 34, 35, 38-41, 47
# Exceptions: SCK stays on pin 27 (IOR7A/GCLKT_3, a global clock input for SPI-slave logic) and the
# oscillator on pin 33 (GCLKT_2 / PLL input); each crosses the others once, on the bottom layer.
# MISO/MOSI/SDA/SCL/TX are on pins with I/O registers; IOR6x pins (no I/O logic) carry slow signals.
MB_LEFT = [  # J1
    ("AN", None), ("RST", 18), ("CS", 19), ("SCK", 27), ("MISO", 20), ("MOSI", 21), ("3V3", "+3V3"), ("GND", "GND")]
MB_RIGHT = [  # J2
    ("PWM", 30), ("INT", 29), ("RX", 28), ("TX", 24), ("SCL", 23), ("SDA", 22), ("5V", None), ("GND", "GND")]

# User I/O columns (upper part of the board), 9 I/O + GND each, pin 1 at the top.
IO_LEFT = [8, 9, 10, 11, 13, 14, 15, 16, 17]     # J3
IO_RIGHT = [47, 41, 40, 39, 38, 35, 34, 32, 31]  # J4

OSC_PIN = 33        # IOR5A / GCLKT_2 / RPLL_T_in: global clock and PLL input
USER_RST_PIN = 6    # IOT9A: user reset push button (active low, debounced)


def mb_net(name):
    return "MB_" + name


def io_net(pin):
    return "IO_" + gowin_io(pin)


def fpga_nets():
    """FPGA pin -> net."""
    n = {1: "+3V3", 25: "+3V3", 36: "+3V3", 12: "+1V2", 37: "+1V2", 2: "GND", 26: "GND", 49: "GND",
         3: "TCK", 4: "TMS", 5: "TDI", 7: "TDO",
         42: "MODE1", 43: "MODE0", 44: "JTAGSEL_N", 45: "READY", 46: "DONE", 48: "RECONFIG_N",
         OSC_PIN: "CLK_24M576", USER_RST_PIN: "USER_RST_N"}
    for name, p in MB_LEFT + MB_RIGHT:
        if isinstance(p, int):
            n[p] = mb_net(name)
    for p in IO_LEFT + IO_RIGHT:
        n[p] = io_net(p)
    assert set(n) == set(FPGA_PINS), sorted(set(FPGA_PINS) - set(n))
    assert len(set(v for v in n.values() if v and v[0] not in "+G")) == sum(1 for v in n.values() if v and v[0] not in "+G")
    return n


def connector_rows():
    """ref -> list of (pin number, net, silkscreen label)."""
    rows = {}
    for ref, table in (("J1", MB_LEFT), ("J2", MB_RIGHT)):
        out = []
        for i, (name, p) in enumerate(table, 1):
            if isinstance(p, int):
                out.append((i, mb_net(name), "%s/%s" % (name, gowin_io(p))))
            else:
                out.append((i, p, name if p else name))
        rows[ref] = out
    for ref, table in (("J3", IO_LEFT), ("J4", IO_RIGHT)):
        rows[ref] = [(i, io_net(p), gowin_io(p)) for i, p in enumerate(table, 1)] + [(10, "GND", "GND")]
    # J5: Gowin USB download cable, 2x5 2.54 mm (UG112 Table 2-1)
    rows["J5"] = [(1, "TCK", "TCK"), (2, "GND", "GND"), (3, "TDI", "TDI"), (4, None, "NC"),
                  (5, "TDO", "TDO"), (6, "+3V3", "VCC"), (7, None, "NC"), (8, None, "NC"),
                  (9, "TMS", "TMS"), (10, "GND", "GND")]
    # J6: JTAG recovery jumper (fit to force the JTAG pins back to JTAG if a design made them GPIO)
    rows["J6"] = [(1, "JTAGSEL_N", "SEL"), (2, "GND", "GND")]
    return rows


# ---------------------------------------------------------------------------
# Part catalogue.  lcsc = JLCPCB part number; basic = JLCPCB Basic part (no feeder fee).
FP_R = "Resistor_SMD:R_0402_1005Metric"
FP_C = "Capacitor_SMD:C_0402_1005Metric"
FP_C0603 = "Capacitor_SMD:C_0603_1608Metric"

CAT = {
    "R22":   dict(sym="Device:R", value="22",    fp=FP_R, lcsc="C25092", mpn="0402WGF220JTCE", basic=True),
    "R330":  dict(sym="Device:R", value="330",   fp=FP_R, lcsc="C25104", mpn="0402WGF3300TCE", basic=True),
    "R1k":   dict(sym="Device:R", value="1k",    fp=FP_R, lcsc="C11702", mpn="0402WGF1001TCE", basic=True),
    "R4k7":  dict(sym="Device:R", value="4.7k",  fp=FP_R, lcsc="C25900", mpn="0402WGF4701TCE", basic=True),
    "R10k":  dict(sym="Device:R", value="10k",   fp=FP_R, lcsc="C25744", mpn="0402WGF1002TCE", basic=True),
    "C100n": dict(sym="Device:C", value="100nF", fp=FP_C, lcsc="C1525",  mpn="CL05B104KO5NNNC", basic=True),
    "C1u":   dict(sym="Device:C", value="1uF",   fp=FP_C, lcsc="C52923", mpn="CL05A105KA5NQNC", basic=True),
    "C10u":  dict(sym="Device:C", value="10uF",  fp=FP_C0603, lcsc="C19702", mpn="CL10A106KP8NNNC", basic=True),
    "LED_R": dict(sym="Device:LED", value="Red",    fp="LED_SMD:LED_0603_1608Metric", lcsc="C2286", mpn="KT-0603R", basic=True),
    "LED_G": dict(sym="Device:LED", value="Green",  fp="LED_SMD:LED_0805_2012Metric", lcsc="C2297", mpn="KT-0805G", basic=True),
    "LED_Y": dict(sym="Device:LED", value="Yellow", fp="LED_SMD:LED_0805_2012Metric", lcsc="C2296", mpn="KT-0805Y", basic=True),
    "NMOS":  dict(sym="Transistor_FET:2N7002", value="2N7002", fp="Package_TO_SOT_SMD:SOT-23", lcsc="C8545", mpn="2N7002", basic=True),
    "SW":    dict(sym="Switch:SW_Push", value="TS-1088-AR02016", fp="Button_Switch_SMD:SW_SPST_TS-1088-xR020",
                  lcsc="C720477", mpn="TS-1088-AR02016", basic=True),
    "FPGA":  dict(sym="mikroBUS_gw1nz:GW1NZ-LV1QN48", value="GW1NZ-LV1QN48C6/I5",
                  fp="Package_DFN_QFN:QFN-48-1EP_6x6mm_P0.4mm_EP4.3x4.3mm", lcsc="C5799569", mpn="GW1NZ-LV1QN48C6/I5", basic=False),
    "LDO":   dict(sym="mikroBUS_gw1nz:TPS7A2012PDBVR", value="TPS7A2012PDBVR", fp="Package_TO_SOT_SMD:SOT-23-5",
                  lcsc="C2864597", mpn="TPS7A2012PDBVR", basic=False),
    "OSC":   dict(sym="Oscillator:ASE-xxxMHz", value="24.576MHz", fp="Oscillator:Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm",
                  lcsc="C5203547", mpn="OT2EL4C4JI-111OLP-24.576M", basic=False),
    # Through-hole pin positions only: not assembled by JLCPCB (excluded from BOM / CPL).
    "HDR8":  dict(sym="Connector_Generic:Conn_01x08", value="mikroBUS", fp="Connector_PinHeader_2.54mm:PinHeader_1x08_P2.54mm_Vertical"),
    "HDR10": dict(sym="Connector_Generic:Conn_01x10", value="IO", fp="Connector_PinHeader_2.54mm:PinHeader_1x10_P2.54mm_Vertical"),
    "HDR2x5": dict(sym="Connector_Generic:Conn_02x05_Odd_Even", value="JTAG_Gowin", fp="Connector_PinHeader_2.54mm:PinHeader_2x05_P2.54mm_Vertical"),
    "HDR2":  dict(sym="Connector_Generic:Conn_01x02", value="JTAGSEL", fp="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"),
}


def two(a, b):
    return {"1": a, "2": b}


def led(anode, cathode):          # Device:LED pin 1 = K, pin 2 = A
    return {"1": cathode, "2": anode}


# ref -> (catalogue key, pin -> net, short description).  None = not connected.
PARTS = {
    # --- power --------------------------------------------------------------------------------
    "U2":  ("LDO", {"1": "+3V3", "2": "GND", "3": "+3V3", "4": None, "5": "+1V2"},
            "1.2 V core LDO, soft-start 750 us typ (VCC ramp 0.6..6 mV/us required)"),
    "C1":  ("C10u", two("+3V3", "GND"), "3.3 V input bulk (mikroBUS 3V3)"),
    "C2":  ("C1u", two("+3V3", "GND"), "LDO input"),
    "C3":  ("C1u", two("+1V2", "GND"), "LDO output (stability, >= 1 uF)"),
    "C4":  ("C10u", two("+1V2", "GND"), "1.2 V bulk near FPGA"),
    "C5":  ("C100n", two("+1V2", "GND"), "VCC pin 12"),
    "C6":  ("C100n", two("+1V2", "GND"), "VCC pin 37"),
    "C7":  ("C100n", two("+3V3", "GND"), "VCCX pin 36"),
    "C8":  ("C100n", two("+3V3", "GND"), "VCCIO0 pin 1"),
    "C9":  ("C100n", two("+3V3", "GND"), "VCCIO1 pin 25"),
    "C10": ("C10u", two("+3V3", "GND"), "3.3 V bulk near FPGA"),
    "R1":  ("R1k", two("+3V3", "LED_PWR_A"), "power LED"),
    "D1":  ("LED_R", led("LED_PWR_A", "GND"), "PWR: 3.3 V present"),
    # --- FPGA + clock ---------------------------------------------------------------------------
    "U1":  ("FPGA", {str(k): v for k, v in fpga_nets().items()},
            "FPGA. JTAGSEL_N: internal pull-up, J6 pulls it low"),
    "X1":  ("OSC", {"1": "+3V3", "2": "GND", "3": "CLK_OSC", "4": "+3V3"},
            "24.576 MHz = 512 x 48 kHz (audio TDM/I2S/PDM clocks), to GCLKT_2/PLL input"),
    "C11": ("C100n", two("+3V3", "GND"), "oscillator VDD"),
    # --- JTAG (as Gowin UG293 Fig 2: J5 wired straight to the FPGA, no series resistors) ----------
    "R2":  ("R4k7", two("TCK", "GND"), "TCK pull-down, required by UG290 7.2.1 (no clock edges when the cable is unplugged)"),
    # --- configuration --------------------------------------------------------------------------
    "R3":  ("R1k", two("MODE0", "GND"), "MODE0 = 0 (AUTO BOOT)"),
    "R4":  ("R1k", two("MODE1", "GND"), "MODE1 = 0 (AUTO BOOT)"),
    "R5":  ("R10k", two("+3V3", "RECONFIG_N"), "RECONFIG_N pull-up"),
    "C12": ("C1u", two("+3V3", "RECONFIG_N"), "RELOAD debounce, to +3V3 so RECONFIG_N follows the rail at power-up"),
    "R6":  ("R1k", two("RECONFIG_N", "RLD_SW"), "RELOAD button series (UG290 Fig 7-1)"),
    "SW2": ("SW", two("RLD_SW", "GND"), "RELOAD: pulses RECONFIG_N, reloads the bitstream from flash"),
    "R7":  ("R4k7", two("+3V3", "DONE"), "DONE pull-up (UG290 Fig 7-1)"),
    "Q1":  ("NMOS", {"1": "DONE", "2": "GND", "3": "LED_DONE_K"}, "DONE LED driver (keeps the LED load off the DONE pin)"),
    "R8":  ("R330", two("+3V3", "LED_DONE_A"), "DONE LED"),
    "D2":  ("LED_G", led("LED_DONE_A", "LED_DONE_K"), "DONE: configured, user mode"),
    "R9":  ("R1k", two("+3V3", "LED_RLD_A"), "RLD LED"),
    "D3":  ("LED_Y", led("LED_RLD_A", "DONE"), "RLD: lit while DONE is low (loading / reload / no valid bitstream)"),
    # --- user reset -----------------------------------------------------------------------------
    "R10": ("R10k", two("+3V3", "USER_RST_N"), "user reset pull-up (debounce: 10k x 100nF = 1 ms)"),
    "C13": ("C100n", two("USER_RST_N", "GND"), "user reset debounce"),
    "R11": ("R1k", two("USER_RST_N", "RST_SW"), "user reset discharge (0.1 ms) / button current limit"),
    "SW1": ("SW", two("RST_SW", "GND"), "RESET: user logic reset, active low"),
    "R12": ("R1k", two("+3V3", "LED_RST_A"), "RST LED"),
    "D4":  ("LED_R", led("LED_RST_A", "RST_SW"), "RST: lit while RESET is pressed"),
    # --- mikroBUS I2C ---------------------------------------------------------------------------
    "R13": ("R4k7", two("+3V3", "MB_SCL"), "I2C SCL pull-up"),
    "R14": ("R4k7", two("+3V3", "MB_SDA"), "I2C SDA pull-up"),
    # --- added after reading Gowin UG293 (GW1NZ schematic manual) -----------------------------------
    "R15": ("R4k7", two("+3V3", "READY"), "READY pull-up (UG293 Fig 4, UG290 Fig 7-1; internal pull-up is only 30..150 uA)"),
    "R16": ("R4k7", two("+3V3", "TMS"), "TMS pull-up (UG293 Fig 2)"),
    "R17": ("R22", two("CLK_OSC", "CLK_24M576"), "oscillator output series resistor, at X1 (UG293 Fig 6)"),
}

# connectors
_rows = connector_rows()
for _ref, _key, _desc in (("J1", "HDR8", "mikroBUS left row (AN..GND)"), ("J2", "HDR8", "mikroBUS right row (PWM..GND)"),
                          ("J3", "HDR10", "user I/O, left column"), ("J4", "HDR10", "user I/O, right column"),
                          ("J5", "HDR2x5", "JTAG, Gowin USB download cable pinout (UG112)"),
                          ("J6", "HDR2", "JTAGSEL_N recovery jumper")):
    PARTS[_ref] = (_key, {str(p): n for p, n, _ in _rows[_ref]}, _desc)

BOARD = dict(
    title="GW1NZ-LV1 FPGA mikroBUS add-on board (size L)",
    rev="1.2",
    date="2026-11-25",
    company="",
    name_silk="GW1NZ FPGA",   # board name: the mikroBUS standard (v2.00, p.12) forbids the word "click" on third-party boards
    # Licence notice of the hardware design (CERN-OHL-P v2 asks for copyright, licence and source location in
    # the sources): printed in the schematic and PCB title blocks.  Software (tools/, fpga/) is Apache-2.0.
    copyright="Copyright 2026 pcardaba",
    licence="CERN-OHL-P-2.0 (see LICENSE-HARDWARE)",
    source="https://github.com/pcardaba/mikroBUS_gw1nz",
)


def licence_notice():
    """Title block lines: copyright + licence, source location."""
    return ("%s. Hardware licence: %s." % (BOARD["copyright"], BOARD["licence"]), "Source: " + BOARD["source"])
