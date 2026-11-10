`timescale 1ns/1ps

// afe_spi_master against a behavioural Intan RHD2216 model:
//   - result of each command returned two commands later
//   - WRITE stores registers, READ returns them, 40..44 = "INTAN", 63 = chip id 2
//   - CALIBRATE starts a 9-command window in which the chip ignores commands
// Checks: init sequence (register values, wait before CALIBRATE, 9 dummies),
// chip id detection, CS high time, and that every sample is tagged with the right
// channel in order with none missing.
module tb_afe_spi #(
  parameter int CH_BASE = 0
);

  localparam int N_CH = 16;
  localparam int CH_W = 4;
  localparam int FRAMES = 60;
  localparam real T_CLK = 83.333;

  logic clk = 1'b0;
  logic rst_n = 1'b0;
  logic cs_n;
  logic sclk;
  logic mosi;
  logic miso = 1'b0;
  logic m_valid;
  logic [CH_W-1:0] m_chan;
  logic [15:0] m_data;
  logic [15:0] dropped;
  logic init_done;
  logic id_ok;
  logic [7:0] chip_id;

  logic [15:0] rx;
  logic [15:0] tx;
  logic [15:0] pipe0 = 16'h0000; // result of the previous command
  logic [15:0] pipe1 = 16'h0000; // result of the command before that
  logic [15:0] res;
  logic [7:0] regs [64];
  logic [11:0] conv_count [64];
  logic [11:0] exp_count [N_CH];
  logic [CH_W-1:0] exp_ch = '0;
  int cal_left = 0;
  int n_cmd = 0;
  int cal_at = -1;
  int first_conv = -1;
  realtime t_last_write = 0;
  realtime t_cal = 0;
  realtime t_cs_up = 0;
  realtime min_cs_high = 1e9;
  int n = 0;
  int errors = 0;

  always #(T_CLK/2) clk = ~clk; // 12 MHz

  afe_spi_master #(
    .N_CH(N_CH),
    .CH_W(CH_W),
    .CLKS_PER_FRAME(600),
    .CH_BASE(CH_BASE)
  ) dut (
    .clk(clk),
    .rst_n(rst_n),
    .enable(1'b1),
    .cs_n(cs_n),
    .sclk(sclk),
    .mosi(mosi),
    .miso(miso),
    .m_valid(m_valid),
    .m_ready(1'b1),
    .m_chan(m_chan),
    .m_data(m_data),
    .dropped(dropped),
    .init_done(init_done),
    .id_ok(id_ok),
    .chip_id(chip_id),
    .z_en(1'b0),
    .z_on(1'b0),
    .z_chan('0),
    .z_scale(2'b01),
    .z_pol(1'b0),
    .m_z(),
    .m_ph()
  );

  initial begin
    for (int i = 0; i < 64; i++) begin
      regs[i] = 8'h00;
      conv_count[i] = '0;
    end
    for (int i = 0; i < N_CH; i++) exp_count[i] = '0;
    regs[40] = "I"; regs[41] = "N"; regs[42] = "T"; regs[43] = "A"; regs[44] = "N";
    regs[63] = 8'd2;
  end

  always @(negedge cs_n) begin
    if (rst_n) begin
      if ($realtime - t_cs_up < min_cs_high) min_cs_high = $realtime - t_cs_up;
    end
    tx = pipe1; // two commands later
    miso = tx[15];
  end

  always @(posedge sclk) begin
    if (!cs_n) rx = {rx[14:0], mosi};
  end

  always @(negedge sclk) begin
    if (!cs_n) begin
      tx = {tx[14:0], 1'b0};
      miso = tx[15];
    end
  end

  always @(posedge cs_n) begin
    t_cs_up = $realtime;
    if (rst_n) begin
      res = 16'h0000;
      if (cal_left > 0) begin
        cal_left = cal_left - 1; // ignored while calibrating
      end else begin
        case (rx[15:14])
          2'b00: begin
            res = {4'(rx[13:8] - 6'(CH_BASE)), conv_count[rx[13:8]]}; // {ch, count} -> checker sees tagging and order
            conv_count[rx[13:8]] = conv_count[rx[13:8]] + 1'b1;
            if (first_conv < 0) first_conv = n_cmd;
          end
          2'b01: begin
            if (rx == 16'h5500) begin
              cal_left = 9;
              cal_at = n_cmd;
              t_cal = $realtime;
            end
          end
          2'b10: begin
            regs[rx[13:8]] = rx[7:0];
            res = {8'hFF, rx[7:0]};
            t_last_write = $realtime;
          end
          2'b11: res = {8'h00, regs[rx[13:8]]};
        endcase
      end
      pipe1 = pipe0;
      pipe0 = res;
      n_cmd = n_cmd + 1;
    end
  end

  always @(posedge clk) begin
    if (m_valid) begin
      if (m_chan !== exp_ch || m_data !== {exp_ch, exp_count[exp_ch]}) begin
        errors = errors + 1;
        if (errors < 10) begin
          $display("MISMATCH sample %0d: got ch=%0d data=%h, expected ch=%0d data=%h",
                   n, m_chan, m_data, exp_ch, {exp_ch, exp_count[exp_ch]});
        end
      end
      exp_count[exp_ch] = exp_count[exp_ch] + 1'b1;
      exp_ch = exp_ch + 1'b1;
      n = n + 1;
    end
  end

  task automatic check(input bit cond, input string what);
    if (!cond) begin
      errors = errors + 1;
      $display("FAIL: %s", what);
    end
  endtask

  initial begin
    repeat (4) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;
    repeat (600*FRAMES) @(posedge clk);
    check(init_done, "init did not finish");
    check(id_ok, "chip id INTAN not recognised");
    check(chip_id == 8'd2, "chip id register 63 not read as 2");
    check(regs[4] == 8'hDB, "register 4 (twoscomp, DSP) wrong");
    check(regs[8] == 8'h16 && regs[12] == 8'h2C, "bandwidth registers wrong");
    check({regs[17], regs[16], regs[15], regs[14]} == 32'(((64'(1) << N_CH) - 1) << CH_BASE),
          $sformatf("amplifier power registers %02x %02x %02x %02x", regs[14], regs[15], regs[16], regs[17]));
    check(cal_at > 0 && t_cal - t_last_write >= 100_000.0, "CALIBRATE less than 100 us after the last WRITE");
    check(first_conv - cal_at > 9, "fewer than 9 dummy commands after CALIBRATE");
    check(min_cs_high >= 154.0, $sformatf("CS high time %0.1f ns < 154 ns", min_cs_high));
    check(dropped == 0, "samples dropped");
    check(n >= (FRAMES-6)*N_CH, $sformatf("too few samples (%0d)", n));
    if (errors == 0) begin
      $display("tb_afe_spi: PASS (%0d samples tagged in order, init + chip id ok, CS high >= %0.0f ns)",
               n, min_cs_high);
    end else begin
      $display("tb_afe_spi: FAIL (%0d samples, %0d errors)", n, errors);
    end
    $finish;
  end

endmodule
