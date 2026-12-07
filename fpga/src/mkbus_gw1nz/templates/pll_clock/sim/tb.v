`timescale 1ns / 1ps
// Testbench: the PLL must lock and give 98.304 MHz (measured on div8 = 12.288 MHz).
// The rPLL only simulates with Gowin's simulation library (Simulate page of the cockpit, "Models of the
// FPGA primitives", or `mkbus_gw1nz sim --models gowin`): the open-source library has an empty box for
// it, so the PLL never locks there and the test says SKIPPED.
module tb;
    reg clk = 0, rst_n = 0;
    wire led, locked, div8;
    always #20.345 clk = ~clk;           // 24.576 MHz

    top dut (.clk(clk), .rst_n(rst_n), .led(led), .locked(locked), .div8(div8));

    integer edges = 0;
    always @(posedge div8) edges = edges + 1;

    initial begin
        $dumpfile("build/wave.vcd");
        $dumpvars(0, tb);
        repeat (5) @(posedge clk);
        rst_n = 1;
        fork : waiting                   // Gowin's model locks after about 200 us
            begin wait (locked === 1'b1); disable waiting; end
            begin #2000000; disable waiting; end
        join
        if (locked !== 1'b1) begin
            $display("SKIPPED: the PLL did not lock: no model of the rPLL in this library (choose Gowin's simulation library)");
            $finish;
        end
        #1000 edges = 0;                 // the reset is released two fast clocks after the lock
        #100000;                         // 100 us of 12.288 MHz: 1228.8 periods
        if (edges < 1220 || edges > 1237) $display("FAIL: %0d periods of div8 in 100 us, expected about 1229 (12.288 MHz)", edges);
        else $display("PASS: PLL locked, div8 = %0d periods in 100 us (12.288 MHz, so 98.304 MHz from the PLL)", edges);
        $finish;
    end
endmodule
