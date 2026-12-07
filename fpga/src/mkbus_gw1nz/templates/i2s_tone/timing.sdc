# Timing constraints (SDC) of this project: edit them on the Constraints page of the cockpit, or here.
# The build sends the clocks to nextpnr (place and route), which checks every path between flip-flops
# against them.  Times in nanoseconds.

# board oscillator X1 (pin CLK): 24.576 MHz
create_clock -name clk -period 40.690 [get_ports {clk}]

# The I2S outputs change on clk edges.  The timing a receiver needs is written with output delays,
# for example 5 ns of setup before the next clk edge.  They are kept for other tools but NOT checked
# by the open-source tools (no timing data for the I/O buffers):
# set_output_delay -clock clk -max 5 [get_ports {bclk lrclk sdata}]
