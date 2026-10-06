module sync_fifo #(
  parameter int DATA_W = 52,
  parameter int DEPTH = 64,
  parameter int PTR_W = $clog2(DEPTH)
)(

  input logic clk,
  input logic rst_n,

  input logic wr_en,
  input logic [DATA_W-1:0] din,
  input logic rd_en,
  output logic [DATA_W-1:0] dout, // registered -> valid the clock after rd_en

  output logic empty,
  output logic full,
  output logic [15:0] overflows // writes dropped while full

);

  logic [DATA_W-1:0] fifo [DEPTH];

  logic [PTR_W:0] wptr; // extra top bit tells full from empty
  logic [PTR_W:0] rptr;
  logic push;
  logic pop;

  assign push = wr_en && !full;
  assign pop = rd_en && !empty;
  assign empty = wptr == rptr;
  assign full = wptr[PTR_W] != rptr[PTR_W] && wptr[PTR_W-1:0] == rptr[PTR_W-1:0];

  always_ff @(posedge clk) begin
    if (push) begin
      fifo[wptr[PTR_W-1:0]] <= din;
    end
    if (pop) begin
      dout <= fifo[rptr[PTR_W-1:0]];
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      wptr <= '0;
    end else if (push) begin
      wptr <= wptr + 1'b1;
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rptr <= '0;
    end else if (pop) begin
      rptr <= rptr + 1'b1;
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      overflows <= '0;
    end else if (wr_en && full && overflows != '1) begin
      overflows <= overflows + 1'b1;
    end
  end

endmodule
