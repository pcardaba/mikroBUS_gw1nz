// UART receiver, 8N1.  `valid` is high for one clock with the received byte in `data`.
module uart_rx #(
    parameter integer CLKS_PER_BIT = 213
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx,                    // asynchronous input
    output reg  [7:0] data = 0,
    output reg        valid = 0
);
    localparam integer BIT_TIME = CLKS_PER_BIT - 1;
    localparam integer HALF_BIT = CLKS_PER_BIT / 2;
    reg [2:0]  sync = 3'b111;                // synchronizer + previous value (edge detect)
    reg [3:0]  bit_n = 0;                    // 0: idle, 1: start bit, 2..9: data, 10: stop
    reg [15:0] timer = 0;
    always @(posedge clk) sync <= {sync[1:0], rx};
    wire rxs = sync[1];

    always @(posedge clk) begin
        valid <= 1'b0;
        if (rst) begin
            bit_n <= 0;
        end else if (bit_n == 0) begin
            if (sync[2] && !rxs) begin       // falling edge: start bit
                bit_n <= 1;
                timer <= HALF_BIT[15:0];           // sample in the middle of each bit
            end
        end else if (timer != 0) begin
            timer <= timer - 1'b1;
        end else begin
            timer <= BIT_TIME[15:0];
            if (bit_n == 1) begin
                bit_n <= rxs ? 4'd0 : 4'd2;  // glitch, not a start bit: back to idle
            end else if (bit_n <= 9) begin
                data  <= {rxs, data[7:1]};
                bit_n <= bit_n + 1'b1;
            end else begin
                valid <= rxs;                // stop bit must be high
                bit_n <= 0;
            end
        end
    end
endmodule
