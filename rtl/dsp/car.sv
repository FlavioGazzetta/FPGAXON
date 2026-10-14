// Common-average reference (Ludwig et al. 2009): subtract the mean of all
// channels of a frame from each of its samples, which removes noise and motion
// artifacts that are common to the array (reference electrode, EMG, cable movement).
//
// A frame is collected in one bank while the previous frame is read out of the
// other, so the output is one frame late (timestamps are unaffected because the
// DSP counts the frames it processes). N_CH must be a power of two: the mean is
// a shift. With en = 0 samples pass through unchanged (same latency).
module car #(
  parameter int N_CH = 16,
  parameter int CH_W = 4
)(

  input logic clk,
  input logic rst_n,
  input logic en,

  input logic s_valid,
  output logic s_ready,
  input logic [CH_W-1:0] s_chan, // channels arrive in order 0..N_CH-1
  input logic signed [15:0] s_data,

  output logic m_valid,
  input logic m_ready,
  output logic [CH_W-1:0] m_chan,
  output logic signed [15:0] m_data,

  output logic [15:0] overruns // should stay 0: input is stalled instead

);

  localparam int L = $clog2(N_CH);
  localparam int SUM_W = 16 + L;

  logic signed [15:0] mem [2*N_CH];
  logic wbank; // bank being filled
  logic signed [SUM_W-1:0] sum;
  logic signed [SUM_W-1:0] sum_n;
  logic signed [15:0] mean;
  logic busy; // reading out a frame
  logic [CH_W:0] rch; // next channel to read
  logic rd_pend; // a read was issued, data valid this clock
  logic [CH_W-1:0] ch_q;
  logic signed [15:0] rdata;
  logic signed [16:0] diff;
  logic in_xfer;
  logic frame_in;
  logic can_read;

  // the last channel of a frame waits until the previous frame has been read out
  assign s_ready = !(busy && s_chan == CH_W'(N_CH-1));
  assign in_xfer = s_valid && s_ready;
  assign frame_in = in_xfer && s_chan == CH_W'(N_CH-1);
  assign sum_n = sum + SUM_W'(s_data);
  assign can_read = busy && rch != (CH_W+1)'(N_CH) && (!m_valid || m_ready) && !rd_pend;

  always_ff @(posedge clk) begin
    if (in_xfer) begin
      mem[{wbank, s_chan}] <= s_data;
    end
    rdata <= mem[{!wbank, rch[CH_W-1:0]}];
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      wbank <= 1'b0;
      sum <= '0;
      busy <= 1'b0;
      rch <= '0;
      rd_pend <= 1'b0;
      m_valid <= 1'b0;
      overruns <= '0;
    end else begin
      if (in_xfer) begin
        sum <= frame_in ? '0 : sum_n;
      end
      if (frame_in) begin
        wbank <= !wbank;
        mean <= en ? 16'(sum_n >>> L) : '0;
        busy <= 1'b1;
        rch <= '0;
        if (busy && overruns != '1) begin
          overruns <= overruns + 1'b1;
        end
      end
      rd_pend <= can_read;
      if (can_read) begin
        ch_q <= rch[CH_W-1:0];
        rch <= rch + 1'b1;
      end
      if (m_valid && m_ready) begin
        m_valid <= 1'b0;
      end
      if (rd_pend) begin
        m_valid <= 1'b1;
        m_chan <= ch_q;
        m_data <= (diff > 17'sd32767) ? 16'sh7FFF : ((diff < -17'sd32768) ? 16'sh8000 : diff[15:0]);
        if (ch_q == CH_W'(N_CH-1) && !frame_in) begin
          busy <= 1'b0;
        end
      end
    end
  end

  assign diff = 17'(rdata) - 17'(mean);

endmodule
