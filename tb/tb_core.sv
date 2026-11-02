`timescale 1ns/1ps

module tb_core #(
  parameter int N_CH = 16,
  parameter int CH_W = $clog2(N_CH)
);

  logic clk = 1'b0;
  logic rst_n = 1'b0;

  logic s_valid = 1'b0;
  logic s_ready;
  logic [CH_W-1:0] s_chan = '0;
  logic [15:0] s_data = '0;
  logic m_valid;
  logic [7:0] m_data;
  logic m_ready = 1'b1;
  logic [31:0] frame;
  logic [15:0] ev_ovf;
  logic [15:0] lfp_ovr;
  logic [15:0] sbp_ovr;
  logic [15:0] car_ovr;
  logic cmd_valid = 1'b0;
  logic [7:0] cmd_data = '0;
  logic [7:0] cmd_err;
  logic [7:0] nocar_cmd [7] = '{8'h05, 8'h10, 8'h01, 8'h0E, 8'h5D, 8'h01, 8'h00}; // write ctrl = 0E (CAR off)
  logic cfg_done = 1'b0;
  string cmds_name;
  int fcmd;
  logic [7:0] cb;
  logic spike;

  string fin_name;
  string fout_name;
  int fin;
  int fout;
  int n_bytes = 0;
  int n_samples = 0;
  int n_spikes = 0;
  logic stall; // +stall -> random backpressure on the byte stream
  logic done = 1'b0;
  logic [15:0] smp;

  always #5 clk = ~clk;

  fpgaxon_core #(
    .N_CH(N_CH),
    .CH_W(CH_W)
  ) dut (
    .clk(clk),
    .rst_n(rst_n),
    .cmd_valid(cmd_valid),
    .cmd_data(cmd_data),
    .s_valid(s_valid),
    .s_ready(s_ready),
    .s_chan(s_chan),
    .s_data(s_data),
    .s_z(1'b0),
    .s_ph(5'd0),
    .z_en(),
    .z_on(),
    .z_chan(),
    .z_scale(),
    .z_pol(),
    .m_valid(m_valid),
    .m_data(m_data),
    .m_ready(m_ready),
    .frame(frame),
    .ev_overflows(ev_ovf),
    .lfp_overruns(lfp_ovr),
    .sbp_overruns(sbp_ovr),
    .car_overruns(car_ovr),
    .cmd_errors(cmd_err),
    .spike_strobe(spike)
  );

  initial begin
    if (!$value$plusargs("samples=%s", fin_name)) fin_name = "out/samples.hex";
    if (!$value$plusargs("out=%s", fout_name)) fout_name = "out/rtl_out.hex";
    stall = $test$plusargs("stall");

    if ($test$plusargs("vcd")) begin
      $dumpfile("tb_core.vcd");
      $dumpvars(0, tb_core);
    end
    fin = $fopen(fin_name, "r");
    fout = $fopen(fout_name, "w");
    if (fin == 0) begin
      $display("ERROR: cannot open %s", fin_name);
      $finish;
    end
    repeat (5) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;
    if ($test$plusargs("nocar")) begin // configure over the downlink before any sample arrives
      foreach (nocar_cmd[i]) begin
        @(negedge clk);
        cmd_valid = 1'b1;
        cmd_data = nocar_cmd[i];
      end
      @(negedge clk);
      cmd_valid = 1'b0;
      repeat (4) @(negedge clk);
    end
    if ($value$plusargs("cmds=%s", cmds_name)) begin // downlink commands from a file (e.g. centroids)
      fcmd = $fopen(cmds_name, "r");
      while ($fscanf(fcmd, "%h\n", cb) == 1) begin
        @(negedge clk);
        cmd_valid = 1'b1;
        cmd_data = cb;
        @(negedge clk);
        cmd_valid = 1'b0; // one byte per two clocks, faster than any UART
      end
      $fclose(fcmd);
      repeat (4) @(negedge clk);
    end
    cfg_done = 1'b1;
  end

  always @(posedge clk) begin // next sample as soon as the current one is taken
    if (rst_n && cfg_done && !done && (!s_valid || s_ready)) begin
      if ($fscanf(fin, "%h\n", smp) == 1) begin
        s_valid <= 1'b1;
        s_data <= smp;
        s_chan <= CH_W'(n_samples % N_CH); // file is frame-major -> ch0..ch15, ch0..
        n_samples = n_samples + 1;
      end else begin
        s_valid <= 1'b0;
        done <= 1'b1;
      end
    end
  end

  always @(posedge clk) begin
    if (stall) begin
      m_ready <= ($urandom % 4) != 0;
    end
    if (m_valid && m_ready) begin
      $fwrite(fout, "%02x\n", m_data);
      n_bytes = n_bytes + 1;
    end
    if (spike) begin
      n_spikes = n_spikes + 1;
    end
  end

  initial begin
    wait (done);
    repeat (20000) @(posedge clk); // drain the FIFO and the last LFP frame
    $display("tb_core: %0d samples (%0d frames), %0d spikes, %0d bytes out, ev_overflows=%0d lfp_overruns=%0d sbp_overruns=%0d car_overruns=%0d cmd_errors=%0d",
             n_samples, frame, n_spikes, n_bytes, ev_ovf, lfp_ovr, sbp_ovr, car_ovr, cmd_err);
    $fclose(fout);
    $finish;
  end

endmodule
