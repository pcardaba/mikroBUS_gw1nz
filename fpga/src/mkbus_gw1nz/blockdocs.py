"""Practical documentation of the hard blocks shown on the cockpit's Blocks page.

One entry per block of blocks.CATALOGUE: what the block does, typical uses, every pin of the
primitive (names as in Yosys' Gowin cell library, checked by the tests), the main settings, what
works with the open-source tools on this board, and links to the exact section of Gowin's
documents.  Facts marked "tested" were checked by building with Yosys / nextpnr / Apicula (OSS CAD
Suite 2026-12-05 and YoWASP with Apicula 0.32); nothing here has been checked on hardware yet
unless said so.

Each entry:
    what      paragraphs: what it does and how, in plain words
    uses      typical uses
    pins      (port, "in"/"out", description); buses written as in the primitive: FBDSEL[5:0]
    settings  (parameter, values, description)
    notes     limits, board specifics, open-source tool support
    links     (label, url)
    pinsets   "iologic" / "serializer": the API adds the board pins that can take the block
    timing    (merged from TIMING) pin row -> (kind, clock, note): how an input may be driven
    rules     (merged from RULES) the wiring rules that avoid the usual mistakes, shown first
"""
from __future__ import annotations

CDN = "https://cdn.gowinsemi.com.cn/%s.pdf"


def _doc(code: str, title: str, page: int | None = None, section: str = "") -> tuple:
    """Link to a Gowin document, opened at the PDF page of the section (page numbers of the
    revision current in 2026-12: UG286-2.1E, UG289-2.3E, UG285-1.5E, UG295-1.4.5E, DS841-2.8E)."""
    label = "%s %s%s" % (code, title, (", " + section) if section else "")
    return label, (CDN % (code + "E")) + ("#page=%d" % page if page else "")


DS841 = "GW1NZ datasheet"
UG286 = "Gowin Clock User Guide"
UG289 = "Gowin Programmable I/O User Guide"
UG285 = "Gowin BSRAM & SSRAM User Guide"
UG295 = "Gowin User Flash User Guide"

_IOLOGIC_NOTE = ("Only on pins with I/O logic: on the GW1NZ-1 the IOL6 / IOR6 pins have none (UG289 chapter 4). "
                 "The build checks this and names the pins you can use.")
_IO_LINK = _doc("UG289", UG289, 47, "4 Input/Output Logic")

DOCS = {
    # -----------------------------------------------------------------------------------------
    "pll": dict(
        what=[
            "The PLL (phase-locked loop) makes new clocks from a reference clock, here the board's 24.576 MHz "
            "oscillator. Inside, a fast oscillator (the VCO, 400 to 800 MHz) is locked to the reference; "
            "dividers then give CLKOUT = CLKIN x FBDIV / IDIV. The VCO runs at CLKOUT x ODIV and must stay in "
            "its range, so the generator chooses ODIV for you. Multiples of 24.576 MHz (49.152, 73.728, "
            "98.304 MHz) are exact; other frequencies are the closest the dividers allow.",
            "Besides CLKOUT the PLL has three more outputs, all locked to the same VCO and therefore in step "
            "with each other: CLKOUTP (same frequency, shifted by 0 to 337.5 degrees in steps of 22.5 degrees, "
            "with an adjustable duty cycle), CLKOUTD (CLKOUT or CLKOUTP divided by an even number from 2 to 128) "
            "and CLKOUTD3 (divided by 3).",
            "LOCK goes high once the outputs are stable. Keep the logic that uses the PLL clocks in reset until "
            "then. Phase, duty and the dividers can also be changed while running (dynamic mode), from "
            "your logic.",
        ],
        uses=[
            "A faster clock for the logic (e.g. 98.304 MHz), or a slower one (CLKOUTD, down to 3.125 MHz / 128).",
            "Clocks related to the audio base frequency 24.576 MHz: they stay exact multiples or fractions.",
            "A shifted copy of a clock (CLKOUTP): sample data in the middle of a bit, or send a clock to an "
            "external chip with a delay that compensates the board traces.",
            "Two or three clocks in a fixed ratio (CLKOUT, CLKOUTD, CLKOUTD3) without logic dividers.",
            "Power saving: hold the PLL in power-down (RESET_P) while it is not needed.",
        ],
        pins=[
            ("CLKIN", "in", "Reference clock. Use the board oscillator (pin CLK, 24.576 MHz): it reaches the PLL through "
                            "a dedicated route."),
            ("CLKFB", "in", "External feedback clock (CLKFB_SEL = \"external\"). Not supported by the open-source tools, "
                            "which always use the internal feedback: leave it at 0."),
            ("RESET", "in", "Restarts the PLL, active high, asynchronous. Needed after the input clock or the dynamic "
                            "dividers change. The outputs and LOCK drop until it locks again."),
            ("RESET_P", "in", "Power-down, active high: the PLL stops and all its outputs are 0 (saves power)."),
            ("IDSEL[5:0]", "in", "Input divider in dynamic mode (DYN_IDIV_SEL = \"true\"): IDIV = 64 - IDSEL. The "
                                 "generated wrapper takes the divider minus 1 (like IDIV_SEL) and inverts it."),
            ("FBDSEL[5:0]", "in", "Feedback divider (the multiplier) in dynamic mode (DYN_FBDIV_SEL = \"true\"): "
                                  "FBDIV = 64 - FBDSEL. The wrapper takes FBDIV minus 1 and inverts it."),
            ("ODSEL[5:0]", "in", "VCO divider in dynamic mode (DYN_ODIV_SEL = \"true\"), coded: 111111 = 2, 111110 = 4, "
                                 "111100 = 8, 111000 = 16, 110000 = 32, 101000 = 48, 100000 = 64, 011000 = 80, "
                                 "010000 = 96, 001000 = 112, 000000 = 128. Keep the VCO in 400..800 MHz."),
            ("PSDA[3:0]", "in", "Phase of CLKOUTP in dynamic mode (DYN_DA_EN = \"true\"): n x 22.5 degrees "
                                "(position of the rising edge)."),
            ("DUTYDA[3:0]", "in", "Duty cycle of CLKOUTP in dynamic mode: position of the falling edge, in 16ths of a "
                                  "period. Duty = ((DUTYDA - PSDA) mod 16) / 16; 0, 1/16 and 15/16 are not allowed."),
            ("FDLY[3:0]", "in", "Fine delay of CLKOUTP in dynamic mode, about 0.125 ns per step."),
            ("CLKOUT", "out", "Main output: CLKIN x FBDIV / IDIV (3.125 to 400 MHz)."),
            ("LOCK", "out", "1 when the PLL is locked. It can glitch while locking: Gowin advises watching it for 2 ms "
                            "before trusting it."),
            ("CLKOUTP", "out", "CLKOUT shifted in phase (PSDA_SEL), with its own duty cycle (DUTYDA_SEL)."),
            ("CLKOUTD", "out", "CLKOUT or CLKOUTP (CLKOUTD_SRC) divided by DYN_SDIV_SEL (even, 2 to 128)."),
            ("CLKOUTD3", "out", "CLKOUT or CLKOUTP (CLKOUTD3_SRC) divided by 3."),
        ],
        settings=[
            ("FCLKIN", "\"3\" .. \"400\" (MHz)", "Frequency of CLKIN; used to set up the loop filter."),
            ("IDIV_SEL, FBDIV_SEL", "0 .. 63", "Static dividers minus 1: IDIV = IDIV_SEL + 1, FBDIV = FBDIV_SEL + 1."),
            ("ODIV_SEL", "2, 4, 8, 16, 32, 48, 64, 80, 96, 112, 128", "VCO divider: VCO = CLKOUT x ODIV_SEL (400..800 MHz)."),
            ("PSDA_SEL", "\"0000\" .. \"1111\"", "Static phase of CLKOUTP, n x 22.5 degrees."),
            ("DUTYDA_SEL", "\"0010\" .. \"1110\"", "Static duty cycle of CLKOUTP in 16ths (\"1000\" = 50 %)."),
            ("DYN_SDIV_SEL", "2 .. 128, even", "Divider of CLKOUTD."),
            ("CLKOUTD_SRC, CLKOUTD3_SRC", "\"CLKOUT\", \"CLKOUTP\"", "Which clock CLKOUTD / CLKOUTD3 divide."),
            ("DYN_IDIV_SEL, DYN_FBDIV_SEL, DYN_ODIV_SEL", "\"false\", \"true\"", "Take the dividers from IDSEL / FBDSEL / "
                                                                              "ODSEL instead of the parameters."),
            ("DYN_DA_EN", "\"false\", \"true\"", "Take phase and duty from PSDA / DUTYDA (and FDLY) instead of the parameters."),
            ("CLKOUT_BYPASS, CLKOUTP_BYPASS, CLKOUTD_BYPASS", "\"false\", \"true\"", "Pass CLKIN straight to that output (no PLL)."),
            ("CLKOUT_DLY_STEP, CLKOUTP_DLY_STEP", "0, 1, 2 (4)", "Fine trim of the outputs in 50 ps steps, dynamic mode only."),
            ("CLKFB_SEL", "\"internal\", \"external\"", "Feedback source; the open-source tools support internal only."),
            ("DEVICE", "\"GW1NZ-1\"", "The FPGA."),
        ],
        notes=[
            "Limits of this FPGA (GW1NZ-LV1, speed C6/I5, DS841 table 3-20): input and phase detector 3 to 400 MHz, "
            "VCO 400 to 800 MHz, CLKOUT 3.125 to 400 MHz. The logic itself rarely runs faster than about 100 to 200 MHz: "
            "check the timing on the Build page.",
            "Open-source tools (tested by building): every pin and setting above is placed, routed and written to "
            "the bitstream, except external feedback (CLKFB). The GW1NZ-1 PLL is listed as \"untested\" by the "
            "Apicula project, and the phase / duty / dynamic options have not been checked on this board yet.",
            "The PLL has no simulation model in the open-source library: the generated wrapper contains an ideal one "
            "(frequency, phase, duty, dividers, reset, power-down, lock after 100 input clocks). With Gowin EDA set up, "
            "the Simulate page can use Gowin's simulation library instead, where the bare rPLL has a model (it locks "
            "after about 200 us).",
        ],
        links=[_doc("UG286", UG286, 52, "5.1 rPLL (ports, parameters, dynamic tables)"),
               _doc("DS841", DS841, 58, "3.4.6 PLL limits"),
               _doc("DS841", DS841, 42, "2.10 Clocks")],
    ),
    # -----------------------------------------------------------------------------------------
    "osc": dict(
        what=[
            "An oscillator inside the FPGA: a clock that needs no pin. It runs at about 250 MHz and is divided by "
            "FREQ_DIV (an even number from 2 to 128), giving 125 MHz down to 1.95 MHz.",
            "It is an RC oscillator: accurate to +-5 % only, and it drifts with temperature and supply. Use the "
            "24.576 MHz crystal oscillator (pin CLK) whenever the frequency matters (UART baud rates, audio, "
            "timing measurements).",
        ],
        uses=[
            "A clock for LEDs, timers, debouncing, where +-5 % is fine.",
            "A second, independent clock: a watchdog that still runs if the main clock stops.",
            "Low power: stop it with OSCEN when idle.",
        ],
        pins=[
            ("OSCEN", "in", "1: running, 0: stopped. On the GW1NZ-1 a change takes effect after more than 1.2 us."),
            ("OSCOUT", "out", "The clock: 250 MHz / FREQ_DIV, +-5 %."),
        ],
        settings=[("FREQ_DIV", "2 .. 128, even", "Divider of the ~250 MHz oscillator.")],
        notes=["One per chip. OSCZ has no simulation model in the open-source library: the generated wrapper contains "
               "an ideal clock (Gowin's simulation library has one: Simulate page)."],
        links=[_doc("UG286", UG286, 152, "6.1.2 OSCZ"), _doc("DS841", DS841, 44, "2.14 On-chip Oscillator")],
    ),
    # -----------------------------------------------------------------------------------------
    "flash": dict(
        what=[
            "64 kbit of non-volatile memory (NOR flash) for your own data, kept without power: 32 rows of 64 words "
            "of 32 bits. It is a separate area from the configuration flash that holds the bitstream.",
            "Reading is like a slow ROM (25 ns access). Writing works like any flash: a bit can only be changed "
            "by erasing a whole page (2048 bytes, up to 120 ms) and then programming words (up to 16 us each). "
            "The pins below are driven by your logic as a sequence with minimum times between steps (UG295 "
            "3.2, timing table 3-9), usually with a small state machine.",
        ],
        uses=["Settings or calibration values kept across power cycles.", "A small log, a serial number, a counter of "
              "power-ups (mind the 10 000 erase cycles)."],
        pins=[
            ("XADR[4:0]", "in", "Row address (32 rows)."),
            ("YADR[5:0]", "in", "Column address: the 32-bit word in the row (64 words)."),
            ("XE", "in", "Row address enable (1 = row selected)."),
            ("YE", "in", "Column address enable (1 = column selected; 0 during a page erase)."),
            ("SE", "in", "Sense amplifier enable: pulse high to read the word at XADR / YADR."),
            ("ERASE", "in", "Erase, active high (with XE = 1, YE = 0, NVSTR = 1)."),
            ("PROG", "in", "Program (write) a word, active high (with XE = YE = 1, NVSTR = 1)."),
            ("NVSTR", "in", "Non-volatile store: high during erase and program, in the documented order."),
            ("DIN[31:0]", "in", "Data to program."),
            ("DOUT[31:0]", "out", "Data read."),
        ],
        settings=[],
        notes=[
            "Modes (UG295 table 3-8): read XE=1 YE=1 SE=1 PROG=0 ERASE=0 NVSTR=0; program XE=1 YE=1 SE=0 PROG=1 "
            "NVSTR=1; page erase XE=1 YE=0 SE=0 ERASE=1 NVSTR=1. Respect the set-up / hold times of table 3-9.",
            "Writing a bitstream to the configuration flash (Program > Write flash) very likely erases the user flash "
            "too (openFPGALoader erases the whole embedded flash first); loading into SRAM does not touch it.",
            "Open-source tools: the block builds (tested); not yet checked on hardware.",
        ],
        links=[_doc("UG295", UG295, 16, "3.2 FLASH64KZ (ports, modes, timing)"), _doc("DS841", DS841, 39, "2.7 User Flash")],
    ),
    # -----------------------------------------------------------------------------------------
    "memory": dict(
        what=[
            "Block RAM: 4 blocks of 18 kbit (72 kbit), each usable as single-port, simple dual-port or true "
            "dual-port memory, from 16k x 1 to 512 x 36 bits. LUT RAM: logic cells used as small 16 x 4 memories "
            "(about 72 of them), with an asynchronous read.",
            "You do not instantiate them: the Memory page writes plain Verilog that Yosys maps onto these blocks "
            "(cascading them for large memories) and tells you what it costs.",
        ],
        uses=["Buffers and FIFOs between clock domains or for audio samples.", "Look-up tables, messages, waveforms (ROM)."],
        pins=[], settings=[],
        notes=["Configure memories on the Memory page."],
        links=[_doc("UG285", UG285, 9, "BSRAM modes and ports"), _doc("DS841", DS841, 33, "2.6 Block SRAM")],
    ),
    # -----------------------------------------------------------------------------------------
    "ODDR": dict(
        what=["A double data rate output register next to the pin: it sends D0 on the rising edge of CLK and D1 on "
              "the falling edge, so one pin carries two bits per clock. Q1 drives the output enable of a "
              "tri-state buffer when the pin is bidirectional. ODDRC adds an asynchronous CLEAR input."],
        uses=["Send a clock out of the FPGA cleanly: D0 = 1, D1 = 0 gives a copy of CLK aligned with the data.",
              "Fast source-synchronous outputs (DDR data buses, I2S / TDM at high rates)."],
        pins=[("D0", "in", "Bit sent on the rising edge of CLK."), ("D1", "in", "Bit sent on the falling edge of CLK."),
              ("TX", "in", "Output enable (tri-state control) data, sent to Q1. 0 when the pin is a plain output."),
              ("CLK", "in", "Clock."), ("Q0", "out", "To the pin (output buffer, possibly through an IODELAY)."),
              ("Q1", "out", "To the OEN of the IOBUF / TBUF driven by Q0, or unconnected.")],
        settings=[("INIT", "0, 1", "Initial value of the output."),
                  ("TXCLK_POL", "0, 1", "Q1 changes on the rising (0) or falling (1) edge.")],
        notes=[_IOLOGIC_NOTE], pinsets="iologic",
        links=[_doc("UG289", UG289, 79, "4.3.1 ODDR"), _IO_LINK],
    ),
    "IDDR": dict(
        what=["A double data rate input register next to the pin: it samples D on both edges of CLK and gives both "
              "bits to the logic at the same time, on Q0 and Q1. IDDRC adds an asynchronous CLEAR input."],
        uses=["Fast source-synchronous inputs (DDR data, fast serial data with a clock)."],
        pins=[("D", "in", "From the pin (input buffer, or the DO output of an IODELAY)."), ("CLK", "in", "Clock."),
              ("Q0", "out", "Bit sampled on one edge (see the timing diagram, UG289 figure 4-4)."),
              ("Q1", "out", "Bit sampled on the other edge.")],
        settings=[("Q0_INIT, Q1_INIT", "1'b0", "Initial values of the outputs.")],
        notes=[_IOLOGIC_NOTE], pinsets="iologic",
        links=[_doc("UG289", UG289, 48, "4.2.1 IDDR"), _IO_LINK],
    ),
    "OSER4": dict(
        what=["Serializer: sends 4 bits per PCLK cycle on one pin, D0 first, using a fast clock FCLK = 2 x PCLK "
              "(both edges of FCLK are used). PCLK must come from FCLK through a CLKDIV (DIV_MODE 2) so both are in "
              "phase. TX0 / TX1 are the matching tri-state controls, sent on Q1."],
        uses=["Output bit rates above what the logic can reach: 4 bits per cycle of the logic clock.",
              "Generating precise patterns (PWM edges, serial protocols) at 4x the logic clock."],
        pins=[("D0, D1, D2, D3", "in", "Parallel data, sent in the order D0, D1, D2, D3."),
              ("TX0, TX1", "in", "Tri-state control data (0 for a plain output)."),
              ("FCLK", "in", "Fast clock (bit rate / 2)."), ("PCLK", "in", "Slow clock = FCLK / 2, from a CLKDIV."),
              ("RESET", "in", "Asynchronous reset, active high."), ("Q0", "out", "Serial data, to the pin."),
              ("Q1", "out", "To the OEN of the IOBUF / TBUF, or unconnected.")],
        settings=[("GSREN, LSREN", "\"false\"/\"true\"", "Global / local (RESET pin) reset enable."),
                  ("TXCLK_POL", "0, 1", "Edge of the tri-state output."),
                  ("HWL", "\"false\", \"true\"", "Timing of the internal data update (see UG289 table 4-30).")],
        notes=[_IOLOGIC_NOTE, "Serializers are also not possible on IOT10A / IOT10B with nextpnr (the PCLK route "
               "fails, tested)."], pinsets="serializer",
        links=[_doc("UG289", UG289, 85, "4.3.3 OSER4"), _doc("UG286", UG286, 137, "5.7 CLKDIV"), _IO_LINK],
    ),
    "OSER8": dict(
        what=["Serializer: 8 bits per PCLK cycle on one pin, D0 first; FCLK = 4 x PCLK (both edges used), PCLK from "
              "a CLKDIV with DIV_MODE 4."],
        uses=["Fast serial outputs, 8 bits per logic clock."],
        pins=[("D0 .. D7", "in", "Parallel data, D0 sent first."), ("TX0 .. TX3", "in", "Tri-state control data."),
              ("FCLK", "in", "Fast clock (bit rate / 2)."), ("PCLK", "in", "Slow clock = FCLK / 4, from a CLKDIV."),
              ("RESET", "in", "Asynchronous reset, active high."), ("Q0", "out", "Serial data, to the pin."),
              ("Q1", "out", "To the OEN of the IOBUF / TBUF, or unconnected.")],
        settings=[("GSREN, LSREN, TXCLK_POL, HWL", "", "As for OSER4.")],
        notes=[_IOLOGIC_NOTE, "Not on IOT10A / IOT10B with nextpnr (tested)."], pinsets="serializer",
        links=[_doc("UG289", UG289, 88, "4.3.4 OSER8"), _doc("UG286", UG286, 137, "5.7 CLKDIV"), _IO_LINK],
    ),
    "OSER10": dict(
        what=["Serializer: 10 bits per PCLK cycle on one pin, D0 first; FCLK = 5 x PCLK, PCLK from a CLKDIV with "
              "DIV_MODE 5. No tri-state control. (OVIDEO, 7 bits with DIV_MODE 3.5, also exists.)"],
        uses=["10-bit links such as TMDS-style (DVI) encodings, at modest rates on this chip."],
        pins=[("D0 .. D9", "in", "Parallel data, D0 sent first."), ("FCLK", "in", "Fast clock (bit rate / 2)."),
              ("PCLK", "in", "Slow clock = FCLK / 5, from a CLKDIV."), ("RESET", "in", "Asynchronous reset, active high."),
              ("Q", "out", "Serial data, to the pin.")],
        settings=[("GSREN, LSREN", "\"false\"/\"true\"", "Global / local reset enable.")],
        notes=[_IOLOGIC_NOTE, "Not on IOT10A / IOT10B with nextpnr (tested)."], pinsets="serializer",
        links=[_doc("UG289", UG289, 92, "4.3.5 OSER10"), _doc("UG286", UG286, 137, "5.7 CLKDIV"), _IO_LINK],
    ),
    "IDES4": dict(
        what=["Deserializer: samples one pin on both edges of FCLK and delivers 4 bits per PCLK cycle "
              "(FCLK = 2 x PCLK, PCLK from a CLKDIV). A pulse on CALIB shifts the word boundary by one bit, to "
              "align the words with the sender (word alignment, 'bit slip')."],
        uses=["Fast serial inputs read 4 bits per logic clock."],
        pins=[("D", "in", "From the pin (input buffer or IODELAY DO)."), ("FCLK", "in", "Fast clock (bit rate / 2)."),
              ("PCLK", "in", "Slow clock = FCLK / 2, from a CLKDIV."),
              ("CALIB", "in", "Pulse (at least one PCLK long) to shift the word alignment by one bit."),
              ("RESET", "in", "Asynchronous reset, active high."), ("Q0, Q1, Q2, Q3", "out", "Parallel data.")],
        settings=[("GSREN, LSREN", "\"false\"/\"true\"", "Global / local reset enable.")],
        notes=[_IOLOGIC_NOTE], pinsets="iologic",
        links=[_doc("UG289", UG289, 53, "4.2.3 IDES4"), _doc("UG286", UG286, 137, "5.7 CLKDIV"), _IO_LINK],
    ),
    "IDES8": dict(
        what=["Deserializer: 8 bits per PCLK cycle (FCLK = 4 x PCLK, CLKDIV DIV_MODE 4); CALIB shifts the word "
              "alignment by one bit."],
        uses=["Fast serial inputs read 8 bits per logic clock."],
        pins=[("D", "in", "From the pin."), ("FCLK", "in", "Fast clock (bit rate / 2)."),
              ("PCLK", "in", "Slow clock = FCLK / 4, from a CLKDIV."), ("CALIB", "in", "Shift the word alignment."),
              ("RESET", "in", "Asynchronous reset, active high."), ("Q0 .. Q7", "out", "Parallel data.")],
        settings=[("GSREN, LSREN", "\"false\"/\"true\"", "Global / local reset enable.")],
        notes=[_IOLOGIC_NOTE], pinsets="iologic",
        links=[_doc("UG289", UG289, 56, "4.2.4 IDES8"), _IO_LINK],
    ),
    "IDES10": dict(
        what=["Deserializer: 10 bits per PCLK cycle (FCLK = 5 x PCLK, CLKDIV DIV_MODE 5); CALIB shifts the word "
              "alignment. (IVIDEO, 7 bits, also exists.)"],
        uses=["10-bit serial inputs."],
        pins=[("D", "in", "From the pin."), ("FCLK", "in", "Fast clock (bit rate / 2)."),
              ("PCLK", "in", "Slow clock = FCLK / 5, from a CLKDIV."), ("CALIB", "in", "Shift the word alignment."),
              ("RESET", "in", "Asynchronous reset, active high."), ("Q0 .. Q9", "out", "Parallel data.")],
        settings=[("GSREN, LSREN", "\"false\"/\"true\"", "Global / local reset enable.")],
        notes=[_IOLOGIC_NOTE], pinsets="iologic",
        links=[_doc("UG289", UG289, 59, "4.2.5 IDES10"), _IO_LINK],
    ),
    "IODELAY": dict(
        what=["A programmable delay on a pin, 128 steps of about 30 ps (0 to ~3.8 ns), on the input or on the "
              "output (not both). The delay is fixed (C_STATIC_DLY) or moved step by step from the logic."],
        uses=["Align incoming data with its clock (centre the sampling point).",
              "Compensate small skews between pins of a bus."],
        pins=[("DI", "in", "Signal to delay: from the input buffer, or from the logic / ODDR / OSER for an output."),
              ("SDTAP", "in", "0: load the static delay C_STATIC_DLY; 1: keep the value set dynamically."),
              ("SETN", "in", "Direction of the dynamic adjustment: 0 more delay, 1 less."),
              ("VALUE", "in", "Each falling edge moves the delay by one step (dynamic mode)."),
              ("DO", "out", "Delayed signal."), ("DF", "out", "Flag: the dynamic adjustment went below 0 or above 127.")],
        settings=[("C_STATIC_DLY", "0 .. 127", "Static delay in steps of about 30 ps.")],
        notes=[_IOLOGIC_NOTE], pinsets="iologic",
        links=[_doc("UG289", UG289, 115, "4.4.1 IODELAY"), _IO_LINK],
    ),
    "CLKDIV": dict(
        what=["Divides a fast clock by 2, 3.5, 4 or 5, with the output in phase with the input. It is the partner "
              "of the serializers / deserializers: it makes their PCLK from FCLK."],
        uses=["PCLK for OSER4 / IDES4 (2), OSER8 / IDES8 (4), OSER10 / IDES10 (5), OVIDEO / IVIDEO (3.5).",
              "A divided global clock with low skew."],
        pins=[("HCLKIN", "in", "Clock to divide (e.g. a PLL output or the CLK pin)."),
              ("RESETN", "in", "Asynchronous reset, active low."),
              ("CALIB", "in", "Shifts the output phase (used with the deserializers' CALIB, UG286 5.7)."),
              ("CLKOUT", "out", "Divided clock.")],
        settings=[("DIV_MODE", "\"2\", \"3.5\", \"4\", \"5\"", "Divider. \"8\" exists on other Gowin chips, not on the "
                   "GW1NZ-1 (the bitstream step fails, tested)."),
                  ("GSREN", "\"false\", \"true\"", "Global reset enable.")],
        notes=["Builds with the open-source tools for 2, 3.5, 4 and 5 (tested)."],
        links=[_doc("UG286", UG286, 137, "5.7 CLKDIV")],
    ),
    "DCS": dict(
        what=["A clock multiplexer on the global clock network: selects one of four clocks, and can switch "
              "between them without glitches (no runt pulses on the output)."],
        uses=["Switch the design between a fast and a slow clock (e.g. PLL clock / oscillator for low power).",
              "Select a clock source at run time."],
        pins=[("CLK0, CLK1, CLK2, CLK3", "in", "The clocks to choose from."),
              ("CLKSEL[3:0]", "in", "Selects the clock: one bit per input, active high (bit 0 = CLK0 ... bit 3 = "
                                    "CLK3, UG286 3.2). Keep exactly one bit set."),
              ("SELFORCE", "in", "0: glitchless switching; 1: plain multiplexer (may glitch)."),
              ("CLKOUT", "out", "Selected clock, on the global network.")],
        settings=[("DCS_MODE", "\"RISING\", \"FALLING\", \"CLK0\"..\"CLK3\", \"GND\", \"VCC\", \"CLKn_GND\", \"CLKn_VCC\"",
                   "RISING / FALLING: glitchless switching on that edge; CLKn: fixed selection; GND / VCC: output held; "
                   "CLKn_GND / CLKn_VCC: CLKn or held low / high.")],
        notes=["Builds with the open-source tools (tested); switching behaviour not checked on hardware."],
        links=[_doc("UG286", UG286, 33, "3.2 DCS")],
    ),
    "DQCE": dict(
        what=["Turns a global clock on and off without glitches: when CE is 0 everything clocked by the output "
              "stops (no toggling: lower power)."],
        uses=["Freeze part of the design to save power.", "Single-step or pause a block for debugging."],
        pins=[("CLKIN", "in", "Clock (needs at least one falling edge to change state)."),
              ("CE", "in", "Clock enable, active high."), ("CLKOUT", "out", "Gated clock.")],
        settings=[],
        notes=["Builds with the open-source tools (tested)."],
        links=[_doc("UG286", UG286, 30, "3.1 DQCE")],
    ),
    "DHCEN": dict(
        what=["Turns a high-speed I/O clock (HCLK: the FCLK of serializers, the input of a CLKDIV) on and off. "
              "Note the polarity: the clock runs when CE is 0."],
        uses=["Stop the serializer clocks while the link is idle."],
        pins=[("CLKIN", "in", "Clock."), ("CE", "in", "Clock enable, active LOW (0 = running)."),
              ("CLKOUT", "out", "Gated clock, to FCLK of the I/O logic or HCLKIN of a CLKDIV.")],
        settings=[],
        notes=["Builds with the open-source tools (tested)."],
        links=[_doc("UG286", UG286, 39, "4.1 DHCEN")],
    ),
}


# ---------------------------------------------------------------------------------------------
# Timing of the pins: how each input may be driven relative to the block's clocks.  Sources are
# named in the notes: a Gowin document (UG286 / UG289 / UG295 text or timing diagram) or, when Gowin
# publishes nothing, "advice" (safe practice, not a documented requirement).
#   clock   a clock input: connect a clock net (pin CLK, PLL, oscillator, CLKDIV, DCS ...)
#   sync    synchronous: sampled on an edge of the named clock: drive it from flip-flops on that clock
#   async   asynchronous: may change at any time, from any clock domain or a pin
#   strobe  edge-sensitive control: each edge acts, so it must be a clean pulse from a flip-flop
#           (a glitch counts as an edge); no clock relation
#   quasi   a setting: change it rarely, then restart the block (reset) or accept a disturbance
#   pad     connected to the pin (through the I/O buffer)
TIMING_KINDS = {"clock": "clock", "sync": "synchronous", "async": "asynchronous OK", "strobe": "clean pulse",
                "quasi": "setting", "pad": "pin"}

_PLL_DYN = ("No clock relation is documented: change the value from one register (all bits at once), "
            "then pulse RESET and wait for LOCK; until then the outputs are not valid (advice).")
TIMING = {
    "pll": {
        "CLKIN": ("clock", "", "The reference clock. Must be stable before the PLL is released from reset "
                               "(UG286 5.1: reset the PLL after the input clock has settled)."),
        "CLKFB": ("clock", "", "External feedback clock; not supported by the open-source tools: tie to 0."),
        "RESET": ("async", "", "Asynchronous, active high (UG286 table 5-2): any time, from any logic or pin. "
                               "The outputs stop and LOCK drops; after release the PLL locks again."),
        "RESET_P": ("async", "", "Asynchronous level (power-down): any time. Outputs are 0 while high."),
        "IDSEL[5:0]": ("quasi", "", _PLL_DYN),
        "FBDSEL[5:0]": ("quasi", "", _PLL_DYN),
        "ODSEL[5:0]": ("quasi", "", _PLL_DYN),
        "PSDA[3:0]": ("quasi", "", "No clock relation is documented: change PSDA / DUTYDA / FDLY together from one "
                                   "register; expect CLKOUTP to be irregular for a few periods around a change, so keep "
                                   "logic clocked by CLKOUTP in a state that tolerates it (advice)."),
        "DUTYDA[3:0]": ("quasi", "", "As PSDA: change together with it, from one register (advice)."),
        "FDLY[3:0]": ("quasi", "", "As PSDA (advice)."),
        "CLKOUT": ("clock", "", "A clock: use it only once LOCK is high."),
        "LOCK": ("async", "", "Not synchronous to any clock and may glitch while locking (UG286 note: watch it "
                              "for 2 ms). Before using it in logic, pass it through a two-flip-flop synchronizer "
                              "on the clock that reads it (advice)."),
        "CLKOUTP": ("clock", "", "A clock, in step with CLKOUT."),
        "CLKOUTD": ("clock", "", "A clock, in step with its source."),
        "CLKOUTD3": ("clock", "", "A clock, in step with its source."),
    },
    "osc": {
        "OSCEN": ("async", "", "A level from any logic or pin; it takes effect more than 1.2 us later on the GW1NZ-1 "
                               "(UG286 6.1.2). Do not drive it from logic clocked by OSCOUT itself, or the oscillator "
                               "can never be restarted."),
        "OSCOUT": ("clock", "", "A clock, unrelated to every other clock of the board (+-5 %): signals crossing "
                                "between it and the CLK domain need synchronizers."),
    },
    "flash": {
        "XADR[4:0]": ("async", "", "No clock: the flash is asynchronous. The address must be stable 20 ns before "
                                   "(Tads) and after (Tadh) the control pulses, and during a read for 25 ns after SE "
                                   "rises (UG295 table 3-9)."),
        "YADR[5:0]": ("async", "", "As XADR."),
        "XE": ("async", "", "Level, part of the mode (UG295 table 3-8); set it with the address."),
        "YE": ("async", "", "Level, part of the mode; set it with the address."),
        "SE": ("strobe", "", "Read strobe: high at least 5 ns (Tpws), low at least 2 ns (Tnws); data is valid 25 ns "
                             "after the rising edge (Tacc) and kept until the next read (UG295 table 3-9)."),
        "ERASE": ("async", "", "Level held for the whole erase (100..120 ms); the order and minimum times between ERASE, "
                               "NVSTR and the end are in UG295 figure 3-9 (Tnvs 5 us, Tnvh 5 us, Trcv 10 us)."),
        "PROG": ("async", "", "Level held for the word program time (8..16 us, Tprog), inside NVSTR: order and times in "
                              "UG295 figure 3-8 (Tnvs 5 us, Tpgs 10 us, Tpgh 20 ns, Tnvh 5 us, Trcv 10 us)."),
        "NVSTR": ("async", "", "Level that frames erase and program, with the minimum times above."),
        "DIN[31:0]": ("async", "", "Stable 20 ns before and after the PROG pulse (Tads / Tadh)."),
        "DOUT[31:0]": ("async", "", "Valid 25 ns after SE rises; register it on your clock after that."),
    },
    "ODDR": {
        "D0": ("sync", "CLK", "Sampled on the rising edge of CLK, sent while CLK is high (UG289 figure 4-16): drive it "
                              "from flip-flops clocked by CLK."),
        "D1": ("sync", "CLK", "Sampled on the rising edge of CLK, sent while CLK is low."),
        "TX": ("sync", "CLK", "Sampled on the rising edge of CLK, like the data."),
        "CLK": ("clock", "", "The clock; the data logic must run on the same clock."),
        "Q0": ("pad", "", "Straight to the output buffer: no logic in between."),
        "Q1": ("pad", "", "Only to the OEN of the same pin's tri-state buffer, or unconnected."),
    },
    "IDDR": {
        "D": ("pad", "", "From the input buffer (or IODELAY DO): the external data must meet set-up / hold at the pin "
                         "relative to CLK."),
        "CLK": ("clock", "", "The sampling clock."),
        "Q0": ("sync", "CLK", "Both bits come out together on the CLK domain (UG289 4.2.1)."),
        "Q1": ("sync", "CLK", "As Q0."),
    },
}
_SER = {
    "FCLK": ("clock", "", "The fast clock. FCLK and PCLK must come from the same source, PCLK from a CLKDIV fed by FCLK "
                          "(UG289), so their edges are aligned."),
    "PCLK": ("clock", "", "The slow clock, from a CLKDIV on FCLK. The parallel data runs on this clock."),
    "RESET": ("async", "", "Asynchronous, active high (UG289): assert any time. Release it with a flip-flop on PCLK, "
                           "and reset the CLKDIV at the same time, so serializers that must stay in step restart "
                           "on the same word (advice)."),
}
for _blk, _data, _tx in (("OSER4", "D0, D1, D2, D3", "TX0, TX1"), ("OSER8", "D0 .. D7", "TX0 .. TX3"), ("OSER10", "D0 .. D9", None)):
    TIMING[_blk] = dict(_SER)
    TIMING[_blk][_data] = ("sync", "PCLK", "Parallel word, registered on the rising edge of PCLK: drive it from "
                                           "flip-flops clocked by PCLK (not by FCLK).")
    if _tx:
        TIMING[_blk][_tx] = ("sync", "PCLK", "Registered on PCLK, like the data.")
    TIMING[_blk]["Q0" if _tx else "Q"] = ("pad", "", "Straight to the output buffer.")
    if _tx:
        TIMING[_blk]["Q1"] = ("pad", "", "Only to the OEN of the same pin's tri-state buffer, or unconnected.")
for _blk, _q in (("IDES4", "Q0, Q1, Q2, Q3"), ("IDES8", "Q0 .. Q7"), ("IDES10", "Q0 .. Q9")):
    TIMING[_blk] = dict(_SER)
    TIMING[_blk]["D"] = ("pad", "", "From the input buffer (or IODELAY DO).")
    TIMING[_blk]["CALIB"] = ("sync", "PCLK", "A pulse at least one PCLK period long, changing on PCLK rising edges "
                                             "(UG289 figure 4-7): drive it from a flip-flop on PCLK. One pulse = one bit "
                                             "of shift; the new alignment shows about 3 PCLK later, so wait before the "
                                             "next pulse.")
    TIMING[_blk][_q] = ("sync", "PCLK", "The parallel word, on the PCLK domain.")
TIMING.update({
    "IODELAY": {
        "DI": ("pad", "", "The signal to delay: from the input buffer, or from the logic / ODDR / OSER for an output."),
        "SDTAP": ("quasi", "", "A level: 0 = static delay (C_STATIC_DLY), 1 = keep the dynamic value. Tie it for the whole "
                               "run, or switch rarely (advice)."),
        "SETN": ("quasi", "", "Direction of the next step: set it before the VALUE pulse and keep it until after it "
                              "(advice; UG289 gives no times)."),
        "VALUE": ("strobe", "", "Each falling edge moves the delay one step (UG289 table 4-49): a clean pulse from a "
                                "flip-flop; a glitch would count as a step. No clock relation."),
        "DO": ("pad", "", "The delayed signal (to the output buffer, or the IDDR / IDES / your logic)."),
        "DF": ("async", "", "Flag; synchronize it before using it in logic (advice)."),
    },
    "CLKDIV": {
        "HCLKIN": ("clock", "", "The fast clock to divide."),
        "RESETN": ("async", "", "Asynchronous, active low (UG286 table 5-34). Reset it together with the serializers it "
                                "clocks, and release both on the same clock (advice)."),
        "CALIB": ("strobe", "", "A pulse shifts the output phase (UG286 5.7: by 180 / 102.8 / 90 / 72 degrees "
                                "depending on DIV_MODE); a clean pulse from a flip-flop. Tie to 0 if unused."),
        "CLKOUT": ("clock", "", "The divided clock, in phase with HCLKIN."),
    },
    "DCS": {
        "CLK0, CLK1, CLK2, CLK3": ("clock", "", "Clocks. In the glitchless modes the clock being left AND the clock "
                                                "being selected must both be running, or the switch never completes "
                                                "(UG286 figures 3-5 / 3-6: it waits for an edge of each)."),
        "CLKSEL[3:0]": ("async", "", "Glitchless modes (SELFORCE = 0, DCS_MODE RISING / FALLING): may change at any "
                                     "time; the DCS holds the output at 1 (RISING) or 0 (FALLING) from the next edge of the "
                                     "old clock to the next edge of the new one (UG286 figures 3-5 / 3-6). With "
                                     "SELFORCE = 1 it is a plain multiplexer: a change can make a runt pulse, so only "
                                     "switch while the logic on CLKOUT is in reset."),
        "SELFORCE": ("quasi", "", "A setting: tie it to 0 (glitchless) unless you need the plain multiplexer."),
        "CLKOUT": ("clock", "", "The selected clock, on the global network."),
    },
    "DQCE": {
        "CLKIN": ("clock", "", "The clock to gate. It must be running for CE to act: DQCE needs a falling edge of "
                               "CLKIN (UG286 3.1)."),
        "CE": ("async", "", "Gowin states only that DQCE needs a falling edge of CLKIN to operate, i.e. CE is taken "
                            "on a falling edge so the output is never cut short; no set-up / hold times are published. "
                            "A change from any domain is therefore safe for the clock, but the cycle it takes effect "
                            "in is not known: drive CE from a flip-flop on a clock that keeps running (CLKIN itself is "
                            "best), never from logic clocked by CLKOUT, which could then never re-enable it (advice)."),
        "CLKOUT": ("clock", "", "The gated clock. Gowin does not say at which level it stops; CE being taken on a "
                                "falling edge suggests low (inferred, not documented)."),
    },
    "DHCEN": {
        "CLKIN": ("clock", "", "The high-speed clock to gate."),
        "CE": ("async", "", "Active LOW. Gowin publishes no timing for it: treat it like DQCE's CE: drive it from a "
                            "flip-flop on a clock that keeps running, never from logic clocked by the gated clock; "
                            "stop the serializers' clock only while they are idle or in reset (advice)."),
        "CLKOUT": ("clock", "", "The gated clock, to FCLK of the I/O logic or HCLKIN of a CLKDIV."),
    },
})

RULES = {
    "pll": ["Clock the logic from the PLL outputs only after LOCK is high; synchronize LOCK first (it is asynchronous and may glitch).",
            "RESET and RESET_P are asynchronous: any source is fine.",
            "Run-time dividers / phase: change them from one register, all bits together, then pulse RESET and wait for LOCK."],
    "osc": ["OSCEN is a plain level (any source), slow to act (> 1.2 us). Never drive it from logic clocked by the "
            "oscillator itself.",
            "The oscillator clock is unrelated to CLK: synchronize every signal that crosses between the two."],
    "flash": ["The flash has no clock: your state machine produces the pulses and must respect the minimum times of "
              "UG295 table 3-9 (count clock cycles: at 24.576 MHz one cycle is 40.7 ns).",
              "Register DOUT on your clock only 25 ns or more after SE rises."],
    "ODDR": ["D0, D1 and TX come from flip-flops clocked by the same CLK as the ODDR.",
             "Q0 goes straight to the output pin."],
    "IDDR": ["Q0 and Q1 are on the CLK domain.", "D comes straight from the input pin."],
    "OSER4": ["Make PCLK with a CLKDIV fed by FCLK; drive the data from flip-flops on PCLK, not FCLK.",
              "RESET is asynchronous; release it (and the CLKDIV's) on PCLK."],
    "IDES4": ["Make PCLK with a CLKDIV fed by FCLK; read Q on PCLK.",
              "CALIB: a pulse of at least one PCLK, from a flip-flop on PCLK; one pulse = one bit; wait ~3 PCLK before the next."],
    "IODELAY": ["VALUE acts on each falling edge: a clean pulse from a flip-flop (a glitch is an extra step).",
                "Set SETN before the VALUE pulse and keep it until after."],
    "CLKDIV": ["RESETN is asynchronous; reset the CLKDIV and the serializers it clocks together.",
               "DIV_MODE 2, 3.5, 4 or 5 only on this chip."],
    "DCS": ["CLKSEL may change at any time in the glitchless modes (SELFORCE = 0): the DCS synchronizes it to the clocks.",
            "Both the old and the new clock must be running when switching, or the output stays stuck at 1 (RISING) / 0 (FALLING).",
            "One CLKSEL bit at a time (one-hot); SELFORCE = 1 makes a plain multiplexer that can glitch."],
    "DQCE": ["CE is safe to change at any time for the clock itself (taken on a falling edge), but drive it from a "
             "flip-flop on CLKIN to know which cycle stops.",
             "Never generate CE in logic clocked by CLKOUT: once stopped, nothing could restart it.",
             "CLKIN must keep running for CE to take effect."],
    "DHCEN": ["CE is active LOW (0 = clock running).",
              "Drive CE from a flip-flop on a clock that keeps running, never from logic on the gated clock.",
              "Stop the serializers' fast clock only while they are idle or in reset."],
}
RULES["OSER8"] = RULES["OSER10"] = RULES["OSER4"]
RULES["IDES8"] = RULES["IDES10"] = RULES["IDES4"]

for _k, _v in TIMING.items():
    DOCS[_k]["timing"] = _v
for _k, _v in RULES.items():
    DOCS[_k]["rules"] = _v


def pin_names(entry: dict) -> list[str]:
    """Port names documented in an entry: "D0, D1", "D0 .. D7" and "FBDSEL[5:0]" expanded to D0, D1, ..., FBDSEL."""
    import re
    out = []
    for name, _, _ in entry.get("pins", []):
        for part in name.split(","):
            part = part.strip()
            m = re.fullmatch(r"([A-Z_]+)(\d+) \.\. \1(\d+)", part)
            if m:
                out += ["%s%d" % (m[1], i) for i in range(int(m[2]), int(m[3]) + 1)]
            elif part:
                out.append(part.split("[")[0])
    return out


def _first_sentence(text: str) -> str:
    """Text up to the first full stop that ends a sentence (not inside parentheses, not an ellipsis)."""
    import re
    for m in re.finditer(r"(?<!\.)\.\s+(?=[A-Z0-9\"])", text):
        head = text[:m.start()]
        if head.count("(") == head.count(")"):
            return head
    return text.rstrip(".")


def pin_docs(entry: dict) -> dict:
    """{port: first sentence of its description [timing class]}, for the comments of instantiation templates."""
    out = {}
    for name, _, text in entry.get("pins", []):
        first = _first_sentence(text)
        kind, clk, _ = entry.get("timing", {}).get(name, (None, "", ""))
        if kind and kind not in ("pad", "clock"):
            first += " [%s]" % ("sync to " + clk if kind == "sync" else TIMING_KINDS[kind])
        for n in pin_names(dict(pins=[(name, "", "")])):
            out[n] = first
    return out
