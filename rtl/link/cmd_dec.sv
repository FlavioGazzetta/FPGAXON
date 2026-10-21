// Downlink command decoder and configuration registers.
//
// Commands use the same framing as the uplink: payload + CRC-16/CCITT-FALSE,
// COBS encoded, terminated by 00. Payload of a register write:
//   10 addr data
// A frame with a bad CRC, a COBS error or an unknown layout is ignored (counted
// in cmd_errors), so a corrupted command can never change the configuration.
// Every accepted write raises ack_req with the register and its new value; the
// packetizer answers with an ACK packet (04 addr data).
//
// Registers (reset values keep the chip in its default configuration):
//   00 thr_mult        threshold = thr_mult/16 x median|hp|        107 (4.5 sigma)
//   01 ctrl            bit0 CAR, bit1 LFP, bit2 SBP, bit3 spikes   0F
//   02 ch_mask[7:0]    spike events per channel                    FF
//   03 ch_mask[15:8]                                               FF
module cmd_dec #(
  parameter int MAX_LEN = 8 // longest accepted payload + CRC
)(

  input logic clk,
  input logic rst_n,

  input logic s_valid, // received bytes
  input logic [7:0] s_data,

  output logic [7:0] thr_mult,
  output logic car_en,
  output logic lfp_en,
  output logic sbp_en,
  output logic spk_en,
  output logic [15:0] ch_mask,

  output logic ack_req, // one clock per accepted write
  output logic [7:0] ack_addr,
  output logic [7:0] ack_data,
  output logic [7:0] cmd_errors

);

  localparam int L_W = $clog2(MAX_LEN + 1);

  logic [7:0] code_left; // bytes left in the current COBS block
  logic block_zero; // a 00 follows the current block (code < FF)
  logic [L_W-1:0] len; // decoded bytes so far
  logic overflow;
  logic [7:0] b0, b1, b2; // first payload bytes
  logic [15:0] crc;
  logic [7:0] last1, last2; // last two decoded bytes (CRC)
  logic [15:0] crc_at2; // CRC over everything before the last two bytes
  logic [15:0] crc_prev;
  logic frame_end;

  assign frame_end = s_valid && s_data == 8'h00;

  function automatic logic [15:0] crc_step(input logic [15:0] c, input logic [7:0] d);
    logic [15:0] x;
    x = c ^ {d, 8'h00};
    for (int i = 0; i < 8; i++) begin
      x = x[15] ? {x[14:0], 1'b0} ^ 16'h1021 : {x[14:0], 1'b0};
    end
    crc_step = x;
  endfunction

  // COBS decode: data bytes pass through; when a new code byte arrives, the block
  // before it ended in an implied 00 (unless its code was FF)
  logic push;
  logic [7:0] push_d;

  always_comb begin
    push = 1'b0;
    push_d = s_data;
    if (s_valid && s_data != 8'h00) begin
      if (code_left != 8'd0) begin
        push = 1'b1;
      end else if (block_zero) begin
        push = 1'b1;
        push_d = 8'h00;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n || frame_end) begin
      code_left <= '0;
      block_zero <= 1'b0;
    end else if (s_valid) begin
      if (code_left == 8'd0) begin // code byte
        code_left <= s_data - 1'b1;
        block_zero <= s_data != 8'hFF;
      end else begin
        code_left <= code_left - 1'b1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n || frame_end) begin
      len <= '0;
      overflow <= 1'b0;
      crc <= 16'hFFFF;
      crc_prev <= 16'hFFFF;
      crc_at2 <= 16'hFFFF;
    end else if (push) begin
      if (len == L_W'(MAX_LEN)) begin
        overflow <= 1'b1;
      end else begin
        len <= len + 1'b1;
        case (len)
          L_W'(0): b0 <= push_d;
          L_W'(1): b1 <= push_d;
          L_W'(2): b2 <= push_d;
          default: ;
        endcase
        last2 <= last1;
        last1 <= push_d;
        crc_at2 <= crc_prev;
        crc_prev <= crc;
        crc <= crc_step(crc, push_d);
      end
    end
  end

  // a frame ends: 3-byte write + 2 CRC bytes, CRC over the first 3 must match
  logic good;
  assign good = frame_end && !overflow && code_left == 8'd0 && len == L_W'(5) && b0 == 8'h10
                && crc_at2 == {last2, last1};

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      thr_mult <= 8'd107;
      {spk_en, sbp_en, lfp_en, car_en} <= 4'hF;
      ch_mask <= 16'hFFFF;
      ack_req <= 1'b0;
      cmd_errors <= '0;
    end else begin
      ack_req <= 1'b0;
      if (good) begin
        ack_req <= 1'b1;
        ack_addr <= b1;
        ack_data <= b2;
        case (b1)
          8'h00: thr_mult <= b2;
          8'h01: {spk_en, sbp_en, lfp_en, car_en} <= b2[3:0];
          8'h02: ch_mask[7:0] <= b2;
          8'h03: ch_mask[15:8] <= b2;
          default: ;
        endcase
      end else if (frame_end && len != '0 && cmd_errors != '1) begin
        cmd_errors <= cmd_errors + 1'b1;
      end
    end
  end

endmodule
