# Timing constraints (SDC) of this project: edit them on the Constraints page of the cockpit, or here.
# The build sends the clocks to nextpnr (place and route), which checks every path between flip-flops
# against them.  Times in nanoseconds.

# board oscillator X1 (pin CLK): 24.576 MHz
create_clock -name clk -period 40.690 [get_ports {clk}]
