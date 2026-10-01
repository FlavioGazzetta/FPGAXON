// sync_fifo.v - single-clock FIFO, registered read (dout valid 1 cycle after rd)
// Writes while full are dropped and counted (overflow is a status, not an error).
`default_nettype none

module sync_fifo #(
    parameter integer W     = 52,
    parameter integer DEPTH = 64,
    parameter integer AW    = $clog2(DEPTH)
) (
    input  wire         clk,
    input  wire         rst,
    input  wire         wr,
    input  wire [W-1:0] din,
    input  wire         rd,
    output reg  [W-1:0] dout,
    output wire         empty,
    output wire         full,
    output reg  [15:0]  overflows
);
    reg [W-1:0] mem [0:DEPTH-1];
    reg [AW:0]  wp, rp;

    assign empty = (wp == rp);
    assign full  = (wp[AW] != rp[AW]) && (wp[AW-1:0] == rp[AW-1:0]);

    always @(posedge clk) begin
        if (wr && !full) mem[wp[AW-1:0]] <= din;
        if (rd && !empty) dout <= mem[rp[AW-1:0]];
    end

    always @(posedge clk) begin
        if (rst) begin
            wp <= 0;
            rp <= 0;
            overflows <= 16'd0;
        end else begin
            if (wr && !full) wp <= wp + 1'b1;
            if (wr && full && overflows != 16'hffff) overflows <= overflows + 1'b1;
            if (rd && !empty) rp <= rp + 1'b1;
        end
    end
endmodule

`default_nettype wire
