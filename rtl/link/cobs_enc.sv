// Streaming COBS encoder (Cheshire & Baker 1999): removes every 00 byte from a
// packet and terminates it with a single 00 delimiter, so a receiver that loses
// bytes (radio dropouts) resynchronises at the next 00.
// Packets are given with s_last on their final byte. Runs of non-zero bytes are
// buffered (sync-read RAM), then sent as {code = run+1, run bytes}.
// Limitation: a run of non-zero bytes must be shorter than BUF_DEPTH (and than 254,
// which would need an extra code byte); the uplink packets are at most 37 bytes.
module cobs_enc #(
  parameter int BUF_DEPTH = 64
)(

  input logic clk,
  input logic rst_n,

  input logic s_valid,
  output logic s_ready,
  input logic [7:0] s_data,
  input logic s_last,

  output logic m_valid,
  output logic [7:0] m_data,
  input logic m_ready

);

  localparam int A_W = $clog2(BUF_DEPTH);

  typedef enum logic [2:0] {FILL, CODE, RD, DATA, DELIM} state_t;

  state_t state;

  logic [7:0] buf_mem [BUF_DEPTH];
  logic [7:0] rdata;
  logic [A_W:0] n; // bytes in the current run
  logic [A_W:0] i; // next byte to send
  logic final_blk; // the packet ends with this run
  logic extra_blk; // the packet ended in 00 -> an empty run (code 01) follows
  logic in_xfer;
  logic out_xfer;

  assign s_ready = state == FILL;
  assign in_xfer = s_valid && s_ready;
  assign out_xfer = m_valid && m_ready;
  assign m_valid = state == CODE || state == DATA || state == DELIM;
  assign m_data = state == CODE ? 8'(n + 1'b1) : (state == DATA ? rdata : 8'h00);

  always_ff @(posedge clk) begin
    if (in_xfer && s_data != 8'h00) begin
      buf_mem[n[A_W-1:0]] <= s_data;
    end
    rdata <= buf_mem[i[A_W-1:0]];
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= FILL;
      n <= '0;
      i <= '0;
      final_blk <= 1'b0;
      extra_blk <= 1'b0;
    end else begin
      case (state)
        FILL: begin
          if (in_xfer) begin
            if (s_data == 8'h00) begin
              state <= CODE;
              final_blk <= 1'b0;
              extra_blk <= s_last;
            end else begin
              n <= n + 1'b1;
              if (s_last) begin
                state <= CODE;
                final_blk <= 1'b1;
              end
            end
          end
        end
        CODE: begin
          if (out_xfer) begin
            i <= '0;
            if (n != '0) begin
              state <= RD;
            end else if (final_blk) begin
              state <= DELIM;
            end else if (extra_blk) begin
              final_blk <= 1'b1; // packet ended in 00 -> empty final run, code 01
              extra_blk <= 1'b0;
            end else begin
              state <= FILL;
            end
          end
        end
        RD: state <= DATA; // rdata valid next clock
        DATA: begin
          if (out_xfer) begin
            i <= i + 1'b1;
            if (i + 1'b1 == n) begin
              n <= '0;
              if (final_blk) begin
                state <= DELIM;
              end else if (extra_blk) begin
                state <= CODE; // empty final run
                final_blk <= 1'b1;
                extra_blk <= 1'b0;
              end else begin
                state <= FILL;
              end
            end else begin
              state <= RD;
            end
          end
        end
        DELIM: begin
          if (out_xfer) begin
            state <= FILL;
            n <= '0;
            final_blk <= 1'b0;
          end
        end
        default: state <= FILL;
      endcase
    end
  end

endmodule
