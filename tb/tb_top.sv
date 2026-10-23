`timescale 1ns/1ps

// Full chip (fpgaxon_top) through its pins only: the host model sends the
// downlink stream from host/hil.py on uart_rxd (replay mode + sample frames)
// and decodes uart_txd back into bytes; host/hil.py --check compares them with
// the Python model. The front end is absent (MISO low), as on a bare iCEBreaker.
module tb_top #(
  parameter int N_CH = 16
);

  localparam int DIV = 4; // 3 Mbaud at 12 MHz, 6 Mbaud at 24 MHz
  localparam real T_HALF = N_CH > 16 ? 20.833 : 41.667; // the PLL clock (24 MHz) is driven directly

  logic clk = 1'b0;
  logic uart_rxd = 1'b1;
  logic uart_txd;
  logic led_r_n, led_g_n;
  logic afe_cs_n, afe_sclk, afe_mosi;

  string fin_name, fout_name;
  int fin, fout;
  logic [7:0] b;
  int n_in = 0;
  int n_out = 0;
  logic sending = 1'b1;

  always #(T_HALF) clk = ~clk;

  fpgaxon_top #(
    .N_CH(N_CH),
    .BAUD_DIV(DIV)
  ) dut (
    .clk(clk),
    .btn_n(1'b1),
    .uart_txd(uart_txd),
    .uart_rxd(uart_rxd),
    .led_r_n(led_r_n),
    .led_g_n(led_g_n),
    .afe_cs_n(afe_cs_n),
    .afe_sclk(afe_sclk),
    .afe_mosi(afe_mosi),
    .afe_miso(1'b0)
  );

  task automatic tx_byte(input logic [7:0] d);
    logic [10:0] frame;
    frame = {2'b11, d, 1'b0}; // start, 8 data LSB first, stop, one idle bit
    for (int i = 0; i < 11; i++) begin
      uart_rxd = frame[i];
      repeat (DIV) @(posedge clk);
    end
  endtask

  // uplink receiver: find the start bit, sample each bit in its middle
  initial begin
    logic [7:0] r;
    forever begin
      @(negedge uart_txd);
      repeat (DIV / 2) @(posedge clk);
      if (uart_txd == 1'b0) begin
        for (int i = 0; i < 8; i++) begin
          repeat (DIV) @(posedge clk);
          r[i] = uart_txd;
        end
        repeat (DIV) @(posedge clk); // stop bit
        $fwrite(fout, "%02x\n", r);
        n_out++;
      end
    end
  end

  initial begin
    if (!$value$plusargs("in=%s", fin_name)) fin_name = "out/downlink.hex";
    if (!$value$plusargs("out=%s", fout_name)) fout_name = "out/top_out.hex";
    fin = $fopen(fin_name, "r");
    fout = $fopen(fout_name, "w");
    if (fin == 0) begin
      $display("ERROR: cannot open %s", fin_name);
      $finish;
    end
    repeat (400) @(posedge clk); // power-on reset
    while ($fscanf(fin, "%h\n", b) == 1) begin
      tx_byte(b);
      n_in++;
    end
    sending = 1'b0;
    repeat (200000) @(posedge clk); // drain
    $display("tb_top: %0d downlink bytes in, %0d uplink bytes out, AFE id_ok=%0d (no front end attached)",
             n_in, n_out, dut.afe_id_ok);
    $fclose(fout);
    $finish;
  end

endmodule
