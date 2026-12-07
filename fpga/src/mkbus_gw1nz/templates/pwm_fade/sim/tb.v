`timescale 1ns / 1ps
// Testbench: in each 256-clock PWM period the high time must equal the duty value.
module tb;
    reg clk = 0, rst_n = 0;
    wire pwm;
    always #20.345 clk = ~clk;

    top #(.STEP_BITS(10)) dut (.clk(clk), .rst_n(rst_n), .pwm(pwm));

    integer high = 0, periods = 0, errors = 0, max_high = 0;
    reg [7:0] duty_at_start;
    always @(posedge clk) if (rst_n) begin
        if (dut.phase == 8'd1) begin              // pwm is registered: one clock late
            if (periods > 0 && high != duty_at_start) begin
                $display("FAIL: high %0d clocks, duty %0d", high, duty_at_start);
                errors = errors + 1;
            end
            if (high > max_high) max_high = high;
            periods = periods + 1;
            high = 0;
            duty_at_start = dut.duty;
        end
        high = high + pwm;
    end

    initial begin
        $dumpfile("build/wave.vcd");
        $dumpvars(0, tb);
        repeat (5) @(posedge clk);
        rst_n = 1;
        repeat (1 << 18) @(posedge clk);         // 256 duty steps: the ramp goes up to 255
        if (max_high < 250) begin $display("FAIL: duty never reached the top (%0d)", max_high); errors = errors + 1; end
        if (errors == 0) $display("PASS: %0d PWM periods checked, duty up to %0d/256", periods, max_high);
        $finish;
    end
endmodule
