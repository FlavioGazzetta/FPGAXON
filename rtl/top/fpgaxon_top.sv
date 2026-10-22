module fpgaxon_top #(
  parameter int BAUD_DIV = 12 // clocks per UART bit: 12 -> 1 Mbaud, 4 -> 3 Mbaud
)(

  input logic clk, // 12 MHz
  input logic btn_n,
  output logic uart_txd, // 1 Mbaud to the host
  input logic uart_rxd, // configuration commands from the host
  output logic led_r_n, // flashes on spikes
  output logic led_g_n, // heartbeat

  output logic afe_cs_n, // SPI AFE on PMOD 1A
  output logic afe_sclk,
  output logic afe_mosi,
  input logic afe_miso

);

  localparam int N_CH = 16;
  localparam int CH_W = 4;

  logic [7:0] por = '0; // power-on reset, also held by the button
  logic rst_n;

  logic smp_valid;
  logic smp_ready;
  logic [CH_W-1:0] smp_chan;
  logic [15:0] smp_data;
  logic [15:0] afe_dropped;
  logic afe_ready;
  logic afe_id_ok;
  logic [7:0] afe_chip_id;

  logic b_valid;
  logic b_ready;
  logic [7:0] b_data;
  logic [31:0] frame;
  logic [15:0] ev_ovf;
  logic [15:0] lfp_ovr;
  logic [15:0] sbp_ovr;
  logic [15:0] car_ovr;
  logic cmd_valid;
  logic [7:0] cmd_data;
  logic [7:0] cmd_err;
  logic rx_ferr;
  logic spike;

  logic [19:0] spike_led = '0; // ~87 ms flash at 12 MHz

  assign rst_n = por[7];

  always_ff @(posedge clk) begin
    if (!btn_n) begin
      por <= '0;
    end else if (!por[7]) begin
      por <= por + 1'b1;
    end
  end

  afe_spi_master #(
    .N_CH(N_CH),
    .CH_W(CH_W),
    .CLKS_PER_FRAME(600)
  ) afe (
    .clk(clk),
    .rst_n(rst_n),
    .enable(1'b1),
    .cs_n(afe_cs_n),
    .sclk(afe_sclk),
    .mosi(afe_mosi),
    .miso(afe_miso),
    .m_valid(smp_valid),
    .m_ready(smp_ready),
    .m_chan(smp_chan),
    .m_data(smp_data),
    .dropped(afe_dropped),
    .init_done(afe_ready),
    .id_ok(afe_id_ok),
    .chip_id(afe_chip_id)
  );

  fpgaxon_core #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) core (
    .clk(clk),
    .rst_n(rst_n),
    .cmd_valid(cmd_valid),
    .cmd_data(cmd_data),
    .s_valid(smp_valid),
    .s_ready(smp_ready),
    .s_chan(smp_chan),
    .s_data(smp_data),
    .m_valid(b_valid),
    .m_data(b_data),
    .m_ready(b_ready),
    .frame(frame),
    .ev_overflows(ev_ovf),
    .lfp_overruns(lfp_ovr),
    .sbp_overruns(sbp_ovr),
    .car_overruns(car_ovr),
    .cmd_errors(cmd_err),
    .spike_strobe(spike)
  );

  uart_rx #(
    .CLKS_PER_BIT(BAUD_DIV)
  ) urx (
    .clk(clk),
    .rst_n(rst_n),
    .rx(uart_rxd),
    .m_valid(cmd_valid),
    .m_data(cmd_data),
    .frame_err(rx_ferr)
  );

  uart_tx #(
    .CLKS_PER_BIT(BAUD_DIV)
  ) uart (
    .clk(clk),
    .rst_n(rst_n),
    .s_valid(b_valid),
    .s_ready(b_ready),
    .s_data(b_data),
    .tx(uart_txd)
  );

  always_ff @(posedge clk) begin
    if (spike) begin
      spike_led <= '1;
    end else if (spike_led != '0) begin
      spike_led <= spike_led - 1'b1;
    end
  end

  assign led_r_n = spike_led == '0;
  assign led_g_n = !(afe_id_ok && frame[14]); // ~0.7 Hz heartbeat, only once the RHD2000 answered "INTAN"

endmodule
