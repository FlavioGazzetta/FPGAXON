`timescale 1ns/1ps

module tb_afe_spi;

  localparam int N_CH = 16;
  localparam int CH_W = 4;
  localparam int FRAMES = 50;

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

  logic [15:0] rx;
  logic [15:0] tx;
  logic [15:0] result = 16'hDEAD;
  logic [11:0] conv_count [N_CH]; // conversions done per channel by the AFE model
  logic [11:0] exp_count [N_CH]; // samples seen per channel by the checker
  logic [CH_W-1:0] exp_ch = '0;
  int n = 0;
  int errors = 0;

  always #41.667 clk = ~clk; // 12 MHz

  afe_spi_master #(
    .N_CH(N_CH),
    .CH_W(CH_W),
    .CLKS_PER_FRAME(600)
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
    .dropped(dropped)
  );

  initial begin
    for (int i = 0; i < N_CH; i++) begin
      conv_count[i] = '0;
      exp_count[i] = '0;
    end
  end

  always @(negedge cs_n) begin // AFE model, SPI mode 0 -> returns the previous conversion
    tx = result;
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
    if (rst_n) begin // cs_n settling high at time 0 is not a conversion
      result = {rx[11:8], conv_count[rx[11:8]]}; // {ch, count} -> checker can see tagging and order
      conv_count[rx[11:8]] = conv_count[rx[11:8]] + 1'b1;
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

  initial begin
    repeat (4) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;
    repeat (600*FRAMES) @(posedge clk);
    if (errors == 0 && n >= (FRAMES-1)*N_CH - 1 && dropped == 0) begin // first scan starts one frame in, first word is empty
      $display("tb_afe_spi: PASS (%0d samples, ordering and tagging correct)", n);
    end else begin
      $display("tb_afe_spi: FAIL (%0d samples, %0d errors, %0d dropped)", n, errors, dropped);
    end
    $finish;
  end

endmodule
