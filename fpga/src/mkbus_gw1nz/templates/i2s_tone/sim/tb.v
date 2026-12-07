`timescale 1ns / 1ps
// Testbench: check the clock ratios and decode the left channel like an I2S DAC would.
module tb;
    reg clk = 0, rst_n = 0;
    wire mclk, bclk, lrclk, sdata;
    always #20.345 clk = ~clk;

    top dut (.clk(clk), .rst_n(rst_n), .mclk(mclk), .bclk(bclk), .lrclk(lrclk), .sdata(sdata));

    // I2S receiver model: bits sampled on the BCLK rising edge
    reg lr_d = 0;
    integer bitn = 99, n = 0, errors = 0, bclk_edges = 0;
    reg [15:0] word;
    reg signed [15:0] prev;
    always @(posedge bclk) begin
        bclk_edges = bclk_edges + 1;
        if (lr_d && !lrclk) bitn = -1;              // left slot starts: skip the delay bit
        else bitn = bitn + 1;
        lr_d = lrclk;
        if (bitn >= 0 && bitn < 16) word[15 - bitn] = sdata;
        if (bitn == 15) begin
            if (n > 1 && $signed(word) - prev != 683 && prev - $signed(word) != 683) begin
                $display("FAIL: left sample %0d after %0d", $signed(word), prev);
                errors = errors + 1;
            end
            prev = word;
            n = n + 1;
        end
    end

    initial begin
        $dumpfile("build/wave.vcd");
        $dumpvars(0, tb);
        repeat (5) @(posedge clk);
        rst_n = 1;
        repeat (512 * 120) @(posedge clk);          // 120 frames = 2.5 tone periods
        if (bclk_edges < 64 * 119 || bclk_edges > 64 * 121) begin
            $display("FAIL: %0d BCLK edges for 120 frames", bclk_edges); errors = errors + 1;
        end
        if (n < 100) begin $display("FAIL: only %0d samples decoded", n); errors = errors + 1; end
        if (errors == 0) $display("PASS: %0d left samples decoded, 64 BCLK per frame", n);
        $finish;
    end
endmodule
