// PWM "breathing": the duty cycle goes 0 -> 255 -> 0 in a triangle.
module top #(
    parameter integer STEP_BITS = 18     // duty changes every 2^STEP_BITS clocks (10.7 ms)
) (
    input  wire clk,                     // 24.576 MHz oscillator
    input  wire rst_n,                   // RESET button, active low
    output reg  pwm = 1'b0
);
    reg [1:0] rst_sync = 2'b00;
    always @(posedge clk) rst_sync <= {rst_sync[0], rst_n};
    wire rst = ~rst_sync[1];

    reg [7:0]           phase = 0;       // PWM counter, period 256 clocks
    reg [STEP_BITS-1:0] step  = 0;
    reg [8:0]           ramp  = 0;       // 0..511: up then down
    wire [7:0] duty = ramp[8] ? ~ramp[7:0] : ramp[7:0];

    always @(posedge clk) begin
        if (rst) begin
            phase <= 0; step <= 0; ramp <= 0; pwm <= 1'b0;
        end else begin
            phase <= phase + 1'b1;
            step  <= step + 1'b1;
            if (&step) ramp <= ramp + 1'b1;
            pwm <= phase < duty;
        end
    end
endmodule
