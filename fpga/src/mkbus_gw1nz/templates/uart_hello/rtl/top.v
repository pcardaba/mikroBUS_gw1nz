// Send a message once per second on TX and echo every byte received on RX.
module top #(
    parameter integer CLKS_PER_BIT = 213,        // 115200 baud at 24.576 MHz
    parameter integer PERIOD = 24576000          // clocks between messages (1 s)
) (
    input  wire clk,                             // 24.576 MHz oscillator
    input  wire rst_n,                           // RESET button, active low
    output wire tx,
    input  wire rx
);
    reg [1:0] rst_sync = 2'b00;
    always @(posedge clk) rst_sync <= {rst_sync[0], rst_n};
    wire rst = ~rst_sync[1];

    localparam [4:0] LEN = 5'd19;               // message length
    function [7:0] msg(input [4:0] i);           // "Hello from GW1NZ!\r\n"
        case (i)
            0: msg = "H";  1: msg = "e";  2: msg = "l";  3: msg = "l";  4: msg = "o";  5: msg = " ";
            6: msg = "f";  7: msg = "r";  8: msg = "o";  9: msg = "m"; 10: msg = " "; 11: msg = "G";
           12: msg = "W"; 13: msg = "1"; 14: msg = "N"; 15: msg = "Z"; 16: msg = "!"; 17: msg = 8'h0d;
           default: msg = 8'h0a;
        endcase
    endfunction

    wire [7:0] rx_data;
    wire       rx_valid, busy;
    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (.clk(clk), .rst(rst), .rx(rx), .data(rx_data), .valid(rx_valid));

    reg  [7:0]  echo = 0;
    reg         echo_pending = 0;
    reg  [4:0]  idx = LEN;                       // LEN: no message in progress
    reg  [31:0] timer = 0;
    reg         start = 0;
    reg  [7:0]  data = 0;
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (.clk(clk), .rst(rst), .start(start), .data(data), .tx(tx), .busy(busy));

    always @(posedge clk) begin
        start <= 1'b0;
        if (rx_valid) begin echo <= rx_data; echo_pending <= 1'b1; end
        if (rst) begin
            idx <= LEN; timer <= 0; echo_pending <= 1'b0;
        end else begin
            timer <= (timer == PERIOD - 1) ? 32'd0 : timer + 1'b1;
            if (timer == PERIOD - 1 && idx == LEN) idx <= 0;
            if (!busy && !start) begin
                if (echo_pending) begin           // echo has priority over the message
                    data <= echo; start <= 1'b1; echo_pending <= 1'b0;
                end else if (idx != LEN) begin
                    data <= msg(idx); start <= 1'b1; idx <= idx + 1'b1;
                end
            end
        end
    end
endmodule
