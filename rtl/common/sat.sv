module sat #(
  parameter int IN_W = 24,
  parameter int OUT_W = 16
)(
  input logic signed [IN_W-1:0] in,
  output logic signed [OUT_W-1:0] out
);

  localparam logic signed [IN_W-1:0] MAX = IN_W'((1 << (OUT_W-1)) - 1);
  localparam logic signed [IN_W-1:0] MIN = -IN_W'(1 << (OUT_W-1));

  always_comb begin
    if (in > MAX) begin
      out = OUT_W'(MAX);
    end else if (in < MIN) begin
      out = OUT_W'(MIN);
    end else begin
      out = OUT_W'(in); // in range -> the bottom OUT_W bits are the value
    end
  end

endmodule
