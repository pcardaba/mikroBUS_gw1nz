# PLL: 98.304 MHz from the 24.576 MHz oscillator (experimental)

The rPLL multiplies the oscillator by 4.  A counter in the 98.304 MHz domain toggles J4.1 at
98.304 MHz / 2^24 (about 2.9 Hz, blink an LED), and J4.2 shows LOCK.  J4.3 outputs the PLL clock
divided by 8 (12.288 MHz) to measure with an oscilloscope or a frequency counter.

Experimental: the open-source tools support the GW1NZ-1 PLL, but upstream lists it as not yet
tested on hardware.  Other frequencies: `mkbus_gw1nz pll <MHz> -o rtl/pll.v`.
The testbench checks the lock and the frequency.  It needs Gowin's simulation library for the rPLL
(`mkbus_gw1nz sim --models gowin`, with Gowin EDA set up); with the open-source models, which have an
empty box for the rPLL, it reports SKIPPED.

Timing: `timing.sdc` constrains `clk` (24.576 MHz); the build works out the 98.304 MHz of `fast_clk`
from the rPLL settings, so place and route checks that domain too (Constraints page).
