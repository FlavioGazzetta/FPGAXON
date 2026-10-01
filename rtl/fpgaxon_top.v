// fpgaxon_top.v - FPGA prototype top level (Lattice iCE40 UP5K, iCEBreaker-style board)
//
//   12 MHz clock, external SPI AFE on PMOD 1A, uplink over UART (FTDI) at 1 Mbaud.
//   Green LED: heartbeat. Red LED: flashes on detected spikes.
//
// This is the only file that is board specific; the core is portable.
`default_nettype none

module fpgaxon_top (
    input  wire CLK,          // 12 MHz
    input  wire BTN_N,        // active-low reset button
    output wire TX,           // UART to host
    output wire LEDR_N,
    output wire LEDG_N,
    // SPI AFE on PMOD 1A
    output wire AFE_CS_N,
    output wire AFE_SCLK,
    output wire AFE_MOSI,
    input  wire AFE_MISO
);
    localparam integer N_CH = 16;
    localparam integer CH_W = 4;

    // power-on reset (also held while the button is pressed)
    reg [7:0] por = 8'd0;
    wire rst = ~por[7];
    always @(posedge CLK)
        if (!BTN_N) por <= 8'd0;
        else if (!por[7]) por <= por + 1'b1;

    wire            smp_valid, smp_ready;
    wire [CH_W-1:0] smp_chan;
    wire [15:0]     smp_data;
    wire [15:0]     afe_dropped;

    afe_spi_master #(.N_CH(N_CH), .CH_W(CH_W), .CLKS_PER_FRAME(600)) u_afe (
        .clk(CLK), .rst(rst), .enable(1'b1),
        .cs_n(AFE_CS_N), .sclk(AFE_SCLK), .mosi(AFE_MOSI), .miso(AFE_MISO),
        .m_valid(smp_valid), .m_ready(smp_ready), .m_chan(smp_chan), .m_data(smp_data),
        .dropped(afe_dropped));

    wire       b_valid, b_ready;
    wire [7:0] b_data;
    wire [31:0] frame;
    wire [15:0] ev_ovf, lfp_ovr;
    wire        spike;

    fpgaxon_core #(.N_CH(N_CH), .CH_W(CH_W)) u_core (
        .clk(CLK), .rst(rst), .thr_mult(8'd90),
        .s_valid(smp_valid), .s_ready(smp_ready), .s_chan(smp_chan), .s_data(smp_data),
        .m_valid(b_valid), .m_data(b_data), .m_ready(b_ready),
        .frame(frame), .ev_overflows(ev_ovf), .lfp_overruns(lfp_ovr),
        .spike_strobe(spike));

    uart_tx #(.CLKS_PER_BIT(12)) u_uart (
        .clk(CLK), .rst(rst), .s_valid(b_valid), .s_ready(b_ready), .s_data(b_data), .tx(TX));

    // LEDs
    reg [19:0] spike_led = 20'd0;
    always @(posedge CLK)
        if (spike) spike_led <= 20'hFFFFF;
        else if (spike_led != 0) spike_led <= spike_led - 1'b1;

    assign LEDR_N = ~(spike_led != 0);
    assign LEDG_N = ~frame[14];   // ~0.7 Hz heartbeat at 20 kHz frame rate
endmodule

`default_nettype wire
