// afe_spi_master.v - reads a generic multi-channel SPI analog front end
//
// Protocol (SPI mode 0, 16-bit words, typical of pipelined AFE/ADC chips):
//   each transaction sends CONVERT(ch) = {2'b00, ch[5:0], 8'h00} on MOSI and
//   returns on MISO the result of the conversion requested by the *previous*
//   transaction. Channels are scanned round-robin, so the result for channel
//   N-1 of frame f arrives in the first transaction of frame f+1.
//
// Timing: SCLK = clk/2. One transaction = 35 clk, so 16 channels take 560
// clk; at 12 MHz and 20 kS/s/ch the frame period is 600 clk.
// Adapt CMD/word format to the AFE you actually use.
`default_nettype none

module afe_spi_master #(
    parameter integer N_CH           = 16,
    parameter integer CH_W           = 4,
    parameter integer CLKS_PER_FRAME = 600
) (
    input  wire              clk,
    input  wire              rst,
    input  wire              enable,

    output reg               cs_n,
    output reg               sclk,
    output reg               mosi,
    input  wire              miso,

    output reg               m_valid,
    input  wire              m_ready,
    output reg  [CH_W-1:0]   m_chan,
    output reg  [15:0]       m_data,
    output reg  [15:0]       dropped
);
    localparam [2:0] A_IDLE = 3'd0, A_CSLOW = 3'd1, A_SHIFT = 3'd2,
                     A_END = 3'd3, A_GAP = 3'd4;
    reg [2:0]  state;
    reg [$clog2(CLKS_PER_FRAME)-1:0] tick_cnt;
    reg        tick;
    reg [CH_W-1:0] ch, prev_ch;
    reg        have_prev;
    reg [15:0] tx_sh, rx_sh;
    reg [4:0]  nbit;

    always @(posedge clk) begin
        if (rst) begin
            tick_cnt <= 0;
            tick     <= 1'b0;
        end else begin
            tick <= 1'b0;
            if (tick_cnt == CLKS_PER_FRAME-1) begin
                tick_cnt <= 0;
                tick     <= enable;
            end else
                tick_cnt <= tick_cnt + 1'b1;
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            state     <= A_IDLE;
            cs_n      <= 1'b1;
            sclk      <= 1'b0;
            mosi      <= 1'b0;
            m_valid   <= 1'b0;
            have_prev <= 1'b0;
            dropped   <= 16'd0;
            ch        <= 0;
        end else begin
            if (m_valid && m_ready) m_valid <= 1'b0;
            case (state)
                A_IDLE: if (tick) begin
                    ch    <= 0;
                    state <= A_CSLOW;
                end
                A_CSLOW: begin
                    cs_n  <= 1'b0;
                    tx_sh <= {2'b00, {(6-CH_W){1'b0}}, ch, 8'h00};
                    mosi  <= 1'b0;                  // MSB of command is 0
                    nbit  <= 5'd16;
                    state <= A_SHIFT;
                end
                A_SHIFT: begin
                    if (!sclk) begin                // rising edge: sample MISO
                        sclk  <= 1'b1;
                        rx_sh <= {rx_sh[14:0], miso};
                    end else begin                  // falling edge: next MOSI bit
                        sclk  <= 1'b0;
                        tx_sh <= {tx_sh[14:0], 1'b0};
                        mosi  <= tx_sh[14];
                        nbit  <= nbit - 1'b1;
                        if (nbit == 5'd1) state <= A_END;
                    end
                end
                A_END: begin
                    cs_n <= 1'b1;
                    if (have_prev) begin
                        if (m_valid && !m_ready) begin
                            if (dropped != 16'hffff) dropped <= dropped + 1'b1;
                        end else begin
                            m_valid <= 1'b1;
                            m_chan  <= prev_ch;
                            m_data  <= rx_sh;
                        end
                    end
                    have_prev <= 1'b1;
                    prev_ch   <= ch;
                    if (ch == N_CH-1) state <= A_IDLE;
                    else begin
                        ch    <= ch + 1'b1;
                        state <= A_GAP;
                    end
                end
                A_GAP: state <= A_CSLOW;
                default: state <= A_IDLE;
            endcase
        end
    end
endmodule

`default_nettype wire
