#!/usr/bin/env python3
"""Write the project library (fpgaxon.kicad_sym: RHD2132; fpgaxon.pretty: lead,
battery/coil and pogo pads), the project files and the schematic
fpgaxon_implant.kicad_sch from design.py. Every pin gets a net label at its end,
so connectivity comes straight from the netlist; unused pins get no-connect flags.

    python3 hardware/implant/gen_sch.py
"""
import os
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design  # noqa: E402
from kicad_parser import Q, dump, find, first, parse  # noqa: E402

SYMDIR = "/usr/share/kicad/symbols"
PROJECT = "fpgaxon_implant"
NS = uuid.UUID("6f1c2a52-9a4e-4b8e-9d36-5b0c6c1f0a11")


def uid(*k):
    return Q(str(uuid.uuid5(NS, "/".join(map(str, k)))))


def font(size=1.27):
    return ["effects", ["font", ["size", size, size]]]


# ---------------------------------------------------------------- RHD2132 symbol
RHD_LEFT = [("VDD", "13", "power_in"), ("VDD", "26", "power_in"), ("VDD", "31", "power_in"),
            ("auxin1", "14", "input"), ("auxin2", "15", "input"), ("auxin3", "16", "input"),
            ("LVDS_en", "30", "input"), ("CS+", "19", "input"), ("CS-", "18", "input"),
            ("SCLK+", "21", "input"), ("SCLK-", "20", "input"), ("MOSI+", "23", "input"),
            ("MOSI-", "22", "input"), ("MISO+", "25", "output"), ("MISO-", "24", "output"),
            ("auxout", "27", "output"), ("ADC_ref", "28", "passive"), ("elec_test", "33", "passive"),
            ("VESD", "32", "power_in"), ("GND", "10", "power_in"), ("GND", "11", "power_in"),
            ("GND", "12", "power_in"), ("GND", "17", "power_in"), ("GND", "29", "power_in"),
            ("GND", "57", "power_in")]


def rhd_symbol():
    right = [(f"in{k}", str(design.rhd2132_in_pin(k)), "input") for k in range(32)]
    left = [(n, num, t) if num != "10" else ("ref_elec", "10", "input") for n, num, t in RHD_LEFT]
    n = max(len(left), len(right))
    top = (n - 1) * 2.54 / 2
    top = round(top / 2.54) * 2.54
    w = 15.24
    body = ["symbol", Q("RHD2132_0_1"),
            ["rectangle", ["start", -w, top + 2.54], ["end", w, top - n * 2.54],
             ["stroke", ["width", 0.254], ["type", "default"]], ["fill", ["type", "background"]]]]
    pins = ["symbol", Q("RHD2132_1_1")]
    for i, (nm, num, typ) in enumerate(left):
        pins.append(["pin", typ, "line", ["at", -w - 2.54, top - i * 2.54, 0], ["length", 2.54],
                     ["name", Q(nm), font()], ["number", Q(num), font()]])
    for i, (nm, num, typ) in enumerate(right):
        pins.append(["pin", typ, "line", ["at", w + 2.54, top - i * 2.54, 180], ["length", 2.54],
                     ["name", Q(nm), font()], ["number", Q(num), font()]])

    def prop(k, v, y, hide=False):
        p = ["property", Q(k), Q(v), ["at", 0, y, 0], font()]
        if hide:
            p.append(["hide", "yes"])
        return p
    return ["symbol", Q("RHD2132"), ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"],
            prop("Reference", "U", top + 5.08), prop("Value", "RHD2132", top + 3.81),
            prop("Footprint", "Package_DFN_QFN:QFN-56-1EP_8x8mm_P0.5mm_EP5.6x5.6mm", 0, True),
            prop("Datasheet", "https://intantech.com/files/Intan_RHD2000_series_datasheet.pdf", 0, True),
            prop("Description", "Intan RHD2132, 32 unipolar amplifiers + 16-bit ADC, SPI, 56-pin QFN 8x8", 0, True),
            body, pins]


def with_ep(lib, name, new_name, num, ep_name="EP"):
    """Copy of a library symbol with the footprint's exposed pad added as a GND pin."""
    sym = parse(open(os.path.join(SYMDIR, f"{lib}.kicad_sym")).read())
    s = next(x for x in find(sym, "symbol") if x[1] == name)
    s = parse(dump(s))
    s[1] = Q(new_name)
    for sub in find(s, "symbol"):
        sub[1] = Q(sub[1].replace(name, new_name, 1))
    unit = [sub for sub in find(s, "symbol") if sub[1].endswith("_1_1")][0]
    gnd = [p for sub in find(s, "symbol") for p in find(sub, "pin") if str(first(p, "name")[1]).startswith("V_{SS}")][0]
    at = first(gnd, "at")
    unit.append(["pin", "passive", "line", ["at", float(at[1]) + 2.54, float(at[2]), int(float(at[3]))], ["length", 2.54],
                 ["name", Q(ep_name), font()], ["number", Q(num), font()]])
    return s


def write_project_lib():
    lib = ["kicad_symbol_lib", ["version", 20241209], ["generator", Q("fpgaxon_gen")],
           ["generator_version", Q("1.0")], rhd_symbol(),
           with_ep("Battery_Management", "MCP73831-2-MC", "MCP73831-2-MC_EP", "9")]
    with open(os.path.join(HERE, "fpgaxon.kicad_sym"), "w") as f:
        f.write(dump(lib) + "\n")
    with open(os.path.join(HERE, "sym-lib-table"), "w") as f:
        f.write('(sym_lib_table\n\t(version 7)\n\t(lib (name "fpgaxon")(type "KiCad")(uri "${KIPRJMOD}/fpgaxon.kicad_sym")'
                '(options "")(descr "FPGAXON parts"))\n)\n')
    with open(os.path.join(HERE, "fp-lib-table"), "w") as f:
        f.write('(fp_lib_table\n\t(version 7)\n\t(lib (name "fpgaxon")(type "KiCad")(uri "${KIPRJMOD}/fpgaxon.pretty")'
                '(options "")(descr "FPGAXON footprints"))\n)\n')
    write_footprints()


# ---------------------------------------------------------------- footprints
def _fp(name, descr, pads, courtyard):
    out = [f'(footprint "{name}"', '\t(version 20241229)', '\t(generator "fpgaxon_gen")', '\t(layer "F.Cu")',
           f'\t(descr "{descr}")', '\t(attr smd)',
           '\t(property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 0.5 0.5) (thickness 0.08))))',
           f'\t(property "Value" "{name}" (at 0 2 0) (layer "F.Fab") (effects (font (size 0.5 0.5) (thickness 0.08))))']
    for num, x, y, shape, sx, sy in pads:
        out.append(f'\t(pad "{num}" smd {shape} (at {x:.3f} {y:.3f}) (size {sx} {sy}) (layers "F.Cu" "F.Mask" "F.Paste"))')
    hx, hy = courtyard
    out.append(f'\t(fp_rect (start {-hx} {-hy}) (end {hx} {hy}) (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))')
    out.append(")")
    return "\n".join(out) + "\n"


def write_footprints():
    d = os.path.join(HERE, "fpgaxon.pretty")
    os.makedirs(d, exist_ok=True)
    lead = [(str(i + 1), (i - 8.5) * 0.5, 0.0, "rect", 0.3, 1.0) for i in range(18)]
    with open(os.path.join(d, "Lead_18_P0.5mm.kicad_mod"), "w") as f:
        f.write(_fp("Lead_18_P0.5mm", "18 bond pads for the polyimide electrode lead, 0.5 mm pitch", lead, (4.75, 0.75)))
    pads4 = [(str(i + 1), (i - 1.5) * 1.3, 0.0, "rect", 0.9, 0.9) for i in range(4)]
    with open(os.path.join(d, "Pads_4_1.0mm.kicad_mod"), "w") as f:
        f.write(_fp("Pads_4_1.0mm", "battery tab and charging coil wire pads", pads4, (2.65, 0.7)))
    pogo = [(str(i + 1), (i - 2) * 1.27, 0.0, "circle", 0.8, 0.8) for i in range(5)]
    with open(os.path.join(d, "Pogo_5_D0.8mm.kicad_mod"), "w") as f:
        f.write(_fp("Pogo_5_D0.8mm", "SWD and power pogo pads, 1.27 mm pitch", pogo, (3.2, 0.65)))


# ---------------------------------------------------------------- library symbols
_libs = {}


def lib_symbols(lib):
    if lib not in _libs:
        path = os.path.join(HERE, "fpgaxon.kicad_sym") if lib == "fpgaxon" else os.path.join(SYMDIR, f"{lib}.kicad_sym")
        tree = parse(open(path).read())
        _libs[lib] = {s[1]: s for s in find(tree, "symbol")}
    return _libs[lib]


def flat_symbol(lib_id):
    """The library symbol with `extends` resolved, renamed to lib_id for lib_symbols."""
    lib, name = lib_id.split(":")
    syms = lib_symbols(lib)
    s = syms[name]
    ext = first(s, "extends")
    if ext:
        parent = flat_symbol(f"{lib}:{ext[1]}")
        pname = parent[1].split(":")[1]
        out = [e for e in parent if not (isinstance(e, list) and e and e[0] in ("property", "symbol"))]
        out[1] = Q(lib_id)
        out += [e for e in s if isinstance(e, list) and e and e[0] == "property"]
        for sub in find(parent, "symbol"):
            sub = list(sub)
            sub[1] = Q(sub[1].replace(pname, name, 1))
            out.append(sub)
        return out
    out = list(s)
    out[1] = Q(lib_id)
    return out


def units_and_pins(sym):
    """{unit: [(number, x, y, angle)]} for body style 1 (unit 0 pins are shared)."""
    name = sym[1].split(":")[1]
    per = {}
    for sub in find(sym, "symbol"):
        tail = sub[1][len(name) + 1:]
        u, style = (int(t) for t in tail.split("_"))
        if style not in (0, 1):
            continue
        for p in find(sub, "pin"):
            at = first(p, "at")
            num = first(p, "number")[1]
            per.setdefault(u, []).append((str(num), float(at[1]), float(at[2]), int(float(at[3])) if len(at) > 3 else 0))
    shared = per.pop(0, [])
    if not per:
        per[1] = []
    for u in per:
        per[u] += shared
    return per


# ---------------------------------------------------------------- project and design rules
RULES = dict(min_clearance=0.075, min_track_width=0.075, min_via_diameter=0.3, min_through_hole_diameter=0.15,
             min_via_annular_width=0.075, min_hole_clearance=0.15, min_hole_to_hole=0.2,
             min_copper_edge_clearance=0.2, min_text_height=0.4, min_text_thickness=0.06,
             min_microvia_diameter=0.2, min_microvia_drill=0.1)
NETCLASS = dict(clearance=0.09, track_width=0.09, via_diameter=0.35, via_drill=0.15,
                microvia_diameter=0.2, microvia_drill=0.1)


def write_project(root):
    """Project file from a KiCad demo project's structure, with this board's rules
    (fine-pitch HDI: 0.09 mm track/space, 0.35/0.15 mm vias)."""
    import glob
    import json
    demo = sorted(glob.glob("/usr/share/kicad/demos/*/*.kicad_pro"))[0]
    d = json.load(open(demo))
    d["meta"]["filename"] = f"{PROJECT}.kicad_pro"
    d["sheets"] = [[str(root), "Root"]]
    d["boards"] = []
    d["board"]["design_settings"]["rules"].update(RULES)
    cls = d["net_settings"]["classes"][0]
    cls.update(NETCLASS)
    d["net_settings"]["classes"] = [cls]
    for k in ("netclass_assignments", "netclass_patterns"):
        if k in d["net_settings"]:
            d["net_settings"][k] = [] if isinstance(d["net_settings"][k], list) else None
    d["text_variables"] = {}
    sev = d["board"]["design_settings"].setdefault("rule_severities", {})
    for k in ("silk_overlap", "silk_over_copper", "silk_edge_clearance", "text_height", "text_thickness"):
        sev[k] = "ignore"                    # the implant board carries no silkscreen
    with open(os.path.join(HERE, f"{PROJECT}.kicad_pro"), "w") as f:
        json.dump(d, f, indent=2)


# ---------------------------------------------------------------- schematic
def main():
    write_project_lib()
    root = uid("root")
    lib_ids = sorted({p["lib_id"] for p in design.PARTS} | {"power:PWR_FLAG"})
    syms = {lid: flat_symbol(lid) for lid in lib_ids}
    items = []
    # layout: big ICs in the top row, passives in a grid below
    x0, y0 = 30.48, 30.48
    col_x, row_y, row_h = x0, y0, 0.0
    max_w = 520.0
    for p in sorted(design.PARTS, key=lambda q: (q["ref"][0] != "U", q["ref"])):
        sym = syms[p["lib_id"]]
        units = units_and_pins(sym)
        for u in sorted(units):
            pins = units[u]
            xs = [x for _, x, _, _ in pins] or [0]
            ys = [y for _, _, y, _ in pins] or [0]
            w = (max(xs) - min(xs)) + 60.0
            h = (max(ys) - min(ys)) + 25.0
            if col_x + w > max_w:
                col_x, row_y, row_h = x0, row_y + row_h, 0.0
            X = round((col_x - min(xs) + 25.0) / 2.54) * 2.54
            Y = round((row_y + max(ys) + 12.0) / 2.54) * 2.54
            col_x += w
            row_h = max(row_h, h)
            inst = ["symbol", ["lib_id", Q(p["lib_id"])], ["at", X, Y, 0], ["unit", u],
                    ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                    ["uuid", uid(p["ref"], u)]]
            for k, v, dy, hide in (("Reference", p["ref"], -3.0, False), ("Value", p["value"], -1.5, False),
                                   ("Footprint", p["fp"], 0, True), ("Description", p["desc"], 0, True)):
                prop = ["property", Q(k), Q(v), ["at", X, Y + min(ys) - 6.0 + dy if dy else Y, 0], font()]
                if hide:
                    prop.append(["hide", "yes"])
                inst.append(prop)
            for num, *_ in pins:
                inst.append(["pin", Q(num), ["uuid", uid(p["ref"], u, "pin", num)]])
            inst.append(["instances", ["project", Q(PROJECT), ["path", Q(f"/{root}"), ["reference", Q(p["ref"])], ["unit", u]]]])
            items.append(inst)
            for num, x, y, ang in pins:
                px, py = round(X + x, 2), round(Y - y, 2)
                net = p["pins"].get(num)
                if net is None:
                    items.append(["no_connect", ["at", px, py], ["uuid", uid(p["ref"], "nc", num)]])
                    continue
                rot, just = {0: (180, "right"), 180: (0, "left"), 90: (270, "right"), 270: (90, "left")}[ang % 360]
                items.append(["global_label", Q(net), ["shape", "passive"], ["at", px, py, rot],
                              ["effects", ["font", ["size", 1.0, 1.0]], ["justify", just]],
                              ["uuid", uid(p["ref"], "lbl", u, num)]])
    # power flags on the nets no output pin drives (ground, the filtered AFE supply, the rectified coil)
    fx = x0
    fy = row_y + row_h + 20.0
    for i, net in enumerate(sorted(design.FLAG_NETS)):
        X, Y = round((fx + i * 20.32) / 2.54) * 2.54, round(fy / 2.54) * 2.54
        ref = f"#FLG{i + 1:02d}"
        items.append(["symbol", ["lib_id", Q("power:PWR_FLAG")], ["at", X, Y, 0], ["unit", 1],
                      ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                      ["uuid", uid(ref)],
                      ["property", Q("Reference"), Q(ref), ["at", X, Y - 5, 0], font(), ["hide", "yes"]],
                      ["property", Q("Value"), Q("PWR_FLAG"), ["at", X, Y - 3.5, 0], font()],
                      ["pin", Q("1"), ["uuid", uid(ref, "pin")]],
                      ["instances", ["project", Q(PROJECT), ["path", Q(f"/{root}"), ["reference", Q(ref)], ["unit", 1]]]]])
        items.append(["global_label", Q(net), ["shape", "passive"], ["at", X, Y, 270],
                      ["effects", ["font", ["size", 1.0, 1.0]], ["justify", "right"]], ["uuid", uid(ref, "lbl")]])
    sch = ["kicad_sch", ["version", 20250610], ["generator", Q("eeschema")], ["generator_version", Q("10.0")],
           ["uuid", root], ["paper", Q("A1")],
           ["title_block", ["title", Q("FPGAXON implant")], ["rev", Q("0.1")],
            ["comment", 1, Q("generated by hardware/implant/gen_sch.py from design.py")]],
           ["lib_symbols"] + [syms[k] for k in lib_ids]] + items + [
           ["sheet_instances", ["path", Q("/"), ["page", Q("1")]]], ["embedded_fonts", "no"]]
    with open(os.path.join(HERE, f"{PROJECT}.kicad_sch"), "w") as f:
        f.write(dump(sch) + "\n")
    write_project(root)
    print(f"wrote {PROJECT}.kicad_sch: {len(design.PARTS)} parts, "
          f"{len({n for p in design.PARTS for n in p['pins'].values()})} nets")


if __name__ == "__main__":
    main()
