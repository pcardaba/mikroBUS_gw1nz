# Timing constraints (SDC) of this project: edit them on the Constraints page of the cockpit, or here.
# The build sends the clocks to nextpnr (place and route), which checks every path between flip-flops
# against them.  Times in nanoseconds.

# board oscillator X1 (pin CLK): 24.576 MHz
create_clock -name clk -period 40.690 [get_ports {clk}]

# fast_clk, the rPLL output (98.304 MHz), needs no line: the build works it out from the rPLL settings
# (x 4).  Writing it is allowed too, and then checked against those settings:
# create_generated_clock -name fast_clk -source [get_ports {clk}] -multiply_by 4 [get_nets {fast_clk}]
