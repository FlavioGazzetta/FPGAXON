`timescale 1ns/1ps

// Electrode impedance sweep through the full chip's pins (fpgaxon_top):
// the host model sends the zcheck command (host/zcheck.py) on uart_rxd, a
// behavioural RHD2216 on the SPI pins answers, and the uplink is decoded from
// uart_txd. The RHD model implements registers 5..7 like the datasheet's test
// circuit: while Zcheck en and DAC power are set, the selected channel's
// conversion returns gain[ch] x (DAC step just written) + noise, i.e. the
// current through the series capacitor into a resistive electrode, and
// is logged (ch dac code) so host/zcheck.py --check can recompute the lock-in.
// Checks here: register 5 settings, DAC power off afterwards, scan resumed.
module tb_zcheck #(
  parameter int N_CH = 16
);

  localparam int DIV = 4;
  localparam real T_HALF = N_CH > 16 ? 20.833 : 41.667;

  logic clk = 1'b0;
  logic uart_rxd = 1'b1;
  logic uart_txd;
  logic led_r_n, led_g_n;
  logic afe_cs_n, afe_sclk, afe_mosi;
  logic afe_miso = 1'b0;

  string fin_name, fout_name, flog_name;
  int fin, fout, flog;
  logic [7:0] b;
  int n_out = 0;
  int errors = 0;

  // RHD model state
  logic [15:0] rx, tx, res;
  logic [15:0] pipe0 = '0, pipe1 = '0;
  logic [7:0] regs [64];
  logic [7:0] dac_prev = 8'h80;
  int cal_left = 0;
  int n_z = 0; // impedance conversions
  int n_norm_after = 0; // ordinary conversions after the sweep
  int seen_on = 0; // register 5 written with the expected test setting
  int sel_seen [64];
  logic sweep_over = 1'b0;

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
    .afe_miso(afe_miso)
  );

  function automatic int gain(input int ch);
    gain = 15 + 31 * ch; // codes per DAC step: 15 .. 480 (16 ch) -> up to 19 k codes
  endfunction

  initial begin
    for (int i = 0; i < 64; i++) begin
      regs[i] = 8'h00;
      sel_seen[i] = 0;
    end
    regs[40] = "I"; regs[41] = "N"; regs[42] = "T"; regs[43] = "A"; regs[44] = "N";
    regs[63] = 8'd2;
  end

  always @(negedge afe_cs_n) begin
    tx = pipe1;
    afe_miso = tx[15];
  end
  always @(posedge afe_sclk) if (!afe_cs_n) rx = {rx[14:0], afe_mosi};
  always @(negedge afe_sclk) begin
    if (!afe_cs_n) begin
      tx = {tx[14:0], 1'b0};
      afe_miso = tx[15];
    end
  end

  always @(posedge afe_cs_n) begin
    res = 16'h0000;
    if (cal_left > 0) begin
      cal_left = cal_left - 1;
    end else begin
      case (rx[15:14])
        2'b00: begin
          if (regs[5][0] && regs[5][6] && rx[13:8] == regs[7][5:0]) begin
            int v;
            v = gain(int'(rx[13:8])) * (int'(regs[6]) - int'(dac_prev))
                + int'($urandom % 33) - 16; // +-16 codes of noise
            res = 16'(v);
            $fwrite(flog, "%0d %0d %0d\n", rx[13:8], regs[6], $signed(res));
            n_z++;
          end else begin
            res = 16'(($urandom % 41) - 20); // quiet recording
            if (sweep_over) n_norm_after++;
          end
        end
        2'b01: if (rx == 16'h5500) cal_left = 9;
        2'b10: begin
          if (rx[13:8] == 6'd6) dac_prev = regs[6];
          regs[rx[13:8]] = rx[7:0];
          if (rx[13:8] == 6'd5 && rx[7:0] == 8'h49) seen_on++;
          if (rx[13:8] == 6'd7 && regs[5][0]) sel_seen[rx[5:0]]++;
          res = {8'hFF, rx[7:0]};
        end
        2'b11: res = {8'h00, regs[rx[13:8]]};
      endcase
    end
    pipe1 = pipe0;
    pipe0 = res;
  end

  task automatic tx_byte(input logic [7:0] d);
    logic [10:0] frame;
    frame = {2'b11, d, 1'b0};
    for (int i = 0; i < 11; i++) begin
      uart_rxd = frame[i];
      repeat (DIV) @(posedge clk);
    end
  endtask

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
        repeat (DIV) @(posedge clk);
        $fwrite(fout, "%02x\n", r);
        n_out++;
      end
    end
  end

  task automatic check(input bit cond, input string what);
    if (!cond) begin
      errors++;
      $display("FAIL: %s", what);
    end
  endtask

  initial begin
    int clk_per_frame;
    clk_per_frame = N_CH > 16 ? 1200 : 600;
    if (!$value$plusargs("in=%s", fin_name)) fin_name = "out/zcheck_downlink.hex";
    if (!$value$plusargs("out=%s", fout_name)) fout_name = "out/zcheck_out.hex";
    if (!$value$plusargs("log=%s", flog_name)) flog_name = "out/zcheck_log.txt";
    fin = $fopen(fin_name, "r");
    fout = $fopen(fout_name, "w");
    flog = $fopen(flog_name, "w");
    if (fin == 0) begin
      $display("ERROR: cannot open %s", fin_name);
      $finish;
    end
    wait (dut.afe_id_ok);
    repeat (clk_per_frame * 10) @(posedge clk);
    while ($fscanf(fin, "%h\n", b) == 1) tx_byte(b);
    wait (dut.z_en);
    wait (!dut.z_en);
    sweep_over = 1'b1;
    repeat (clk_per_frame * 20) @(posedge clk);
    check(seen_on > 0, "register 5 never set to DAC power + 1 pF + Zcheck en (0x49)");
    check(regs[5] == 8'h00, $sformatf("register 5 = %02x after the sweep (test circuit left on)", regs[5]));
    for (int c = 0; c < N_CH; c++) check(sel_seen[c] > 0, $sformatf("channel %0d never selected", c));
    check(n_norm_after >= 10 * N_CH, "channel scan did not resume after the sweep");
    repeat (20000) @(posedge clk); // drain the uplink
    $display("tb_zcheck: %0d impedance conversions, %0d uplink bytes, scan resumed with %0d conversions, %0d errors",
             n_z, n_out, n_norm_after, errors);
    $fclose(fout);
    $fclose(flog);
    if (errors != 0) $display("RESULT: FAIL");
    $finish;
  end

endmodule
