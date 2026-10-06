module afe_spi_master #(
  parameter int N_CH = 16,
  parameter int CH_W = 4,
  parameter int CLKS_PER_FRAME = 600 // 12 MHz / 20 kS/s
)(

  input logic clk,
  input logic rst_n,
  input logic enable,

  output logic cs_n,
  output logic sclk, // clk/2, mode 0
  output logic mosi, // CONVERT(ch) = {2'b00, ch[5:0], 8'h00}
  input logic miso, // result of the previous transaction's conversion

  output logic m_valid,
  input logic m_ready,
  output logic [CH_W-1:0] m_chan,
  output logic [15:0] m_data,
  output logic [15:0] dropped // samples lost while the consumer was busy

);

  localparam int TICK_W = $clog2(CLKS_PER_FRAME);

  typedef enum logic [2:0] {IDLE, CS_LOW, SHIFT, FINISH, GAP} state_t;

  state_t state;
  state_t next_state;

  logic [TICK_W-1:0] tick_cnt;
  logic frame_end;
  logic tick; // start of a frame scan
  logic [CH_W-1:0] ch;
  logic [CH_W-1:0] prev_ch; // the channel miso is returning
  logic have_prev; // first transaction after reset returns nothing
  logic [15:0] tx_sh;
  logic [15:0] rx_sh;
  logic [4:0] nbit;
  logic last_ch;
  logic word_done;

  assign frame_end = tick_cnt == TICK_W'(CLKS_PER_FRAME-1);
  assign last_ch = ch == CH_W'(N_CH-1);
  assign word_done = sclk && nbit == 5'd1; // 16th falling edge
  assign cs_n = !(state == SHIFT || state == FINISH);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      tick_cnt <= '0;
      tick <= 1'b0;
    end else begin
      tick <= enable && frame_end;
      tick_cnt <= frame_end ? '0 : tick_cnt + 1'b1;
    end
  end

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
      IDLE: next_state = tick ? CS_LOW : IDLE;
      CS_LOW: next_state = SHIFT;
      SHIFT: next_state = word_done ? FINISH : SHIFT;
      FINISH: next_state = last_ch ? IDLE : GAP;
      GAP: next_state = CS_LOW;
      default: next_state = IDLE;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ch <= '0;
    end else if (state == IDLE && tick) begin
      ch <= '0;
    end else if (state == FINISH && !last_ch) begin
      ch <= ch + 1'b1;
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sclk <= 1'b0;
      mosi <= 1'b0;
    end else if (state == CS_LOW) begin
      tx_sh <= {2'b00, 6'(ch), 8'h00};
      mosi <= 1'b0; // command MSB
      nbit <= 5'd16;
    end else if (state == SHIFT) begin
      sclk <= !sclk;
      if (!sclk) begin // rising edge -> sample miso
        rx_sh <= {rx_sh[14:0], miso};
      end else begin // falling edge -> next mosi bit
        tx_sh <= {tx_sh[14:0], 1'b0};
        mosi <= tx_sh[14];
        nbit <= nbit - 1'b1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      have_prev <= 1'b0;
    end else if (state == FINISH) begin
      have_prev <= 1'b1;
      prev_ch <= ch;
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      m_valid <= 1'b0;
      dropped <= '0;
    end else begin
      if (m_valid && m_ready) begin
        m_valid <= 1'b0;
      end
      if (state == FINISH && have_prev) begin
        if (m_valid && !m_ready) begin
          dropped <= (dropped != '1) ? dropped + 1'b1 : dropped;
        end else begin
          m_valid <= 1'b1;
          m_chan <= prev_ch;
          m_data <= rx_sh;
        end
      end
    end
  end

endmodule
