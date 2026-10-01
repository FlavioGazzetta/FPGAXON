// uart_tx.v - 8N1 transmitter with ready/valid byte input
// On the FPGA prototype this is the uplink; on the implant it is replaced
// by the radio / backscatter modem interface.
`default_nettype none

module uart_tx #(
    parameter integer CLKS_PER_BIT = 12      // 12 MHz / 12 = 1 Mbaud
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       s_valid,
    output wire       s_ready,
    input  wire [7:0] s_data,
    output reg        tx
);
    reg [9:0]  sh;
    reg [3:0]  nbits;
    reg [$clog2(CLKS_PER_BIT+1)-1:0] cnt;

    assign s_ready = (nbits == 0);

    always @(posedge clk) begin
        if (rst) begin
            tx    <= 1'b1;
            nbits <= 0;
            cnt   <= 0;
        end else if (nbits == 0) begin
            if (s_valid) begin
                sh    <= {1'b1, s_data, 1'b0};   // stop, data (LSB first), start
                nbits <= 4'd10;
                cnt   <= 0;
            end
        end else begin
            tx <= sh[0];
            if (cnt == CLKS_PER_BIT-1) begin
                cnt   <= 0;
                sh    <= {1'b1, sh[9:1]};
                nbits <= nbits - 1'b1;
            end else
                cnt <= cnt + 1'b1;
        end
    end
endmodule

`default_nettype wire
