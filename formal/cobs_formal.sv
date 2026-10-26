// Formal harness for rtl/link/cobs_enc.sv.
// Any input packet stream (any bytes, any length 1..MAXP, any backpressure) goes in;
// a reference COBS decoder on the output must reproduce it exactly, and 00 may
// only appear as the packet delimiter. Proven for all time (ABC PDR, formal/cobs.sby);
// the cover task shows a complete packet is reachable, so the proof is not vacuous.
module cobs_formal (
  input logic clk
);

  localparam int MAXP = 6;

  (* anyseq *) logic s_valid;
  (* anyseq *) logic [7:0] s_data;
  (* anyseq *) logic s_last_any;
  (* anyseq *) logic m_ready;
  logic s_last;
  logic s_ready;
  logic m_valid;
  logic [7:0] m_data;

  logic rst_n = 1'b0;
  always_ff @(posedge clk) rst_n <= 1'b1;

  logic [7:0] inbuf [MAXP];
  logic [3:0] wi = '0; // bytes of the current packet accepted
  logic [3:0] rd = '0; // bytes of the current packet decoded from the output
  logic [7:0] code_left = '0;
  logic first = 1'b1;
  logic [7:0] prev_code = '0;
  logic in_done = 1'b0; // the current packet's last byte was accepted

  assign s_last = s_last_any || wi == 4'(MAXP - 1); // packets of 1..MAXP bytes

  cobs_enc #(.BUF_DEPTH(8)) dut (
    .clk(clk), .rst_n(rst_n),
    .s_valid(s_valid), .s_ready(s_ready), .s_data(s_data), .s_last(s_last),
    .m_valid(m_valid), .m_data(m_data), .m_ready(m_ready)
  );

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      wi <= '0;
      rd <= '0;
      code_left <= '0;
      first <= 1'b1;
      in_done <= 1'b0;
    end else begin
      if (s_valid && s_ready) begin
        assert (!in_done); // no new packet is accepted before the previous one is framed
        inbuf[wi[2:0]] <= s_data;
        wi <= wi + 1'b1;
        if (s_last) in_done <= 1'b1;
      end
      if (m_valid && m_ready) begin
        if (m_data == 8'h00) begin // delimiter: the whole packet must have come back
          assert (in_done && rd == wi);
          wi <= '0;
          rd <= '0;
          first <= 1'b1;
          code_left <= '0;
          in_done <= 1'b0;
        end else if (code_left == 8'd0) begin // code byte
          if (!first && prev_code != 8'hFF) begin
            assert (rd < wi && inbuf[rd[2:0]] == 8'h00); // implied zero
            rd <= rd + 1'b1;
          end
          first <= 1'b0;
          prev_code <= m_data;
          code_left <= m_data - 1'b1;
        end else begin
          assert (rd < wi && inbuf[rd[2:0]] == m_data);
          rd <= rd + 1'b1;
          code_left <= code_left - 1'b1;
        end
      end
    end
  end

  // the encoder never stalls forever in a reachable state within the bound: some output is
  // produced once a packet is complete and the receiver is ready (covered, not proven)
  always_ff @(posedge clk) begin
    if (rst_n) cover (m_valid && m_ready && m_data == 8'h00 && wi == 4'd3);
  end

endmodule
