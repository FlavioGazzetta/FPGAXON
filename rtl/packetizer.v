// packetizer.v - frames spike events and LFP frames into an uplink byte stream
//
//   SPIKE (8 B):      A5 | 1c | ts[31:0] | peak[15:0]
//   LFP   (4+2N B):   5A | 20 | seq[15:0] | N x lfp[15:0]
// (big-endian; parser in sim/fpgaxon_sim/packets.py)
//
// LFP frames have priority (they are periodic and the buffer is only
// double-buffered); spike events wait in the FIFO.
`default_nettype none

module packetizer #(
    parameter integer N_CH = 16,
    parameter integer CH_W = 4
) (
    input  wire              clk,
    input  wire              rst,

    // spike event FIFO (registered read)
    input  wire              fifo_empty,
    output reg               fifo_rd,
    input  wire [51:0]       fifo_dout,     // {ts[31:0], ch[3:0], peak[15:0]}

    // LFP frame notification + buffer read port (sync read)
    input  wire              lfp_done,
    input  wire [15:0]       lfp_seq,
    output reg  [CH_W:0]     lfp_raddr,
    input  wire [15:0]       lfp_rdata,

    // byte stream out
    output wire              m_valid,
    output wire [7:0]        m_data,
    input  wire              m_ready,

    output reg  [15:0]       lfp_overruns
);
    localparam [2:0] P_IDLE = 3'd0, P_POP = 3'd1, P_LOADSPK = 3'd2,
                     P_SEND = 3'd3, P_LRD = 3'd4, P_LWAIT = 3'd5;
    reg [2:0]  state;
    reg [63:0] sh;
    reg [3:0]  nbytes;
    reg        mode_lfp;
    reg [CH_W:0] lch;        // channels already loaded
    reg        pend;
    reg [15:0] pend_seq;
    reg [15:0] cur_seq;

    assign m_valid = (state == P_SEND);
    assign m_data  = sh[63:56];

    // pending LFP frame latch
    wire take_lfp = (state == P_IDLE) && pend;
    always @(posedge clk) begin
        if (rst) begin
            pend <= 1'b0;
            lfp_overruns <= 16'd0;
        end else begin
            if (lfp_done) begin
                if (pend && !take_lfp && lfp_overruns != 16'hffff)
                    lfp_overruns <= lfp_overruns + 1'b1;   // previous frame never sent
                pend     <= 1'b1;
                pend_seq <= lfp_seq;
            end else if (take_lfp)
                pend <= 1'b0;
        end
    end

    always @(posedge clk) begin
        fifo_rd <= 1'b0;
        if (rst) begin
            state <= P_IDLE;
        end else begin
            case (state)
                P_IDLE: begin
                    if (pend) begin
                        cur_seq  <= pend_seq;
                        sh       <= {8'h5A, 8'h20, pend_seq, 32'h0};
                        nbytes   <= 4'd4;
                        mode_lfp <= 1'b1;
                        lch      <= 0;
                        state    <= P_SEND;
                    end else if (!fifo_empty) begin
                        fifo_rd <= 1'b1;
                        state   <= P_POP;
                    end
                end
                P_POP:     state <= P_LOADSPK;     // fifo_dout valid next cycle
                P_LOADSPK: begin
                    sh       <= {8'hA5, 4'h1, fifo_dout[19:16], fifo_dout[51:20], fifo_dout[15:0]};
                    nbytes   <= 4'd8;
                    mode_lfp <= 1'b0;
                    state    <= P_SEND;
                end
                P_SEND: if (m_ready) begin
                    sh     <= {sh[55:0], 8'h00};
                    nbytes <= nbytes - 1'b1;
                    if (nbytes == 4'd1) begin
                        if (mode_lfp && lch != N_CH) begin
                            lfp_raddr <= {cur_seq[0], lch[CH_W-1:0]};
                            state     <= P_LRD;
                        end else
                            state <= P_IDLE;
                    end
                end
                P_LRD:   state <= P_LWAIT;          // RAM read in flight
                P_LWAIT: begin
                    sh     <= {lfp_rdata, 48'h0};
                    nbytes <= 4'd2;
                    lch    <= lch + 1'b1;
                    state  <= P_SEND;
                end
                default: state <= P_IDLE;
            endcase
        end
    end
endmodule

`default_nettype wire
