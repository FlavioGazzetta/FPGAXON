// tb_afe_spi.v - afe_spi_master against a behavioural pipelined SPI AFE.
// The AFE returns {ch[3:0], frame[11:0]} for each conversion, so the test can
// check channel tagging, ordering and the one-transaction pipeline delay.
`timescale 1ns/1ps
`default_nettype none

module tb_afe_spi;
    localparam integer N_CH = 16;
    reg clk = 1'b0;
    always #41.667 clk = ~clk;   // 12 MHz
    reg rst = 1'b1;

    wire cs_n, sclk, mosi;
    reg  miso = 1'b0;
    wire m_valid;
    wire [3:0] m_chan;
    wire [15:0] m_data;
    wire [15:0] dropped;

    afe_spi_master #(.N_CH(N_CH), .CH_W(4), .CLKS_PER_FRAME(600)) dut (
        .clk(clk), .rst(rst), .enable(1'b1),
        .cs_n(cs_n), .sclk(sclk), .mosi(mosi), .miso(miso),
        .m_valid(m_valid), .m_ready(1'b1), .m_chan(m_chan), .m_data(m_data),
        .dropped(dropped));

    // ---- behavioural AFE (SPI mode 0) ----
    reg [15:0] rx, tx, result;
    reg [11:0] conv_count [0:N_CH-1];
    integer i;
    initial for (i = 0; i < N_CH; i = i + 1) conv_count[i] = 0;
    initial result = 16'hDEAD;

    always @(negedge cs_n) begin tx = result; miso = tx[15]; end
    always @(posedge sclk) if (!cs_n) rx = {rx[14:0], mosi};
    always @(negedge sclk) if (!cs_n) begin tx = {tx[14:0], 1'b0}; miso = tx[15]; end
    always @(posedge cs_n) begin
        // command {00, ch[5:0], 8'h00} -> convert that channel
        result = {rx[11:8], conv_count[rx[11:8]]};
        conv_count[rx[11:8]] = conv_count[rx[11:8]] + 1;
    end

    // ---- checker ----
    integer n = 0, errors = 0;
    reg [3:0]  exp_ch = 0;
    reg [11:0] exp_cnt [0:N_CH-1];
    initial for (i = 0; i < N_CH; i = i + 1) exp_cnt[i] = 0;

    always @(posedge clk) if (m_valid) begin
        if (m_chan !== exp_ch || m_data !== {exp_ch, exp_cnt[exp_ch]}) begin
            errors = errors + 1;
            if (errors < 10)
                $display("MISMATCH sample %0d: got ch=%0d data=%h, expected ch=%0d data=%h",
                         n, m_chan, m_data, exp_ch, {exp_ch, exp_cnt[exp_ch]});
        end
        exp_cnt[exp_ch] = exp_cnt[exp_ch] + 1;
        exp_ch = exp_ch + 1;
        n = n + 1;
    end

    initial begin
        repeat (4) @(posedge clk);
        rst <= 1'b0;
        repeat (600 * 50) @(posedge clk);   // 50 frames
        if (errors == 0 && n >= 49 * N_CH - 1 && dropped == 0)
            $display("tb_afe_spi: PASS (%0d samples, ordering and tagging correct)", n);
        else
            $display("tb_afe_spi: FAIL (%0d samples, %0d errors, %0d dropped)", n, errors, dropped);
        $finish;
    end
endmodule

`default_nettype wire
