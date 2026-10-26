// Formal harness for rtl/common/sync_fifo.sv against a reference queue:
// data comes out in order and unchanged, empty and full are exact, and a push
// into a full FIFO is dropped. Proven for all time (ABC PDR, formal/fifo.sby).
module fifo_formal (
  input logic clk
);

  localparam int D = 4;

  (* anyseq *) logic wr_en;
  (* anyseq *) logic rd_en;
  (* anyseq *) logic [7:0] din;
  logic [7:0] dout;
  logic empty, full;
  logic [15:0] overflows;

  logic rst_n = 1'b0;
  always_ff @(posedge clk) rst_n <= 1'b1;

  sync_fifo #(.DATA_W(8), .DEPTH(D)) dut (
    .clk(clk), .rst_n(rst_n), .wr_en(wr_en), .din(din), .rd_en(rd_en),
    .dout(dout), .empty(empty), .full(full), .overflows(overflows)
  );

  logic [7:0] q [D];
  logic [2:0] n = '0;
  logic [7:0] expect_q;
  logic check = 1'b0;
  logic push, pop;

  assign push = wr_en && n != 3'(D);
  assign pop = rd_en && n != 3'd0;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      n <= '0;
      check <= 1'b0;
    end else begin
      check <= pop;
      if (pop) expect_q <= q[0];
      // shift-register queue model
      for (int i = 0; i < D; i++) begin
        if (pop) begin
          if (i < D - 1) q[i] <= (push && 3'(i + 1) == n) ? din : q[i + 1];
          else q[i] <= din;
        end else if (push && 3'(i) == n) begin
          q[i] <= din;
        end
      end
      n <= n + 3'(push) - 3'(pop);
    end
  end

  always_comb begin
    if (rst_n) begin
      assert (empty == (n == 3'd0));
      assert (full == (n == 3'(D)));
      assert (n <= 3'(D));
    end
  end

  always_ff @(posedge clk) begin
    if (rst_n && check) assert (dout == expect_q);
  end

endmodule
