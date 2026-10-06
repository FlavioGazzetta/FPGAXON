module uart_tx #(
  parameter int CLKS_PER_BIT = 12 // 12 MHz / 12 -> 1 Mbaud
)(
  input logic clk,
  input logic rst_n,
  input logic s_valid,
  output logic s_ready,
  input logic [7:0] s_data,
  output logic tx
);

  localparam int CNT_W = $clog2(CLKS_PER_BIT);

  typedef enum logic {IDLE, SEND} state_t;

  state_t state;
  state_t next_state;

  logic [9:0] sh; // {stop, data LSB first, start}
  logic [3:0] nbits; // left in sh
  logic [CNT_W-1:0] cnt;
  logic bit_end;

  assign bit_end = cnt == CNT_W'(CLKS_PER_BIT-1);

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
      IDLE: next_state = s_valid ? SEND : IDLE;
      SEND: next_state = (bit_end && nbits == 4'd1) ? IDLE : SEND;
      default: next_state = IDLE;
    endcase
  end

  always_ff @(posedge clk) begin
    case (state)
      IDLE: begin
        sh <= {1'b1, s_data, 1'b0};
        nbits <= 4'd10;
        cnt <= '0;
      end
      SEND: begin
        cnt <= bit_end ? '0 : cnt + 1'b1;
        if (bit_end) begin
          sh <= {1'b1, sh[9:1]};
          nbits <= nbits - 1'b1;
        end
      end
      default: ;
    endcase
  end

  assign tx = state == SEND ? sh[0] : 1'b1; // line idles high
  assign s_ready = state == IDLE;

endmodule
