// Downlink command decoder and configuration registers.
//
// Commands use the same framing as the uplink: payload + CRC-16/CCITT-FALSE,
// COBS encoded, terminated by 00. Payloads:
//   10 addr data                 register write
//   20 N x sample[15:0]          one frame of ADC samples for replay (ctrl bit 4):
//                                hardware-in-the-loop testing without a front end
//   30 ch slot pk[15:0] pos[15:0] width valid
//                                load a spike-sorting centroid (rtl/dsp/sorter.sv)
// A frame with a bad CRC, a COBS error or an unknown layout is ignored (counted
// in cmd_errors), so a corrupted command can never change the configuration.
// Every accepted write raises ack_req with the register and its new value; the
// packetizer answers with an ACK packet (04 addr data). A sample frame is only
// released (m_valid, channels 0..N-1 in order) once its CRC has been checked;
// payload bytes go to a double-buffered RAM so the next frame can arrive meanwhile.
//
// Registers (reset values keep the chip in its default configuration):
//   00 thr_mult        threshold = thr_mult/16 x median|hp|        107 (4.5 sigma)
//   01 ctrl            bit0 CAR, bit1 LFP, bit2 SBP, bit3 spikes,  0F
//                      bit4 replay (samples from the downlink)
//   02.. ch_mask       spike events per channel, one byte per 8     FF..
//                      channels (02 = ch 0..7, 03 = ch 8..15, ...)
//   10 zcheck          bit7 start an electrode impedance sweep,     00
//                      bits 2:0 {pol, scale} (rtl/dsp/zmeas.sv)
module cmd_dec #(
  parameter int N_CH = 16,
  parameter int CH_W = 4,
  parameter int MAX_LEN = 1 + 2*N_CH + 2 // longest accepted payload + CRC
)(

  input logic clk,
  input logic rst_n,

  input logic s_valid, // received bytes
  input logic [7:0] s_data,

  output logic [7:0] thr_mult,
  output logic car_en,
  output logic lfp_en,
  output logic sbp_en,
  output logic spk_en,
  output logic [N_CH-1:0] ch_mask,
  output logic replay_en,
  output logic z_start, // one clock: start an impedance sweep with z_cfg
  output logic [2:0] z_cfg,

  output logic m_valid, // replayed samples
  input logic m_ready,
  output logic [CH_W-1:0] m_chan,
  output logic [15:0] m_data,

  output logic cw_en, // centroid write, one clock
  output logic [CH_W+1:0] cw_addr, // {chan, slot}
  output logic [40:0] cw_data, // {valid, peak, pos, width}

  output logic ack_req, // one clock per accepted write
  output logic [7:0] ack_addr,
  output logic [7:0] ack_data,
  output logic [7:0] cmd_errors

);

  localparam int L_W = $clog2(MAX_LEN + 1);
  localparam int B_W = $clog2(MAX_LEN);

  logic [7:0] code_left; // bytes left in the current COBS block
  logic block_zero; // a 00 follows the current block (code < FF)
  logic [L_W-1:0] len; // decoded bytes so far
  logic overflow;
  logic [7:0] b0, b1, b2, b3, b4, b5, b6, b7, b8; // first payload bytes
  logic [15:0] crc;
  logic [7:0] last1, last2; // last two decoded bytes (CRC)
  logic [15:0] crc_at2; // CRC over everything before the last two bytes
  logic [15:0] crc_prev;
  logic frame_end;
  typedef enum logic [1:0] {R_IDLE, R_HI, R_LO, R_OUT} rstate_t;
  rstate_t rstate;
  logic [7:0] buf_mem [2*(1 << B_W)];
  logic wbank;
  logic rd_busy;
  logic [CH_W:0] ri;
  logic [B_W-1:0] raddr;
  logic [7:0] rdata;
  logic [7:0] hi;

  assign frame_end = s_valid && s_data == 8'h00;

  function automatic logic [15:0] crc_step(input logic [15:0] c, input logic [7:0] d);
    logic [15:0] x;
    x = c ^ {d, 8'h00};
    for (int i = 0; i < 8; i++) begin
      x = x[15] ? {x[14:0], 1'b0} ^ 16'h1021 : {x[14:0], 1'b0};
    end
    crc_step = x;
  endfunction

  // COBS decode: data bytes pass through; when a new code byte arrives, the block
  // before it ended in an implied 00 (unless its code was FF)
  logic push;
  logic [7:0] push_d;

  always_comb begin
    push = 1'b0;
    push_d = s_data;
    if (s_valid && s_data != 8'h00) begin
      if (code_left != 8'd0) begin
        push = 1'b1;
      end else if (block_zero) begin
        push = 1'b1;
        push_d = 8'h00;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n || frame_end) begin
      code_left <= '0;
      block_zero <= 1'b0;
    end else if (s_valid) begin
      if (code_left == 8'd0) begin // code byte
        code_left <= s_data - 1'b1;
        block_zero <= s_data != 8'hFF;
      end else begin
        code_left <= code_left - 1'b1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n || frame_end) begin
      len <= '0;
      overflow <= 1'b0;
      crc <= 16'hFFFF;
      crc_prev <= 16'hFFFF;
      crc_at2 <= 16'hFFFF;
    end else if (push) begin
      if (len == L_W'(MAX_LEN)) begin
        overflow <= 1'b1;
      end else begin
        len <= len + 1'b1;
        case (len)
          L_W'(0): b0 <= push_d;
          L_W'(1): b1 <= push_d;
          L_W'(2): b2 <= push_d;
          L_W'(3): b3 <= push_d;
          L_W'(4): b4 <= push_d;
          L_W'(5): b5 <= push_d;
          L_W'(6): b6 <= push_d;
          L_W'(7): b7 <= push_d;
          L_W'(8): b8 <= push_d;
          default: ;
        endcase
        buf_mem[{wbank, B_W'(len)}] <= push_d;
        last2 <= last1;
        last1 <= push_d;
        crc_at2 <= crc_prev;
        crc_prev <= crc;
        crc <= crc_step(crc, push_d);
      end
    end
  end

  // a frame ends: CRC over all but the last two bytes must equal them
  logic intact;
  logic good;
  logic good_smp;
  assign intact = frame_end && !overflow && code_left == 8'd0 && crc_at2 == {last2, last1};
  assign good = intact && len == L_W'(5) && b0 == 8'h10;
  logic good_cen;
  assign good_cen = intact && len == L_W'(11) && b0 == 8'h30 && b1 < 8'(N_CH) && b2 < 8'd4;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      cw_en <= 1'b0;
    end else begin
      cw_en <= good_cen;
      if (good_cen) begin
        cw_addr <= {CH_W'(b1), b2[1:0]};
        cw_data <= {b8[0], b3, b4, b5, b6, b7};
      end
    end
  end
  assign good_smp = intact && len == L_W'(MAX_LEN) && b0 == 8'h20 && replay_en && !rd_busy;

  // replay read-out: bytes 1+2i (high) and 2+2i (low) of the bank just completed

  assign rd_busy = rstate != R_IDLE;
  assign raddr = rstate == R_HI ? B_W'(1 + 2*ri) : B_W'(2 + 2*ri);

  always_ff @(posedge clk) begin
    rdata <= buf_mem[{!wbank, raddr}];
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rstate <= R_IDLE;
      wbank <= 1'b0;
      m_valid <= 1'b0;
      ri <= '0;
    end else begin
      case (rstate)
        R_IDLE: begin
          if (good_smp) begin
            wbank <= !wbank;
            ri <= '0;
            rstate <= R_HI;
          end
        end
        R_HI: rstate <= R_LO; // high byte address presented, data next clock
        R_LO: begin
          hi <= rdata;
          rstate <= R_OUT;
        end
        R_OUT: begin
          if (!m_valid) begin
            m_valid <= 1'b1;
            m_chan <= CH_W'(ri);
            m_data <= {hi, rdata};
          end else if (m_ready) begin
            m_valid <= 1'b0;
            ri <= ri + 1'b1;
            rstate <= (ri == (CH_W+1)'(N_CH-1)) ? R_IDLE : R_HI;
          end
        end
        default: rstate <= R_IDLE;
      endcase
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      thr_mult <= 8'd107;
      {replay_en, spk_en, sbp_en, lfp_en, car_en} <= 5'h0F;
      ch_mask <= '1;
      ack_req <= 1'b0;
      cmd_errors <= '0;
      z_start <= 1'b0;
      z_cfg <= 3'b001;
    end else begin
      ack_req <= 1'b0;
      z_start <= 1'b0;
      if (good) begin
        ack_req <= 1'b1;
        ack_addr <= b1;
        ack_data <= b2;
        case (b1)
          8'h00: thr_mult <= b2;
          8'h01: {replay_en, spk_en, sbp_en, lfp_en, car_en} <= b2[4:0];
          8'h10: begin
            z_cfg <= b2[2:0];
            z_start <= b2[7];
          end
          default: begin
            for (int i = 0; i < N_CH; i++) begin
              if (b1 == 8'(2 + i / 8)) begin
                ch_mask[i] <= b2[i % 8];
              end
            end
          end
        endcase
      end else if (frame_end && len != '0 && !good_smp && !good_cen && cmd_errors != '1) begin
        cmd_errors <= cmd_errors + 1'b1;
      end
    end
  end

endmodule
