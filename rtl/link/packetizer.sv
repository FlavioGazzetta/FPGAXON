// Uplink packets (payload, before COBS framing), big-endian fields:
//   SPIKE: 01 ch ts[31:0] peak[15:0] pos[15:0] width unit
//   LFP:   02 seq[15:0] N x lfp[15:0]
//   SBP:   03 seq[15:0] N x sbp[15:0]
//   ACK:   04 addr data                  (a downlink register write was applied)
//   IMP:   05 ch I[31:0] Q[31:0]         (electrode impedance lock-in, rtl/dsp/zmeas.sv)
// each followed by CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) of the payload.
// m_last marks the final CRC byte, so cobs_enc can close the frame.
module packetizer #(
  parameter int N_CH = 16,
  parameter int CH_W = 4
)(

  input logic clk,
  input logic rst_n,

  input logic fifo_empty,
  output logic fifo_rd,
  input logic [79:0] fifo_dout, // {ts[31:0], ch[7:0], peak, pos, width}, valid the clock after fifo_rd
  output logic sort_start, // the event in fifo_dout goes to the sorter ...
  input logic sort_done, // ... which answers with its unit
  input logic [7:0] sort_unit,

  input logic lfp_done,
  input logic [15:0] lfp_seq,
  output logic [CH_W:0] lfp_raddr, // {bank, chan}
  input logic [15:0] lfp_rdata, // valid the clock after lfp_raddr

  input logic ack_req,
  input logic [7:0] ack_addr,
  input logic [7:0] ack_data,

  input logic imp_req, // one clock, at most one per 50 ms
  input logic [71:0] imp_data, // {ch, I, Q}

  input logic lfp_en, // stream enables from the configuration registers
  input logic sbp_en,

  input logic sbp_done,
  input logic [15:0] sbp_seq,
  output logic [CH_W:0] sbp_raddr,
  input logic [15:0] sbp_rdata,

  output logic m_valid,
  output logic [7:0] m_data,
  output logic m_last,
  input logic m_ready,

  output logic [15:0] lfp_overruns, // frames replaced before they were sent
  output logic [15:0] sbp_overruns

);

  typedef enum logic [3:0] {IDLE, POP, SORT, LOAD, SEND, WORD_READ, WORD_LOAD, CRC_LOAD, CRC_SEND} state_t;
  typedef enum logic [2:0] {M_SPIKE, M_LFP, M_SBP, M_ACK, M_IMP} mode_t;

  state_t state;
  state_t next_state;

  logic [95:0] sh; // bytes go out from the top
  logic [3:0] nbytes; // left in sh
  mode_t mode;
  logic [CH_W:0] wch; // words loaded so far
  logic lpend; // an LFP frame is waiting
  logic spend; // an SBP frame is waiting
  logic [15:0] lpend_seq;
  logic [15:0] spend_seq;
  logic [15:0] cur_seq;
  logic apend; // an ACK is waiting
  logic [15:0] apend_v;
  logic take_ack;
  logic ipend; // an impedance result is waiting
  logic [71:0] ipend_v;
  logic take_imp;
  logic take_lfp;
  logic take_sbp;
  logic last_byte;
  logic more_words;
  logic [15:0] crc;
  logic [15:0] crc_n;
  logic xfer;

  assign take_ack = state == IDLE && apend; // ACKs and impedance results are rare and short
  assign take_imp = state == IDLE && !apend && ipend;
  assign take_lfp = state == IDLE && !apend && !ipend && lpend; // LFP and SBP next -> their buffers are only double-buffered
  assign take_sbp = state == IDLE && !apend && !ipend && !lpend && spend;
  assign xfer = m_valid && m_ready;
  assign last_byte = m_ready && nbytes == 4'd1;
  assign more_words = (mode == M_LFP || mode == M_SBP) && wch != (CH_W+1)'(N_CH);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= IDLE;
    end else begin
      state <= next_state;
    end
  end

  always_comb begin
    next_state = state;
    case (state)
      IDLE: next_state = (apend || ipend || lpend || spend) ? SEND : (!fifo_empty ? POP : IDLE);
      POP: next_state = SORT;
      SORT: next_state = sort_done ? LOAD : SORT;
      LOAD: next_state = SEND;
      SEND: next_state = last_byte ? (more_words ? WORD_READ : CRC_LOAD) : SEND;
      WORD_READ: next_state = WORD_LOAD;
      WORD_LOAD: next_state = SEND;
      CRC_LOAD: next_state = CRC_SEND;
      CRC_SEND: next_state = last_byte ? IDLE : CRC_SEND;
      default: next_state = IDLE;
    endcase
  end

  assign fifo_rd = state == POP;
  logic sort_req;
  assign sort_start = state == SORT && !sort_req;
  always_ff @(posedge clk) begin
    if (!rst_n || state != SORT) begin
      sort_req <= 1'b0;
    end else begin
      sort_req <= 1'b1; // start is a single pulse
    end
  end
  logic [7:0] unit_q;
  always_ff @(posedge clk) begin
    if (sort_done) begin
      unit_q <= sort_unit;
    end
  end
  assign lfp_raddr = {cur_seq[0], wch[CH_W-1:0]};
  assign sbp_raddr = {cur_seq[0], wch[CH_W-1:0]};
  assign m_valid = state == SEND || state == CRC_SEND;
  assign m_data = sh[95:88];
  assign m_last = state == CRC_SEND && nbytes == 4'd1;

  // CRC-16/CCITT-FALSE, one byte per clock
  always_comb begin
    crc_n = crc ^ {m_data, 8'h00};
    for (int i = 0; i < 8; i++) begin
      crc_n = crc_n[15] ? {crc_n[14:0], 1'b0} ^ 16'h1021 : {crc_n[14:0], 1'b0};
    end
  end

  always_ff @(posedge clk) begin
    if (state == IDLE) begin
      crc <= 16'hFFFF;
    end else if (state == SEND && xfer) begin
      crc <= crc_n;
    end
  end

  always_ff @(posedge clk) begin
    case (state)
      IDLE: begin
        if (apend) begin // 04 addr data
          sh <= {8'h04, apend_v, 72'h0};
          nbytes <= 4'd3;
          mode <= M_ACK;
        end else if (ipend) begin // 05 ch I Q
          sh <= {8'h05, ipend_v, 16'h0};
          nbytes <= 4'd10;
          mode <= M_IMP;
        end else if (lpend || spend) begin // header -> type seq
          sh <= {lpend ? 8'h02 : 8'h03, lpend ? lpend_seq : spend_seq, 72'h0};
          nbytes <= 4'd3;
          mode <= lpend ? M_LFP : M_SBP;
          cur_seq <= lpend ? lpend_seq : spend_seq;
          wch <= '0;
        end
      end
      LOAD: begin // 01 ch ts peak pos width unit
        sh <= {8'h01, fifo_dout[47:40], fifo_dout[79:48], fifo_dout[39:0], unit_q};
        nbytes <= 4'd12;
        mode <= M_SPIKE;
      end
      SEND, CRC_SEND: begin
        if (m_ready) begin
          sh <= {sh[87:0], 8'h00};
          nbytes <= nbytes - 1'b1;
        end
      end
      WORD_LOAD: begin
        sh <= {mode == M_LFP ? lfp_rdata : sbp_rdata, 80'h0};
        nbytes <= 4'd2;
        wch <= wch + 1'b1;
      end
      CRC_LOAD: begin
        sh <= {crc, 80'h0};
        nbytes <= 4'd2;
      end
      default: ;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      lpend <= 1'b0;
      spend <= 1'b0;
      apend <= 1'b0;
      ipend <= 1'b0;
    end else begin
      if (imp_req) begin
        ipend <= 1'b1;
        ipend_v <= imp_data;
      end else if (take_imp) begin
        ipend <= 1'b0;
      end
      if (ack_req) begin
        apend <= 1'b1;
        apend_v <= {ack_addr, ack_data};
      end else if (take_ack) begin
        apend <= 1'b0;
      end
      if (lfp_done && lfp_en) begin
        lpend <= 1'b1;
        lpend_seq <= lfp_seq;
      end else if (take_lfp) begin
        lpend <= 1'b0;
      end
      if (sbp_done && sbp_en) begin
        spend <= 1'b1;
        spend_seq <= sbp_seq;
      end else if (take_sbp) begin
        spend <= 1'b0;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      lfp_overruns <= '0;
      sbp_overruns <= '0;
    end else begin
      if (lfp_done && lfp_en && lpend && !take_lfp && lfp_overruns != '1) begin
        lfp_overruns <= lfp_overruns + 1'b1;
      end
      if (sbp_done && sbp_en && spend && !take_sbp && sbp_overruns != '1) begin
        sbp_overruns <= sbp_overruns + 1'b1;
      end
    end
  end

endmodule
