#!/usr/bin/env python3
"""Grid router for the implant board (no external autorouter).

A* on a 0.05 mm grid over the four signal layers F.Cu, In2.Cu, In3.Cu, B.Cu;
In1/In4 are the GND planes. Clearance is kept by dilating every other net's
copper (pads, tracks, vias) by clearance + half the track width before each
search, so any grid path is legal. HDI stack-up: a layer change uses a via that
spans only the two signal layers it joins (blind F-In2 and In3-B, buried
In2-In3, 0.3/0.15 mm), so it needs clearance only there, and none may sit under
the antenna. GND pads are not routed: each gets a filled 0.2/0.1 mm microvia
in the pad down to the adjacent plane (F-In1, B-In4). Multi-pin nets grow as a tree from the first pad. Nets that
fail are ripped up and retried once with the blocking nets routed after them.
KiCad's DRC checks the result (make pcb).

    python3 hardware/implant/gen_route.py
"""
import heapq
import math
import os
import sys
import time

import numpy as np
import pcbnew
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design  # noqa: E402

G = 0.05                                  # grid (mm)
CLR = 0.09
W_SIG, W_PWR = 0.09, 0.10                # mA-level supplies: 0.10 mm is ample
VIA_D, VIA_DRILL = 0.3, 0.15            # blind / buried, one signal-layer pair
UVIA_D, UVIA_DRILL = 0.25, 0.1          # microvia in GND pads to the plane below (0.075 ring)
EDGE = 0.25
LAYERS = [pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.In3_Cu, pcbnew.B_Cu]
POWER = {"3V3", "3V3A", "1V2", "1V2PLL", "VBAT", "VRECT"}
VIA_COST = 8.0
PLANE_COST = 1.6                         # other nets pay this per step inside a supply pour (design.PLANES)
LAYER_IDX = {"F.Cu": 0, "In2.Cu": 1, "In3.Cu": 2, "B.Cu": 3}
mm = pcbnew.FromMM


class Grid:
    def __init__(self, board):
        self.board = board
        bb = board.GetBoardEdgesBoundingBox()
        self.x0, self.y0 = pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop())
        self.nx = int(pcbnew.ToMM(bb.GetWidth()) / G) + 2
        self.ny = int(pcbnew.ToMM(bb.GetHeight()) / G) + 2
        self.cx = self.x0 + pcbnew.ToMM(bb.GetWidth()) / 2
        self.cy = self.y0 + pcbnew.ToMM(bb.GetHeight()) / 2
        self.r = pcbnew.ToMM(bb.GetWidth()) / 2
        self.cu = np.full((len(LAYERS), self.ny, self.nx), -1, np.int32)   # net id of copper, -1 free
        yy, xx = np.mgrid[0:self.ny, 0:self.nx]
        self.rad = np.hypot(self.x0 + xx * G - self.cx, self.y0 + yy * G - self.cy)
        self.keep = np.zeros((self.ny, self.nx), bool)                     # no vias (antenna)
        for z in board.Zones():
            if z.GetIsRuleArea() and z.GetDoNotAllowVias():
                zb = z.GetBoundingBox()
                m_ = 0.25                             # a via's copper must stay out too, not just its centre
                x1, y1 = self.ij(pcbnew.ToMM(zb.GetLeft()) - m_, pcbnew.ToMM(zb.GetTop()) - m_)
                x2, y2 = self.ij(pcbnew.ToMM(zb.GetRight()) + m_, pcbnew.ToMM(zb.GetBottom()) + m_)
                self.keep[max(y1, 0):max(y2, 0) + 1, max(x1, 0):max(x2, 0) + 1] = True

    def ij(self, x, y):
        return int(round((x - self.x0) / G)), int(round((y - self.y0) / G))

    def xy(self, i, j):
        return self.x0 + i * G, self.y0 + j * G

    def paint_box(self, li, x1, y1, x2, y2, net):
        i1, j1 = int(math.floor((x1 - self.x0) / G)), int(math.floor((y1 - self.y0) / G))
        i2, j2 = int(math.ceil((x2 - self.x0) / G)), int(math.ceil((y2 - self.y0) / G))
        self.cu[li, max(j1, 0):j2 + 1, max(i1, 0):i2 + 1] = net

    def paint_disk(self, li, i, j, rmm, net):
        rmm += 0.75 * G                                # cover every cell the copper touches
        k = int(math.ceil(rmm / G))
        for dj in range(-k, k + 1):
            for di in range(-k, k + 1):
                if (di * di + dj * dj) * G * G <= rmm * rmm + 1e-9:
                    jj, ii = j + dj, i + di
                    if 0 <= jj < self.ny and 0 <= ii < self.nx:
                        self.cu[li, jj, ii] = net


def disk(rmm):
    k = int(math.ceil(rmm / G))
    yy, xx = np.mgrid[-k:k + 1, -k:k + 1]
    return (xx * xx + yy * yy) * G * G <= rmm * rmm + 1e-9


def width(name):
    return design.SURFACE.get(name, W_PWR if name in POWER else W_SIG)


class Router:
    def __init__(self, board):
        self.b = board
        self.g = Grid(board)
        self.nets = {}
        self.pads = []          # (net, layer index, box mm, centre ij, pad)
        for fp in board.GetFootprints():
            for p in fp.Pads():
                if p.IsOnLayer(pcbnew.F_Cu):
                    li = 0
                elif p.IsOnLayer(pcbnew.B_Cu):
                    li = 3
                else:
                    continue                    # paste-only apertures have no copper
                n = p.GetNetname()
                if not n or n.startswith("unconnected"):
                    nid = -2
                else:
                    nid = self.nets.setdefault(n, len(self.nets))
                bb = p.GetBoundingBox()
                box = (pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()),
                       pcbnew.ToMM(bb.GetRight()), pcbnew.ToMM(bb.GetBottom()))
                c = self.g.ij(pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y))
                self.pads.append((nid, li, box, c, p))
                self.g.paint_box(li, *box, nid if nid >= 0 else 10 ** 6)
        self.name = {v: k for k, v in self.nets.items()}
        self.planes = {}        # net name -> (layer index, 2D mask of the pour)
        for net, (lname, box) in design.PLANES.items():
            mask = ~self.g.keep & (self.g.rad < self.g.r - EDGE)
            if box:
                yy, xx = np.mgrid[0:self.g.ny, 0:self.g.nx]
                X, Y = self.g.x0 + xx * G - self.g.cx, self.g.cy - (self.g.y0 + yy * G)
                mask &= (X >= box[0] + 0.3) & (X <= box[2] - 0.3) & (Y >= box[1] + 0.3) & (Y <= box[3] - 0.3)
            self.planes[net] = (LAYER_IDX[lname], mask)
        self._cost = {}
        self.cu_pads = self.g.cu.copy()
        self.paths = {}         # net -> [(path, width)]
        self.holes = np.zeros((self.g.ny, self.g.nx), bool)   # via centres
        self.tracks = []        # (net, layer index, [(i, j), ...], width)
        self.vias = []          # (net, i, j, layer index 1, layer index 2)
        self.uvias = []         # GND microvias: (pad layer index, x mm, y mm)
        self.stitch = []        # GND through vias joining In1 and In4
        self._pc = {}
        self.edge = self.g.rad > (self.g.r - EDGE)

    # ------------------------------------------------------------ masks
    def blocked(self, nid, w):
        other = (self.g.cu >= 0) & (self.g.cu != nid)
        st = disk(CLR + w / 2 + 0.01)
        tb = np.stack([ndimage.binary_dilation(other[l], st) for l in range(len(LAYERS))])
        tb |= (self.g.rad > self.g.r - (EDGE + w / 2))[None]
        tb &= self.g.cu != nid                      # a track may always run inside its own net's copper
        if self.name.get(nid) != "RF":
            tb |= self.g.keep[None]                 # nothing but the feed under the antenna, on any layer
        sv = disk(CLR + VIA_D / 2 + 0.01)
        near = np.stack([ndimage.binary_dilation(other[l], sv) for l in range(len(LAYERS))])
        common = (self.g.rad > self.g.r - (EDGE + VIA_D / 2)) | self.g.keep
        common |= ndimage.binary_dilation(self.holes, disk(VIA_DRILL + 0.25))     # hole to hole
        vb = np.stack([near[l] | near[l + 1] | common for l in range(len(LAYERS) - 1)])
        if self.name.get(nid) in design.SURFACE:
            vb[:] = True                            # surface-only nets: no vias
        return tb, vb

    # ------------------------------------------------------------ search
    def cost_mask(self, nid):
        """Cells inside another net's supply pour: routing there costs extra, to keep the pour whole."""
        if nid not in self._cost:
            m = np.zeros(self.g.cu.shape, bool)
            for net, (l, mask) in self.planes.items():
                if net != self.name.get(nid):
                    m[l] |= mask
            self._cost[nid] = m
        return self._cost[nid]

    def astar(self, nid, sources, targets, tb, vb, box, soft=None, penalty=0.0, goal=None):
        """sources/targets: sets of (l, j, i). Returns list of (l, j, i) or None.
        With goal = (layer, mask), any masked point on that layer is a target (a via to a pour)."""
        (i1, j1, i2, j2) = box
        tset = targets
        cm = self.cost_mask(nid)
        gl, gm = goal if goal is not None else (None, None)
        if goal is None:
            tc = np.array([t for t in targets]).mean(0)   # coarse heuristic: distance to the target centroid

            def hf(l, j, i):
                dx, dy = abs(i - tc[2]), abs(j - tc[1])
                return max(dx, dy) + 0.414 * min(dx, dy) - 3.0
        else:
            def hf(l, j, i):
                return 0.0
        best = {}
        prev = {}
        pq = []
        for s in sources:
            best[s] = 0.0
            heapq.heappush(pq, (hf(*s), 0.0, s))
        moves = [(0, 1, 1.0), (0, -1, 1.0), (1, 0, 1.0), (-1, 0, 1.0),
                 (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)]
        n = 0
        while pq:
            f, gcost, s = heapq.heappop(pq)
            if gcost > best.get(s, 1e18) + 1e-9:
                continue
            if s in tset or (s[0] == gl and gm[s[1], s[2]]):
                path = [s]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                return path[::-1]
            n += 1
            if n > 1500000:
                return None
            l, j, i = s
            for di, dj, c in moves:
                ii, jj = i + di, j + dj
                if not (i1 <= ii <= i2 and j1 <= jj <= j2):
                    continue
                q = (l, jj, ii)
                if tb[l, jj, ii] and q not in tset:
                    continue
                if di and dj and (tb[l, j, ii] or tb[l, jj, i]) and q not in tset:
                    continue
                ng = gcost + c * (PLANE_COST if cm[l, jj, ii] else 1.0) + (penalty if soft is not None and soft[l, jj, ii] else 0.0)
                if ng < best.get(q, 1e18):
                    best[q] = ng
                    prev[q] = s
                    heapq.heappush(pq, (ng + hf(*q), ng, q))
            for ll in (l - 1, l + 1):
                if 0 <= ll < len(LAYERS) and not vb[min(l, ll), j, i] and not tb[ll, j, i]:
                    if True:
                        q = (ll, j, i)
                        ng = gcost + VIA_COST
                        if ng < best.get(q, 1e18):
                            best[q] = ng
                            prev[q] = s
                            heapq.heappush(pq, (ng + hf(*q), ng, q))
        return None

    def pad_cells(self, pad_entry, nid):
        """Grid points strictly inside the pad (track ends land on real copper)."""
        _, li, box, c, _ = pad_entry
        m = 0.04
        i1 = int(math.ceil((box[0] + m - self.g.x0) / G))
        j1 = int(math.ceil((box[1] + m - self.g.y0) / G))
        i2 = int(math.floor((box[2] - m - self.g.x0) / G))
        j2 = int(math.floor((box[3] - m - self.g.y0) / G))
        if i2 < i1:
            i1 = i2 = c[0]
        if j2 < j1:
            j1 = j2 = c[1]
        pad = pad_entry[4]
        key = (id(pad), i1, j1, i2, j2)
        if key not in self._pc:
            cells = set()
            for j in range(j1, j2 + 1):
                for i in range(i1, i2 + 1):
                    x, y = self.g.xy(i, j)
                    if pad.HitTest(pcbnew.VECTOR2I(mm(x), mm(y)), 0):
                        cells.add((li, j, i))
            self._pc[key] = cells or {(li, c[1], c[0])}
        return set(self._pc[key])
        return {(li, j, i) for j in range(j1, j2 + 1) for i in range(i1, i2 + 1)}

    def add_via(self, nid, i, j, l1, l2):
        self.vias.append((nid, i, j, l1, l2))
        self.holes[j, i] = True
        for l in range(l1, l2 + 1):                # every layer the via passes through
            self.g.paint_disk(l, i, j, VIA_D / 2, nid)

    def collapse(self, path, tb, vb, k=8):
        """Two layer changes less than k cells apart -> both at the first point, if the
        final layer is free along the stretch (one via instead of two close ones)."""
        out = list(path)
        n = 0
        while n < len(out) - 1:
            if out[n][0] != out[n + 1][0]:
                for m in range(n + 2, min(n + 2 + k, len(out) - 1)):
                    if out[m][0] != out[m + 1][0]:
                        lf = out[m + 1][0]
                        stretch = [(lf, q[1], q[2]) for q in out[n + 1:m + 1]]
                        l0 = out[n][0]
                        span_ok = all(not vb[p_, out[n][1], out[n][2]] for p_ in range(min(l0, lf), max(l0, lf)))
                        if span_ok and all(not tb[c] for c in stretch):
                            out = out[:n + 1] + [(out[n + 1][0], out[n][1], out[n][2])] * 0 + \
                                [(lf, out[n][1], out[n][2])] + stretch + out[m + 1:]
                        break
            n += 1
        dedup = [out[0]]
        for q in out[1:]:
            if q != dedup[-1]:
                dedup.append(q)
        return dedup

    @staticmethod
    def _elbow(a, b, diag_first):
        """Cells of the shortest 45-degree route from a to b on one layer: one straight
        run and one diagonal run (at most one bend)."""
        (j0, i0), (j1, i1) = a, b
        dj, di = j1 - j0, i1 - i0
        sj, si = (dj > 0) - (dj < 0), (di > 0) - (di < 0)
        nd = min(abs(dj), abs(di))
        ns = max(abs(dj), abs(di)) - nd
        st = (sj, 0) if abs(dj) > abs(di) else (0, si)
        steps = [(sj, si)] * nd + [st] * ns if diag_first else [st] * ns + [(sj, si)] * nd
        out, j, i = [(j0, i0)], j0, i0
        for a_, b_ in steps:
            j, i = j + a_, i + b_
            out.append((j, i))
        return out

    def _clear(self, l, cells, tb):
        for (j0, i0), (j1, i1) in zip(cells, cells[1:]):
            if tb[l, j1, i1]:
                return False
            if j0 != j1 and i0 != i1 and (tb[l, j0, i1] or tb[l, j1, i0]):
                return False
        return True

    def smooth(self, path, tb, window=160):
        """Fewer bends, never longer: on each layer, replace the longest stretches that
        can be done as one straight run plus one diagonal run."""
        out, n = [], 0
        while n < len(path):
            m = n
            while m + 1 < len(path) and path[m + 1][0] == path[n][0]:
                m += 1
            l = path[n][0]
            run = [(q[1], q[2]) for q in path[n:m + 1]]
            k = 0
            new = [run[0]]
            while k < len(run) - 1:
                best = None
                for e in range(min(len(run) - 1, k + window), k + 1, -1):
                    for df in (True, False):
                        c = self._elbow(run[k], run[e], df)
                        if len(c) <= e - k + 1 and self._clear(l, c, tb):
                            best = (e, c)
                            break
                    if best:
                        break
                if best:
                    new += best[1][1:]
                    k = best[0]
                else:
                    new.append(run[k + 1])
                    k += 1
            out += [(l, j, i) for j, i in new]
            n = m + 1
        return out

    def crowded(self, path, dmin=0.36):
        """A via of this path closer than dmin to another via at a different point
        (stacked layer changes at one point are merged into one via)."""
        pts = []
        for a, b in zip(path, path[1:]):
            if a[0] != b[0]:
                pts.append((a[2], a[1], min(a[0], b[0]), max(a[0], b[0])))
        by_xy = {}
        for i, j, l1, l2 in pts:
            by_xy.setdefault((i, j), []).append((l1, l2))
        for (i, j), spans in by_xy.items():                       # merged spans must be contiguous
            ls = sorted(spans)
            if any(b[0] != a[1] for a, b in zip(ls, ls[1:])):
                return (i, j)
        xy = list(by_xy)
        for a in range(len(xy)):
            for b in range(a + 1, len(xy)):
                if math.hypot(xy[a][0] - xy[b][0], xy[a][1] - xy[b][1]) * G < dmin:
                    return xy[b]
        return None

    def commit(self, nid, path, w, record=True):
        if record:
            self.paths.setdefault(nid, []).append((path, w))
        seg = [path[0]]
        for a, bq in zip(path, path[1:]):
            if a[0] != bq[0]:                       # layer change -> via over that layer pair
                self.add_via(nid, a[2], a[1], min(a[0], bq[0]), max(a[0], bq[0]))
                if len(seg) > 1:
                    self.tracks.append((nid, seg[0][0], [(p[2], p[1]) for p in seg], w))
                seg = [bq]
            else:
                seg.append(bq)
        if len(seg) > 1:
            self.tracks.append((nid, seg[0][0], [(p[2], p[1]) for p in seg], w))
        for l, j, i in path:
            self.g.paint_disk(l, i, j, w / 2, nid)

    def rebuild(self):
        """Repaint the grid from the pads and the recorded paths (after a rip-up)."""
        self.g.cu = self.cu_pads.copy()
        self.holes[:] = False
        self.tracks, self.vias = [], []
        for nid, lst in self.paths.items():
            for path, w in lst:
                self.commit(nid, path, w, record=False)

    def rip(self, nids):
        for n in nids:
            self.paths.pop(n, None)
        self.rebuild()

    def soft_masks(self, nid, w):
        """Blocked by pads and the edge only; other nets' routed copper is a soft cost."""
        keep_cu = self.g.cu
        self.g.cu = self.cu_pads
        hold = self.holes.copy()
        self.holes[:] = False
        tb, vb = self.blocked(nid, w)
        self.g.cu, self.holes = keep_cu, hold
        other = (keep_cu >= 0) & (keep_cu != nid) & (self.cu_pads == -1)
        st = disk(CLR + w / 2 + 0.01)
        soft = np.stack([ndimage.binary_dilation(other[l], st) for l in range(len(LAYERS))])
        return tb, vb, soft

    def victims(self, nid, w):
        """Nets whose tracks lie on the cheapest soft path of the failed net."""
        pads = [p for p in self.pads if p[0] == nid]
        tb, vb, soft = self.soft_masks(nid, w)
        tree = self.pad_cells(pads[0], nid)
        hit = set()
        for tgt in pads[1:]:
            tcells = self.pad_cells(tgt, nid)
            path = self.astar(nid, tcells, tree, tb, vb, (0, 0, self.g.nx - 1, self.g.ny - 1), soft, 20.0)
            if path is None:
                continue
            for l, j, i in path:
                k = int(math.ceil((CLR + w + 0.05) / G))
                blk = self.g.cu[l, max(j - k, 0):j + k + 1, max(i - k, 0):i + k + 1]
                hit |= {int(x) for x in np.unique(blk) if x >= 0 and x != nid and int(x) in self.paths}
            tree |= set(path)
        return hit

    def find(self, nid, sources, targets, tb, vb, box, goal=None):
        """A*, then straightening; retried until no two vias of the path crowd each other."""
        vb_try = vb.copy()
        for _ in range(8):
            path = self.astar(nid, sources, targets, tb, vb_try, box, goal=goal)
            if path is None:
                return None
            path = self.collapse(path, tb, vb_try)
            path = self.smooth(path, tb)
            bad = self.crowded(path)
            if bad is None:
                return path
            i, j = bad
            vb_try[:, max(j - 7, 0):j + 8, max(i - 7, 0):i + 8] = True
        return None

    def route_plane(self, nid, w):
        """Supply with its own pour: a short stub and one via from every pad to that layer."""
        ok = True
        for pad in [p for p in self.pads if p[0] == nid]:
            tb, vb = self.blocked(nid, w)
            ci, cj = pad[3]
            m = int(3.0 / G)
            box = (max(ci - m, 0), max(cj - m, 0), min(ci + m, self.g.nx - 1), min(cj + m, self.g.ny - 1))
            path = self.find(nid, self.pad_cells(pad, nid), set(), tb, vb, box, goal=self.planes[self.name[nid]])
            if path is None:
                ok = False
                continue
            self.commit(nid, path, w)
        return ok

    def route_net(self, nid):
        w = width(self.name[nid])
        pads = [p for p in self.pads if p[0] == nid]
        self.paths.pop(nid, None)
        if self.name[nid] in self.planes:
            return self.route_plane(nid, w)
        tb, vb = self.blocked(nid, w)
        tree = self.pad_cells(pads[0], nid)
        todo = pads[1:]
        ok = True
        while todo:
            # connect the nearest remaining pad
            ci = np.mean([[t[2], t[1]] for t in tree], 0)
            todo.sort(key=lambda p: abs(p[3][0] - ci[0]) + abs(p[3][1] - ci[1]))
            tgt = todo.pop(0)
            tcells = self.pad_cells(tgt, nid)
            pts = [(c[2], c[1]) for c in tree] + [(c[2], c[1]) for c in tcells]
            m = int(4.0 / G)
            box = (max(min(p[0] for p in pts) - m, 0), max(min(p[1] for p in pts) - m, 0),
                   min(max(p[0] for p in pts) + m, self.g.nx - 1), min(max(p[1] for p in pts) + m, self.g.ny - 1))
            path = self.find(nid, tcells, tree, tb, vb, box)
            if path is None:
                ok = False
                continue
            self.commit(nid, path, w)
            tree |= set(path) | tcells
            tb, vb = self.blocked(nid, w)
        return ok

    def fanout_gnd(self):
        """A filled microvia in each GND pad (several in exposed pads) to the adjacent plane."""
        nid = self.nets["GND"]
        n = 0
        for _, li, box, c, pad in [q for q in self.pads if q[0] == nid]:
            w_mm, h_mm = box[2] - box[0], box[3] - box[1]
            pts = [(0.5, 0.5)] if max(w_mm, h_mm) < 1.5 else [(fx, fy) for fx in (0.25, 0.5, 0.75) for fy in (0.25, 0.5, 0.75)]
            for fx, fy in pts:
                x, y = box[0] + fx * w_mm, box[1] + fy * h_mm
                self.uvias.append((li, x, y))
                i, j = self.g.ij(x, y)
                self.holes[j, i] = True
            n += 1
        return n

    def stitch_gnd(self, pitch=1.6, max_n=24):
        """Through vias tying the two GND planes together, wherever they fit."""
        nid = self.nets["GND"]
        _, vb = self.blocked(nid, W_SIG)
        free = ~vb[0] & ~vb[1] & ~vb[2]
        step = int(pitch / G)
        n = 0
        for j in range(step // 2, self.g.ny, step):
            for i in range(step // 2, self.g.nx, step):
                if n >= max_n:
                    return n
                # nearest free point in this lattice cell
                win = free[j:j + step, i:i + step]
                pts = np.argwhere(win)
                if not len(pts):
                    continue
                jj, ii = pts[len(pts) // 2] + (j, i)
                ii, jj = int(ii), int(jj)
                self.stitch.append((ii, jj))
                self.holes[jj, ii] = True
                for l in range(len(LAYERS)):
                    self.g.paint_disk(l, ii, jj, VIA_D / 2, nid)
                _, vb = self.blocked(nid, W_SIG)
                free = ~vb[0] & ~vb[1] & ~vb[2]
                n += 1
        return n

    # ------------------------------------------------------------ output
    def write(self):
        nets = self.b.GetNetsByName()
        for t in [t for t in self.b.GetTracks()]:
            self.b.Remove(t)
        for nid, li, pts, w in self.tracks:
            net = nets[self.name[nid]]
            simp = [pts[0]]
            for k in range(1, len(pts) - 1):
                a, b, c = simp[-1], pts[k], pts[k + 1]
                if (b[0] - a[0]) * (c[1] - b[1]) != (b[1] - a[1]) * (c[0] - b[0]):
                    simp.append(b)
            simp.append(pts[-1])
            if len(simp) == 2 and simp[0] == simp[1]:
                continue
            for a, b in zip(simp, simp[1:]):
                t = pcbnew.PCB_TRACK(self.b)
                t.SetStart(pcbnew.VECTOR2I(mm(self.g.xy(*a)[0]), mm(self.g.xy(*a)[1])))
                t.SetEnd(pcbnew.VECTOR2I(mm(self.g.xy(*b)[0]), mm(self.g.xy(*b)[1])))
                t.SetWidth(mm(w))
                t.SetLayer(LAYERS[li])
                t.SetNet(net)
                self.b.Add(t)
        merged = {}
        for nid, i, j, l1, l2 in self.vias:           # stacked layer changes at one point -> one via
            k = (nid, i, j)
            a, b = merged.get(k, (l1, l2))
            merged[k] = (min(a, l1), max(b, l2))
        for (nid, i, j), (l1, l2) in merged.items():
            v = pcbnew.PCB_VIA(self.b)
            x, y = self.g.xy(i, j)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            if (l1, l2) == (0, 3):
                v.SetViaType(pcbnew.VIATYPE_THROUGH)
            elif l1 == 0 or l2 == 3:
                v.SetViaType(pcbnew.VIATYPE_BLIND)
            else:
                v.SetViaType(pcbnew.VIATYPE_BURIED)
            v.SetLayerPair(LAYERS[l1], LAYERS[l2])
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(nets[self.name[nid]])
            self.b.Add(v)
        gnd = nets["GND"]
        for i, j in self.stitch:
            v = pcbnew.PCB_VIA(self.b)
            x, y = self.g.xy(i, j)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(gnd)
            self.b.Add(v)
        for li, x, y in self.uvias:
            v = pcbnew.PCB_VIA(self.b)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_MICROVIA)
            v.SetLayerPair(*((pcbnew.F_Cu, pcbnew.In1_Cu) if li == 0 else (pcbnew.In4_Cu, pcbnew.B_Cu)))
            v.SetWidth(mm(UVIA_D))
            v.SetDrill(mm(UVIA_DRILL))
            v.SetNet(gnd)
            self.b.Add(v)


def attempt(path, first, seed=0):
    board = pcbnew.LoadBoard(path)
    R = Router(board)
    nets = [n for n in R.nets.values() if R.name[n] != "GND" and sum(1 for p in R.pads if p[0] == n) >= 2]
    rnd = np.random.default_rng(seed)
    jitter = {n: rnd.random() for n in nets}
    pf = seed % 2 == 1                            # odd rounds: supplies first
    nets.sort(key=lambda n: (R.name[n] not in design.SURFACE, R.name[n] not in design.PLANES, R.name[n] not in first,
                             (R.name[n] not in POWER) if pf else (R.name[n] in POWER),
                             sum(1 for p in R.pads if p[0] == n) + (3 * jitter[n] if seed else 0)))
    failed = [R.name[n] for n in nets if not R.route_net(n)]
    n_g = R.fanout_gnd()                           # ground last: it only needs a via to a plane
    return board, R, failed, n_g, len(nets)


def repair(R, failed, passes=4, max_victims=4):
    """Rip-up and reroute: for each failed net, rip up the (few, non-supply) nets on
    its cheapest soft path, route it, re-route the ripped nets; a step is kept only
    if fewer nets are incomplete afterwards."""
    import copy
    nid_of = {v: k for k, v in R.name.items()}
    routable = [n for n in R.nets.values() if R.name[n] != "GND" and sum(1 for p in R.pads if p[0] == n) >= 2]

    def bad():
        return {R.name[n] for n in routable if not complete(R, n)}
    cur = bad()
    for it in range(passes):
        improved = False
        for name in sorted(cur):
            if name not in cur:
                continue
            nid = nid_of[name]
            w = width(name)
            vic = {v for v in R.victims(nid, w) if R.name[v] not in POWER and R.name[v] not in design.SURFACE}
            if len(vic) > max_victims:
                continue
            snap = copy.deepcopy(R.paths)
            R.rip(vic | {nid})
            R.route_net(nid)
            for v in sorted(vic):
                R.route_net(v)
            new = bad()
            if len(new) < len(cur):
                print(f"  repair {name}: ripped {sorted(R.name[v] for v in vic)} -> {len(new)} incomplete")
                cur, improved = new, True
            else:
                R.paths = snap
                R.rebuild()
        if not improved:
            break
    return sorted(cur)


def complete(R, nid):
    pads = [p for p in R.pads if p[0] == nid]
    if len(pads) < 2:
        return True
    cells = set()
    for path, _ in R.paths.get(nid, []):
        cells |= set(path)
    # every pad touched by the routed tree (first pad is the root)
    return all(cells & R.pad_cells(p, nid) for p in pads)


SEED = int(os.environ.get("ROUTE_SEED", "0"))


def main(rounds=12):
    path = os.environ.get("ROUTE_PCB", os.path.join(HERE, "fpgaxon_implant.kicad_pcb"))
    t0 = time.time()
    first, best = [], None
    for k in range(rounds):
        board, R, failed, n_g, n = attempt(path, first, k + SEED)
        print(f"round {k + 1}: {n - len(failed)} of {n} nets, {len(R.vias)} vias, {len(R.uvias)} GND microvias; failed {failed}")
        if best is None or len(failed) < len(best[2]):
            best = (board, R, failed)
        if not failed:
            break
        first = (failed + [f for f in first if f not in failed])[:12]
    board, R, failed = best
    failed = repair(R, failed)
    print(f"GND stitching vias: {R.stitch_gnd()}")
    R.write()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.Save(path)
    print(f"after rip-up and reroute: {len(failed)} nets incomplete {failed}; {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
