"""FPGAXON implant scene builder.

    blender -b --factory-startup -P blender/build_scene.py -- \
        --data out/blender_data.json --out out [--no-render] [--render-anim]

Units: 1 Blender unit = 1 mm.

Builds:
  * brain     - blender/assets/brain.{glb,gltf,obj,stl,ply} if present (auto
                scaled to 167 mm length, centred), else a procedural brain
                with central + Sylvian sulci and a gyral pattern.
  * skull     - conformal vault ~4 mm above the cortex, 6 mm thick, with a
                craniotomy at the implant site, semi-transparent.
  * implant   - titanium housing (23 mm x 5 mm) seated in the craniotomy,
                cutaway to show battery, PCB, SoC/FPGA, AFE, PMIC, radio,
                charging coil and ceramic RF window; feedthrough + lead.
  * array     - 4x4 penetrating electrodes (400 um pitch, 1.5 mm) on the
                precentral gyrus (left M1), tips in layer 5.
  * tissue    - the simulated neurons at their true positions under the
                array, cortical layers, animated with the simulated spikes;
                electrode tips light up when the chip detects a spike.
Cameras: CAM_overview, CAM_implant, CAM_array. Renders stills of each.
"""
import argparse
import glob
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector, noise
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

HERE = os.path.dirname(os.path.abspath(__file__))


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(HERE, "..", "out", "blender_data.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "..", "out"))
    ap.add_argument("--brain", default=None, help="mesh file to use instead of procedural brain")
    ap.add_argument("--brain-rot", default="0,0,0", help="XYZ degrees applied to imported brain")
    ap.add_argument("--target", default=None, help="x,y,z mm implant target on cortex (override)")
    ap.add_argument("--detail", type=int, default=7, help="icosphere subdivisions for procedural brain")
    ap.add_argument("--samples", type=int, default=48)
    ap.add_argument("--res", default="1600x900")
    ap.add_argument("--slowmo", type=float, default=5.0)
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--render-anim", action="store_true", help="render array close-up animation")
    return ap.parse_args(argv)


def collection(name, parent=None):
    c = bpy.data.collections.new(name)
    (parent or bpy.context.scene.collection).children.link(c)
    return c


def link(obj, coll):
    coll.objects.link(obj)
    return obj


def set_input(node, names, value):
    for n in names if isinstance(names, (list, tuple)) else [names]:
        if n in node.inputs:
            node.inputs[n].default_value = value
            return node.inputs[n]
    return None


def material(name, color, metallic=0.0, rough=0.5, alpha=1.0, emission=None, strength=0.0,
             transmission=0.0, subsurface=0.0):
    m = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    set_input(b, "Base Color", (*color, 1.0))
    set_input(b, "Metallic", metallic)
    set_input(b, "Roughness", rough)
    set_input(b, "Alpha", alpha)
    set_input(b, ["Transmission Weight", "Transmission"], transmission)
    set_input(b, ["Subsurface Weight", "Subsurface"], subsurface)
    if emission is not None:
        set_input(b, ["Emission Color", "Emission"], (*emission, 1.0))
        set_input(b, "Emission Strength", strength)
    if alpha < 1.0:
        for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND")):
            try:
                setattr(m, attr, val)
                break
            except Exception:
                pass
    m.diffuse_color = (*color, alpha)
    return m


def glow_material(name, base, glow, k=40.0):
    """Emission driven by the object's custom property 'glow' (animated)."""
    m = material(name, base, rough=0.4, emission=glow, strength=0.0)
    nt = m.node_tree
    b = nt.nodes.get("Principled BSDF")
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_type = "OBJECT"
    attr.attribute_name = "glow"
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = k
    nt.links.new(attr.outputs["Fac"], mul.inputs[0])
    nt.links.new(mul.outputs[0], b.inputs["Emission Strength"])
    return m


def brain_material():
    m = material("brain", (0.80, 0.55, 0.52), rough=0.55, subsurface=0.15)
    nt = m.node_tree
    b = nt.nodes.get("Principled BSDF")
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.inputs["Distance"].default_value = 4.0        # mm: sulcus scale
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.30, 0.12, 0.12, 1)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = (0.88, 0.64, 0.60, 1)
    nt.links.new(ao.outputs["AO"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    return m


def mesh_object(name, bm, coll, mat=None, smooth=True):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if smooth:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    obj = bpy.data.objects.new(name, me)
    if mat:
        me.materials.append(mat)
    return link(obj, coll)


def bake(obj):
    """Apply modifiers + transform into a fresh mesh (works in background mode)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = bpy.data.meshes.new_from_object(ev)
    me.transform(obj.matrix_world)
    obj.modifiers.clear()
    old = obj.data
    obj.data = me
    obj.matrix_world = Matrix.Identity(4)
    if old.users == 0:
        bpy.data.meshes.remove(old)
    return obj


def primitive(kind, coll, name, mat=None, **kw):
    bm = bmesh.new()
    if kind == "cyl":
        bmesh.ops.create_cone(bm, cap_ends=True, segments=kw.get("seg", 64),
                              radius1=kw["r"], radius2=kw.get("r2", kw["r"]), depth=kw["h"])
    elif kind == "box":
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector(kw["size"]), verts=bm.verts)
    elif kind == "sphere":
        bmesh.ops.create_icosphere(bm, subdivisions=kw.get("sub", 2), radius=kw["r"])
    elif kind == "torus":
        maj, mn, seg = kw["R"], kw["r"], kw.get("seg", 96)
        verts = []
        for i in range(seg):
            a = 2 * math.pi * i / seg
            ring = []
            for j in range(12):
                b = 2 * math.pi * j / 12
                ring.append(bm.verts.new(((maj + mn * math.cos(b)) * math.cos(a),
                                          (maj + mn * math.cos(b)) * math.sin(a), mn * math.sin(b))))
            verts.append(ring)
        for i in range(seg):
            for j in range(12):
                bm.faces.new((verts[i][j], verts[(i + 1) % seg][j],
                              verts[(i + 1) % seg][(j + 1) % 12], verts[i][(j + 1) % 12]))
    obj = mesh_object(name, bm, coll, mat, smooth=kind in ("sphere", "torus", "cyl"))
    if kind == "cyl":
        # flat caps should not be smooth-shaded: use auto-smooth-like split by angle
        obj.data.polygons.foreach_set("use_smooth", [len(p.vertices) == 4 for p in obj.data.polygons])
    obj.location = kw.get("loc", (0, 0, 0))
    return obj


def look_at(obj, target, up=None):
    f = (Vector(target) - obj.location).normalized()
    if up is None:
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = f.to_track_quat("-Z", "Y")
        return
    r = f.cross(Vector(up)).normalized()
    u = r.cross(f)
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = Matrix((r, u, -f)).transposed().to_quaternion()


def frame_from_normal(origin, n):
    z = n.normalized()
    a = Vector((0, 1, 0))
    y = (a - z * a.dot(z)).normalized()
    x = y.cross(z)
    M = Matrix((x, y, z)).transposed().to_4x4()
    M.translation = origin
    return M


def smoothstep(e0, e1, x):
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3 - 2 * t)


# ----------------------------------------------------------------------------
# brain
# ----------------------------------------------------------------------------
CS_Y0, CS_SLOPE, CS_ZREF = -8.0, 0.45, 60.0   # central sulcus: y = Y0 + SLOPE*(ZREF - z)


def central_sulcus_y(z):
    return CS_Y0 + CS_SLOPE * (CS_ZREF - z)


def hemisphere(side, sub, coll, mat):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=1.0)
    cx = 35.5 * side
    for v in bm.verts:
        x, y, z = v.co
        lat = x * side
        llat = 34.0 * lat if lat >= 0 else -34.0 * (abs(lat) ** 0.55)
        taper = 1.0 - 0.20 * max(0.0, y) ** 2 - 0.10 * max(0.0, -y) ** 2
        lz = 52.0 * z if z > 0 else 36.0 * z
        # temporal lobe hangs lower, laterally, in the middle third
        lz -= 12.0 * math.exp(-((y - 0.1) / 0.3) ** 2) * max(0.0, -z) * max(0.0, lat)
        v.co = Vector((cx + side * llat * taper, 82.0 * y, lz + 10.0))
    bm.normal_update()
    off = Vector((17.3, -4.1, 9.7)) * (1 if side > 0 else 2)
    for v in bm.verts:
        p = v.co
        w = noise.noise_vector(p * 0.025 + off) * 6.0
        n1 = noise.noise((p + w) * 0.085 + off)
        groove = 1.0 - smoothstep(0.0, 0.16, abs(n1))
        dcs = p.y - central_sulcus_y(p.z)
        groove *= 1.0 - 0.85 * math.exp(-((dcs - 6.0) / 4.0) ** 2)   # clean precentral gyrus
        disp = -5.0 * groove ** 1.5 + 0.8 * (1.0 - groove)
        lat = (p.x - cx) * side
        dorsal = smoothstep(-10.0, 15.0, p.z)
        disp -= 5.5 * math.exp(-(dcs / 1.6) ** 2) * dorsal                      # central sulcus
        if lat > 5.0 and p.y < 32.0:                                           # Sylvian fissure
            zs = 2.0 + 0.28 * (25.0 - p.y)
            disp -= 6.0 * math.exp(-((p.z - zs) / 1.8) ** 2) * smoothstep(5.0, 20.0, lat)
        v.co = p + v.normal * disp
    return mesh_object(f"cerebrum_{'L' if side < 0 else 'R'}", bm, coll, mat)


def cerebellum(coll, mat):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=6, radius=1.0)
    for v in bm.verts:
        x, y, z = v.co
        v.co = Vector((48.0 * x, -62.0 + 27.0 * y, -30.0 + 22.0 * z))
    bm.normal_update()
    for v in bm.verts:
        p = v.co
        d = -0.8 * abs(math.sin(p.z * 1.4 + 2.0 * noise.noise(p * 0.05)))
        d -= 3.0 * math.exp(-(p.x / 2.5) ** 2) * smoothstep(-70.0, -80.0, p.y)
        v.co = p + v.normal * d
    return mesh_object("cerebellum", bm, coll, mat)


def brainstem(coll, mat):
    obj = primitive("cyl", coll, "brainstem", mat, r=9.0, r2=12.0, h=55.0, seg=48)
    obj.location = (0, -30.0, -52.0)
    obj.rotation_euler = (math.radians(-18), 0, 0)
    return bake(obj)


def import_brain(path, rot_deg, coll, mat):
    ext = os.path.splitext(path)[1].lower()
    before = set(bpy.data.objects)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=path)
    elif ext == ".ply":
        bpy.ops.wm.ply_import(filepath=path)
    else:
        raise ValueError(f"unsupported brain format {ext}")
    new = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    bm = bmesh.new()
    for o in new:
        tmp = bmesh.new()
        tmp.from_mesh(o.data)
        tmp.transform(o.matrix_world)
        me = bpy.data.meshes.new("tmp")
        tmp.to_mesh(me)
        tmp.free()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
    for o in [o for o in bpy.data.objects if o not in before]:
        bpy.data.objects.remove(o)
    rx, ry, rz = (math.radians(float(a)) for a in rot_deg.split(","))
    bm.transform(Matrix.Rotation(rx, 4, "X") @ Matrix.Rotation(ry, 4, "Y") @ Matrix.Rotation(rz, 4, "Z"))
    xs = [v.co for v in bm.verts]
    lo = Vector((min(c.x for c in xs), min(c.y for c in xs), min(c.z for c in xs)))
    hi = Vector((max(c.x for c in xs), max(c.y for c in xs), max(c.z for c in xs)))
    s = 167.0 / max(hi - lo)
    bmesh.ops.translate(bm, vec=-(lo + hi) / 2, verts=bm.verts)
    bmesh.ops.scale(bm, vec=(s, s, s), verts=bm.verts)
    print(f"[brain] imported {path}: {len(bm.verts)} verts, scaled x{s:.3g}")
    return [mesh_object("brain_imported", bm, coll, mat)]


def bvh_of(objs):
    verts, polys, off = [], [], 0
    for o in objs:
        me = o.data
        verts += [o.matrix_world @ v.co for v in me.vertices]
        polys += [[i + off for i in p.vertices] for p in me.polygons]
        off += len(me.vertices)
    return BVHTree.FromPolygons(verts, polys), verts


def find_target(objs, override, procedural):
    bvh, verts = bvh_of(objs)
    if override:
        p = Vector([float(a) for a in override.split(",")])
        loc, nrm, _, _ = bvh.find_nearest(p)
        return loc, smoothed_normal(verts, loc, nrm)
    # M1 hand knob: dorsal convexity of the left precentral gyrus, ~35-40 mm from midline
    d_out = Vector((-0.15, 0.0, 0.99)).normalized()
    best = None
    for dy in [i * 0.5 for i in range(-8, 9)]:
        for dz in (-6.0, -3.0, 0.0, 3.0):
            c = Vector((-32.0, 2.5 + dy, 10.0 + dz))
            hit, nrm, _, _ = bvh.ray_cast(c + d_out * 200.0, -d_out)
            if hit is None:
                continue
            ok = True
            if procedural:
                dcs = hit.y - central_sulcus_y(hit.z)
                ok = 3.0 <= dcs <= 9.0
            r = (hit - c).length
            if ok and (best is None or r > best[0]):
                best = (r, hit, nrm)
    _, loc, nrm = best
    return loc, smoothed_normal(verts, loc, nrm)


def smoothed_normal(verts, loc, fallback, radius=7.0):
    kd = KDTree(len(verts))
    for i, v in enumerate(verts):
        kd.insert(v, i)
    kd.balance()
    pts = [co for co, _, _ in kd.find_range(loc, radius)]
    if len(pts) < 10:
        return fallback.normalized()
    c = sum(pts, Vector()) / len(pts)
    # normal = smallest-variance direction of the local patch (PCA), oriented outward
    cov = [[sum((p[i] - c[i]) * (p[j] - c[j]) for p in pts) for j in range(3)] for i in range(3)]
    M = Matrix(cov)
    v = Vector((fallback)).normalized()
    inv = M.inverted_safe()
    for _ in range(30):            # inverse power iteration -> smallest eigenvector
        v = (inv @ v).normalized()
    return v if v.dot(fallback) > 0 else -v


# ----------------------------------------------------------------------------
# skull
# ----------------------------------------------------------------------------
def skull(brain_objs, coll, mat, P, n, hole_r=12.5):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=5, radius=1.0)
    bmesh.ops.scale(bm, vec=(95, 120, 95), verts=bm.verts)
    obj = mesh_object("skull", bm, coll, mat)
    obj.location = (0, -10, 0)
    obj = bake(obj)
    bvh, _ = bvh_of(brain_objs)
    for v in obj.data.vertices:          # shrink onto the brain, then offset outwards
        loc, nrm, _, _ = bvh.find_nearest(v.co)
        if loc is not None:
            v.co = loc + (v.co - loc).normalized() * 4.0
    sm = obj.modifiers.new("smooth", "SMOOTH")
    sm.factor, sm.iterations = 1.0, 25
    obj = bake(obj)
    so = obj.modifiers.new("thickness", "SOLIDIFY")
    so.thickness, so.offset = 6.0, 1.0
    obj = bake(obj)
    # cut the vault (remove skull base) and drill the craniotomy
    cutter_coll = collection("_cutters")
    base = primitive("box", cutter_coll, "cut_base", size=(400, 400, 200), loc=(0, 0, -112.0))
    hole = primitive("cyl", cutter_coll, "cut_hole", r=hole_r, h=60.0, seg=96)
    hole.matrix_world = frame_from_normal(P + n * 8.0, n)
    for c in (base, hole):
        b = obj.modifiers.new("cut", "BOOLEAN")
        b.operation, b.object = "DIFFERENCE", c
        try:
            b.solver = "EXACT"
        except Exception:
            pass
    obj = bake(obj)
    for c in (base, hole):
        bpy.data.objects.remove(c)
    bpy.data.collections.remove(cutter_coll)
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    return obj


# ----------------------------------------------------------------------------
# implant
# ----------------------------------------------------------------------------
def implant(P, n, coll, mats, cam_side):
    """Housing seated in the craniotomy. Local frame: z along cortical normal,
    origin at housing bottom (5.5 mm above the pia)."""
    root = bpy.data.objects.new("IMPLANT_FRAME", None)
    link(root, coll)
    root.matrix_world = frame_from_normal(P + n * 5.5, n)
    parts = []

    def add(obj):
        obj.parent = root
        parts.append(obj)
        return obj

    # cutaway: remove the quadrant facing the implant camera from every disc layer
    cut = primitive("box", coll, "_cut", size=(14, 14, 12),
                    loc=(math.copysign(7, cam_side.x), math.copysign(7, cam_side.y), 2.5))
    cut.parent = root

    def cutaway(obj, extra=()):
        for c in (*extra, cut):
            b = obj.modifiers.new("b", "BOOLEAN")
            b.operation, b.object = "DIFFERENCE", c
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
        mats_ = list(obj.data.materials)
        obj.modifiers.clear()
        obj.data = me
        me.materials.clear()
        for m in mats_:
            me.materials.append(m)
        return obj

    # titanium can (open top; the lid is the ceramic RF/charging window)
    shell = add(primitive("cyl", coll, "housing_titanium", mats["ti"], r=11.5, h=4.4, loc=(0, 0, 2.2), seg=96))
    inner = primitive("cyl", coll, "_inner", r=10.9, h=4.4, loc=(0, 0, 2.6), seg=96)
    inner.parent = root
    cutaway(shell, extra=(inner,))
    bpy.data.objects.remove(inner)
    for name, mat_, kw in (("battery_LiIon", "battery", dict(r=8.0, h=1.6, loc=(0, 0, 1.2))),
                           ("pcb", "pcb", dict(r=10.5, h=0.6, loc=(0, 0, 2.4))),
                           ("rf_window_ceramic", "ceramic", dict(r=11.5, h=0.6, loc=(0, 0, 4.7)))):
        cutaway(add(primitive("cyl", coll, name, mats[mat_], seg=96, **kw)))
    cutaway(add(primitive("torus", coll, "charging_coil", mats["copper"], R=9.6, r=0.35, loc=(0, 0, 4.0))))
    bpy.data.objects.remove(cut)

    # components on the PCB, all outside the cutaway quadrant (x<0, y<0)
    comps = [("SoC_FPGA_iCE40UP5K", (7.0, 7.0, 0.9), (-3.5, 4.0), mats["chip"]),
             ("AFE_16ch", (4.0, 4.0, 0.8), (5.0, -3.5), mats["chip"]),
             ("PMIC", (3.0, 3.0, 0.8), (7.5, 3.0), mats["chip"]),
             ("radio_BLE", (3.0, 3.0, 0.8), (3.5, 7.0), mats["chip"]),
             ("crystal", (2.0, 1.2, 0.5), (8.5, -0.5), mats["metal"])]
    for name, size, (x, y), m in comps:
        add(primitive("box", coll, name, m, size=size, loc=(x, y, 2.7 + size[2] / 2)))
    add(primitive("cyl", coll, "feedthrough", mats["ceramic"], r=1.2, h=1.2, loc=(7.0, 0, -0.4)))

    # lead: feedthrough -> down through the dura -> array (array top at z=-5.25)
    cu = bpy.data.curves.new("lead", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth, cu.bevel_resolution = 0.28, 4
    sp = cu.splines.new("BEZIER")
    pts = [(7.0, 0, -1.0), (8.5, 0, -3.2), (4.0, 0, -5.0), (1.0, 0, -5.12)]
    sp.bezier_points.add(len(pts) - 1)
    for bp, co in zip(sp.bezier_points, pts):
        bp.co = co
        bp.handle_left_type = bp.handle_right_type = "AUTO"
    lead = bpy.data.objects.new("lead_polyimide", cu)
    cu.materials.append(mats["lead"])
    link(lead, coll)
    add(lead)
    return root, parts


def labels(coll, items, cam):
    out = []
    for text, loc in items:
        cu = bpy.data.curves.new(text, "FONT")
        cu.body = text
        cu.size = 1.3
        cu.align_x = "CENTER"
        o = bpy.data.objects.new("label_" + text, cu)
        link(o, coll)
        o.location = loc
        c = o.constraints.new("TRACK_TO")
        c.target, c.track_axis, c.up_axis = cam, "TRACK_Z", "UP_Y"
        o.data.materials.append(material("label_" + text, (1, 1, 1), emission=(1, 1, 1), strength=2.0))
        out.append(o)
    return out


# ----------------------------------------------------------------------------
# electrode array + simulated tissue
# ----------------------------------------------------------------------------
LAYERS_MM = [("L1", 0.0, 0.3), ("L2/3", 0.3, 1.2), ("L5", 1.2, 2.3), ("L6", 2.3, 3.0)]


def array_and_tissue(P, n, data, coll, tissue_coll, mats):
    root = bpy.data.objects.new("ARRAY_FRAME", None)
    link(root, coll)
    root.matrix_world = frame_from_normal(P, n)
    A = data["array"]
    L = A["shank_len_um"] / 1000.0
    span = (A["cols"] - 1) * A["pitch_um"] / 1000.0 + 0.4

    base = primitive("box", coll, "array_base", mats["silicon"], size=(span, span, 0.25), loc=(0, 0, 0.125))
    base.parent = root
    sites = []
    for ch, (x, y, depth) in enumerate(data["sites"]):
        x, y, d = x / 1000.0, y / 1000.0, depth / 1000.0
        sh = primitive("cyl", coll, f"shank_{ch:02d}", mats["silicon"], r=0.04, r2=0.004, h=L, seg=16,
                       loc=(x, y, -L / 2))
        sh.parent = root
        s = primitive("sphere", coll, f"site_ch{ch:02d}", mats["site"], r=0.018, sub=2,
                      loc=(x, y, -d + 0.03))
        s.parent = root
        s["glow"] = 0.0
        sites.append(s)

    # cortical block with layer boundaries
    blk = primitive("box", tissue_coll, "cortex_block", mats["tissue"], size=(span + 1.2, span + 1.2, 3.0),
                    loc=(0, 0, -1.5))
    blk.parent = root
    for name, top, bot in LAYERS_MM[1:]:
        pl = primitive("box", tissue_coll, f"layer_boundary_{name}", mats["layer"],
                       size=(span + 1.2, span + 1.2, 0.002), loc=(0, 0, -top))
        pl.parent = root
    for name, top, bot in LAYERS_MM:
        cu = bpy.data.curves.new(name, "FONT")
        cu.body, cu.size = name, 0.16
        o = bpy.data.objects.new("label_" + name, cu)
        link(o, tissue_coll)
        o.parent = root
        o.location = ((span + 1.2) / 2 + 0.05, -(span + 1.2) / 2, -(top + bot) / 2)
        o.rotation_euler = (math.radians(90), 0, 0)
        o.data.materials.append(mats["label"])

    # neurons
    inter_me = bpy.data.meshes.new("interneuron")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.008)
    bm.to_mesh(inter_me)
    bm.free()
    inter_me.materials.append(mats["inter"])
    neurons = []
    for i, nd in enumerate(data["neurons"]):
        x, y, z = (c / 1000.0 for c in nd["p"])
        if nd["exc"]:
            bm = bmesh.new()
            bmesh.ops.create_cone(bm, cap_ends=True, segments=6, radius1=0.011, radius2=0.0, depth=0.024)
            dend = max(z - 0.1, 0.05)       # apical dendrite up to layer 1
            r = bmesh.ops.create_cone(bm, cap_ends=False, segments=4, radius1=0.0009, radius2=0.0005,
                                      depth=dend)
            bmesh.ops.translate(bm, vec=(0, 0, dend / 2 + 0.006), verts=r["verts"])
            dv = set(r["verts"])
            for fc in bm.faces:
                if all(v in dv for v in fc.verts):
                    fc.material_index = 1
            me = bpy.data.meshes.new(f"pyr_{i}")
            bm.to_mesh(me)
            bm.free()
            me.materials.append(mats["pyr"])
            me.materials.append(mats["dendrite"])
        else:
            me = inter_me
        o = bpy.data.objects.new(f"neuron_{i:03d}_{'pyr' if nd['exc'] else 'int'}", me)
        link(o, tissue_coll)
        o.parent = root
        o.location = (x, y, -z)
        o["glow"] = 0.0
        neurons.append(o)
    return root, sites, neurons, blk


def get_fcurve(obj, path):
    obj.keyframe_insert(data_path=path, frame=0)
    ad = obj.animation_data
    act = ad.action
    fcs = getattr(act, "fcurves", None)
    if fcs is None:
        from bpy_extras import anim_utils
        fcs = anim_utils.action_get_channelbag_for_slot(act, ad.action_slot).fcurves
    return fcs.find(path)


def animate_glow(obj, frames, n_frames, tau=1.5):
    """frames: float frame numbers of events -> exponentially decaying 'glow'."""
    env = [0.0] * (n_frames + 2)
    for f in frames:
        k0 = int(math.ceil(f))
        for k in range(k0, min(k0 + 8, n_frames + 2)):
            env[k] = max(env[k], math.exp(-(k - f) / tau))
    keys = [(k, v) for k, v in enumerate(env)
            if v > 0.01 or (k > 0 and env[k - 1] > 0.01) or (k + 1 < len(env) and env[k + 1] > 0.01)]
    if not keys:
        return
    fc = get_fcurve(obj, '["glow"]')
    fc.keyframe_points.clear()
    fc.keyframe_points.add(len(keys))
    co = []
    for k, v in keys:
        co += [float(k), v]
    fc.keyframe_points.foreach_set("co", co)
    for kp in fc.keyframe_points:
        kp.interpolation = "LINEAR"
    fc.update()


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def main():
    args = parse_args()
    with open(args.data) as f:
        data = json.load(f)
    os.makedirs(args.out, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 0.001
    sc.unit_settings.length_unit = "MILLIMETERS"

    mats = dict(
        ti=material("titanium", (0.62, 0.62, 0.64), metallic=1.0, rough=0.28),
        battery=material("battery", (0.15, 0.15, 0.17), metallic=0.6, rough=0.4),
        pcb=material("pcb_polyimide", (0.55, 0.33, 0.08), rough=0.45),
        chip=material("chip_package", (0.05, 0.05, 0.06), rough=0.35),
        metal=material("metal", (0.8, 0.8, 0.8), metallic=1.0, rough=0.2),
        copper=material("copper", (0.95, 0.5, 0.3), metallic=1.0, rough=0.25),
        ceramic=material("zirconia", (0.92, 0.92, 0.9), rough=0.3, alpha=0.55),
        lead=material("lead", (0.85, 0.6, 0.15), rough=0.35),
        silicon=material("silicon", (0.55, 0.58, 0.65), metallic=0.85, rough=0.25),
        site=glow_material("electrode_site", (0.9, 0.85, 0.5), (1.0, 0.85, 0.2), k=60.0),
        tissue=material("tissue", (0.85, 0.55, 0.55), rough=0.6, alpha=0.08),
        layer=material("layer_boundary", (0.9, 0.9, 1.0), alpha=0.18),
        label=material("label", (1, 1, 1), emission=(1, 1, 1), strength=1.5),
        pyr=glow_material("pyramidal", (0.08, 0.12, 0.25), (0.35, 0.75, 1.0), k=60.0),
        inter=glow_material("interneuron", (0.25, 0.06, 0.08), (1.0, 0.35, 0.3), k=60.0),
        dendrite=material("dendrite", (0.4, 0.5, 0.7), rough=0.5, alpha=0.12),
        skull=material("bone", (0.92, 0.88, 0.78), rough=0.6, alpha=0.12),
    )

    c_brain = collection("Brain")
    c_skull = collection("Skull")
    c_impl = collection("Implant")
    c_array = collection("ElectrodeArray")
    c_tissue = collection("SimulatedTissue")
    c_cam = collection("Cameras_Lights")

    brain_path = args.brain
    if brain_path is None:
        found = sorted(sum([glob.glob(os.path.join(HERE, "assets", f"brain.{e}"))
                            for e in ("glb", "gltf", "obj", "stl", "ply")], []))
        brain_path = found[0] if found else None
    bmat = brain_material()
    if brain_path:
        brain_objs = import_brain(brain_path, args.brain_rot, c_brain, bmat)
        procedural = False
    else:
        print(f"[brain] procedural brain (subdiv {args.detail}); drop a mesh in blender/assets/ to replace")
        brain_objs = [hemisphere(-1, args.detail, c_brain, bmat), hemisphere(1, args.detail, c_brain, bmat),
                      cerebellum(c_brain, bmat), brainstem(c_brain, bmat)]
        procedural = True

    P, n = find_target(brain_objs[:1] if procedural else brain_objs, args.target, procedural)
    print(f"[target] implant target on cortex: {tuple(round(c, 1) for c in P)}  normal {tuple(round(c, 2) for c in n)}")
    M = frame_from_normal(P, n)
    t1 = M.col[0].xyz
    t2 = M.col[1].xyz

    skull(brain_objs, c_skull, mats["skull"], P, n)
    # cutaway faces the implant camera, which sits at -t1 / -t2 in housing frame
    impl_root, impl_parts = implant(P, n, c_impl, mats, cam_side=Vector((-1, -1, 0)))
    arr_root, sites, neurons, blk = array_and_tissue(P, n, data, c_array, c_tissue, mats)

    # --- cameras & lights ---
    def camera(name, loc, target, lens=50.0, clip=(1.0, 3000.0), up=None):
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        cd.clip_start, cd.clip_end = clip
        o = bpy.data.objects.new(name, cd)
        link(o, c_cam)
        o.location = loc
        look_at(o, target, up)
        return o

    cam_over = camera("CAM_overview", Vector((-330, 170, 120)), Vector((0, -10, 0)), lens=50, up=Vector((0, 0, 1)))
    cam_impl = camera("CAM_implant", P + n * 40 - t1 * 32 - t2 * 32, P + n * 6.5, lens=60, up=n)
    cam_arr = camera("CAM_array", P - n * 0.4 - t1 * 4.5 - t2 * 5.5, P - n * 1.1, lens=40,
                     clip=(0.01, 500), up=n)
    labels(c_impl, [("SoC / FPGA", M @ Vector((-3.5, 4.0, 11.5))),
                    ("16-ch AFE", M @ Vector((6.0, -4.0, 10.0))),
                    ("Li-ion cell", M @ Vector((-9.0, -9.0, 1.5))),
                    ("lead to array", M @ Vector((11.0, 0.0, 0.5)))], cam_impl)

    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 4.5
    sun.data.angle = math.radians(3)                  # crisp shadows in the sulci
    sun.rotation_euler = (math.radians(62), math.radians(-10), math.radians(-150))
    link(sun, c_cam)
    fill = bpy.data.objects.new("fill", bpy.data.lights.new("fill", "SUN"))
    fill.data.energy = 0.5
    fill.rotation_euler = (math.radians(-60), math.radians(40), 0)
    link(fill, c_cam)
    world = bpy.data.worlds.new("world")
    sc.world = world
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.03, 0.035, 0.045, 1)
        bg.inputs[1].default_value = 0.6

    # --- animation from the simulation ---
    fps = 24
    n_frames = int(data["anim_seconds"] * args.slowmo * fps)
    sc.render.fps = fps
    sc.frame_start, sc.frame_end = 1, n_frames
    to_frame = lambda t: 1.0 + t * args.slowmo * fps
    per_neuron = {}
    for t, i in zip(data["spikes"]["t"], data["spikes"]["n"]):
        per_neuron.setdefault(i, []).append(to_frame(t))
    for i, o in enumerate(neurons):
        animate_glow(o, per_neuron.get(i, []), n_frames)
    per_ch = {}
    for t, ch in zip(data["chip_events"]["t"], data["chip_events"]["ch"]):
        per_ch.setdefault(ch, []).append(to_frame(t))
    for ch, o in enumerate(sites):
        animate_glow(o, per_ch.get(ch, []), n_frames, tau=2.5)
    ev_frames = [int(f) for fs_ in per_ch.values() for f in fs_]
    hist = [0] * (n_frames + 1)
    for f in ev_frames:
        if 0 <= f <= n_frames:
            for k in range(f, min(f + 3, n_frames + 1)):
                hist[k] += 1
    best_frame = max(range(1, n_frames + 1), key=lambda k: hist[k]) if ev_frames else n_frames // 2
    sc.frame_set(best_frame)
    print(f"[anim] {n_frames} frames ({data['anim_seconds']} s simulated, {args.slowmo}x slow motion); "
          f"stills at frame {best_frame}")

    # --- render settings ---
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = args.samples
    try:
        sc.cycles.use_denoising = True
    except Exception:
        pass
    w, h = (int(v) for v in args.res.split("x"))
    sc.render.resolution_x, sc.render.resolution_y = w, h
    sc.render.film_transparent = False
    sc.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in
                                                          sc.view_settings.bl_rna.properties["view_transform"].enum_items] else "Filmic"

    for scr in bpy.data.screens:
        for area in scr.areas:
            for sp in area.spaces:
                if sp.type == "VIEW_3D":
                    sh = sp.shading
                    sh.type = "SOLID"
                    sh.light = "STUDIO"
                    sh.show_cavity = True
                    sh.cavity_type = "BOTH"
                    sh.curvature_ridge_factor = 1.0
                    sh.curvature_valley_factor = 2.0
                    sh.show_shadows = True
                    sh.color_type = "MATERIAL"
                    sp.clip_start, sp.clip_end = 0.01, 5000.0
    blend_path = os.path.join(os.path.abspath(args.out), "fpgaxon_scene.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    print(f"[save] {blend_path}")
    if args.no_render:
        return

    shots = {
        "overview": (cam_over, dict(tissue=False, labels=False)),
        "implant": (cam_impl, dict(tissue=False, labels=True)),
        "array": (cam_arr, dict(tissue=True, labels=False, hide_big=True)),
    }
    label_objs = [o for o in c_impl.objects if o.name.startswith("label_")]
    rdir = os.path.join(os.path.abspath(args.out), "renders")
    os.makedirs(rdir, exist_ok=True)
    for name, (cam, opt) in shots.items():
        c_tissue.hide_render = not opt["tissue"]
        for o in label_objs:
            o.hide_render = not opt["labels"]
        big = opt.get("hide_big", False)
        c_brain.hide_render = big
        c_skull.hide_render = big
        for o in impl_parts:
            if o.name != "lead_polyimide":
                o.hide_render = big
        sc.camera = cam
        sc.render.filepath = os.path.join(rdir, f"{name}.png")
        bpy.ops.render.render(write_still=True)
        print(f"[render] {sc.render.filepath}")

    if args.render_anim:
        sc.camera = cam_arr
        sc.render.filepath = os.path.join(rdir, "array_anim", "frame_")
        bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main()
