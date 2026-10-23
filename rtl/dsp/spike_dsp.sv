module spike_dsp #(
  parameter int N_CH = 16,
  parameter int CH_W = 4,
  parameter int K_HP = 4, // high-pass pole at 1 - 2^-K_HP -> ~205 Hz per stage at 20 kS/s
  parameter int K_LP = 6, // LFP low-pass pole at 1 - 2^-K_LP -> ~50 Hz
  parameter int K_N = 8, // median tracker step = estimate * 2^-K_N -> ~13 ms time constant
  parameter int WIN = 20, // peak search after a crossing, also the dead time -> 1 ms
  parameter int WARMUP = 4096, // frames before detection is armed, lets the noise estimate settle
  parameter int LFP_DEC = 40, // 20 kS/s -> 500 S/s
  parameter int SBP_DEC = 200, // spike-band power bin -> 10 ms
  parameter int SBP_SH = 3 // SBP output = sum |hp| over the bin >> SBP_SH, saturated to 16 bits
)(

  input logic clk,
  input logic rst_n,
  input logic [7:0] thr_mult, // Q4.4 -> threshold = thr_mult/16 * median |hp|

  input logic s_valid,
  output logic s_ready,
  input logic [CH_W-1:0] s_chan, // channels arrive in order 0..N_CH-1
  input logic signed [15:0] s_data,

  output logic ev_valid,
  output logic [31:0] ev_ts, // frame of the threshold crossing
  output logic [CH_W-1:0] ev_chan,
  output logic signed [15:0] ev_peak, // most negative spike-band sample in the window
  output logic signed [15:0] ev_pos, // largest sample after that trough
  output logic [7:0] ev_width, // samples from the trough to that maximum

  output logic lfp_we,
  output logic [CH_W:0] lfp_waddr, // {bank, chan}, bank = LSB of the LFP frame count
  output logic signed [15:0] lfp_wdata,
  output logic lfp_done, // the last channel of an LFP frame has been written
  output logic [15:0] lfp_seq_done,

  output logic sbp_we,
  output logic [CH_W:0] sbp_waddr, // {bank, chan}
  output logic [15:0] sbp_wdata,
  output logic sbp_done,
  output logic [15:0] sbp_seq_done,

  output logic [31:0] frame

);

  localparam int X_W = 16;
  localparam int Y_W = 24;
  localparam int NM_W = 22; // median of |hp| in Q4
  localparam int CNT_W = 6;
  localparam int SB_W = 24;
  localparam int K_W = 5; // sample index within the window
  localparam int ST_W = 3*X_W + 3*Y_W + NM_W + CNT_W + SB_W + 2*K_W + X_W; // + {tp, mx, mp} -> 198 bits
  localparam int THR_W = NM_W; // (nm * thr_mult) >> 8
  localparam int DEC_W = $clog2(LFP_DEC);
  localparam int SDEC_W = $clog2(SBP_DEC);
  localparam logic [CNT_W-1:0] WIN_C = CNT_W'(WIN);

  typedef enum logic [2:0] {INIT, IDLE, READ, HP1, HP2, CMP, DETECT} state_t;

  state_t state;
  state_t next_state;

  logic [ST_W-1:0] st_mem [N_CH]; // per-channel state in one sync-read RAM -> block RAM / SRAM macro
  logic [ST_W-1:0] rd_word;
  logic [ST_W-1:0] wr_word;
  logic st_we;

  logic signed [X_W-1:0] x1p;
  logic signed [Y_W-1:0] y1;
  logic signed [X_W-1:0] h1p;
  logic signed [Y_W-1:0] y2;
  logic signed [Y_W-1:0] lp;
  logic [NM_W-1:0] nm;
  logic [CNT_W-1:0] cnt;
  logic signed [X_W-1:0] pk;
  logic [SB_W-1:0] sb;
  logic [K_W-1:0] tp; // trough index
  logic signed [X_W-1:0] mx; // max since the trough
  logic [K_W-1:0] mp; // its index

  logic signed [X_W-1:0] x_r;
  logic [CH_W-1:0] ch_r;
  logic signed [Y_W-1:0] y1n_r;
  logic signed [X_W-1:0] h1_r;
  logic signed [Y_W-1:0] lpn_r;
  logic signed [Y_W-1:0] y2n_r;
  logic signed [X_W-1:0] hp_r;
  logic [THR_W-1:0] thr_r;
  logic [DEC_W-1:0] dec_cnt;
  logic [SDEC_W-1:0] sdec_cnt;
  logic [15:0] lfp_seq;
  logic [15:0] sbp_seq;

  logic signed [Y_W-1:0] y1n;
  logic signed [X_W-1:0] h1;
  logic signed [Y_W-1:0] lpn;
  logic signed [Y_W-1:0] y2n;
  logic signed [X_W-1:0] hp;
  logic [NM_W+7:0] thr_full;
  logic [16:0] ahp;
  logic [16:0] ahp_c;
  logic up_c;
  logic trig_c;
  logic lt_pk_c;
  logic gt_mx_c;
  logic lt_pk;
  logic gt_mx;
  logic [NM_W-1:0] step;
  logic [NM_W-1:0] nmn;
  logic up;
  logic [SB_W-1:0] sbn;
  logic [SB_W-SBP_SH-1:0] sb_sh;
  logic [15:0] sbp;
  logic signed [THR_W:0] hp_ext;
  logic signed [THR_W:0] neg_thr;
  logic signed [X_W-1:0] lfp;
  logic armed;
  logic idle;
  logic trig;
  logic emit;
  logic last_ch;
  logic dec_frame;
  logic sbp_frame;
  logic signed [X_W-1:0] pk_n;
  logic [CNT_W-1:0] cnt_n;
  logic [K_W-1:0] k;
  logic newmin;
  logic newmax;
  logic [K_W-1:0] tp_n;
  logic signed [X_W-1:0] mx_n;
  logic [K_W-1:0] mp_n;

  assign s_ready = state == IDLE;
  assign last_ch = ch_r == CH_W'(N_CH-1);
  assign dec_frame = dec_cnt == DEC_W'(LFP_DEC-1);
  assign sbp_frame = sdec_cnt == SDEC_W'(SBP_DEC-1);
  assign armed = frame >= WARMUP;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= INIT;
    end else begin
      state <= next_state;
    end
  end

  always_comb begin
    next_state = state;
    case (state)
      INIT: next_state = last_ch ? IDLE : INIT; // clear one channel of state per clock
      IDLE: next_state = s_valid ? READ : IDLE;
      READ: next_state = HP1;
      HP1: next_state = HP2;
      HP2: next_state = CMP;
      CMP: next_state = DETECT;
      DETECT: next_state = IDLE;
      default: next_state = IDLE;
    endcase
  end

  assign st_we = state == INIT || state == DETECT;
  assign wr_word = state == INIT ? '0 : {x_r, y1n_r, h1_r, y2n_r, lpn_r, nmn, cnt_n, pk_n,
                                         sbp_frame ? SB_W'(0) : sbn, tp_n, mx_n, mp_n};
  assign {x1p, y1, h1p, y2, lp, nm, cnt, pk, sb, tp, mx, mp} = rd_word;

  always_ff @(posedge clk) begin
    if (st_we) begin
      st_mem[ch_r] <= wr_word;
    end
    rd_word <= st_mem[ch_r];
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ch_r <= '0;
    end else if (state == INIT) begin
      ch_r <= last_ch ? '0 : ch_r + 1'b1;
    end else if (state == IDLE && s_valid) begin
      ch_r <= s_chan;
    end
  end

  always_ff @(posedge clk) begin
    if (state == IDLE && s_valid) begin
      x_r <= s_data;
    end
  end

  assign y1n = y1 - (y1 >>> K_HP) + Y_W'(x_r) - Y_W'(x1p);
  assign lpn = lp + Y_W'(x_r) - (lp >>> K_LP);

  sat #(
    .IN_W(Y_W),
    .OUT_W(X_W)
  ) h1_sat (
    .in(y1n),
    .out(h1)
  );

  always_ff @(posedge clk) begin
    if (state == HP1) begin
      y1n_r <= y1n;
      h1_r <= h1;
      lpn_r <= lpn;
    end
  end

  assign y2n = y2 - (y2 >>> K_HP) + Y_W'(h1_r) - Y_W'(h1p);
  assign thr_full = nm * thr_mult; // uses the noise estimate before this sample

  sat #(
    .IN_W(Y_W),
    .OUT_W(X_W)
  ) hp_sat (
    .in(y2n),
    .out(hp)
  );

  always_ff @(posedge clk) begin
    if (state == HP2) begin
      y2n_r <= y2n;
      hp_r <= hp;
      thr_r <= thr_full[NM_W+7:8];
    end
  end

  // CMP stage: all comparisons are registered here, DETECT only selects and adds
  assign ahp_c = hp_r[X_W-1] ? 17'(-$signed({hp_r[X_W-1], hp_r})) : {1'b0, hp_r};

  always_ff @(posedge clk) begin
    if (state == CMP) begin
      ahp <= ahp_c;
      up <= {ahp_c, 4'b0} > 21'(nm);
      trig_c <= hp_ext < neg_thr;
      lt_pk_c <= hp_r < pk;
      gt_mx_c <= hp_r > mx;
    end
  end

  assign lt_pk = lt_pk_c;
  assign gt_mx = gt_mx_c;

  // median tracker: step towards |hp| by a fraction of the estimate -> converges to median |hp|
  assign step = (nm >> K_N) == '0 ? NM_W'(1) : nm >> K_N;
  assign nmn = up ? nm + step : nm - ((step > nm) ? nm : step);

  // spike-band power: sum of |hp| over the bin
  assign sbn = sb + SB_W'(ahp);
  assign sb_sh = sbn[SB_W-1:SBP_SH];
  assign sbp = (sb_sh > (SB_W-SBP_SH)'(16'hFFFF)) ? 16'hFFFF : sb_sh[15:0];

  assign hp_ext = (THR_W+1)'(hp_r);
  assign neg_thr = -$signed({1'b0, thr_r});
  assign idle = cnt == '0;
  assign trig = idle && armed && trig_c; // negative crossing -> extracellular spikes point down
  assign emit = !idle && cnt == CNT_W'(1); // window ends on this sample
  assign pk_n = !idle ? (lt_pk ? hp_r : pk) : (trig ? hp_r : pk);
  assign cnt_n = !idle ? cnt - 1'b1 : (trig ? WIN_C : '0);

  // waveform features: a new minimum restarts the search for the positive peak after it
  assign k = K_W'(WIN + 1 - int'(cnt));
  assign newmin = !idle && lt_pk;
  assign newmax = !idle && !newmin && gt_mx;
  assign tp_n = newmin ? k : (trig ? '0 : tp);
  assign mx_n = (newmin || newmax || trig) ? hp_r : mx;
  assign mp_n = (newmin || newmax) ? k : (trig ? '0 : mp);

  sat #(
    .IN_W(Y_W),
    .OUT_W(X_W)
  ) lfp_sat (
    .in(lpn_r >>> K_LP),
    .out(lfp)
  );

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ev_valid <= 1'b0;
      lfp_we <= 1'b0;
      sbp_we <= 1'b0;
    end else begin
      ev_valid <= state == DETECT && emit;
      lfp_we <= state == DETECT && dec_frame;
      sbp_we <= state == DETECT && sbp_frame;
    end
  end

  always_ff @(posedge clk) begin
    if (state == DETECT && emit) begin
      ev_ts <= frame - WIN;
      ev_chan <= ch_r;
      ev_peak <= pk_n;
      ev_pos <= mx_n;
      ev_width <= 8'(mp_n - tp_n);
    end
    if (state == DETECT && dec_frame) begin
      lfp_waddr <= {lfp_seq[0], ch_r};
      lfp_wdata <= lfp;
    end
    if (state == DETECT && sbp_frame) begin
      sbp_waddr <= {sbp_seq[0], ch_r};
      sbp_wdata <= sbp;
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      frame <= '0;
      dec_cnt <= '0;
      sdec_cnt <= '0;
      lfp_seq <= '0;
      lfp_seq_done <= '0;
      lfp_done <= 1'b0;
      sbp_seq <= '0;
      sbp_seq_done <= '0;
      sbp_done <= 1'b0;
    end else begin
      lfp_done <= 1'b0;
      sbp_done <= 1'b0;
      if (state == DETECT && last_ch) begin // frame ends with its last channel
        frame <= frame + 1'b1;
        dec_cnt <= dec_frame ? '0 : dec_cnt + 1'b1;
        sdec_cnt <= sbp_frame ? '0 : sdec_cnt + 1'b1;
        if (dec_frame) begin
          lfp_done <= 1'b1;
          lfp_seq_done <= lfp_seq;
          lfp_seq <= lfp_seq + 1'b1;
        end
        if (sbp_frame) begin
          sbp_done <= 1'b1;
          sbp_seq_done <= sbp_seq;
          sbp_seq <= sbp_seq + 1'b1;
        end
      end
    end
  end

endmodule
