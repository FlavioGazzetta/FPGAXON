// SPI master for an Intan RHD2000-family front end (RHD2216: 16 channels).
//
// RHD2000 SPI (datasheet): mode 0, 16-bit words MSB first, CS high between
// every word (>= 154 ns), and each command's result returns on MISO
// TWO commands later. Commands:
//   CONVERT(C) 00 C[5:0] 0000000 H     -> sample of channel C
//   CALIBRATE  01010101 00000000       -> ADC self-calibration, then 9 dummy commands
//   WRITE(R,D) 10 R[5:0] D[7:0]        -> returns {FF, D}
//   READ(R)    11 R[5:0] 00000000      -> returns {00, reg}; regs 40..44 hold "INTAN"
//
// After reset: 2 x READ(63), WRITE registers 0..17, wait >= 100 us, CALIBRATE,
// 9 dummies, READ(40..44) to check the chip ID, then one scan of CONVERT(0..N_CH-1)
// per frame tick. Results are tagged with the command that produced them, so the
// two-deep pipeline wraps across frames transparently (ch N-2 and N-1 of one frame
// arrive in the first two words of the next).
//
// Impedance test (rtl/dsp/zmeas.sv drives z_*): while z_en is set, a frame is
//   WRITE(5, Zcheck ctrl) WRITE(7, chan) WRITE(6, sine[k]) CONVERT(chan)
// instead of the channel scan: the DAC steps through a 20-entry sine (1 kHz at
// 20 kS/s), the selected electrode's response is converted one word later and
// returned with m_z = 1 and its table phase k (sim/fpgaxon_sim/impedance.py).
module afe_spi_master #(
  parameter int N_CH = 16,
  parameter int CH_W = 4,
  parameter int CLKS_PER_FRAME = 600, // 12 MHz / 20 kS/s
  parameter int CS_HIGH_CLKS = 2, // >= 154 ns at 12 MHz
  parameter int CAL_WAIT_CLKS = 1300, // >= 100 us between register writes and CALIBRATE
  parameter bit LOW_RATE = 1 // total rate <= 350 kS/s (16 ch) -> low-power biases, else datasheet defaults
)(

  input logic clk,
  input logic rst_n,
  input logic enable,

  output logic cs_n,
  output logic sclk, // clk/2, mode 0
  output logic mosi,
  input logic miso,

  output logic m_valid,
  input logic m_ready,
  output logic [CH_W-1:0] m_chan,
  output logic [15:0] m_data, // two's complement (register 4 twoscomp = 1)
  output logic [15:0] dropped, // samples lost while the consumer was busy

  output logic init_done,
  output logic id_ok, // registers 40..44 read back as "INTAN"
  output logic [7:0] chip_id, // register 63: 1 = RHD2132, 2 = RHD2216, 4 = RHD2164

  input logic z_en, // impedance frames instead of the scan
  input logic z_on, // DAC power + Zcheck en (0: switch the test circuit off)
  input logic [CH_W-1:0] z_chan,
  input logic [1:0] z_scale, // series capacitor: 00 0.1 pF, 01 1 pF, 11 10 pF
  input logic z_pol, // RHD2216: 0 = in+, 1 = in-
  output logic m_z, // sample is an impedance-test conversion ...
  output logic [4:0] m_ph // ... taken after DAC table entry m_ph

);

  localparam int TICK_W = $clog2(CLKS_PER_FRAME);
  localparam int WAIT_W = $clog2(CAL_WAIT_CLKS + 1);

  // init program: index -> command
  localparam logic [5:0] P_READ63 = 6'd0; // 2 words
  localparam logic [5:0] P_WRITE = 6'd2; // 18 words, registers 0..17
  localparam logic [5:0] P_CAL = 6'd20; // CALIBRATE, preceded by the wait
  localparam logic [5:0] P_DUMMY = 6'd21; // 9 dummies
  localparam logic [5:0] P_ID = 6'd30; // READ(40..44)
  localparam logic [5:0] P_END = 6'd35;

  typedef enum logic [2:0] {IDLE, CS_LOW, SHIFT, FINISH, GAP} xfer_t;
  typedef enum logic [1:0] {K_NONE, K_CONV, K_READ, K_ZCONV} kind_t;

  xfer_t state;
  logic [TICK_W-1:0] tick_cnt;
  logic frame_end;
  logic tick; // start of a frame scan
  logic run; // init finished, scanning
  logic [5:0] pc; // init program counter
  logic [WAIT_W-1:0] wait_cnt;
  logic [CH_W-1:0] ch; // next CONVERT channel
  logic scanning;
  logic [15:0] cmd;
  logic [15:0] tx_sh;
  logic [15:0] rx_sh;
  logic [4:0] nbit;
  logic [1:0] gap_cnt;
  logic word_done;
  logic start; // begin a transaction this clock
  kind_t kind0, kind1; // tags of the last two commands (1 = two commands ago)
  logic [5:0] arg0, arg1;
  logic [4:0] id_good; // one bit per "INTAN" character
  logic zf; // this frame is an impedance frame
  logic zon_q;
  logic [CH_W-1:0] zch_q;
  logic [1:0] zscale_q;
  logic zpol_q;
  logic [1:0] zw; // word within an impedance frame
  logic [4:0] zph; // DAC table phase
  logic [4:0] ph0, ph1;
  logic [7:0] reg_data;

  function automatic logic [7:0] init_reg(input logic [4:0] r);
    case (r)
      5'd0: init_reg = 8'hDE; // ADC reference / comparator settings (datasheet default)
      5'd1: init_reg = LOW_RATE ? 8'h44 : 8'h42; // VDD sense on, ADC buffer bias 4 (<= 350 kS/s) or 2
      5'd2: init_reg = LOW_RATE ? 8'h12 : 8'h04; // MUX bias 18 (<= 350 kS/s) or 4 (datasheet default)
      5'd3: init_reg = 8'h00; // temp sensor off, digout low
      5'd4: init_reg = 8'hDB; // weak MISO, twoscomp, DSP offset removal on, N = 11 (~1.6 Hz)
      5'd5: init_reg = 8'h00; // impedance check off
      5'd6: init_reg = 8'h80; // impedance DAC
      5'd7: init_reg = 8'h00;
      5'd8: init_reg = 8'h16; // upper cutoff 7.5 kHz
      5'd9: init_reg = 8'h80;
      5'd10: init_reg = 8'h17;
      5'd11: init_reg = 8'h80;
      5'd12: init_reg = 8'h2C; // lower cutoff 1.0 Hz
      5'd13: init_reg = 8'h86;
      default: init_reg = 8'hFF; // 14..17: amplifiers powered
    endcase
  endfunction

  // round(128 + 127 sin(2 pi k / 20))
  function automatic logic [7:0] dac_sine(input logic [4:0] k);
    case (k)
      5'd0, 5'd10: dac_sine = 8'd128;
      5'd1, 5'd9: dac_sine = 8'd167;
      5'd2, 5'd8: dac_sine = 8'd203;
      5'd3, 5'd7: dac_sine = 8'd231;
      5'd4, 5'd6: dac_sine = 8'd249;
      5'd5: dac_sine = 8'd255;
      5'd11, 5'd19: dac_sine = 8'd89;
      5'd12, 5'd18: dac_sine = 8'd53;
      5'd13, 5'd17: dac_sine = 8'd25;
      5'd14, 5'd16: dac_sine = 8'd7;
      default: dac_sine = 8'd1; // 15
    endcase
  endfunction

  function automatic logic [7:0] intan_char(input logic [2:0] i);
    case (i)
      3'd0: intan_char = 8'h49; // I
      3'd1: intan_char = 8'h4E; // N
      3'd2: intan_char = 8'h54; // T
      3'd3: intan_char = 8'h41; // A
      default: intan_char = 8'h4E; // N
    endcase
  endfunction

  assign frame_end = tick_cnt == TICK_W'(CLKS_PER_FRAME-1);
  assign word_done = sclk && nbit == 5'd1; // 16th falling edge
  assign cs_n = !(state == SHIFT || state == FINISH);
  assign init_done = run;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      tick_cnt <= '0;
      tick <= 1'b0;
    end else begin
      tick <= enable && run && frame_end;
      tick_cnt <= frame_end ? '0 : tick_cnt + 1'b1;
    end
  end

  // what to send next
  always_comb begin
    cmd = 16'hFF00; // READ(63)
    if (run && zf) begin
      case (zw)
        2'd0: cmd = {2'b10, 6'd5, zon_q ? {2'b01, 1'b0, zscale_q, 1'b0, zpol_q, 1'b1} : 8'h00}; // off: register 5 back to 00
        2'd1: cmd = {2'b10, 6'd7, 8'(zch_q)};
        2'd2: cmd = {2'b10, 6'd6, dac_sine(zph)};
        default: cmd = {2'b00, 6'(zch_q), 8'h00};
      endcase
    end else if (run) begin
      cmd = {2'b00, 6'(ch), 8'h00}; // CONVERT(ch), H = 0
    end else if (pc >= P_WRITE && pc < P_CAL) begin
      cmd = {2'b10, (pc - P_WRITE), init_reg(5'(pc - P_WRITE))};
    end else if (pc == P_CAL) begin
      cmd = 16'h5500;
    end else if (pc >= P_ID && pc < P_END) begin
      cmd = {2'b11, 6'd40 + (pc - P_ID), 8'h00};
    end
  end

  // transaction scheduling: back to back during init (with the calibration wait),
  // one burst of N_CH CONVERTs per frame tick when running
  always_comb begin
    start = 1'b0;
    if (state == IDLE) begin
      if (run) begin
        start = tick || scanning;
      end else begin
        start = pc != P_CAL || wait_cnt == '0;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state <= IDLE;
      sclk <= 1'b0;
      mosi <= 1'b0;
      gap_cnt <= '0;
    end else begin
      case (state)
        IDLE: begin
          if (start) begin
            state <= CS_LOW;
          end
        end
        CS_LOW: begin
          tx_sh <= cmd;
          mosi <= cmd[15];
          nbit <= 5'd16;
          state <= SHIFT;
        end
        SHIFT: begin
          sclk <= !sclk;
          if (!sclk) begin // rising edge -> sample miso
            rx_sh <= {rx_sh[14:0], miso};
          end else begin // falling edge -> next mosi bit
            tx_sh <= {tx_sh[14:0], 1'b0};
            mosi <= tx_sh[14];
            nbit <= nbit - 1'b1;
          end
          if (word_done) begin
            state <= FINISH;
          end
        end
        FINISH: begin
          state <= GAP;
          gap_cnt <= 2'(CS_HIGH_CLKS - 1);
        end
        GAP: begin // CS high time, CS_LOW adds one more clock
          if (gap_cnt == '0) begin
            state <= IDLE;
          end else begin
            gap_cnt <= gap_cnt - 1'b1;
          end
        end
        default: state <= IDLE;
      endcase
    end
  end

  // sequencer: advances on each finished transaction
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      run <= 1'b0;
      pc <= '0;
      ch <= '0;
      scanning <= 1'b0;
      wait_cnt <= WAIT_W'(CAL_WAIT_CLKS);
      zf <= 1'b0;
      zw <= '0;
      zph <= '0;
    end else begin
      if (!run && pc == P_CAL && wait_cnt != '0) begin
        wait_cnt <= wait_cnt - 1'b1;
      end
      if (run && state == IDLE && tick) begin
        scanning <= 1'b1;
        zf <= z_en; // the test settings are taken once per frame
        zon_q <= z_on;
        zch_q <= z_chan;
        zscale_q <= z_scale;
        zpol_q <= z_pol;
        zw <= '0;
        if (!z_en) begin
          zph <= '0;
        end
      end
      if (state == FINISH) begin
        if (!run) begin
          if (pc == P_END - 6'd1) begin
            run <= 1'b1;
            ch <= '0;
          end
          pc <= pc + 1'b1;
        end else if (zf) begin
          zw <= zw + 1'b1;
          scanning <= zw != 2'd3;
          if (zw == 2'd3) begin
            zph <= (zph == 5'd19) ? '0 : zph + 1'b1;
          end
        end else begin
          ch <= (ch == CH_W'(N_CH-1)) ? '0 : ch + 1'b1;
          scanning <= ch != CH_W'(N_CH-1);
        end
      end
    end
  end

  // result tagging: the word just received belongs to the command two transactions back
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      kind0 <= K_NONE;
      kind1 <= K_NONE;
      arg0 <= '0;
      arg1 <= '0;
    end else if (state == FINISH) begin
      kind1 <= kind0;
      arg1 <= arg0;
      ph1 <= ph0;
      // the dummies after CALIBRATE return nothing useful, impedance-frame WRITEs neither
      if (run) begin
        kind0 <= !zf ? K_CONV : (zw == 2'd3 ? K_ZCONV : K_NONE);
      end else begin
        kind0 <= (cmd[15:14] == 2'b11 && !(pc >= P_DUMMY && pc < P_ID)) ? K_READ : K_NONE;
      end
      arg0 <= cmd[13:8];
      ph0 <= zph;
    end
  end

  assign reg_data = rx_sh[7:0];

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      id_good <= '0;
      chip_id <= '0;
    end else if (state == FINISH && kind1 == K_READ) begin
      if (arg1 == 6'd63) begin
        chip_id <= reg_data;
      end
      if (arg1 >= 6'd40 && arg1 <= 6'd44) begin
        id_good[3'(arg1 - 6'd40)] <= rx_sh[15:8] == 8'h00 && reg_data == intan_char(3'(arg1 - 6'd40));
      end
    end
  end

  assign id_ok = &id_good;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      m_valid <= 1'b0;
      dropped <= '0;
    end else begin
      if (m_valid && m_ready) begin
        m_valid <= 1'b0;
      end
      if (state == FINISH && (kind1 == K_CONV || kind1 == K_ZCONV)) begin
        if (m_valid && !m_ready) begin
          dropped <= (dropped != '1) ? dropped + 1'b1 : dropped;
        end else begin
          m_valid <= 1'b1;
          m_chan <= CH_W'(arg1);
          m_data <= rx_sh;
          m_z <= kind1 == K_ZCONV;
          m_ph <= ph1;
        end
      end
    end
  end

endmodule
