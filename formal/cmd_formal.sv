// Formal harness for rtl/link/cmd_dec.sv: for ANY downlink byte stream, a
// configuration register changes only right after a well-formed COBS frame that
// decodes to `10 addr data` + a correct CRC-16, and takes exactly that data; a
// centroid is written only after a valid `30 ...` frame, and an impedance sweep
// starts only after a valid write to register 10. Line noise, truncated,
// merged or forged frames can therefore never reconfigure the implant.
// The harness decodes independently: its own COBS decoder, and the CRC residue
// test (CRC over payload + its big-endian CRC is 0), not the RTL's comparison.
// Proven for all time (ABC PDR, formal/cmd.sby), with N_CH = 2 to keep it small.
module cmd_formal (
  input logic clk
);

  (* anyseq *) logic s_valid;
  (* anyseq *) logic [7:0] s_data;
  (* anyseq *) logic m_ready;

  logic rst_n = 1'b0;
  always_ff @(posedge clk) rst_n <= 1'b1;

  logic [7:0] thr_mult;
  logic car_en, lfp_en, sbp_en, spk_en, replay_en;
  logic [1:0] ch_mask;
  logic m_valid;
  logic m_chan;
  logic [15:0] m_data;
  logic cw_en;
  logic [2:0] cw_addr;
  logic [40:0] cw_data;
  logic ack_req;
  logic [7:0] ack_addr, ack_data, cmd_errors;
  logic z_start;
  logic [2:0] z_cfg;

  cmd_dec #(.N_CH(2), .CH_W(1)) dut (
    .clk(clk), .rst_n(rst_n), .s_valid(s_valid), .s_data(s_data),
    .thr_mult(thr_mult), .car_en(car_en), .lfp_en(lfp_en), .sbp_en(sbp_en), .spk_en(spk_en),
    .ch_mask(ch_mask), .replay_en(replay_en), .z_start(z_start), .z_cfg(z_cfg), .m_valid(m_valid), .m_ready(m_ready), .m_chan(m_chan),
    .m_data(m_data), .cw_en(cw_en), .cw_addr(cw_addr), .cw_data(cw_data), .ack_req(ack_req),
    .ack_addr(ack_addr), .ack_data(ack_data), .cmd_errors(cmd_errors));

  function automatic logic [15:0] crc_step(input logic [15:0] c, input logic [7:0] d);
    logic [15:0] x;
    x = c;
    for (int i = 7; i >= 0; i--) begin
      x = (x[15] ^ d[i]) ? {x[14:0], 1'b0} ^ 16'h1021 : {x[14:0], 1'b0};
    end
    crc_step = x;
  endfunction

  // independent COBS decode of the incoming stream
  logic [7:0] code_left = '0;
  logic zero_pending = 1'b0; // the block that just ended implies a 00 before the next one
  logic started = 1'b0;
  logic [3:0] len = '0; // saturates at 15
  logic [7:0] f0, f1, f2;
  logic [15:0] crc_all = 16'hFFFF;

  // what the last completed frame was
  logic last_write = 1'b0;
  logic last_cen = 1'b0;
  logic [7:0] last_addr, last_data;

  logic push;
  logic [7:0] pd;
  always_comb begin
    push = 1'b0;
    pd = s_data;
    if (s_valid && s_data != 8'h00) begin
      if (code_left != 8'd0) begin
        push = 1'b1;
      end else if (zero_pending) begin
        push = 1'b1;
        pd = 8'h00;
      end
    end
  end

  logic well_formed;
  assign well_formed = started && code_left == 8'd0;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      code_left <= '0;
      zero_pending <= 1'b0;
      started <= 1'b0;
      len <= '0;
      crc_all <= 16'hFFFF;
      last_write <= 1'b0;
      last_cen <= 1'b0;
    end else begin
      last_write <= 1'b0;
      last_cen <= 1'b0;
      if (s_valid && s_data == 8'h00) begin // delimiter
        last_write <= well_formed && crc_all == 16'h0000 && len == 4'd5 && f0 == 8'h10;
        last_cen <= well_formed && crc_all == 16'h0000 && len == 4'd11 && f0 == 8'h30;
        last_addr <= f1;
        last_data <= f2;
        code_left <= '0;
        zero_pending <= 1'b0;
        started <= 1'b0;
        len <= '0;
        crc_all <= 16'hFFFF;
      end else if (s_valid) begin
        if (code_left == 8'd0) begin
          code_left <= s_data - 1'b1;
          zero_pending <= s_data != 8'hFF;
          started <= 1'b1;
        end else begin
          code_left <= code_left - 1'b1;
        end
        if (push) begin
          if (len != 4'd15) len <= len + 1'b1;
          if (len == 4'd0) f0 <= pd;
          if (len == 4'd1) f1 <= pd;
          if (len == 4'd2) f2 <= pd;
          crc_all <= crc_step(crc_all, pd);
        end
      end
    end
  end

  // previous register values
  logic [7:0] thr_q;
  logic [4:0] ctrl_q;
  logic [1:0] mask_q;
  logic [2:0] zcfg_q;
  logic rst_q = 1'b0;
  always_ff @(posedge clk) begin
    thr_q <= thr_mult;
    ctrl_q <= {replay_en, spk_en, sbp_en, lfp_en, car_en};
    mask_q <= ch_mask;
    zcfg_q <= z_cfg;
    rst_q <= rst_n;
  end

  always_comb begin
    if (rst_n && rst_q) begin
      if (thr_mult != thr_q) assert (last_write && last_addr == 8'h00 && thr_mult == last_data);
      if ({replay_en, spk_en, sbp_en, lfp_en, car_en} != ctrl_q)
        assert (last_write && last_addr == 8'h01 && {replay_en, spk_en, sbp_en, lfp_en, car_en} == last_data[4:0]);
      if (ch_mask != mask_q) assert (last_write && last_addr == 8'h02 && ch_mask == last_data[1:0]);
      if (ack_req) assert (last_write && ack_addr == last_addr && ack_data == last_data);
      if (cw_en) assert (last_cen);
      // an impedance sweep (which pauses recording) starts only on a valid write to 10
      if (z_start) assert (last_write && last_addr == 8'h10 && last_data[7]);
      if (z_cfg != zcfg_q) assert (last_write && last_addr == 8'h10 && z_cfg == last_data[2:0]);
    end
  end

  // non-vacuity: a valid write can change the threshold
  always_comb begin
    if (rst_n && rst_q) cover (thr_mult != thr_q);
  end

endmodule
