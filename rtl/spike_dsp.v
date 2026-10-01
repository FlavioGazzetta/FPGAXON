// spike_dsp.v - time-multiplexed per-channel signal processing
//
// One shared datapath serves all N_CH channels; per-channel filter and
// detector state lives in a single synchronous-read RAM (maps to iCE40 EBR,
// and to an SRAM macro on a future SoC). 5 clock cycles per sample.
//
// Bit-exact golden model: sim/fpgaxon_sim/dsp_ref.py
//
//   y1  = y1 - (y1>>>K_HP) + x  - x1p ; h1 = sat16(y1)     high-pass #1
//   y2  = y2 - (y2>>>K_HP) + h1 - h1p ; hp = sat16(y2)     high-pass #2
//   lp  = lp + x - (lp>>>K_LP)        ; lfp = sat16(lp>>>K_LP)
//   thr = ((na>>K_N) * thr_mult) >> 4                       (old na)
//   na  = na + |hp| - (na>>K_N)
//   negative threshold crossing -> track min for WIN samples -> event
//
// Samples must arrive in channel order 0..N_CH-1; the frame counter
// advances after channel N_CH-1.
`default_nettype none

module spike_dsp #(
    parameter integer N_CH    = 16,
    parameter integer CH_W    = 4,
    parameter integer K_HP    = 4,
    parameter integer K_LP    = 6,
    parameter integer K_N     = 10,
    parameter integer WIN     = 20,
    parameter integer WARMUP  = 4096,
    parameter integer LFP_DEC = 20
) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire [7:0]           thr_mult,      // Q4.4 threshold multiplier

    // sample input (ready/valid)
    input  wire                 s_valid,
    output wire                 s_ready,
    input  wire [CH_W-1:0]      s_chan,
    input  wire signed [15:0]   s_data,

    // spike event output (1-cycle pulse)
    output reg                  ev_valid,
    output reg  [31:0]          ev_ts,
    output reg  [CH_W-1:0]      ev_chan,
    output reg  signed [15:0]   ev_peak,

    // LFP buffer write port (double-buffered by lfp_bank)
    output reg                  lfp_we,
    output reg  [CH_W:0]        lfp_waddr,     // {bank, chan}
    output reg  signed [15:0]   lfp_wdata,
    output reg                  lfp_done,      // pulse: LFP frame complete
    output reg  [15:0]          lfp_seq_done,  // seq of the completed frame

    output reg  [31:0]          frame
);
    // ------------------------------------------------------------------
    // per-channel state word
    // ------------------------------------------------------------------
    localparam integer W_X1P = 16, W_Y1 = 24, W_H1P = 16, W_Y2 = 24,
                       W_LP = 24, W_NA = 27, W_CNT = 6, W_PK = 16;
    localparam [W_CNT-1:0] WIN_C = WIN;
    localparam integer SW = W_X1P + W_Y1 + W_H1P + W_Y2 + W_LP + W_NA + W_CNT + W_PK; // 153

    reg  [SW-1:0] st_mem [0:N_CH-1];
    reg  [SW-1:0] rd_word;
    reg  [SW-1:0] wr_word;
    reg           st_we;
    reg  [CH_W-1:0] st_addr;

    always @(posedge clk) begin
        if (st_we) st_mem[st_addr] <= wr_word;
        rd_word <= st_mem[st_addr];
    end

    // unpack (MSB first)
    wire signed [W_X1P-1:0] r_x1p = rd_word[SW-1 -: W_X1P];
    wire signed [W_Y1-1:0]  r_y1  = rd_word[SW-W_X1P-1 -: W_Y1];
    wire signed [W_H1P-1:0] r_h1p = rd_word[SW-W_X1P-W_Y1-1 -: W_H1P];
    wire signed [W_Y2-1:0]  r_y2  = rd_word[SW-W_X1P-W_Y1-W_H1P-1 -: W_Y2];
    wire signed [W_LP-1:0]  r_lp  = rd_word[W_PK+W_CNT+W_NA+W_LP-1 -: W_LP];
    wire        [W_NA-1:0]  r_na  = rd_word[W_PK+W_CNT+W_NA-1 -: W_NA];
    wire        [W_CNT-1:0] r_cnt = rd_word[W_PK+W_CNT-1 -: W_CNT];
    wire signed [W_PK-1:0]  r_pk  = rd_word[W_PK-1:0];

    function signed [15:0] sat16;
        input signed [W_Y1-1:0] v;
        begin
            if (v > $signed(24'sd32767))       sat16 = 16'sh7fff;
            else if (v < $signed(-24'sd32768)) sat16 = 16'sh8000;
            else                               sat16 = v[15:0];
        end
    endfunction

    // ------------------------------------------------------------------
    // FSM
    // ------------------------------------------------------------------
    localparam [2:0] S_INIT = 3'd0, S_IDLE = 3'd1, S_RD = 3'd2,
                     S_C1 = 3'd3, S_C2 = 3'd4, S_C3 = 3'd5;
    reg [2:0] state;
    assign s_ready = (state == S_IDLE);

    reg signed [15:0] x_r;
    reg [CH_W-1:0]    ch_r;
    reg signed [W_Y1-1:0] y1n_r;
    reg signed [15:0]     h1_r;
    reg signed [W_LP-1:0] lpn_r;
    reg signed [W_Y2-1:0] y2n_r;
    reg signed [15:0]     hp_r;
    reg [20:0]            thr_r;

    reg [$clog2(LFP_DEC)-1:0] dec_cnt;
    reg [15:0] lfp_seq;

    // ---- stage C1: high-pass #1 and LFP accumulator -------------------
    wire signed [W_Y1-1:0] x_ext   = {{(W_Y1-16){x_r[15]}}, x_r};
    wire signed [W_Y1-1:0] x1p_ext = {{(W_Y1-16){r_x1p[15]}}, r_x1p};
    wire signed [W_Y1-1:0] y1n     = r_y1 - (r_y1 >>> K_HP) + x_ext - x1p_ext;
    wire signed [W_LP-1:0] lpn     = r_lp + x_ext - (r_lp >>> K_LP);

    // ---- stage C2: high-pass #2 and threshold --------------------------
    wire signed [W_Y2-1:0] h1_ext  = {{(W_Y2-16){h1_r[15]}}, h1_r};
    wire signed [W_Y2-1:0] h1p_ext = {{(W_Y2-16){r_h1p[15]}}, r_h1p};
    wire signed [W_Y2-1:0] y2n     = r_y2 - (r_y2 >>> K_HP) + h1_ext - h1p_ext;
    wire [W_NA-K_N-1:0]    mabs    = r_na >> K_N;          // mean |hp|
    wire [W_NA-K_N+7:0]    thr_full = mabs * thr_mult;
    wire [20:0]            thr     = thr_full[W_NA-K_N+7:4];

    // ---- stage C3: noise update, detection, write-back -----------------
    wire [16:0]       ahp   = hp_r[15] ? (~{hp_r[15], hp_r} + 17'd1) : {1'b0, hp_r};
    wire [W_NA-1:0]   nan   = r_na + {{(W_NA-17){1'b0}}, ahp} - (r_na >> K_N);
    wire signed [21:0] hp22 = {{6{hp_r[15]}}, hp_r};
    wire signed [21:0] nthr = -$signed({1'b0, thr_r});
    wire              armed = (frame >= WARMUP);
    wire              idle  = (r_cnt == 0);
    wire              trig  = idle && armed && (hp22 < nthr);
    wire signed [15:0] pk_min = (hp_r < r_pk) ? hp_r : r_pk;
    wire signed [15:0] pk_n  = !idle ? pk_min : (trig ? hp_r : r_pk);
    wire [W_CNT-1:0]  cnt_n  = !idle ? (r_cnt - 1'b1) : (trig ? WIN_C : {W_CNT{1'b0}});
    wire              emit   = !idle && (r_cnt == 1);
    wire signed [W_LP-1:0] lfp_sh = lpn_r >>> K_LP;
    wire              last_ch = (ch_r == N_CH-1);
    wire              dec_frame = (dec_cnt == LFP_DEC-1);

    always @(*) begin
        st_we   = 1'b0;
        st_addr = ch_r;
        wr_word = {x_r, y1n_r, h1_r, y2n_r, lpn_r, nan, cnt_n, pk_n};
        case (state)
            S_INIT: begin st_we = 1'b1; wr_word = {SW{1'b0}}; end
            S_C3:   st_we = 1'b1;
            default: ;
        endcase
    end

    always @(posedge clk) begin
        ev_valid <= 1'b0;
        lfp_we   <= 1'b0;
        lfp_done <= 1'b0;
        if (rst) begin
            state   <= S_INIT;
            ch_r    <= {CH_W{1'b0}};
            frame   <= 32'd0;
            dec_cnt <= 0;
            lfp_seq <= 16'd0;
            lfp_seq_done <= 16'd0;
        end else begin
            case (state)
                S_INIT: begin
                    if (ch_r == N_CH-1) begin
                        ch_r  <= {CH_W{1'b0}};
                        state <= S_IDLE;
                    end else
                        ch_r <= ch_r + 1'b1;
                end
                S_IDLE: if (s_valid) begin
                    x_r   <= s_data;
                    ch_r  <= s_chan;
                    state <= S_RD;
                end
                S_RD: state <= S_C1;               // rd_word <= st_mem[ch_r]
                S_C1: begin
                    y1n_r <= y1n;
                    h1_r  <= sat16(y1n);
                    lpn_r <= lpn;
                    state <= S_C2;
                end
                S_C2: begin
                    y2n_r <= y2n;
                    hp_r  <= sat16(y2n);
                    thr_r <= thr;
                    state <= S_C3;
                end
                S_C3: begin
                    // state write-back happens via st_we in this cycle
                    if (emit) begin
                        ev_valid <= 1'b1;
                        ev_ts    <= frame - WIN;
                        ev_chan  <= ch_r;
                        ev_peak  <= pk_n;
                    end
                    if (dec_frame) begin
                        lfp_we    <= 1'b1;
                        lfp_waddr <= {lfp_seq[0], ch_r};
                        lfp_wdata <= sat16(lfp_sh);
                    end
                    if (last_ch) begin
                        frame <= frame + 1;
                        if (dec_frame) begin
                            dec_cnt      <= 0;
                            lfp_done     <= 1'b1;
                            lfp_seq_done <= lfp_seq;
                            lfp_seq      <= lfp_seq + 1'b1;
                        end else
                            dec_cnt <= dec_cnt + 1'b1;
                    end
                    state <= S_IDLE;
                end
                default: state <= S_IDLE;
            endcase
        end
    end
endmodule

`default_nettype wire
