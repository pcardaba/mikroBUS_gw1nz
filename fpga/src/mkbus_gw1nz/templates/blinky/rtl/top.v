// Blinky: divide the 24.576 MHz clock and drive an LED.
module top #(
    parameter integer DIV_BITS = 24      // LED period = 2^DIV_BITS / 24.576 MHz = 0.68 s
) (
    input  wire clk,                     // 24.576 MHz oscillator
    input  wire rst_n,                   // RESET button, active low (asynchronous to clk)
    output wire led
);
    // Bring the button into the clock domain (two flip-flops against metastability).
    reg [1:0] rst_sync = 2'b00;
    always @(posedge clk) rst_sync <= {rst_sync[0], rst_n};
    wire rst = ~rst_sync[1];

    reg [DIV_BITS-1:0] count = 0;
    always @(posedge clk)
        if (rst) count <= 0;
        else     count <= count + 1'b1;

    assign led = count[DIV_BITS-1];
endmodule
