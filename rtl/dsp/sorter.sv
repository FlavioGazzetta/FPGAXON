// On-chip spike sorting by nearest centroid (bit-exact model: sim/fpgaxon_sim/sorting.py).
//
// Each channel has K = 4 centroid slots {valid, peak, pos, width}, loaded by the
// host over the downlink after it has clustered a short recording. A spike gets
//   unit = argmin_k |peak - c.peak| + |pos - c.pos| + 16 |width - c.width|
// over the valid slots (lowest index on ties), or FF if none is valid. L1 distance:
// adders only, no multiplier.
//
// The sorter sits after the event FIFO, where events leave at the uplink's pace
// (one per 150+ clocks), so it can take 3 clocks per slot: read, absolute
// differences (registered), sum and compare. Start with the event fields stable;
// done pulses with the unit 12 clocks later.
module sorter #(
  parameter int N_CH = 16,
  parameter int CH_W = 4
)(

  input logic clk,
  input logic rst_n,

  input logic cw_en, // centroid write
  input logic [CH_W+1:0] cw_addr, // {chan, slot}
  input logic [40:0] cw_data, // {valid, peak[15:0], pos[15:0], width[7:0]}

  input logic start,
  input logic [CH_W-1:0] chan, // held stable until done
  input logic signed [15:0] peak,
  input logic signed [15:0] pos,
  input logic [7:0] width,

  output logic done,
  output logic [7:0] unit

);

  typedef enum logic [1:0] {IDLE, RD, ABS, CMP} state_t;

  state_t state;
  logic [40:0] cmem [4*N_CH];
  logic [40:0] rdata;
  logic [1:0] slot;
  logic [16:0] apk, apos;
  logic [8:0] aw;
  logic valid_q;
  logic [18:0] d_l1;
  logic [18:0] best_d;
  logic [7:0] best_u;
  logic better;

  always_ff @(posedge clk) begin
    if (cw_en) begin
      cmem[cw_addr] <= cw_data;
    end
    rdata <= cmem[{chan, slot}];
  end

  function automatic logic [16:0] absdiff17(input logic signed [15:0] a, input logic signed [15:0] b);
    logic signed [16:0] d;
    d = 17'(a) - 17'(b);
    absdiff17 = d[16] ? 17'(-d) : 17'(d);
  endfunction

  assign d_l1 = 19'(apk) + 19'(apos) + {6'b0, aw, 4'b0};
  assign better = valid_q && (best_u == 8'hFF || d_l1 < best_d);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= IDLE;
      done <= 1'b0;
    end else begin
      done <= 1'b0;
      case (state)
        IDLE: begin
          if (start) begin
            slot <= '0;
            best_u <= 8'hFF;
            best_d <= '1;
            state <= RD;
          end
        end
        RD: state <= ABS; // centroid {chan, slot} is read this clock
        ABS: begin
          apk <= absdiff17(peak, $signed(rdata[39:24]));
          apos <= absdiff17(pos, $signed(rdata[23:8]));
          aw <= (width >= rdata[7:0]) ? 9'(width - rdata[7:0]) : 9'(rdata[7:0] - width);
          valid_q <= rdata[40];
          state <= CMP;
        end
        CMP: begin
          if (better) begin
            best_d <= d_l1;
            best_u <= 8'(slot);
          end
          if (slot == 2'd3) begin
            unit <= better ? 8'd3 : best_u;
            done <= 1'b1;
            state <= IDLE;
          end else begin
            slot <= slot + 1'b1;
            state <= RD;
          end
        end
        default: state <= IDLE;
      endcase
    end
  end

endmodule
