`timescale 1ns/1ps

module tb_uart_tx;

  localparam int CLKS_PER_BIT = 12;
  localparam int N_BYTES = 64;

  logic clk = 1'b0;
  logic rst_n = 1'b0;
  logic s_valid = 1'b0;
  logic s_ready;
  logic [7:0] s_data = '0;
  logic tx;

  logic [7:0] sent [N_BYTES];
  logic [7:0] got;
  int n_sent = 0;
  int n_got = 0;
  int errors = 0;

  always #41.667 clk = ~clk;

  uart_tx #(
    .CLKS_PER_BIT(CLKS_PER_BIT)
  ) dut (
    .clk(clk),
    .rst_n(rst_n),
    .s_valid(s_valid),
    .s_ready(s_ready),
    .s_data(s_data),
    .tx(tx)
  );

  always @(posedge clk) begin // back-to-back bytes -> also checks stop bit to next start bit
    if (s_valid && s_ready) begin
      sent[n_sent] = s_data;
      n_sent = n_sent + 1;
    end
    if (rst_n && (!s_valid || s_ready)) begin
      s_valid <= n_sent < N_BYTES;
      s_data <= 8'($urandom);
    end
  end

  initial begin // receiver samples the middle of every bit
    wait (rst_n);
    while (n_got < N_BYTES) begin
      @(negedge tx);
      repeat (CLKS_PER_BIT/2) @(posedge clk);
      if (tx !== 1'b0) errors = errors + 1; // start bit
      for (int b = 0; b < 8; b++) begin
        repeat (CLKS_PER_BIT) @(posedge clk);
        got[b] = tx;
      end
      repeat (CLKS_PER_BIT) @(posedge clk);
      if (tx !== 1'b1) errors = errors + 1; // stop bit
      if (got !== sent[n_got]) begin
        errors = errors + 1;
        $display("MISMATCH byte %0d: got %h expected %h", n_got, got, sent[n_got]);
      end
      n_got = n_got + 1;
    end
    $display("tb_uart_tx: %s (%0d bytes, %0d errors)", errors == 0 ? "PASS" : "FAIL", n_got, errors);
    $finish;
  end

  initial begin
    repeat (4) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;
    repeat (N_BYTES*CLKS_PER_BIT*12) @(posedge clk);
    $display("tb_uart_tx: FAIL (timeout, %0d bytes)", n_got);
    $finish;
  end

endmodule
