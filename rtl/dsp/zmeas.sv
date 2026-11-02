// Electrode impedance sweep (bit-exact model: sim/fpgaxon_sim/impedance.py).
//
// start (a downlink write, cfg = {pol, scale[1:0]}) steps through every channel:
// the front end switches to impedance frames for that channel (afe_spi_master,
// z_* outputs), SETTLE samples are discarded while the electrode and filters
// settle, then MEAS samples are demodulated by a lock-in against the DAC sine:
//   I = sum x cos(2 pi k / 20),  Q = sum x sin(2 pi k / 20)   (tables x 127)
// and {chan, I >>> 4, Q >>> 4} is handed to the packetizer (IMPEDANCE packet).
// Afterwards the test circuit is switched off for one frame and the scan resumes.
// The two 16 x 8 products map to iCE40 SB_MAC16 DSP blocks (synth_ice40 -dsp);
// the 36-bit sums stay in logic. The result is read straight from the
// accumulators while r_valid is high (the packetizer latches it).
module zmeas #(
  parameter int N_CH = 16,
  parameter int CH_W = 4,
  parameter int SETTLE = 200,
  parameter int MEAS = 800
)(

  input logic clk,
  input logic rst_n,

  input logic start,
  input logic [2:0] cfg, // {pol, scale[1:0]}

  input logic s_valid, // front-end samples (all of them, only m_z ones are used)
  input logic s_z,
  input logic [CH_W-1:0] s_chan,
  input logic [4:0] s_ph,
  input logic [15:0] s_data,

  output logic z_en,
  output logic z_on,
  output logic [CH_W-1:0] z_chan,
  output logic [1:0] z_scale,
  output logic z_pol,

  output logic r_valid, // one clock per channel, with:
  output logic [7:0] r_chan,
  output logic [31:0] r_i,
  output logic [31:0] r_q

);

  localparam int CNT_W = $clog2(SETTLE + MEAS + 1);

  typedef enum logic [2:0] {IDLE, SETTLE_S, MEAS_S, MAC, DONE, NEXT, EXIT} state_t;

  state_t state;
  logic [CNT_W-1:0] cnt;
  logic [1:0] exit_cnt;
  logic signed [35:0] acc_i, acc_q;
  logic signed [15:0] xq;
  logic signed [7:0] rc, rs; // reference values for xq
  logic take;

  // round(127 cos(2 pi k / 20)); sin(k) = cos(k - 5)
  function automatic logic [7:0] cos_tab(input logic [4:0] k);
    case (k)
      5'd0: cos_tab = 8'd127;
      5'd1, 5'd19: cos_tab = 8'd121;
      5'd2, 5'd18: cos_tab = 8'd103;
      5'd3, 5'd17: cos_tab = 8'd75;
      5'd4, 5'd16: cos_tab = 8'd39;
      5'd5, 5'd15: cos_tab = 8'd0;
      5'd6, 5'd14: cos_tab = -8'sd39;
      5'd7, 5'd13: cos_tab = -8'sd75;
      5'd8, 5'd12: cos_tab = -8'sd103;
      5'd9, 5'd11: cos_tab = -8'sd121;
      default: cos_tab = -8'sd127; // 10
    endcase
  endfunction

  assign take = s_valid && s_z && s_chan == z_chan;
  assign z_en = state != IDLE;
  assign z_on = state != EXIT;
  assign r_chan = 8'(z_chan);
  assign r_i = 32'(acc_i >>> 4);
  assign r_q = 32'(acc_q >>> 4);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= IDLE;
      r_valid <= 1'b0;
      z_chan <= '0;
      z_scale <= 2'b01;
      z_pol <= 1'b0;
    end else begin
      r_valid <= 1'b0;
      case (state)
        IDLE: begin
          if (start) begin
            z_scale <= cfg[1:0];
            z_pol <= cfg[2];
            z_chan <= '0;
            cnt <= '0;
            state <= SETTLE_S;
          end
        end
        SETTLE_S: begin
          if (take) begin
            cnt <= cnt + 1'b1;
            if (cnt == CNT_W'(SETTLE - 1)) begin
              acc_i <= '0;
              acc_q <= '0;
              state <= MEAS_S;
            end
          end
        end
        MEAS_S: begin
          if (take) begin
            xq <= $signed(s_data);
            rc <= $signed(cos_tab(s_ph));
            rs <= $signed(cos_tab((s_ph >= 5'd5) ? s_ph - 5'd5 : s_ph + 5'd15));
            cnt <= cnt + 1'b1;
            state <= MAC;
          end
        end
        MAC: begin
          acc_i <= acc_i + 36'(xq * rc);
          acc_q <= acc_q + 36'(xq * rs);
          state <= (cnt == CNT_W'(SETTLE + MEAS)) ? DONE : MEAS_S;
        end
        DONE: begin
          r_valid <= 1'b1;
          state <= NEXT;
        end
        NEXT: begin // r_* read this clock
          cnt <= '0;
          if (z_chan == CH_W'(N_CH-1)) begin
            exit_cnt <= '0;
            state <= EXIT;
          end else begin
            z_chan <= z_chan + 1'b1;
            state <= SETTLE_S;
          end
        end
        EXIT: begin // one frame with the test circuit off has been sent once two more samples are back
          if (s_valid && s_z) begin
            exit_cnt <= exit_cnt + 1'b1;
            if (exit_cnt == 2'd1) begin
              state <= IDLE;
            end
          end
        end
        default: state <= IDLE;
      endcase
    end
  end

endmodule
