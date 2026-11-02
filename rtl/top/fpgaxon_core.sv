module fpgaxon_core #(
  parameter int N_CH = 16,
  parameter int CH_W = 4,
  parameter int K_HP = 4,
  parameter int K_LP = 6,
  parameter int K_N = 8,
  parameter int WIN = 20,
  parameter int WARMUP = 4096,
  parameter int LFP_DEC = 40,
  parameter int SBP_DEC = 200,
  parameter int SBP_SH = 3,
  parameter int FIFO_DEPTH = 64
)(

  input logic clk,
  input logic rst_n,
  input logic cmd_valid, // downlink bytes (COBS frames, see cmd_dec.sv)
  input logic [7:0] cmd_data,

  input logic s_valid,
  output logic s_ready,
  input logic [CH_W-1:0] s_chan,
  input logic [15:0] s_data,
  input logic s_z, // impedance-test sample (afe_spi_master m_z, m_ph)
  input logic [4:0] s_ph,

  output logic z_en, // impedance test control to the front end
  output logic z_on,
  output logic [CH_W-1:0] z_chan,
  output logic [1:0] z_scale,
  output logic z_pol,

  output logic m_valid, // COBS-framed byte stream, packets end with 00
  output logic [7:0] m_data,
  input logic m_ready,

  output logic [31:0] frame,
  output logic [15:0] ev_overflows,
  output logic [15:0] lfp_overruns,
  output logic [15:0] sbp_overruns,
  output logic [15:0] car_overruns,
  output logic [7:0] cmd_errors,
  output logic spike_strobe // one clock per detected spike

);

  logic ev_valid;
  logic [31:0] ev_ts;
  logic [CH_W-1:0] ev_chan;
  logic [15:0] ev_peak;
  logic [15:0] ev_pos;
  logic [7:0] ev_width;
  logic lfp_we;
  logic [CH_W:0] lfp_waddr;
  logic [15:0] lfp_wdata;
  logic lfp_done;
  logic [15:0] lfp_seq;
  logic sbp_we;
  logic [CH_W:0] sbp_waddr;
  logic [15:0] sbp_wdata;
  logic sbp_done;
  logic [15:0] sbp_seq;

  logic c_valid;
  logic c_ready;
  logic [CH_W-1:0] c_chan;
  logic [15:0] c_data;

  logic p_valid;
  logic p_ready;
  logic [7:0] p_data;
  logic p_last;

  logic fifo_empty;
  logic fifo_full;
  logic fifo_rd;
  logic [79:0] fifo_dout;
  logic sort_start;
  logic sort_done;
  logic [7:0] sort_unit;
  logic cw_en;
  logic [CH_W+1:0] cw_addr;
  logic [40:0] cw_data;

  logic [15:0] lfp_mem [2*N_CH]; // two banks -> the DSP fills one while the packetizer reads the other
  logic [15:0] lfp_rdata;
  logic [CH_W:0] lfp_raddr;
  logic [15:0] sbp_mem [2*N_CH];
  logic [15:0] sbp_rdata;
  logic [CH_W:0] sbp_raddr;

  logic [7:0] thr_mult;
  logic car_en;
  logic lfp_en;
  logic sbp_en;
  logic spk_en;
  logic [N_CH-1:0] ch_mask;
  logic ack_req;
  logic [7:0] ack_addr;
  logic [7:0] ack_data;
  logic ev_keep;
  logic replay_en;
  logic r_valid;
  logic r_ready;
  logic [CH_W-1:0] r_chan;
  logic [15:0] r_data;
  logic i_valid; // sample source: front end, or the downlink in replay mode
  logic i_ready;
  logic [CH_W-1:0] i_chan;
  logic [15:0] i_data;

  logic z_start;
  logic [2:0] z_cfg;
  logic imp_req;
  logic [7:0] imp_ch;
  logic [31:0] imp_i, imp_q;

  // impedance-test samples go to zmeas only, never into the recording path
  assign i_valid = replay_en ? r_valid : (s_valid && !s_z);
  assign i_chan = replay_en ? r_chan : s_chan;
  assign i_data = replay_en ? r_data : s_data;
  assign r_ready = replay_en && i_ready;
  assign s_ready = (replay_en || s_z) ? 1'b1 : i_ready; // front-end samples are discarded while replaying

  zmeas #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) zm (
    .clk(clk),
    .rst_n(rst_n),
    .start(z_start),
    .cfg(z_cfg),
    .s_valid(s_valid && s_ready),
    .s_z(s_z),
    .s_chan(s_chan),
    .s_ph(s_ph),
    .s_data(s_data),
    .z_en(z_en),
    .z_on(z_on),
    .z_chan(z_chan),
    .z_scale(z_scale),
    .z_pol(z_pol),
    .r_valid(imp_req),
    .r_chan(imp_ch),
    .r_i(imp_i),
    .r_q(imp_q)
  );

  assign spike_strobe = ev_valid;
  assign ev_keep = ev_valid && spk_en && ch_mask[ev_chan];

  // spike sorting on events leaving the FIFO (fifo_dout = {ts, ch[7:0], peak, pos, width})
  sorter #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) sort (
    .clk(clk),
    .rst_n(rst_n),
    .cw_en(cw_en),
    .cw_addr(cw_addr),
    .cw_data(cw_data),
    .start(sort_start),
    .chan(fifo_dout[40 +: CH_W]),
    .peak(fifo_dout[39:24]),
    .pos(fifo_dout[23:8]),
    .width(fifo_dout[7:0]),
    .done(sort_done),
    .unit(sort_unit)
  );



  cmd_dec #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) cmd (
    .clk(clk),
    .rst_n(rst_n),
    .s_valid(cmd_valid),
    .s_data(cmd_data),
    .thr_mult(thr_mult),
    .car_en(car_en),
    .lfp_en(lfp_en),
    .sbp_en(sbp_en),
    .spk_en(spk_en),
    .ch_mask(ch_mask),
    .replay_en(replay_en),
    .z_start(z_start),
    .z_cfg(z_cfg),
    .cw_en(cw_en),
    .cw_addr(cw_addr),
    .cw_data(cw_data),
    .m_valid(r_valid),
    .m_ready(r_ready),
    .m_chan(r_chan),
    .m_data(r_data),
    .ack_req(ack_req),
    .ack_addr(ack_addr),
    .ack_data(ack_data),
    .cmd_errors(cmd_errors)
  );

  car #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) car_i (
    .clk(clk),
    .rst_n(rst_n),
    .en(car_en),
    .s_valid(i_valid),
    .s_ready(i_ready),
    .s_chan(i_chan),
    .s_data(i_data),
    .m_valid(c_valid),
    .m_ready(c_ready),
    .m_chan(c_chan),
    .m_data(c_data),
    .overruns(car_overruns)
  );

  spike_dsp #(
    .N_CH(N_CH),
    .CH_W(CH_W),
    .K_HP(K_HP),
    .K_LP(K_LP),
    .K_N(K_N),
    .WIN(WIN),
    .WARMUP(WARMUP),
    .LFP_DEC(LFP_DEC),
    .SBP_DEC(SBP_DEC),
    .SBP_SH(SBP_SH)
  ) dsp (
    .clk(clk),
    .rst_n(rst_n),
    .thr_mult(thr_mult),
    .s_valid(c_valid),
    .s_ready(c_ready),
    .s_chan(c_chan),
    .s_data(c_data),
    .ev_valid(ev_valid),
    .ev_ts(ev_ts),
    .ev_chan(ev_chan),
    .ev_peak(ev_peak),
    .ev_pos(ev_pos),
    .ev_width(ev_width),
    .lfp_we(lfp_we),
    .lfp_waddr(lfp_waddr),
    .lfp_wdata(lfp_wdata),
    .lfp_done(lfp_done),
    .lfp_seq_done(lfp_seq),
    .sbp_we(sbp_we),
    .sbp_waddr(sbp_waddr),
    .sbp_wdata(sbp_wdata),
    .sbp_done(sbp_done),
    .sbp_seq_done(sbp_seq),
    .frame(frame)
  );

  sync_fifo #(
    .DATA_W(80),
    .DEPTH(FIFO_DEPTH)
  ) event_fifo (
    .clk(clk),
    .rst_n(rst_n),
    .wr_en(ev_keep),
    .din({ev_ts, 8'(ev_chan), ev_peak, ev_pos, ev_width}),
    .rd_en(fifo_rd),
    .dout(fifo_dout),
    .empty(fifo_empty),
    .full(fifo_full),
    .overflows(ev_overflows)
  );

  always_ff @(posedge clk) begin
    if (lfp_we) begin
      lfp_mem[lfp_waddr] <= lfp_wdata;
    end
    lfp_rdata <= lfp_mem[lfp_raddr];
  end

  always_ff @(posedge clk) begin
    if (sbp_we) begin
      sbp_mem[sbp_waddr] <= sbp_wdata;
    end
    sbp_rdata <= sbp_mem[sbp_raddr];
  end

  packetizer #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) pkt (
    .clk(clk),
    .rst_n(rst_n),
    .fifo_empty(fifo_empty),
    .fifo_rd(fifo_rd),
    .fifo_dout(fifo_dout),
    .sort_start(sort_start),
    .sort_done(sort_done),
    .sort_unit(sort_unit),
    .lfp_done(lfp_done),
    .lfp_seq(lfp_seq),
    .lfp_raddr(lfp_raddr),
    .lfp_rdata(lfp_rdata),
    .ack_req(ack_req),
    .ack_addr(ack_addr),
    .ack_data(ack_data),
    .imp_req(imp_req),
    .imp_data({imp_ch, imp_i, imp_q}),
    .lfp_en(lfp_en),
    .sbp_en(sbp_en),
    .sbp_done(sbp_done),
    .sbp_seq(sbp_seq),
    .sbp_raddr(sbp_raddr),
    .sbp_rdata(sbp_rdata),
    .m_valid(p_valid),
    .m_data(p_data),
    .m_last(p_last),
    .m_ready(p_ready),
    .lfp_overruns(lfp_overruns),
    .sbp_overruns(sbp_overruns)
  );

  cobs_enc #(
    .BUF_DEPTH(2*N_CH + 8) // longest run of non-zero bytes: an LFP/SBP packet + CRC
  ) cobs (
    .clk(clk),
    .rst_n(rst_n),
    .s_valid(p_valid),
    .s_ready(p_ready),
    .s_data(p_data),
    .s_last(p_last),
    .m_valid(m_valid),
    .m_data(m_data),
    .m_ready(m_ready)
  );

endmodule
