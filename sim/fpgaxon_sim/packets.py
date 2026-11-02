"""Uplink packet format produced by rtl/link/packetizer.sv + rtl/link/cobs_enc.sv.

Payload (big-endian fields), followed by CRC-16/CCITT-FALSE of the payload:
  SPIKE  01 | ch | ts[31:0] | peak[15:0] | pos[15:0] | width | unit
                                                   ts = frame index of the crossing,
                                                   peak = signed min of the spike band,
                                                   pos = max after the trough, width = samples
                                                   from trough to that max (waveform features),
                                                   unit = on-chip sorting result (FF = unsorted)
  LFP    02 | seq[15:0] | N x lfp[15:0]            500 S/s, one int16 per channel
  SBP    03 | seq[15:0] | N x sbp[15:0]            100 S/s, spike-band power per channel
  ACK    04 | addr | data                          a downlink register write was applied

Downlink (host -> chip, same framing):
  10 | addr | data            writes a register (00 thr_mult,
                              01 ctrl = CAR|LFP<<1|SBP<<2|spikes<<3|replay<<4, 02/03 spike channel mask)
  20 | N x sample[15:0]       one frame of ADC samples, used in replay mode
  30 | ch | slot | pk[15:0] | pos[15:0] | width | valid    load a spike-sorting centroid

Each packet is COBS encoded and terminated by a single 00 byte, so a receiver
that loses or corrupts bytes resynchronises at the next 00, and the CRC rejects
damaged packets.
"""
import numpy as np

T_SPIKE, T_LFP, T_SBP, T_ACK, T_IMP = 0x01, 0x02, 0x03, 0x04, 0x05
CMD_WRITE, CMD_SAMPLES, CMD_CENTROID = 0x10, 0x20, 0x30
REG_THR, REG_CTRL, REG_MASK_LO, REG_MASK_HI = 0x00, 0x01, 0x02, 0x03
REG_ZCHECK = 0x10


def crc16(data, crc=0xFFFF):
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def cobs_encode(data):
    out, run = bytearray(), bytearray()
    for b in data:
        if b == 0:
            out += bytes([len(run) + 1]) + run
            run = bytearray()
        else:
            run.append(b)
            if len(run) == 254:
                out += bytes([255]) + run
                run = bytearray()
    out += bytes([len(run) + 1]) + run
    return bytes(out) + b"\x00"


def cobs_decode(frame):
    """frame without the trailing 00. Returns bytes or None if malformed."""
    out, i = bytearray(), 0
    while i < len(frame):
        code = frame[i]
        if code == 0 or i + code > len(frame):
            return None
        out += frame[i + 1:i + code]
        i += code
        if code < 255 and i < len(frame):
            out.append(0)
    return bytes(out)


def frame_packet(payload):
    c = crc16(payload)
    return cobs_encode(bytes(payload) + bytes([c >> 8, c & 255]))


def zcheck_command(scale=1, pol=0):
    """Start an electrode impedance sweep (series capacitor: scale 0 = 0.1 pF,
    1 = 1 pF, 3 = 10 pF; pol: RHD2216 input, 0 = in+, 1 = in-)."""
    return write_command(REG_ZCHECK, 0x80 | (pol << 2) | scale)


def write_command(addr, data):
    """Downlink frame that sets one configuration register (rtl/link/cmd_dec.sv)."""
    return frame_packet(bytes([CMD_WRITE, addr & 255, data & 255]))


def centroid_command(ch, slot, pk, pos, width, valid=True):
    """Downlink frame that loads one sorting centroid (rtl/dsp/sorter.sv)."""
    return frame_packet(bytes([CMD_CENTROID, ch, slot]) + int(pk & 0xFFFF).to_bytes(2, "big")
                        + int(pos & 0xFFFF).to_bytes(2, "big") + bytes([width & 255, 1 if valid else 0]))


def samples_command(frame):
    """Downlink frame carrying one frame of ADC samples for replay (int16 per channel)."""
    return frame_packet(bytes([CMD_SAMPLES]) + np.asarray(frame, ">i2").tobytes())


def spike_packet(ts, ch, pk, pos, width, unit=0xFF):
    return frame_packet(bytes([T_SPIKE, ch]) + int(ts).to_bytes(4, "big")
                        + int(pk & 0xFFFF).to_bytes(2, "big") + int(pos & 0xFFFF).to_bytes(2, "big")
                        + bytes([width, unit]))


def parse(data, n_ch):
    """Returns (events (n,6) [ts,ch,pk,pos,width,unit] sorted, lfp dict seq->int16[n_ch],
    sbp dict seq->uint16[n_ch], stats dict(packets, crc_errors, bad_frames))."""
    ev, lfp, sbp = [], {}, {}
    st = dict(packets=0, crc_errors=0, bad_frames=0, acks=[], imp=[])
    frames = bytes(data).split(b"\x00")
    if frames and frames[-1] == b"":
        frames = frames[:-1]
    else:
        frames = frames[:-1]            # trailing partial frame
    L = 3 + 2 * n_ch
    for fr in frames:
        if not fr:
            continue
        p = cobs_decode(fr)
        if p is None or len(p) < 3:
            st["bad_frames"] += 1
            continue
        body, c = p[:-2], int.from_bytes(p[-2:], "big")
        if crc16(body) != c:
            st["crc_errors"] += 1
            continue
        t = body[0]
        if t == T_SPIKE and len(body) == 12:
            ev.append((int.from_bytes(body[2:6], "big"), body[1],
                       int.from_bytes(body[6:8], "big", signed=True),
                       int.from_bytes(body[8:10], "big", signed=True), body[10], body[11]))
        elif t == T_ACK and len(body) == 3:
            st["acks"].append((body[1], body[2]))
        elif t == T_IMP and len(body) == 10:            # ch, I, Q (rtl/dsp/zmeas.sv)
            st["imp"].append((body[1], int.from_bytes(body[2:6], "big", signed=True),
                              int.from_bytes(body[6:10], "big", signed=True)))
        elif t in (T_LFP, T_SBP) and len(body) == L:
            seq = int.from_bytes(body[1:3], "big")
            if t == T_LFP:
                lfp[seq] = np.frombuffer(body[3:], dtype=">i2").astype(np.int16)
            else:
                sbp[seq] = np.frombuffer(body[3:], dtype=">u2").astype(np.uint16)
        else:
            st["bad_frames"] += 1
            continue
        st["packets"] += 1
    events = np.array(ev, np.int64).reshape(-1, 6)
    if len(events):
        events = events[np.lexsort((events[:, 1], events[:, 0]))]
    return events, lfp, sbp, st


def packet_bytes(n_ch):
    """Typical on-air size of each packet type incl. CRC, COBS code and delimiter."""
    return dict(spike=12 + 2 + 2, lfp=3 + 2 * n_ch + 2 + 2, sbp=3 + 2 * n_ch + 2 + 2)
