// fpgaxon_core.v - technology-independent recording core
//
//   samples -> spike_dsp -> event FIFO --\
//                       \-> LFP RAM -----> packetizer -> byte stream
//
// Everything below this level is plain synthesizable Verilog-2005 with no
// vendor primitives, so it can move unchanged from the FPGA to an ASIC/SoC
// flow (e.g. OpenLane/OpenROAD).
`default_nettype none

module fpgaxon_core #(
    parameter integer N_CH       = 16,
    parameter integer CH_W       = 4,
    parameter integer K_HP       = 4,
    parameter integer K_LP       = 6,
    parameter integer K_N        = 10,
    parameter integer WIN        = 20,
    parameter integer WARMUP     = 4096,
    parameter integer LFP_DEC    = 20,
    parameter integer FIFO_DEPTH = 64
) (
    input  wire              clk,
    input  wire              rst,
    input  wire [7:0]        thr_mult,

    input  wire              s_valid,
    output wire              s_ready,
    input  wire [CH_W-1:0]   s_chan,
    input  wire [15:0]       s_data,

    output wire              m_valid,
    output wire [7:0]        m_data,
    input  wire              m_ready,

    output wire [31:0]       frame,
    output wire [15:0]       ev_overflows,
    output wire [15:0]       lfp_overruns,
    output wire              spike_strobe     // 1-cycle pulse per detected spike
);
    wire              ev_valid;
    wire [31:0]       ev_ts;
    wire [CH_W-1:0]   ev_chan;
    wire [15:0]       ev_peak;
    wire              lfp_we;
    wire [CH_W:0]     lfp_waddr;
    wire [15:0]       lfp_wdata;
    wire              lfp_done;
    wire [15:0]       lfp_seq;

    spike_dsp #(.N_CH(N_CH), .CH_W(CH_W), .K_HP(K_HP), .K_LP(K_LP), .K_N(K_N),
                .WIN(WIN), .WARMUP(WARMUP), .LFP_DEC(LFP_DEC)) u_dsp (
        .clk(clk), .rst(rst), .thr_mult(thr_mult),
        .s_valid(s_valid), .s_ready(s_ready), .s_chan(s_chan), .s_data(s_data),
        .ev_valid(ev_valid), .ev_ts(ev_ts), .ev_chan(ev_chan), .ev_peak(ev_peak),
        .lfp_we(lfp_we), .lfp_waddr(lfp_waddr), .lfp_wdata(lfp_wdata),
        .lfp_done(lfp_done), .lfp_seq_done(lfp_seq), .frame(frame));

    assign spike_strobe = ev_valid;

    // spike event FIFO: {ts, ch (4 bits), peak}
    wire        fifo_empty, fifo_full, fifo_rd;
    wire [51:0] fifo_dout;
    wire [3:0]  ch4 = ev_chan;
    sync_fifo #(.W(52), .DEPTH(FIFO_DEPTH)) u_fifo (
        .clk(clk), .rst(rst),
        .wr(ev_valid), .din({ev_ts, ch4, ev_peak}),
        .rd(fifo_rd), .dout(fifo_dout), .empty(fifo_empty), .full(fifo_full),
        .overflows(ev_overflows));

    // LFP double buffer: 2 banks x N_CH words
    reg  [15:0]   lfp_mem [0:2*N_CH-1];
    reg  [15:0]   lfp_rdata;
    wire [CH_W:0] lfp_raddr;
    always @(posedge clk) begin
        if (lfp_we) lfp_mem[lfp_waddr] <= lfp_wdata;
        lfp_rdata <= lfp_mem[lfp_raddr];
    end

    packetizer #(.N_CH(N_CH), .CH_W(CH_W)) u_pkt (
        .clk(clk), .rst(rst),
        .fifo_empty(fifo_empty), .fifo_rd(fifo_rd), .fifo_dout(fifo_dout),
        .lfp_done(lfp_done), .lfp_seq(lfp_seq), .lfp_raddr(lfp_raddr), .lfp_rdata(lfp_rdata),
        .m_valid(m_valid), .m_data(m_data), .m_ready(m_ready),
        .lfp_overruns(lfp_overruns));
endmodule

`default_nettype wire
