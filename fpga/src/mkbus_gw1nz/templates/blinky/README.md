# Blink an LED on header pin J4.1 (IOT10A)

The board has no LED driven by the FPGA: wire an LED with a 330 ohm resistor from J4.1 (IOT10A)
to GND (J4.10).  Press RESET to stop the counter while the button is held.

    mkbus_gw1nz build      # bitstream in build/
    mkbus_gw1nz sim        # testbench (needs Icarus Verilog: mkbus_gw1nz setup --full)
    mkbus_gw1nz program    # load into the FPGA (SRAM); add --flash to keep it after power-off
