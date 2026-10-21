module uart_rx #(
  parameter int CLKS_PER_BIT = 12 // 12 MHz / 12 -> 1 Mbaud
)(
  input logic clk,
  input logic rst_n,
  input logic rx, // asynchronous, idles high
  output logic m_valid, // one clock per received byte
  output logic [7:0] m_data,
  output logic frame_err // stop bit was low (byte dropped)
);

  localparam int CNT_W = $clog2(CLKS_PER_BIT);

  typedef enum logic [1:0] {IDLE, START, DATA, STOP} state_t;

  state_t state;
  logic [1:0] sync; // 2-FF synchroniser
  logic rxs;
  logic [CNT_W-1:0] cnt;
  logic [2:0] nbit;
  logic [7:0] sh;
  logic mid;

  assign rxs = sync[1];
  assign mid = cnt == CNT_W'(CLKS_PER_BIT/2 - 1);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sync <= '1;
    end else begin
      sync <= {sync[0], rx};
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= IDLE;
      m_valid <= 1'b0;
      frame_err <= 1'b0;
      cnt <= '0;
    end else begin
      m_valid <= 1'b0;
      frame_err <= 1'b0;
      case (state)
        IDLE: begin
          cnt <= '0;
          if (!rxs) begin
            state <= START;
          end
        end
        START: begin // confirm the start bit in its middle, then count whole bits from there
          if (mid) begin
            cnt <= '0;
            nbit <= '0;
            state <= rxs ? IDLE : DATA;
          end else begin
            cnt <= cnt + 1'b1;
          end
        end
        DATA: begin
          if (cnt == CNT_W'(CLKS_PER_BIT-1)) begin
            cnt <= '0;
            sh <= {rxs, sh[7:1]}; // LSB first
            nbit <= nbit + 1'b1;
            if (nbit == 3'd7) begin
              state <= STOP;
            end
          end else begin
            cnt <= cnt + 1'b1;
          end
        end
        STOP: begin
          if (cnt == CNT_W'(CLKS_PER_BIT-1)) begin
            state <= IDLE;
            if (rxs) begin
              m_valid <= 1'b1;
              m_data <= sh;
            end else begin
              frame_err <= 1'b1;
            end
          end else begin
            cnt <= cnt + 1'b1;
          end
        end
        default: state <= IDLE;
      endcase
    end
  end

endmodule
