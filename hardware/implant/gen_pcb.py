#!/usr/bin/env python3
"""Build fpgaxon_implant.kicad_pcb from design.py with KiCad's Python API:
6-layer round board, footprints placed on both sides, every pad on its net,
GND planes on In1 and In4, an antenna keep-out, and links to the schematic
symbols. Routing is left to an autorouter or to hand (see README.md).

    python3 hardware/implant/gen_pcb.py
"""
import math
import os
import sys

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design  # noqa: E402
from gen_sch import uid  # noqa: E402

FPDIR = "/usr/share/kicad/footprints"
CX, CY = 100.0, 100.0          # board centre on the sheet (mm)
mm = pcbnew.FromMM


def pt(x, y):
    return pcbnew.VECTOR2I(mm(CX + x), mm(CY - y))


def load_fp(fpid):
    lib, name = fpid.split(":")
    path = os.path.join(HERE, "fpgaxon.pretty") if lib == "fpgaxon" else os.path.join(FPDIR, f"{lib}.pretty")
    fp = pcbnew.FootprintLoad(path, name)
    if fp is None:
        raise SystemExit(f"footprint not found: {fpid}")
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    return fp


def circle_poly(r, n=96):
    return [(r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def add_zone(board, net, layer, poly, name, keepout=False):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    o = z.Outline()
    o.NewOutline()
    for x, y in poly:
        o.Append(pt(x, y))
    if keepout:
        z.SetIsRuleArea(True)                       # no ground or vias under the antenna, on any layer
        z.SetDoNotAllowZoneFills(True)
        z.SetDoNotAllowVias(True)
        z.SetDoNotAllowTracks(False)
        z.SetDoNotAllowPads(False)
        z.SetDoNotAllowFootprints(False)
        z.SetLayerSet(pcbnew.LSET.AllCuMask())
    else:
        z.SetNet(net)
        z.SetLocalClearance(mm(0.15))
        z.SetMinThickness(mm(0.1))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
    z.SetZoneName(name)
    board.Add(z)
    return z


def schematic_nets():
    """(ref, pad) -> net from KiCad's netlist export of the schematic, as
    'Update PCB from Schematic' would assign them (incl. unconnected-(...) nets)."""
    import subprocess
    import tempfile
    from kicad_parser import find, first, parse
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "n.net")
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", out,
                        os.path.join(HERE, "fpgaxon_implant.kicad_sch")], check=True, capture_output=True)
        t = parse(open(out).read())
    m = {}
    for n in find(first(t, "nets"), "net"):
        name = str(first(n, "name")[1])
        for nd in find(n, "node"):
            m[(str(first(nd, "ref")[1]), str(first(nd, "pin")[1]))] = name
    return m


def main():
    sch = schematic_nets()
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(6)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(mm(0.8))
    nc = ds.m_NetSettings.GetDefaultNetclass()
    nc.SetClearance(mm(0.09))
    nc.SetTrackWidth(mm(0.09))
    nc.SetViaDiameter(mm(0.35))
    nc.SetViaDrill(mm(0.15))
    ds.m_TrackMinWidth = mm(0.075)
    ds.m_MinClearance = mm(0.075)
    ds.m_ViasMinSize = mm(0.3)
    ds.m_MinThroughDrill = mm(0.15)
    ds.m_HoleToHoleMin = mm(0.2)
    ds.m_CopperEdgeClearance = mm(0.2)

    nets = {}
    for p in design.PARTS:
        for n in list(p["pins"].values()) + [v for (r_, _), v in sch.items() if r_ == p["ref"]]:
            if n not in nets:
                ni = pcbnew.NETINFO_ITEM(board, n)
                board.Add(ni)
                nets[n] = ni

    r = design.BOARD_D / 2
    kx1, ky1, kx2, ky2 = design.ANT_KEEP
    keep = [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)]
    fps = {}
    for p in design.PARTS:
        fp = load_fp(p["fp"])
        fp.SetReference(p["ref"])
        fp.SetValue(p["value"])
        fp.GetField(pcbnew.FIELD_T_DESCRIPTION).SetText(p["desc"])
        fp.SetPath(pcbnew.KIID_PATH(f"/{uid(p['ref'], 1)}"))
        board.Add(fp)
        for pad in fp.Pads():
            net = sch.get((p["ref"], pad.GetNumber())) or p["pins"].get(pad.GetNumber())
            if net:
                pad.SetNet(nets[net])
        # no silkscreen is made for the implant (silk checks are off in the project); refs on the fab layer
        fp.Reference().SetLayer(pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab)
        fp.Reference().SetTextSize(pcbnew.VECTOR2I(mm(0.3), mm(0.3)))
        fp.Reference().SetTextThickness(mm(0.05))
        fps[p["ref"]] = fp
    placed = {"F": [], "B": []}

    def put(fp, x, y, side, rot):
        if fp.IsFlipped() != (side == "B"):
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        fp.SetOrientationDegrees(rot)
        fp.SetPosition(pt(x, y))

    def crt(fp, side):
        return fp.GetCourtyard(pcbnew.F_CrtYd if side == "F" else pcbnew.B_CrtYd).BBox()

    def inside(bb, margin=0.3):
        for X in (bb.GetLeft(), bb.GetRight()):
            for Y in (bb.GetTop(), bb.GetBottom()):
                if math.hypot(pcbnew.ToMM(X) - CX, pcbnew.ToMM(Y) - CY) > r - margin:
                    return False
        return True

    kb = pcbnew.BOX2I(pt(kx1, ky2), pcbnew.VECTOR2L(mm(kx2 - kx1), mm(ky2 - ky1)))
    done_refs = []

    def orient(ref, x, y, side, rot):
        """Small parts: of rot and rot + 180, take the one whose pads end up nearest the
        pads they connect to on the parts already placed."""
        fp = fps[ref]
        if len(fp.Pads()) > 6:
            put(fp, x, y, side, rot)
            return
        best = None
        for r_ in (rot, rot + 180):
            put(fp, x, y, side, r_)
            cost = 0.0
            for pd in fp.Pads():
                n = pd.GetNetname()
                if not n or n == "GND" or n.startswith("unconnected"):
                    continue
                ds_ = [math.hypot(pd.GetPosition().x - q.GetPosition().x, pd.GetPosition().y - q.GetPosition().y)
                       for o in done_refs for q in fps[o].Pads() if q.GetNetname() == n]
                cost += min(ds_) if ds_ else 0.0
            if best is None or cost < best[0] - 1:
                best = (cost, r_)
        put(fp, x, y, side, best[1])

    for ref, (x, y, side, rot) in design.PLACE.items():
        orient(ref, x, y, side, rot)
        done_refs.append(ref)
        bb = crt(fps[ref], side)
        if not inside(bb, 0.2):
            print(f"warning: {ref} reaches past the board edge")
        if ref in design.ESCAPE:                      # keep a ring clear for the fine-pitch fan-out
            bb.Inflate(mm(design.ESCAPE[ref]))
        placed[side].append(bb)
    order = sorted(design.AUTO_SIDE, key=lambda q: (q[0] not in "UDY", q[0] == "R", q))
    for ref in order:
        side = design.AUTO_SIDE[ref]
        fp = fps[ref]
        tref, tpin = design.NEAR[ref]
        anchor = next(pd.GetPosition() for pd in fps[tref].Pads() if pd.GetNumber() == tpin)
        axm, aym = pcbnew.ToMM(anchor.x) - CX, CY - pcbnew.ToMM(anchor.y)
        done = False
        for k in range(0, 90):
            rr = 0.15 * k
            nang = max(1, int(2 * math.pi * rr / 0.15))
            for j in range(nang):
                a = 2 * math.pi * j / nang
                x, y = axm + rr * math.cos(a), aym + rr * math.sin(a)
                for rot in (0, 90):
                    put(fp, x, y, side, rot)
                    bb = crt(fp, side)
                    bb.Inflate(mm(0.12))                    # room for escape routing between parts
                    if not inside(bb):
                        continue
                    if any(bb.Intersects(o) for o in placed[side]):
                        continue
                    if ref not in design.RF_PARTS and bb.Intersects(kb):
                        continue
                    if ref in design.ESCAPE:
                        bb.Inflate(mm(design.ESCAPE[ref]))
                    placed[side].append(bb)
                    orient(ref, x, y, side, rot)
                    done_refs.append(ref)
                    done = True
                    break
                if done:
                    break
            if done:
                break
        if not done:
            print(f"warning: no room for {ref}")

    edge = pcbnew.PCB_SHAPE(board)
    edge.SetShape(pcbnew.SHAPE_T_CIRCLE)
    edge.SetCenter(pt(0, 0))
    edge.SetEnd(pt(r, 0))
    edge.SetLayer(pcbnew.Edge_Cuts)
    edge.SetWidth(mm(0.05))
    board.Add(edge)

    for layer, name in ((pcbnew.In1_Cu, "GND_In1"), (pcbnew.In4_Cu, "GND_In4")):
        add_zone(board, nets["GND"], layer, circle_poly(r - 0.25), name)
    add_zone(board, None, pcbnew.F_Cu, keep, "antenna_keepout", keepout=True)
    # supply and shield pours, filled around the routing afterwards (gen_route.py refills)
    for net, (lname, box) in design.PLANES.items():
        poly = circle_poly(r - 0.25)
        if box:                                   # the part of the board inside the box
            x1, y1, x2, y2 = box
            n_ = 720
            poly = [(min(max(x, x1), x2), min(max(y, y1), y2)) for x, y in circle_poly(r - 0.25, n_)]
            poly = [q for k, q in enumerate(poly) if q != poly[k - 1]]
            if not (x1 <= 0 <= x2 and y1 <= 0 <= y2):   # clamping needs the centre inside: walk the box edge instead
                inside_c = [(x, y) for x, y in circle_poly(r - 0.25, n_) if x1 <= x <= x2 and y1 <= y <= y2]
                corners = [(x, y) for x in (x1, x2) for y in (y1, y2) if math.hypot(x, y) < r - 0.25]
                cut = []
                for xc in (x1, x2):                    # where the box sides cross the circle
                    h = (r - 0.25) ** 2 - xc ** 2
                    if h > 0:
                        cut += [(xc, y) for y in (math.sqrt(h), -math.sqrt(h)) if y1 <= y <= y2]
                for yc in (y1, y2):
                    h = (r - 0.25) ** 2 - yc ** 2
                    if h > 0:
                        cut += [(x, yc) for x in (math.sqrt(h), -math.sqrt(h)) if x1 <= x <= x2]
                pts_ = inside_c + corners + cut
                mx, my = sum(q[0] for q in pts_) / len(pts_), sum(q[1] for q in pts_) / len(pts_)
                poly = sorted(pts_, key=lambda q: math.atan2(q[1] - my, q[0] - mx))   # convex: order by angle
        add_zone(board, nets[net], board.GetLayerID(lname), poly, f"{net}_{lname[:3]}")
    add_zone(board, nets["GND"], pcbnew.F_Cu, circle_poly(r - 0.25), "GND_F")
    add_zone(board, nets["GND"], pcbnew.B_Cu, circle_poly(r - 0.25), "GND_B")

    for i, (txt, y) in enumerate((("FPGAXON implant v0.1", -9.2),)):
        t = pcbnew.PCB_TEXT(board)
        t.SetText(txt)
        t.SetPosition(pt(-2.5, y))
        t.SetLayer(pcbnew.F_Fab)
        t.SetTextSize(pcbnew.VECTOR2I(mm(0.5), mm(0.5)))
        t.SetTextThickness(mm(0.08))
        board.Add(t)

    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    out = os.path.join(HERE, "fpgaxon_implant.kicad_pcb")
    board.Save(out)
    print(f"wrote {out}: {len(design.PARTS)} footprints, {len(nets)} nets, 6 layers, {design.BOARD_D} mm round")


if __name__ == "__main__":
    main()
