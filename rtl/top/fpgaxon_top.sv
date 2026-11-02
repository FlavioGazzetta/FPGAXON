// iCEBreaker board top. N_CH = 16 (RHD2216) runs from the 12 MHz oscillator;
// N_CH = 32 (RHD2132) needs a 32-word SPI scan per 50 us frame and runs from the
// iCE40 PLL at 24 MHz. The PLL is the only vendor primitive in the design.
module fpgaxon_top #(
  parameter int N_CH = 16,
  parameter int CH_W = $clog2(N_CH),
  parameter int CLK_MHZ = N_CH > 16 ? 24 : 12,
  parameter int BAUD_DIV = CLK_MHZ // clocks per UART bit: CLK_MHZ -> 1 Mbaud
)(

  input logic clk, // 12 MHz oscillator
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

  localparam int CLKS_PER_FRAME = CLK_MHZ * 50; // 20 kS/s per channel

  logic clk_sys;
  logic pll_lock;
  logic [7:0] por = '0; // power-on reset, also held by the button and until the PLL locks
  logic rst_n;

  generate
    if (CLK_MHZ == 12) begin : g_noclk
      assign clk_sys = clk;
      assign pll_lock = 1'b1;
    end else begin : g_pll
`ifdef SYNTHESIS
      SB_PLL40_PAD #( // icepll -i 12 -o 24
        .FEEDBACK_PATH("SIMPLE"),
        .DIVR(4'b0000),
        .DIVF(7'b0111111),
        .DIVQ(3'b101),
        .FILTER_RANGE(3'b001)
      ) pll (
        .PACKAGEPIN(clk),
        .PLLOUTGLOBAL(clk_sys),
        .LOCK(pll_lock),
        .RESETB(1'b1),
        .BYPASS(1'b0)
      );
`else
      assign clk_sys = clk; // simulation: the testbench drives the system clock directly
      assign pll_lock = 1'b1;
`endif
    end
  endgenerate

  logic smp_valid;
  logic smp_ready;
  logic [CH_W-1:0] smp_chan;
  logic [15:0] smp_data;
  logic smp_z;
  logic [4:0] smp_ph;
  logic z_en, z_on, z_pol;
  logic [CH_W-1:0] z_chan;
  logic [1:0] z_scale;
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

  logic [20:0] spike_led = '0; // ~87 ms flash at 24 MHz, ~170 ms at 12 MHz

  assign rst_n = por[7];

  always_ff @(posedge clk_sys) begin
    if (!btn_n || !pll_lock) begin
      por <= '0;
    end else if (!por[7]) begin
      por <= por + 1'b1;
    end
  end

  afe_spi_master #(
    .N_CH(N_CH),
    .CH_W(CH_W),
    .CLKS_PER_FRAME(CLKS_PER_FRAME),
    .CAL_WAIT_CLKS(CLK_MHZ * 110),
    .LOW_RATE(N_CH <= 16)
  ) afe (
    .clk(clk_sys),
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
    .chip_id(afe_chip_id),
    .z_en(z_en),
    .z_on(z_on),
    .z_chan(z_chan),
    .z_scale(z_scale),
    .z_pol(z_pol),
    .m_z(smp_z),
    .m_ph(smp_ph)
  );

  fpgaxon_core #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) core (
    .clk(clk_sys),
    .rst_n(rst_n),
    .cmd_valid(cmd_valid),
    .cmd_data(cmd_data),
    .s_valid(smp_valid),
    .s_ready(smp_ready),
    .s_chan(smp_chan),
    .s_data(smp_data),
    .s_z(smp_z),
    .s_ph(smp_ph),
    .z_en(z_en),
    .z_on(z_on),
    .z_chan(z_chan),
    .z_scale(z_scale),
    .z_pol(z_pol),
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
    .clk(clk_sys),
    .rst_n(rst_n),
    .rx(uart_rxd),
    .m_valid(cmd_valid),
    .m_data(cmd_data),
    .frame_err(rx_ferr)
  );

  uart_tx #(
    .CLKS_PER_BIT(BAUD_DIV)
  ) uart (
    .clk(clk_sys),
    .rst_n(rst_n),
    .s_valid(b_valid),
    .s_ready(b_ready),
    .s_data(b_data),
    .tx(uart_txd)
  );

  always_ff @(posedge clk_sys) begin
    if (spike) begin
      spike_led <= '1;
    end else if (spike_led != '0) begin
      spike_led <= spike_led - 1'b1;
    end
  end

  assign led_r_n = spike_led == '0;
  assign led_g_n = !(afe_id_ok && frame[14]); // ~0.7 Hz heartbeat, only once the RHD2000 answered "INTAN"

endmodule
