`timescale 1ns/1ps

// Downlink: UART bits -> uart_rx -> cmd_dec. Four valid register writes are mixed
// with a frame whose CRC is wrong, a junk frame and a truncated frame; only the
// valid ones may change the configuration, each with one ACK.
module tb_cmd;

  localparam int N = 43;

  logic clk = 1'b0;
  logic rst_n = 1'b0;
  logic rx = 1'b1;
  logic b_valid;
  logic [7:0] b_data;
  logic ferr;
  logic [7:0] thr_mult;
  logic car_en, lfp_en, sbp_en, spk_en;
  logic [15:0] ch_mask; // default N_CH = 16
  logic ack_req;
  logic [7:0] ack_addr, ack_data;
  logic [7:0] cmd_errors;
  logic replay_en;
  logic r_valid;
  logic [3:0] r_chan;
  logic [15:0] r_data;
  int n_ack = 0;
  int errors = 0;
  logic [7:0] seq [N] = '{
    8'h02, 8'h10, 8'h04, 8'h60, 8'he3, 8'h59, 8'h00,                  // thr_mult = 60
    8'h02, 8'h10, 8'h04, 8'h24, 8'hab, 8'h9d, 8'h00,                  // thr_mult = 20, one bit flipped -> CRC error
    8'h06, 8'h10, 8'h02, 8'h0f, 8'h18, 8'h72, 8'h00,                  // ch_mask[7:0] = 0F
    8'h13, 8'h37, 8'h42, 8'h00,                                       // junk
    8'h03, 8'h10, 8'h03, 8'h03, 8'hda, 8'hac, 8'h00,                  // ch_mask[15:8] = 00
    8'h02, 8'h10, 8'h04, 8'h00,                                       // truncated
    8'h06, 8'h10, 8'h01, 8'h0b, 8'h0d, 8'ha5, 8'h00};                 // ctrl = 0B (SBP off)

  always #41.667 clk = ~clk; // 12 MHz

  uart_rx #(.CLKS_PER_BIT(12)) urx (
    .clk(clk), .rst_n(rst_n), .rx(rx), .m_valid(b_valid), .m_data(b_data), .frame_err(ferr));

  cmd_dec dut (
    .clk(clk), .rst_n(rst_n), .s_valid(b_valid), .s_data(b_data),
    .thr_mult(thr_mult), .car_en(car_en), .lfp_en(lfp_en), .sbp_en(sbp_en), .spk_en(spk_en),
    .ch_mask(ch_mask), .replay_en(replay_en), .m_valid(r_valid), .m_ready(1'b1), .m_chan(r_chan),
    .m_data(r_data), .cw_en(), .cw_addr(), .cw_data(), .ack_req(ack_req), .ack_addr(ack_addr), .ack_data(ack_data),
    .cmd_errors(cmd_errors));

  task automatic send_byte(input logic [7:0] b);
    rx = 1'b0;                       // start bit, 1 us at 1 Mbaud
    #1000;
    for (int i = 0; i < 8; i++) begin
      rx = b[i];
      #1000;
    end
    rx = 1'b1;                       // stop bit + a little idle
    #1300;
  endtask

  always @(posedge clk) begin
    if (ack_req) n_ack = n_ack + 1;
    if (ferr) begin
      errors = errors + 1;
      $display("FAIL: UART framing error");
    end
  end

  initial begin
    #500;
    rst_n = 1'b1;
    #2000;
    if (thr_mult != 8'd107 || ch_mask != 16'hFFFF || !car_en || !sbp_en) begin
      errors = errors + 1;
      $display("FAIL: reset values");
    end
    foreach (seq[i]) send_byte(seq[i]);
    #5000;
    if (thr_mult != 8'h60) begin errors++; $display("FAIL: thr_mult = %h", thr_mult); end
    if (ch_mask != 16'h000F) begin errors++; $display("FAIL: ch_mask = %h", ch_mask); end
    if ({spk_en, sbp_en, lfp_en, car_en} != 4'hB) begin errors++; $display("FAIL: ctrl"); end
    if (n_ack != 4) begin errors++; $display("FAIL: %0d ACKs, expected 4", n_ack); end
    if (cmd_errors != 8'd3) begin errors++; $display("FAIL: cmd_errors = %0d, expected 3", cmd_errors); end
    if (errors == 0) $display("tb_cmd: PASS (4 writes applied and acknowledged, 3 bad frames rejected)");
    else $display("tb_cmd: FAIL (%0d errors)", errors);
    $finish;
  end

endmodule
