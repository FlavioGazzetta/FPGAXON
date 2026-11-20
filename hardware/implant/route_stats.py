#!/usr/bin/env python3
"""Routing quality of the implant board: track length, segments, bends, vias.
    python3 hardware/implant/route_stats.py [board.kicad_pcb]"""
import collections
import math
import os
import sys

import pcbnew

args = [a for a in sys.argv[1:] if not a.startswith("-")]
path = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "fpgaxon_implant.kicad_pcb")
b = pcbnew.LoadBoard(path)
seg, vias, length = collections.Counter(), collections.Counter(), collections.defaultdict(float)
ends = collections.defaultdict(list)
for t in b.GetTracks():
    n = t.GetNetname()
    if t.GetClass() == "PCB_VIA":
        vias[n] += 1
        continue
    seg[n] += 1
    length[n] += t.GetLength() / 1e6
    a, e = t.GetStart(), t.GetEnd()
    d = math.atan2(e.y - a.y, e.x - a.x)
    for p in ((a.x, a.y), (e.x, e.y)):
        ends[(n, t.GetLayer(), p)].append(d)
bends = collections.Counter()
for (n, _, _), ds in ends.items():
    if len(ds) == 2 and abs(math.sin(ds[0] - ds[1])) > 1e-6:
        bends[n] += 1
# straight-line need: minimum spanning tree over each net's pads
need = {}
for n in seg:
    ps = [(p.GetPosition().x / 1e6, p.GetPosition().y / 1e6) for fp in b.GetFootprints() for p in fp.Pads() if p.GetNetname() == n]
    if len(ps) < 2:
        continue
    done, rest, tot = [ps[0]], ps[1:], 0.0
    while rest:
        d, q = min((math.dist(a, c), c) for a in done for c in rest)
        tot += d
        done.append(q)
        rest.remove(q)
    need[n] = tot
sig = [n for n in seg if n != "GND" and n in need]
L, N = sum(length[n] for n in sig), sum(need[n] for n in sig)
print(f"nets {len(sig)}  track {L:.0f} mm  straight-line minimum {N:.0f} mm  detour {100 * (L / N - 1):.0f}%  "
      f"segments {sum(seg[n] for n in sig)}  bends {sum(bends[n] for n in sig)}  "
      f"bends per net {sum(bends[n] for n in sig) / len(sig):.1f}  vias {sum(vias[n] for n in sig)}")
if "-v" in sys.argv:
    for n in sorted(sig, key=lambda n: -bends[n])[:12]:
        print(f"  {n:10s} {length[n]:5.1f} mm (min {need[n]:4.1f})  bends {bends[n]:3d}  vias {vias[n]}")
