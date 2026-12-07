// rPLL: 24.576 MHz -> 98.304 MHz.  CLKOUT = FCLKIN * (FBDIV_SEL + 1) / (IDIV_SEL + 1);
// VCO = CLKOUT * ODIV_SEL must stay in 400..800 MHz (here 786.432 MHz).
// Values from `mkbus_gw1nz pll 98.304` (Apicula gowin_pll).
module pll (
    input  wire clock_in,                // 24.576 MHz
    output wire clock_out,               // 98.304 MHz
    output wire locked
);
    rPLL #(
        .FCLKIN("24.576"),
        .DEVICE("GW1NZ-1"),
        .IDIV_SEL(0),                    // input divider 1
        .FBDIV_SEL(3),                   // feedback divider 4
        .ODIV_SEL(8)                     // VCO / 8
    ) u_pll (
        .CLKIN(clock_in), .CLKOUT(clock_out), .LOCK(locked),
        .CLKOUTP(), .CLKOUTD(), .CLKOUTD3(),
        .RESET(1'b0), .RESET_P(1'b0), .CLKFB(1'b0),
        .FBDSEL(6'b0), .IDSEL(6'b0), .ODSEL(6'b0), .PSDA(4'b0), .DUTYDA(4'b0), .FDLY(4'b0)
    );
endmodule
