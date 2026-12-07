// I2S master, 48 kHz frames of 2 x 32-bit slots, 16-bit samples: a 1 kHz triangle tone.
//   clk 24.576 MHz = 512 x 48 kHz.  MCLK = clk/2, BCLK = clk/8 (64 x 48 kHz), LRCLK = clk/512.
//   I2S: LRCLK low = left; the MSB follows one BCLK after the LRCLK edge; data change on the
//   falling edge of BCLK and are sampled by the receiver on the rising edge.
module top (
    input  wire clk,                     // 24.576 MHz oscillator
    input  wire rst_n,                   // RESET button, active low: mutes the tone
    output reg  mclk  = 1'b0,
    output reg  bclk  = 1'b0,
    output reg  lrclk = 1'b0,
    output reg  sdata = 1'b0
);
    reg [1:0] rst_sync = 2'b00;
    always @(posedge clk) rst_sync <= {rst_sync[0], rst_n};
    wire rst = ~rst_sync[1];

    reg  [8:0] cnt = 0;                  // position in the frame, in clk cycles
    wire [8:0] nxt = cnt + 1'b1;         // the outputs are registered: compute them for cnt + 1
    wire [4:0] slotbit = nxt[7:3] - 1'b1; // bit in the 32-bit slot, one BCLK late (I2S delay)
    reg  signed [15:0] sample = 0;
    wire [31:0] slot = {sample, 16'h0000};

    // tone generator: +-683 per sample, direction flips every 24 samples -> 48 samples = 1 kHz
    reg  signed [15:0] tone = -16'sd8196;
    reg  [4:0] k = 0;
    reg        up = 1'b1;

    always @(posedge clk) begin
        cnt   <= nxt;
        mclk  <= nxt[0];
        bclk  <= nxt[2];
        lrclk <= nxt[8];
        sdata <= slot[~slotbit];
        if (nxt == 0) begin              // start of a frame: next sample
            sample <= rst ? 16'sd0 : tone;
            tone    <= up ? tone + 16'sd683 : tone - 16'sd683;
            if (k == 23) begin k <= 0; up <= ~up; end
            else k <= k + 1'b1;
        end
    end
endmodule
