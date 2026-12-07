// Run logic at 98.304 MHz from the PLL.
module top (
    input  wire clk,                     // 24.576 MHz oscillator
    input  wire rst_n,                   // RESET button, active low
    output wire led,
    output wire locked,
    output wire div8
);
    wire fast_clk;
    pll u_pll (.clock_in(clk), .clock_out(fast_clk), .locked(locked));

    // reset synchronized to the fast clock, held while the PLL is not locked
    reg [1:0] rst_sync = 2'b00;
    always @(posedge fast_clk) rst_sync <= {rst_sync[0], rst_n & locked};
    wire rst = ~rst_sync[1];

    reg [23:0] count = 0;
    always @(posedge fast_clk)
        if (rst) count <= 0;
        else     count <= count + 1'b1;

    assign led  = count[23];
    assign div8 = count[2];
endmodule
