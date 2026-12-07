`timescale 1ns / 1ps
// Testbench: decode TX, expect "Hello", then send 'A' on RX and expect it echoed.
module tb;
    localparam integer CPB = 16;                 // short bit time for a fast simulation
    reg clk = 0, rst_n = 0, rx = 1;
    wire tx;
    always #20.345 clk = ~clk;

    top #(.CLKS_PER_BIT(CPB), .PERIOD(20000)) dut (.clk(clk), .rst_n(rst_n), .tx(tx), .rx(rx));

    task recv(output [7:0] b);                   // UART receiver model
        integer i;
        begin
            @(negedge tx);
            repeat (CPB + CPB / 2) @(posedge clk);
            for (i = 0; i < 8; i = i + 1) begin b[i] = tx; repeat (CPB) @(posedge clk); end
        end
    endtask

    task send(input [7:0] b);                    // UART transmitter model
        integer i;
        begin
            rx = 0; repeat (CPB) @(posedge clk);
            for (i = 0; i < 8; i = i + 1) begin rx = b[i]; repeat (CPB) @(posedge clk); end
            rx = 1; repeat (CPB) @(posedge clk);
        end
    endtask

    reg [7:0] c;
    reg [8*5-1:0] got;
    integer i, errors = 0;
    initial begin
        $dumpfile("build/wave.vcd");
        $dumpvars(0, tb);
        repeat (5) @(posedge clk);
        rst_n = 1;
        for (i = 0; i < 5; i = i + 1) begin recv(c); got = {got[8*4-1:0], c}; end
        if (got != "Hello") begin $display("FAIL: received \"%s\", expected \"Hello\"", got); errors = errors + 1; end
        // wait for the end of the message, then test the echo
        for (i = 5; i < 19; i = i + 1) recv(c);
        fork
            send("A");
            begin recv(c); if (c != "A") begin $display("FAIL: echo %h, expected 41", c); errors = errors + 1; end end
        join
        if (errors == 0) $display("PASS: \"Hello\" received and 'A' echoed");
        $finish;
    end
    initial begin #20_000_000 $display("FAIL: timeout"); $finish; end
endmodule
