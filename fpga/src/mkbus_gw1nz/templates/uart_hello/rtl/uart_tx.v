// UART transmitter, 8N1.  Pulse `start` with `data` while `busy` is low.
module uart_tx #(
    parameter integer CLKS_PER_BIT = 213     // 24.576 MHz / 115200 baud (error 0.16 %)
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    input  wire [7:0] data,
    output reg        tx = 1'b1,
    output wire       busy
);
    localparam integer BIT_TIME = CLKS_PER_BIT - 1;    // timer counts BIT_TIME .. 0 for each bit
    reg [9:0]  shift = 10'h3ff;              // stop bit, 8 data bits (LSB first), start bit
    reg [3:0]  bits = 0;                     // bits left to start
    reg [15:0] timer = 0;                    // clocks left in the current bit
    assign busy = bits != 0 || timer != 0;   // includes the whole stop bit

    always @(posedge clk) begin
        if (rst) begin
            tx <= 1'b1; bits <= 0; timer <= 0;
        end else if (!busy) begin
            if (start) begin
                shift <= {1'b1, data, 1'b0};
                bits  <= 10;
                timer <= 0;
            end
        end else if (timer == 0) begin
            tx    <= shift[0];
            shift <= {1'b1, shift[9:1]};
            bits  <= bits - 1'b1;
            timer <= BIT_TIME[15:0];
        end else begin
            timer <= timer - 1'b1;
        end
    end
endmodule
