`timescale 1ns / 1ps
// Testbench: with DIV_BITS = 4 the LED must toggle every 8 clock cycles.
module tb;
    reg clk = 0, rst_n = 0;
    wire led;
    always #20.345 clk = ~clk;           // 24.576 MHz

    top #(.DIV_BITS(4)) dut (.clk(clk), .rst_n(rst_n), .led(led));

    integer toggles = 0, errors = 0, last = 0, cycle = 0;
    reg led_d = 0;
    always @(posedge clk) begin
        cycle <= cycle + 1;
        led_d <= led;
        if (rst_n && led !== led_d) begin
            if (toggles > 0 && cycle - last != 8) begin
                $display("FAIL: LED toggled after %0d cycles, expected 8", cycle - last);
                errors = errors + 1;
            end
            toggles = toggles + 1;
            last = cycle;
        end
    end

    initial begin
        $dumpfile("build/wave.vcd");
        $dumpvars(0, tb);
        repeat (5) @(posedge clk);
        rst_n = 1;
        repeat (100) @(posedge clk);
        if (toggles < 10) begin $display("FAIL: only %0d LED toggles", toggles); errors = errors + 1; end
        if (errors == 0) $display("PASS: %0d LED toggles, period 16 cycles", toggles);
        $finish;
    end
endmodule
