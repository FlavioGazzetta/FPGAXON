module packetizer #(
  parameter int N_CH = 16,
  parameter int CH_W = 4
)(

  input logic clk,
  input logic rst_n,

  input logic fifo_empty,
  output logic fifo_rd,
  input logic [51:0] fifo_dout, // {ts[31:0], ch[3:0], peak[15:0]}, valid the clock after fifo_rd

  input logic lfp_done,
  input logic [15:0] lfp_seq,
  output logic [CH_W:0] lfp_raddr, // {bank, chan}
  input logic [15:0] lfp_rdata, // valid the clock after lfp_raddr

  output logic m_valid,
  output logic [7:0] m_data,
  input logic m_ready,

  output logic [15:0] lfp_overruns // LFP frames replaced before they were sent

);

  typedef enum logic [2:0] {IDLE, POP, LOAD, SEND, LFP_READ, LFP_LOAD} state_t;

  state_t state;
  state_t next_state;

  logic [63:0] sh; // bytes go out from the top
  logic [3:0] nbytes; // left in sh
  logic mode_lfp;
  logic [CH_W:0] lch; // LFP channels loaded so far
  logic pend; // an LFP frame is waiting
  logic [15:0] pend_seq;
  logic [15:0] cur_seq;
  logic take_lfp;
  logic last_byte;
  logic more_lfp;

  assign take_lfp = state == IDLE && pend; // LFP first -> its buffer is only double-buffered
  assign last_byte = m_ready && nbytes == 4'd1;
  assign more_lfp = mode_lfp && lch != (CH_W+1)'(N_CH);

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
      IDLE: next_state = pend ? SEND : (!fifo_empty ? POP : IDLE);
      POP: next_state = LOAD;
      LOAD: next_state = SEND;
      SEND: next_state = last_byte ? (more_lfp ? LFP_READ : IDLE) : SEND;
      LFP_READ: next_state = LFP_LOAD;
      LFP_LOAD: next_state = SEND;
      default: next_state = IDLE;
    endcase
  end

  assign fifo_rd = state == POP;
  assign lfp_raddr = {cur_seq[0], lch[CH_W-1:0]};
  assign m_valid = state == SEND;
  assign m_data = sh[63:56];

  always_ff @(posedge clk) begin
    case (state)
      IDLE: begin
        if (pend) begin // header -> 5A 20 seq
          sh <= {8'h5A, 8'h20, pend_seq, 32'h0};
          nbytes <= 4'd4;
          mode_lfp <= 1'b1;
          cur_seq <= pend_seq;
          lch <= '0;
        end
      end
      LOAD: begin // A5 1c ts peak
        sh <= {8'hA5, 4'h1, fifo_dout[19:16], fifo_dout[51:20], fifo_dout[15:0]};
        nbytes <= 4'd8;
        mode_lfp <= 1'b0;
      end
      SEND: begin
        if (m_ready) begin
          sh <= {sh[55:0], 8'h00};
          nbytes <= nbytes - 1'b1;
        end
      end
      LFP_LOAD: begin
        sh <= {lfp_rdata, 48'h0};
        nbytes <= 4'd2;
        lch <= lch + 1'b1;
      end
      default: ;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      pend <= 1'b0;
    end else if (lfp_done) begin
      pend <= 1'b1;
      pend_seq <= lfp_seq;
    end else if (take_lfp) begin
      pend <= 1'b0;
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      lfp_overruns <= '0;
    end else if (lfp_done && pend && !take_lfp && lfp_overruns != '1) begin
      lfp_overruns <= lfp_overruns + 1'b1;
    end
  end

endmodule
