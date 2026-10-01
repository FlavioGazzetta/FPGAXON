// tb_core.v - replays simulated ADC samples (out/samples.hex from
// sim/run_sim.py) through fpgaxon_core and dumps the uplink byte stream.
// check_rtl.py then compares the stream with the bit-exact Python model.
//
//   +samples=<file>  input, one 4-hex-digit sample per line, frame-major
//   +out=<file>      output, one 2-hex-digit byte per line
//   +stall           random backpressure on the byte stream
//   +vcd             dump waves to tb_core.vcd
`timescale 1ns/1ps
`default_nettype none

module tb_core;
    localparam integer N_CH = 16;

    reg clk = 1'b0;
    always #5 clk = ~clk;
    reg rst = 1'b1;

    reg         s_valid = 1'b0;
    wire        s_ready;
    reg  [3:0]  s_chan = 4'd0;
    reg  [15:0] s_data = 16'd0;
    wire        m_valid;
    wire [7:0]  m_data;
    reg         m_ready = 1'b1;
    wire [31:0] frame;
    wire [15:0] ev_ovf, lfp_ovr;
    wire        spike;

    fpgaxon_core #(.N_CH(N_CH), .CH_W(4)) dut (
        .clk(clk), .rst(rst), .thr_mult(8'd90),
        .s_valid(s_valid), .s_ready(s_ready), .s_chan(s_chan), .s_data(s_data),
        .m_valid(m_valid), .m_data(m_data), .m_ready(m_ready),
        .frame(frame), .ev_overflows(ev_ovf), .lfp_overruns(lfp_ovr),
        .spike_strobe(spike));

    reg [8*512-1:0] fin_name, fout_name;
    integer fin, fout, r, nbytes, nsamples, nspikes;
    reg stall, done;
    reg [3:0] ch_cnt;
    reg [15:0] smp;

    initial begin
        if (!$value$plusargs("samples=%s", fin_name)) fin_name = "out/samples.hex";
        if (!$value$plusargs("out=%s", fout_name))    fout_name = "out/rtl_out.hex";
        stall = $test$plusargs("stall");
        if ($test$plusargs("vcd")) begin
            $dumpfile("tb_core.vcd");
            $dumpvars(0, tb_core);
        end
        fin  = $fopen(fin_name, "r");
        fout = $fopen(fout_name, "w");
        if (fin == 0) begin
            $display("ERROR: cannot open %0s", fin_name);
            $finish;
        end
        nbytes = 0; nsamples = 0; nspikes = 0; done = 1'b0; ch_cnt = 4'd0;
        repeat (5) @(posedge clk);
        rst <= 1'b0;
    end

    // sample source: present the next sample whenever the current one is taken
    always @(posedge clk) begin
        if (!rst && !done && (!s_valid || s_ready)) begin
            r = $fscanf(fin, "%h\n", smp);
            if (r == 1) begin
                s_valid  <= 1'b1;
                s_data   <= smp;
                s_chan   <= ch_cnt;
                ch_cnt   <= (ch_cnt == N_CH-1) ? 4'd0 : ch_cnt + 4'd1;
                nsamples = nsamples + 1;
            end else begin
                s_valid <= 1'b0;
                done    <= 1'b1;
            end
        end
    end

    // byte sink
    always @(posedge clk) begin
        if (stall) m_ready <= ($random & 3) != 0;
        if (m_valid && m_ready) begin
            $fwrite(fout, "%02x\n", m_data);
            nbytes = nbytes + 1;
        end
        if (spike) nspikes = nspikes + 1;
    end

    // finish once input is exhausted and the pipeline has drained
    initial begin
        wait (done);
        repeat (20000) @(posedge clk);
        $display("tb_core: %0d samples (%0d frames), %0d spikes, %0d bytes out, ev_overflows=%0d lfp_overruns=%0d",
                 nsamples, frame, nspikes, nbytes, ev_ovf, lfp_ovr);
        $fclose(fout);
        $finish;
    end
endmodule

`default_nettype wire
