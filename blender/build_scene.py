"""FPGAXON implant scene builder.

    blender -b --factory-startup -P blender/build_scene.py -- \
        --data out/blender_data.json --out out [--no-render] [--render-anim]

Units: 1 Blender unit = 1 mm.

Builds:
  * brain     - blender/assets/brain.{glb,gltf,obj,stl,ply} if present (auto
                scaled to 167 mm length, centred), else a procedural brain
                with central + Sylvian sulci and a gyral pattern.
  * head      - adult head to ANSUR II proportions (lofted, no face features),
                scalp 5.5 mm; skull vault 6.5 mm, 4 mm above the cortex, cut
                along the cranial base, with a craniotomy at the implant site.
  * implant   - titanium housing (23 mm x 7 mm) seated in the craniotomy,
                cutaway to show the cell, the routed board from KiCad
                (out/pcb3d/implant.glb), charging coil and ceramic RF window;
                feedthrough + lead.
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
    ap.add_argument("--procedural-head", action="store_true",
                    help="lofted ANSUR head and procedural brain instead of blender/assets/head_mri.obj")
    ap.add_argument("--detail", type=int, default=8, help="icosphere subdivisions for procedural brain")
    ap.add_argument("--samples", type=int, default=48)
    ap.add_argument("--res", default="1600x900")
    ap.add_argument("--slowmo", type=float, default=10.0)
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--render-anim", action="store_true", help="render array close-up animation")
    ap.add_argument("--anim-res", default="800x450")
    ap.add_argument("--anim-samples", type=int, default=12)
    ap.add_argument("--anim-frames", default="", help="start,end (default: whole range)")
    ap.add_argument("--anim-step", type=int, default=1)
    ap.add_argument("--no-stills", action="store_true")
    ap.add_argument("--live", action="store_true",
                    help="build into a fresh 'FPGAXON' scene of the running Blender (MCP) "
                         "instead of resetting to factory settings; implies --no-render")
    return ap.parse_args(argv)


def fresh_scene(name="FPGAXON"):
    """Live mode: replace only our own scene, leave the user's other scenes alone."""
    old = bpy.data.scenes.get(name)
    if old is not None:
        for c in list(old.collection.children_recursive):
            for o in list(c.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.data.collections.remove(c)
        bpy.data.scenes.remove(old)
    for blk in (bpy.data.meshes, bpy.data.curves, bpy.data.materials, bpy.data.cameras,
                bpy.data.lights, bpy.data.images):
        for d in list(blk):
            if d.users == 0:
                blk.remove(d)
    sc = bpy.data.scenes.new(name)
    if bpy.context.window is not None:
        bpy.context.window.scene = sc
    return sc


# halo colour per unit the on-chip sorter assigns (rtl/dsp/sorter.sv), FF = unsorted
UNSORTED = 0xFF
UNIT_COLOURS = [(0.1, 0.85, 1.0), (1.0, 0.2, 0.8), (0.4, 1.0, 0.2), (1.0, 0.9, 0.15)]
UNSORTED_COLOUR = (1.0, 0.55, 0.1)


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
    cx = 32.0 * side
    for v in bm.verts:
        x, y, z = v.co
        lat = x * side
        llat = 30.0 * lat if lat >= 0 else -30.0 * (abs(lat) ** 0.55)
        llat *= 1.0 - 0.32 * max(0.0, z) ** 3                                   # domed vertex
        taper = 1.0 - 0.32 * max(0.0, y) ** 2 - 0.12 * max(0.0, -y) ** 2
        lz = 52.0 * z if z > 0 else 36.0 * z
        # temporal lobe hangs lower, laterally, in the middle third
        lz -= 12.0 * math.exp(-((y - 0.1) / 0.3) ** 2) * max(0.0, -z) * max(0.0, lat)
        # frontal and occipital poles converge towards the midline (about 22 mm off it, not 32)
        conv = 1.0 - 0.30 * max(0.0, y) ** 3 - 0.25 * max(0.0, -y) ** 3   # and the occipital poles
        v.co = Vector(((cx + side * llat * taper) * conv, 78.5 * y, lz + 10.0))
    bm.normal_update()
    off = Vector((17.3, -4.1, 9.7)) * (1 if side > 0 else 2)
    for v in bm.verts:
        p = v.co
        # Gyri: zero-crossings of a domain-warped noise field give long meandering
        # sulci (~10 mm gyral period); gyral crowns are rounded, sulci narrow and deep.
        w = noise.noise_vector(p * 0.02 + off) * 9.0
        a1 = abs(noise.noise((p + w) * 0.074 + off))
        a2 = abs(noise.noise((p + w * 0.7) * 0.11 + off * 3.1))
        seg = smoothstep(0.15, 0.35, noise.noise(p * 0.05 + off * 1.7))         # sulcal branches in segments
        sulc1 = 1.0 - smoothstep(0.0, 0.05, a1)
        sulc2 = (1.0 - smoothstep(0.0, 0.04, a2)) * seg * smoothstep(0.1, 0.3, a1)
        crown = math.sqrt(smoothstep(0.0, 0.3, a1))
        dcs = p.y - central_sulcus_y(p.z)
        dorsal = smoothstep(-10.0, 15.0, p.z)
        # keep the pre- and postcentral gyri as clean parallel strips beside the central sulcus
        clean = math.exp(-((dcs - 6.5) / 4.5) ** 2) + math.exp(-((dcs + 6.0) / 4.0) ** 2) * 0.8
        clean = min(1.0, clean) * dorsal
        sulc1 *= 1.0 - 0.95 * clean
        sulc2 *= 1.0 - 0.9 * clean
        disp = 2.0 * crown * (1.0 - 0.6 * clean) + 1.6 * clean - 6.0 * sulc1 - 3.5 * sulc2
        disp -= 7.0 * math.exp(-(dcs / 1.1) ** 2) * dorsal                      # central sulcus
        disp -= 4.5 * math.exp(-((dcs - 13.0) / 1.0) ** 2) * dorsal * smoothstep(20, 45, abs(p.x - cx * 0.0))  # precentral sulcus
        lat = (p.x - cx) * side
        if lat > 5.0 and p.y < 32.0:                                           # Sylvian fissure
            zs = 2.0 + 0.28 * (25.0 - p.y)
            disp -= 7.0 * math.exp(-((p.z - zs) / 1.5) ** 2) * smoothstep(5.0, 20.0, lat)
        # medial wall flattening near the longitudinal fissure
        v.co = p + v.normal * disp
    bm.normal_update()
    return mesh_object(f"cerebrum_{'L' if side < 0 else 'R'}", bm, coll, mat)


def cerebellum(coll, mat):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=6, radius=1.0)
    for v in bm.verts:
        x, y, z = v.co
        v.co = Vector((46.0 * x, -52.0 + 25.0 * y, -30.0 + 21.0 * z))   # under the occipital lobes
    bm.normal_update()
    for v in bm.verts:
        p = v.co
        d = -0.8 * abs(math.sin(p.z * 1.4 + 2.0 * noise.noise(p * 0.05)))
        d -= 3.0 * math.exp(-(p.x / 2.5) ** 2) * smoothstep(-60.0, -70.0, p.y)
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
# Head profile: one cross-section per depth d below the vertex (mm), each a front
# and a back superellipse half joined at the widest line y0:
#   (d, y0, W, yf, yb, nf, nb)  W half-width, yf / yb front / back extent,
#   nf / nb exponents (2 = ellipse, < 2 pointed, > 2 boxy). y is anterior, from
# the ear canal (tragion). Anchored to ANSUR II male means (US Army 2012,
# n = 4082): head length 199.5, head breadth 154.3, tragion to top of head 131.1,
# bizygomatic breadth 142.6, menton-sellion 122.6, neck circumference 398; the
# jaw width (~120 bigonial) and the profile shape between landmarks are estimates.
# No face features: the face is a smooth mannequin surface.
HEAD_PROFILE = [
    (0.0, -10, 0.5, -9, -11, 2.0, 2.0),
    (4.0, -10, 30, 27, -42, 2.0, 2.0),
    (14.0, -12, 52, 56, -66, 2.2, 2.2),
    (30.0, -15, 67.5, 78, -85, 2.4, 2.4),
    (50.0, -18, 75, 89.5, -96, 2.5, 2.5),
    (72.0, -20, 77.2, 94, -101, 2.4, 2.5),       # max breadth 154.3, opisthocranion
    (92.0, -18, 76.5, 98.5, -100, 2.3, 2.4),     # glabella: length 199.5
    (108.0, -15, 74, 93, -96, 2.2, 2.3),         # sellion (nasal root) recess
    (124.0, -12, 71.3, 91, -89, 2.0, 2.4),       # cheekbones: bizygomatic 142.6
    (142.0, -10, 68, 90, -80, 1.8, 2.5),
    (162.0, -8, 64, 89, -72, 1.6, 2.5),
    (182.0, -6, 61, 87, -67, 1.5, 2.5),
    (198.0, -6, 60, 84, -66, 1.4, 2.6),          # jaw angle
    (212.0, -9, 60, 80, -68, 1.3, 2.4),
    (224.0, -10, 60, 73, -70, 1.25, 2.3),
    (231.0, -11, 60, 64, -72, 1.4, 2.2),         # menton: menton-sellion 122.6
    (242.0, -12, 60, 53, -71, 1.8, 2.1),         # under the chin, sloping back to the throat
    (254.0, -11, 60, 50, -70, 2.0, 2.0),
    (300.0, -11, 60, 50, -70, 2.0, 2.0),         # neck 120 x 120 mm, circumference ~380
]
TRAGION_DEPTH = 131.1


def _profile_at(d):
    """Cross-section parameters at depth d, Catmull-Rom between the table rows."""
    P = HEAD_PROFILE
    if d <= P[0][0]:
        return P[0][1:]
    for i in range(len(P) - 1):
        if P[i][0] <= d <= P[i + 1][0]:
            t = (d - P[i][0]) / (P[i + 1][0] - P[i][0])
            p0, p1, p2, p3 = P[max(i - 1, 0)], P[i], P[i + 1], P[min(i + 2, len(P) - 1)]
            return tuple(0.5 * (2 * b + (-a + c) * t + (2 * a - 5 * b + 4 * c - e) * t * t
                                + (-a + 3 * b - 3 * c + e) * t ** 3)
                         for a, b, c, e in zip(p0[1:], p1[1:], p2[1:], p3[1:]))
    return P[-1][1:]


def loft_head(coll, name, mat, origin, inset=0.0, d_max=300.0, step=2.0, n_ring=128):
    """Closed head surface lofted from HEAD_PROFILE, `inset` mm inside the skin.
    origin: position of the vertex (top of head) at y = tragion."""
    ox, oy, oz = origin
    bm = bmesh.new()
    rings = []
    d = inset
    while d <= d_max + 1e-6:
        y0, W, yf, yb, nf, nb = _profile_at(d)
        W, yf, yb = max(W - inset, 0.3), yf - inset, yb + inset
        ring = []
        for k in range(n_ring):
            t = 2 * math.pi * k / n_ring
            c, s_ = math.cos(t), math.sin(t)
            front = c >= 0
            n_ = nf if front else nb
            ext = (yf - y0) if front else (y0 - yb)
            y = y0 + math.copysign(abs(c) ** (2 / n_), c) * ext
            x = math.copysign(abs(s_) ** (2 / n_), s_) * W
            ring.append(bm.verts.new((ox + x, oy + y, oz - d)))
        rings.append(ring)
        d += step
    for r0, r1 in zip(rings, rings[1:]):
        for k in range(n_ring):
            bm.faces.new((r0[k], r0[(k + 1) % n_ring], r1[(k + 1) % n_ring], r1[k]))
    top = bm.verts.new((ox, oy - 10.0, oz - inset + 0.3))
    for k in range(n_ring):
        bm.faces.new((top, rings[0][(k + 1) % n_ring], rings[0][k]))
    bm.faces.new(list(reversed(rings[-1])))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return mesh_object(name, bm, coll, mat)


def _skull_outer(coll, O, floor_d, scalp=5.5):
    o = loft_head(coll, "_skull_probe", None, O, inset=0.0, d_max=floor_d)
    o.data.update()
    nrm = [v.normal.copy() for v in o.data.vertices]   # read all first: moving a vertex re-derives normals
    for v, nv in zip(o.data.vertices, nrm):            # true normal offset under the scalp
        v.co -= nv * scalp
    o.data.update()
    return o


FLOOR_D = 145.0     # cranial floor (posterior fossa) below the vertex


def head_origin(brain_objs, cushion=3.0, bone=6.5, scalp=5.5):
    """Vertex `cushion` + bone + scalp above the highest cortex, tragion fore-aft
    centred on the brain (y = 0 of HEAD_PROFILE is the ear canal)."""
    vs = [o.matrix_world @ v.co for o in brain_objs[:3] for v in o.data.vertices]
    zt = max(v.z for v in vs) + cushion + bone + scalp
    upper = [v for v in vs if v.z > zt - 100]
    yf, yb = max(v.y for v in upper), min(v.y for v in upper)
    oy = 0.5 * ((yf + yb) - (_profile_at(70)[2] + _profile_at(72)[3]))
    return Vector((0.0, oy, zt))


def conform_brain(brain_objs, O, gap=1.0, bone=6.5, scalp=5.5, floor_d=FLOOR_D):
    """The brain takes the shape of the skull: cortex that would reach into the
    inner table is pressed back to `gap` mm inside it (CSF is typically ~4 mm).
    Returns the largest correction in mm."""
    tmp = collection("_probe")
    probe = _skull_outer(tmp, O, floor_d, scalp)
    bm = bmesh.new()
    bm.from_mesh(probe.data)
    bvh = BVHTree.FromBMesh(bm)
    z_ok = O.z - floor_d + scalp + bone + 6.0
    worst = 0.0
    for o in brain_objs[:3]:
        me = o.data
        for v in me.vertices:
            p = o.matrix_world @ v.co
            if p.z < z_ok:
                continue
            loc, nrm, _, d = bvh.find_nearest(p)
            sd = d if (loc - p).dot(nrm) > 0 else -d
            if sd < bone + gap:
                v.co = o.matrix_world.inverted() @ (p - nrm * (bone + gap - sd))
                worst = max(worst, bone + gap - sd)
        me.update()
    bm.free()
    bpy.data.objects.remove(probe)
    bpy.data.collections.remove(tmp)
    print(f"[head] vertex z = {O.z:.1f} mm, tragion y = {O.y:.1f} mm; cortex pressed in by up to {worst:.1f} mm to fit the skull")
    return worst


def _boolean(obj, cutters, op="DIFFERENCE"):
    for c in cutters:
        b = obj.modifiers.new("cut", "BOOLEAN")
        b.operation, b.object = op, c
        for attr, val in (("solver", "EXACT"), ("material_mode", "TRANSFER")):
            try:
                setattr(b, attr, val)
            except Exception:
                pass
    obj = bake(obj)
    # smooth the anatomical surfaces, keep the flat cut faces (other material slots) flat
    obj.data.polygons.foreach_set("use_smooth", [p.material_index == 0 for p in obj.data.polygons])
    return obj


def head(brain_objs, coll, mats, P, n, O, hole_r=12.5, cutaway=True, floor_d=FLOOR_D):
    """Skull (outer table / diploe / inner table look via the cut-face material)
    and the whole head, with a stepped illustration cutaway in front of the implant,
    so the overview shows brain, bone and scalp layers and the implant seated in the
    bone. The cutaway stops at the cranial base (floor_d below the vertex, about
    the posterior fossa floor), where the cranium is closed, so the cut never opens
    the face or the neck."""
    z_floor = O.z - floor_d
    cutter_coll = collection("_cutters")
    hole = primitive("cyl", cutter_coll, "cut_hole", mats["bone_cut"], r=hole_r, h=60.0, seg=128)
    hole.matrix_world = frame_from_normal(P + n * 8.0, n)
    # the anterior-left wedge is removed from the bone, a larger one from the scalp, both above the floor
    top = O.z + 20.0
    bone_win = primitive("box", cutter_coll, "cut_bone_win", mats["bone_cut"], size=(200, 200, top - z_floor - 4.0),
                         loc=(-100 - 4.0, P.y + hole_r + 4.0 + 100, (top + z_floor + 4.0) / 2))
    scalp_win = primitive("box", cutter_coll, "cut_scalp_win", mats["scalp_cut"], size=(200, 200, top - z_floor),
                          loc=(-100 - 8.0, P.y - hole_r - 14.0 + 100, (top + z_floor) / 2))
    # skull: the cranium (outer table 5.5 mm under the skin, 6.5 mm thick), closed at ear level
    bone = _skull_outer(coll, O, floor_d)
    bone.name = "skull"
    bone.data.materials.append(mats["skull"])
    so = bone.modifiers.new("thickness", "SOLIDIFY")
    so.thickness, so.offset = 6.5, -1.0
    bone = bake(bone)
    bone = _boolean(bone, [hole] + ([bone_win] if cutaway else []))
    # the whole head down to the neck, 5.5 mm of scalp shown in the cut
    scalp = loft_head(coll, "scalp", mats["scalp"], O, inset=0.0, d_max=290.0)
    so = scalp.modifiers.new("thickness", "SOLIDIFY")
    so.thickness, so.offset = 5.5, -1.0
    scalp = bake(scalp)
    scalp = _boolean(scalp, [scalp_win] if cutaway else [hole])
    for c in (hole, bone_win, scalp_win):
        bpy.data.objects.remove(c)
    bpy.data.collections.remove(cutter_coll)
    return bone, scalp


HEAD_MRI = os.path.join(HERE, "assets", "head_mri.obj")
MRI_TARGET = "-38,-4,58"      # left precentral hand knob, relative to the brain's centre and top


def _subsurf(obj, levels):
    m = obj.modifiers.new("subsurf", "SUBSURF")
    m.levels = m.render_levels = levels
    return bake(obj)


def import_mri_head(path, c_brain, c_skull, bmat, mats, brain_top=64.0):
    """Skull, jaw, brain and skin of one person, modelled on their MRI
    (OpenGameArt "Brain and Skull" by drummyfish, CC0; blender/assets/README.md).
    Turned to +Y anterior, centred on the brain with its top at brain_top (the frame
    the rest of the scene uses), subdivided, the skin given 5 mm of thickness."""
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=path)
    new = {o.name.split(".")[0]: o for o in bpy.data.objects if o not in before}
    R = Matrix.Rotation(math.pi, 4, "Z")            # the file faces -Y
    for o in new.values():
        o.data.transform(R @ o.matrix_world)
        o.matrix_world = Matrix.Identity(4)
    bv = [v.co for v in new["brain"].data.vertices]
    lo = Vector([min(c[i] for c in bv) for i in range(3)])
    hi = Vector([max(c[i] for c in bv) for i in range(3)])
    T = Matrix.Translation(Vector((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, brain_top - hi.z)))
    out = {}
    for name, o in new.items():
        for c in o.users_collection:
            c.objects.unlink(o)
        if name == "eyes":
            bpy.data.objects.remove(o)
            continue
        o.data.transform(T)
        bm = bmesh.new()
        bm.from_mesh(o.data)                         # close the neck (and any small gaps) so booleans work
        bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(o.data)
        bm.free()
        link(o, c_brain if name == "brain" else c_skull)
        o.data.materials.clear()
        o.data.materials.append(bmat if name == "brain" else (mats["scalp"] if name == "face" else mats["skull"]))
        out[name] = _subsurf(o, 2)
        out[name].data.polygons.foreach_set("use_smooth", [True] * len(out[name].data.polygons))
    scalp = out["face"]
    scalp.name = "scalp"                              # a surface: cut_head opens it, then gives it thickness
    out["skull"].name = "skull"
    print(f"[head] MRI head: brain {hi.x - lo.x:.0f} x {hi.y - lo.y:.0f} x {hi.z - lo.z:.0f} mm")
    return [out["brain"]], out["skull"], scalp


def _window_surface(obj, x_max, y_min, z_min, z_max):
    """Remove the part of a surface inside the box x < x_max, y > y_min,
    z_min < z < z_max, after slicing it along the box planes for clean edges."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    for co, no in (((x_max, 0, 0), (1, 0, 0)), ((0, y_min, 0), (0, 1, 0)),
                   ((0, 0, z_min), (0, 0, 1)), ((0, 0, z_max), (0, 0, 1))):
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(bm, geom=geom, plane_co=co, plane_no=no)
    dead = []
    for f in bm.faces:
        c = f.calc_center_median()
        if c.x < x_max and c.y > y_min and z_min < c.z < z_max:
            dead.append(f)
    bmesh.ops.delete(bm, geom=dead, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def cut_head(bone, scalp, P, n, mats, z_floor, top, hole_r=12.5, scalp_thick=5.0):
    """Craniotomy and the stepped illustration cutaway, between z_floor and top.
    The bone is cut with booleans; the skin surface is opened first and then given
    its thickness, with the cut faces in the section colour."""
    cutter_coll = collection("_cutters")
    hole = primitive("cyl", cutter_coll, "cut_hole", mats["bone_cut"], r=hole_r, h=60.0, seg=128)
    hole.matrix_world = frame_from_normal(P + n * 8.0, n)
    bone_win = primitive("box", cutter_coll, "cut_bone_win", mats["bone_cut"], size=(200, 200, top - z_floor - 4.0),
                         loc=(-100 - 4.0, P.y + hole_r + 4.0 + 100, (top + z_floor + 4.0) / 2))
    bone = _boolean(bone, [hole, bone_win])
    for c in (hole, bone_win):
        bpy.data.objects.remove(c)
    bpy.data.collections.remove(cutter_coll)
    _window_surface(scalp, -8.0, P.y - hole_r - 14.0, z_floor, top)
    if mats["scalp_cut"].name not in [m.name for m in scalp.data.materials]:
        scalp.data.materials.append(mats["scalp_cut"])
    so = scalp.modifiers.new("thickness", "SOLIDIFY")
    so.thickness, so.offset = scalp_thick, -1.0
    so.use_rim, so.material_offset_rim = True, 1
    scalp = bake(scalp)
    scalp.data.polygons.foreach_set("use_smooth", [p.material_index == 0 for p in scalp.data.polygons])
    return bone, scalp


def dura_patch(brain_objs, coll, mat, P, n, r_out=12.4, r_in=3.0):
    """Dura over the craniotomy, cut open (r_in) where the array goes through."""
    M = frame_from_normal(P, n)
    bvh, _ = bvh_of(brain_objs)
    bm = bmesh.new()
    rings, seg = 24, 96
    grid = []
    for i in range(rings + 1):
        r = r_in + (r_out - r_in) * i / rings
        row = []
        for j in range(seg):
            a = 2 * math.pi * j / seg
            q = M @ Vector((r * math.cos(a), r * math.sin(a), 6.0))
            hit, nrm, _, _ = bvh.ray_cast(q, -n)
            if hit is None:
                hit = M @ Vector((r * math.cos(a), r * math.sin(a), 0.0))
            row.append(bm.verts.new(hit + n * 0.5))
        grid.append(row)
    for i in range(rings):
        for j in range(seg):
            bm.faces.new((grid[i][j], grid[i][(j + 1) % seg], grid[i + 1][(j + 1) % seg], grid[i + 1][j]))
    obj = mesh_object("dura", bm, coll, mat)
    so = obj.modifiers.new("thickness", "SOLIDIFY")
    so.thickness = 0.3
    return bake(obj)


# ----------------------------------------------------------------------------
# implant
# ----------------------------------------------------------------------------
# Housing internals in the implant's local frame: z along the cortical normal,
# z = 0 at the bottom of the can. Each part carries a 'layer' used by the exploded view.
# Stack from the floor up: cell, board (1.55 mm regulators on both faces of the
# 0.8 mm board), ferrite and coil, then the lid on top of the can at CAN_H.
CAN_R, CAN_H, WALL = 11.5, 6.8, 0.6
PCB_Z = 4.15         # board mid-plane
COIL_Z = CAN_H - 0.35
SEAT = 9.9 - CAN_H   # can bottom above the cortex point, so the flange rests on the bone

# the routed board as KiCad exports it (hardware/implant/export_3d.py, make pcb3d)
PCB_GLB = os.path.join(os.path.dirname(HERE), "out", "pcb3d", "implant.glb")
PCB_D = 21.5                     # board diameter, hardware/implant/design.py BOARD_D
PCB_TURN = math.radians(107)     # turns the lead pads (J1) over the feedthrough
CHIP_MARKS = {"U1": "RHD2132", "U2": "iCE40\nUP5K", "U3": "nRF\n52832"}


def import_pcb(coll, mats, z, flip=True, prefix=""):
    """Board, copper, mask and every part's 3D model, in mm, centred, mid-plane at z.
    flip puts the bottom side (radio, antenna) on top, facing the ceramic lid.
    Returns [(obj, ref)], ref None for the board layers."""
    if not os.path.exists(PCB_GLB):
        raise SystemExit(f"{PCB_GLB} is missing: run make pcb3d")
    before = set(bpy.data.objects)
    mats_before = set(bpy.data.materials)
    bpy.ops.import_scene.gltf(filepath=PCB_GLB)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    bpy.context.view_layer.update()

    def box(o):
        c = [o.matrix_world @ Vector(v) for v in o.bound_box]
        return [min(p[i] for p in c) for i in range(3)], [max(p[i] for p in c) for i in range(3)]

    # the importer converts to scene units itself, so scale by the known board diameter
    width = {o: box(o)[1][0] - box(o)[0][0] for o in meshes}
    layers = [o for o in meshes if width[o] > 0.7 * max(width.values())]
    lo = [min(box(o)[0][i] for o in layers) for i in range(3)]
    hi = [max(box(o)[1][i] for o in layers) for i in range(3)]
    centre = Vector([(a + b) / 2 for a, b in zip(lo, hi)])
    T = (Matrix.Translation((0, 0, z)) @ Matrix.Rotation(PCB_TURN if flip else -PCB_TURN, 4, "Z")
         @ Matrix.Rotation(math.pi if flip else 0.0, 4, "X") @ Matrix.Scale(PCB_D / (hi[0] - lo[0]), 4)
         @ Matrix.Translation(-centre))
    out = []
    for o in meshes:
        ref = None if o in layers else (o.parent.name.split(".")[0] if o.parent else None)
        o.data.transform(T @ o.matrix_world)
        o.parent = None
        o.matrix_world = Matrix.Identity(4)
        for c in list(o.users_collection):
            c.objects.unlink(o)
        link(o, coll)
        o.name = prefix + (f"pcb_{ref}" if ref else "pcb_layer")
        out.append((o, ref))
    for o in new:
        if o.type != "MESH":
            bpy.data.objects.remove(o)
    bpy.context.view_layer.update()      # refresh the bounding boxes after the transforms
    # KiCad exports every model material as rough metal: plastics become dielectric
    for m in set(bpy.data.materials) - mats_before:
        b = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m.node_tree else None
        if b is None:
            continue
        col = b.inputs["Base Color"].default_value
        lum = 0.3 * col[0] + 0.6 * col[1] + 0.1 * col[2]
        if b.inputs["Metallic"].default_value > 0.5:
            metal = lum > 0.3
            b.inputs["Metallic"].default_value = 1.0 if metal else 0.0
            b.inputs["Roughness"].default_value = 0.3 if metal else 0.65
        else:
            b.inputs["Roughness"].default_value = 0.35
    # part numbers on the big packages, on the face away from the board
    for o, ref in list(out):
        if ref not in CHIP_MARKS:
            continue
        a, b = box(o)
        up = (a[2] + b[2]) / 2 > z
        cu = bpy.data.curves.new(f"{ref}_mark", "FONT")
        cu.body, cu.size, cu.align_x, cu.align_y = CHIP_MARKS[ref], (b[0] - a[0]) * 0.16, "CENTER", "CENTER"
        cu.materials.append(mats["marking"])
        t = bpy.data.objects.new(prefix + f"pcb_{ref}_marking", cu)
        link(t, coll)
        t.location = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (b[2] + 0.01) if up else (a[2] - 0.01))
        t.rotation_euler = (0.0 if up else math.pi, 0.0, PCB_TURN if flip else -PCB_TURN)
        out.append((t, ref))
    return out


def implant_parts(coll, mats, skip_quadrant=None, prefix=""):
    """Returns list of (obj, layer). skip_quadrant=(sx, sy) drops small parts whose
    centre lies in that quadrant (the seated view cuts it away)."""
    parts = []

    def add(obj, layer):
        obj.name = prefix + obj.name
        parts.append((obj, layer))
        return obj

    def keep(x, y):
        return skip_quadrant is None or not (x * skip_quadrant[0] > 0 and y * skip_quadrant[1] > 0)

    # titanium can: open-top cup with a seating flange, lid is the ceramic RF/charging window
    shell = primitive("cyl", coll, "housing_titanium", mats["ti"], r=CAN_R, h=CAN_H, loc=(0, 0, CAN_H / 2), seg=128)
    inner = primitive("cyl", coll, "_inner", r=CAN_R - WALL, h=CAN_H, loc=(0, 0, CAN_H / 2 + WALL), seg=128)
    _boolean(shell, [inner])
    bpy.data.objects.remove(inner)
    add(shell, 0)
    flange = primitive("cyl", coll, "flange_titanium", mats["ti"], r=CAN_R + 0.9, h=0.4, loc=(0, 0, CAN_H - 0.2), seg=128)
    hole = primitive("cyl", coll, "_fh", r=CAN_R - 0.2, h=2, loc=(0, 0, CAN_H - 0.2), seg=128)
    _boolean(flange, [hole])
    bpy.data.objects.remove(hole)
    add(flange, 0)

    # feedthrough in the floor: alumina insulator with 6 platinum pins
    ft = add(primitive("cyl", coll, "feedthrough_alumina", mats["ceramic_w"], r=1.6, h=0.9, loc=(6.8, 0, 0.3), seg=48), 1)
    for k in range(6):
        a = 2 * math.pi * k / 6
        add(primitive("cyl", coll, f"ft_pin_{k}", mats["platinum"], r=0.12, h=1.6,
                      loc=(6.8 + 0.9 * math.cos(a), 0.9 * math.sin(a), 0.4), seg=12), 1)

    # coin Li-ion cell with nickel tabs
    add(primitive("cyl", coll, "battery_LiIon", mats["battery"], r=8.6, h=1.4, loc=(0, 0, 1.25), seg=96), 2)
    add(primitive("cyl", coll, "battery_cap", mats["metal"], r=7.6, h=0.06, loc=(0, 0, 1.98), seg=96), 2)
    for k, x in enumerate((-2.0, 2.0)):
        add(primitive("box", coll, f"battery_tab_{k}", mats["nickel"], size=(1.2, 9.6, 0.08), loc=(x, 4.6, 2.03)), 2)

    # the routed board, radio side up; parts in the cut-away quadrant are left out
    for o, ref in import_pcb(coll, mats, PCB_Z):
        if ref is not None:
            c = sum((Vector(v) for v in o.bound_box), Vector()) / 8 if o.type == "MESH" else o.location
            if not keep(c.x, c.y):
                bpy.data.objects.remove(o)
                continue
        add(o, 3)

    # flat spiral charging coil under the lid
    cu = bpy.data.curves.new("charging_coil", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth, cu.bevel_resolution = 0.09, 2
    sp = cu.splines.new("POLY")
    turns, r0, r1, nseg = 9, 8.2, 10.4, 9 * 96
    sp.points.add(nseg)
    for i in range(nseg + 1):
        f = i / nseg
        a = 2 * math.pi * turns * f
        r = r0 + (r1 - r0) * f
        sp.points[i].co = (r * math.cos(a), r * math.sin(a), COIL_Z, 1.0)
    coil = bpy.data.objects.new("charging_coil", cu)
    cu.materials.append(mats["copper"])
    link(coil, coll)
    add(coil, 4)
    add(primitive("cyl", coll, "ferrite_sheet", mats["ferrite"], r=10.5, h=0.15, loc=(0, 0, COIL_Z - 0.2), seg=96), 4)

    # ceramic (alumina) lid: RF and inductive power pass through it, titanium would block both
    add(primitive("cyl", coll, "lid_alumina", mats["ceramic_w"], r=CAN_R + 0.9, h=0.6, loc=(0, 0, CAN_H + 0.3), seg=128), 5)
    return parts


def implant(P, n, coll, mats, cam_side):
    """Seated housing with a cutaway quadrant facing the implant camera."""
    root = bpy.data.objects.new("IMPLANT_FRAME", None)
    link(root, coll)
    root.matrix_world = frame_from_normal(P + n * SEAT, n)
    sx, sy = (1 if cam_side.x > 0 else -1), (1 if cam_side.y > 0 else -1)
    parts = implant_parts(coll, mats, skip_quadrant=(sx, sy))
    cut = primitive("box", coll, "_cut", size=(14, 14, 14), loc=(7 * sx, 7 * sy, 2.5))
    cut.parent = root
    half = primitive("box", coll, "_cut_half", size=(30, 15, 14), loc=(0, 7.5 * sy, 6.0))   # lid layers
    half.parent = root
    bpy.context.view_layer.update()
    out = []
    for obj, layer in parts:
        obj.parent = root
        if obj.type == "MESH":
            xs = [v.co.x for v in obj.data.vertices]
            if max(xs) - min(xs) > 9:          # the discs (can, cell, PCB, lid) get cut
                bpy.context.view_layer.update()
                top = obj.name.startswith(("lid", "ferrite", "flange"))
                _boolean(obj, [half] if top else [cut])
                obj.parent = root
        out.append(obj)
    # the coil is a curve: cut it by converting to mesh first
    coil = next(o for o in out if o.name == "charging_coil")
    me = bpy.data.meshes.new_from_object(coil.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    cmesh = bpy.data.objects.new("charging_coil_mesh", me)
    link(cmesh, coll)
    cmesh.parent = root
    bpy.context.view_layer.update()
    _boolean(cmesh, [half])
    out = [o for o in out if o is not coil] + [cmesh]
    bpy.data.objects.remove(coil)
    bpy.data.objects.remove(cut)
    bpy.data.objects.remove(half)

    # lead: flat polyimide ribbon from the feedthrough, service loop, down through the dura to the array
    cu = bpy.data.curves.new("lead", "CURVE")
    cu.dimensions = "3D"
    cu.extrude = 0.45
    cu.bevel_depth, cu.bevel_resolution = 0.06, 1
    sp_ = cu.splines.new("BEZIER")
    pts = [(6.8, 0, -0.3), (8.0, 0.5, -2.2), (11.0, 3.0, -3.4), (12.5, -1.0, -4.0), (8.5, -2.0, -4.9),
           (3.0, -0.6, -5.15), (0.9, 0, -5.2)]
    k = (SEAT - 0.6) / 4.9        # the loop drawn for a 5.5 mm seat, fitted between the can and the array
    pts = [(x, y, -0.3 + (z + 0.3) * k) for x, y, z in pts]
    sp_.bezier_points.add(len(pts) - 1)
    for bp, co in zip(sp_.bezier_points, pts):
        bp.co = co
        bp.handle_left_type = bp.handle_right_type = "AUTO"
    lead = bpy.data.objects.new("lead_polyimide", cu)
    cu.materials.append(mats["lead"])
    link(lead, coll)
    lead.parent = root
    out.append(lead)
    return root, out


def exploded_implant(coll, mats, origin, axis_gap=4.2):
    """Same parts, no cutaway, separated along z by layer, standing on their own at `origin`."""
    root = bpy.data.objects.new("EXPLODED_FRAME", None)
    link(root, coll)
    root.location = origin
    parts = implant_parts(coll, mats, prefix="x_")
    for obj, layer in parts:
        obj.parent = root
        obj.location.z += layer * axis_gap
    # a second board beside the stack, turned over to show the front end and FPGA side
    side = []
    for o, ref in import_pcb(coll, mats, 0.0, flip=False, prefix="x_under_"):
        o.parent = root
        o.matrix_parent_inverse = Matrix.Identity(4)
        o.location += Vector(UNDER_AT)
        side.append(o)
    return root, parts + [(o, 3) for o in side]


UNDER_AT = (-6.0, 30.0, 4.0)     # exploded view: the turned-over board, relative to the stack


def labels(coll, items, cam, size=1.3, mat=None):
    """Text labels that face the camera, each with a thin leader line to its anchor."""
    out = []
    lmat = mat or material("label_text", (1, 1, 1), emission=(1, 1, 1), strength=2.0)
    for text, loc, anchor in items:
        cu = bpy.data.curves.new(text, "FONT")
        cu.body = text
        cu.size = size
        cu.align_x = "LEFT"
        cu.align_y = "CENTER"
        o = bpy.data.objects.new("label_" + text, cu)
        link(o, coll)
        o.location = loc
        c = o.constraints.new("TRACK_TO")
        c.target, c.track_axis, c.up_axis = cam, "TRACK_Z", "UP_Y"
        cu.materials.append(lmat)
        out.append(o)
        if anchor is not None:
            lc = bpy.data.curves.new("leader_" + text, "CURVE")
            lc.dimensions = "3D"
            lc.bevel_depth = size * 0.035
            s = lc.splines.new("POLY")
            s.points.add(1)
            s.points[0].co = (*loc, 1)
            s.points[1].co = (*anchor, 1)
            lo = bpy.data.objects.new("label_leader_" + text, lc)
            lc.materials.append(lmat)
            link(lo, coll)
            out.append(lo)
    return out


# ----------------------------------------------------------------------------
# electrode array + simulated tissue
# ----------------------------------------------------------------------------
# M1 is agranular: no layer 4. Depths in mm below the pia.
LAYERS_MM = [("L1", 0.0, 0.3), ("L2/3", 0.3, 1.2), ("L5", 1.2, 2.3), ("L6", 2.3, 3.0)]
LAYER_TINT = {"L1": (0.92, 0.80, 0.78), "L2/3": (0.86, 0.66, 0.66), "L5": (0.80, 0.56, 0.60),
              "L6": (0.72, 0.52, 0.58)}


def _tube(bm, p0, p1, r0, r1, seg=5):
    """Tapered cylinder from p0 to p1 (mathutils Vectors), returns its faces."""
    p0, p1 = Vector(p0), Vector(p1)
    d = p1 - p0
    L = d.length
    if L < 1e-6:
        return []
    M = Matrix.Translation((p0 + p1) / 2) @ d.normalized().to_track_quat("Z", "Y").to_matrix().to_4x4()
    r = bmesh.ops.create_cone(bm, cap_ends=False, segments=seg, radius1=r0, radius2=r1, depth=L, matrix=M)
    vs = set(r["verts"])
    return [f for f in bm.faces if all(v in vs for v in f.verts)]


def _branch(bm, rnd, p, direction, length, r0, steps=4, wiggle=0.35):
    """Slightly meandering dendrite as a chain of tubes; returns faces."""
    faces = []
    d = Vector(direction).normalized()
    for k in range(steps):
        d = (d + Vector((rnd.gauss(0, wiggle), rnd.gauss(0, wiggle), rnd.gauss(0, wiggle)))).normalized()
        q = p + d * (length / steps)
        ra = r0 * (1 - 0.6 * k / steps)
        faces += _tube(bm, p, q, ra, ra * 0.85, seg=4)
        p = q
    return faces, p


def pyramidal_mesh(name, depth_mm, rnd, mats):
    """L5 pyramidal cell: pyramid-shaped soma, apical dendrite to an L1 tuft,
    obliques, and a skirt of basal dendrites (origin at the soma)."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=6, radius1=0.011, radius2=0.002, depth=0.026,
                          matrix=Matrix.Translation((0, 0, 0.004)))
    soma = set(bm.faces)
    dend = []
    top = Vector((0, 0, 0.017))
    h = max(depth_mm - 0.12, 0.1)            # apical trunk reaches layer 1
    f, end = _branch(bm, rnd, top, (0, 0, 1), h, 0.0032, steps=6, wiggle=0.05)
    dend += f
    for _ in range(3):                       # tuft in layer 1
        a = rnd.uniform(0, 2 * math.pi)
        f, _e = _branch(bm, rnd, end, (math.cos(a), math.sin(a), 0.6), rnd.uniform(0.06, 0.12), 0.0018)
        dend += f
    for _ in range(2):                       # obliques
        a = rnd.uniform(0, 2 * math.pi)
        f, _e = _branch(bm, rnd, top + Vector((0, 0, h * rnd.uniform(0.15, 0.4))),
                        (math.cos(a), math.sin(a), 0.5), rnd.uniform(0.05, 0.09), 0.0017)
        dend += f
    for k in range(5):                       # basal dendrites
        a = 2 * math.pi * k / 5 + rnd.uniform(-0.4, 0.4)
        f, _e = _branch(bm, rnd, Vector((0, 0, -0.006)), (math.cos(a), math.sin(a), -0.5),
                        rnd.uniform(0.07, 0.13), 0.0022)
        dend += f
    for fc in bm.faces:
        fc.material_index = 0 if fc in soma else 1
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mats["pyr"])
    me.materials.append(mats["dendrite"])
    return me


def interneuron_mesh(name, rnd, mats):
    """Fast-spiking basket cell: round soma and short, beaded, local dendrites."""
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.008)
    soma = set(bm.faces)
    for _ in range(6):
        v = Vector((rnd.gauss(0, 1), rnd.gauss(0, 1), rnd.gauss(0, 1))).normalized()
        f, _e = _branch(bm, rnd, v * 0.007, v, rnd.uniform(0.04, 0.08), 0.0016, wiggle=0.5)
    for fc in bm.faces:
        fc.material_index = 0 if fc in soma else 1
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mats["inter"])
    me.materials.append(mats["dendrite"])
    return me


def vessels(coll, root, mats, half, rnd):
    """A penetrating arteriole, an ascending venule and a sparse capillary bed."""
    bm = bmesh.new()
    for (x, y), r, name in (((-half * 0.55, half * 0.45), 0.018, "arteriole"),
                            ((half * 0.6, -half * 0.3), 0.022, "venule")):
        p = Vector((x, y, 0.0))
        for k in range(14):
            q = p + Vector((rnd.gauss(0, 0.03), rnd.gauss(0, 0.03), -0.2))
            _tube(bm, p, q, r, r * 0.97, seg=10)
            # capillary branches
            if k % 2 == 1:
                a = rnd.uniform(0, 2 * math.pi)
                _branch(bm, rnd, q, (math.cos(a), math.sin(a), rnd.uniform(-0.3, 0.3)),
                        rnd.uniform(0.3, 0.7), 0.005, steps=6, wiggle=0.45)
            p = q
            r *= 0.95
    for _ in range(40):
        p = Vector((rnd.uniform(-half, half), rnd.uniform(-half, half), -rnd.uniform(0.1, 2.9)))
        a = rnd.uniform(0, 2 * math.pi)
        _branch(bm, rnd, p, (math.cos(a), math.sin(a), rnd.uniform(-0.5, 0.5)), rnd.uniform(0.2, 0.5),
                0.004, steps=6, wiggle=0.5)
    obj = mesh_object("blood_vessels", bm, coll, mats["vessel"])
    obj.parent = root
    return obj


def scale_bar(coll, root, mats, loc, length=0.5):
    bar = primitive("box", coll, "scale_bar", mats["label"], size=(length, 0.012, 0.012),
                    loc=(loc[0] + length / 2, loc[1], loc[2]))
    bar.parent = root
    cu = bpy.data.curves.new("scale_label", "FONT")
    cu.body, cu.size, cu.align_x = f"{int(length * 1000)} µm", 0.12, "CENTER"
    o = bpy.data.objects.new("label_scale", cu)
    link(o, coll)
    o.parent = root
    o.location = (loc[0] + length / 2, loc[1], loc[2] + 0.04)
    o.rotation_euler = (math.radians(90), 0, 0)
    cu.materials.append(mats["label"])
    return bar


def array_and_tissue(P, n, data, coll, tissue_coll, mats):
    root = bpy.data.objects.new("ARRAY_FRAME", None)
    link(root, coll)
    root.matrix_world = frame_from_normal(P, n)
    A = data["array"]
    L = A["shank_len_um"] / 1000.0
    span = (A["cols"] - 1) * A["pitch_um"] / 1000.0 + 0.4
    rnd = __import__("random").Random(3)

    # Utah-style array: silicon base, tapered shanks insulated in parylene, platinum tips
    base = primitive("box", coll, "array_base", mats["silicon"], size=(span, span, 0.2), loc=(0, 0, 0.1))
    base.parent = root
    sites = []
    for ch, (x, y, depth) in enumerate(data["sites"]):
        x, y, d = x / 1000.0, y / 1000.0, depth / 1000.0
        sh = primitive("cyl", coll, f"shank_{ch:02d}", mats["silicon"], r=0.04, r2=0.012, h=L - 0.05, seg=20,
                       loc=(x, y, -(L - 0.05) / 2))
        sh.parent = root
        tip = primitive("cyl", coll, f"tip_ch{ch:02d}", mats["platinum"], r=0.012, r2=0.001, h=0.05, seg=20,
                        loc=(x, y, -L + 0.025))
        tip.parent = root
        # detection halos: one per sorted unit seen on this channel (colour = unit id the chip
        # assigned), scaled up from zero whenever the chip reports a spike of that unit
        ev = data["chip_events"]
        seen = sorted({u for c, u in zip(ev["ch"], ev.get("unit", [UNSORTED] * len(ev["ch"]))) if c == ch})
        halos = {}
        for u in seen:
            halo = primitive("sphere", coll, f"detect_ch{ch:02d}_u{u if u != UNSORTED else 'x'}",
                             mats["halo"][u if u < len(UNIT_COLOURS) else -1], r=0.1, sub=3,
                             loc=(x, y, -L + 0.02))
            halo.parent = root
            halo.scale = (0.0, 0.0, 0.0)
            halos[u] = halo
        sites.append(halos)

    # cortical block: one translucent slab per layer, so layer boundaries show as a tint change
    W = span + 1.2
    blk = None
    for name, top, bot in LAYERS_MM:
        m = material("layer_" + name, LAYER_TINT[name], rough=0.9, alpha=0.035)
        o = primitive("box", tissue_coll, f"cortex_{name}", m, size=(W, W, bot - top),
                      loc=(0, 0, -(top + bot) / 2))
        o.parent = root
        blk = blk or o
        cu = bpy.data.curves.new(name, "FONT")
        cu.body, cu.size = name, 0.16
        lo = bpy.data.objects.new("label_" + name, cu)
        link(lo, tissue_coll)
        lo.parent = root
        lo.location = (W / 2 + 0.05, -W / 2, -(top + bot) / 2)
        lo.rotation_euler = (math.radians(90), 0, 0)
        lo.data.materials.append(mats["label"])
    vessels(tissue_coll, root, mats, W / 2 - 0.05, rnd)
    scale_bar(tissue_coll, root, mats, (-W / 2 + 0.1, -W / 2, -3.0 + 0.08))

    neurons = []
    for i, nd in enumerate(data["neurons"]):
        x, y, z = (c / 1000.0 for c in nd["p"])
        r = __import__("random").Random(1000 + i)
        if nd["exc"]:
            me = pyramidal_mesh(f"pyr_{i}", z, r, mats)
        else:
            me = interneuron_mesh(f"int_{i}", r, mats)
        o = bpy.data.objects.new(f"neuron_{i:03d}_{'pyr' if nd['exc'] else 'int'}", me)
        link(o, tissue_coll)
        o.parent = root
        o.location = (x, y, -z)
        o.rotation_euler = (0, 0, r.uniform(0, 2 * math.pi))
        o["glow"] = 0.0
        neurons.append(o)
    return root, sites, neurons, blk


def get_fcurve(obj, path, index=-1):
    obj.keyframe_insert(data_path=path, frame=0, index=index)
    ad = obj.animation_data
    act = ad.action
    fcs = getattr(act, "fcurves", None)
    if fcs is None:
        from bpy_extras import anim_utils
        fcs = anim_utils.action_get_channelbag_for_slot(act, ad.action_slot).fcurves
    return fcs.find(path, index=max(index, 0))


def animate_glow(obj, frames, n_frames, tau=1.5, paths=(('["glow"]', -1),)):
    """frames: float frame numbers of events -> exponentially decaying envelope,
    keyed on the object's 'glow' property (or on other paths, e.g. scale)."""
    env = [0.0] * (n_frames + 2)
    for f in frames:
        k0 = int(math.ceil(f))
        for k in range(k0, min(k0 + 8, n_frames + 2)):
            env[k] = max(env[k], math.exp(-(k - f) / tau))
    keys = [(k, v) for k, v in enumerate(env)
            if v > 0.01 or (k > 0 and env[k - 1] > 0.01) or (k + 1 < len(env) and env[k + 1] > 0.01)]
    if not keys:
        return
    co = []
    for k, v in keys:
        co += [float(k), v]
    for path, index in paths:
        fc = get_fcurve(obj, path, index)
        fc.keyframe_points.clear()
        fc.keyframe_points.add(len(keys))
        fc.keyframe_points.foreach_set("co", co)
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
        fc.update()


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def main(argv=None):
    if argv is not None:
        sys.argv = ["blender", "--"] + list(argv)
    args = parse_args()
    if args.live:
        args.no_render = True
    with open(args.data) as f:
        data = json.load(f)
    os.makedirs(args.out, exist_ok=True)

    if args.live:
        sc = fresh_scene()
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 0.001
    sc.unit_settings.length_unit = "MILLIMETERS"

    mats = dict(
        ti=material("titanium", (0.62, 0.62, 0.64), metallic=1.0, rough=0.28),
        battery=material("battery", (0.15, 0.15, 0.17), metallic=0.6, rough=0.4),
        pcb=material("pcb_soldermask", (0.04, 0.22, 0.10), rough=0.3),
        gold=material("enig_gold", (1.0, 0.76, 0.33), metallic=1.0, rough=0.2),
        platinum=material("platinum", (0.85, 0.85, 0.82), metallic=1.0, rough=0.15),
        nickel=material("nickel", (0.7, 0.68, 0.62), metallic=1.0, rough=0.3),
        cap=material("mlcc", (0.55, 0.42, 0.28), rough=0.5),
        res=material("resistor", (0.03, 0.03, 0.03), rough=0.4),
        marking=material("laser_marking", (0.75, 0.75, 0.75), rough=0.8),
        ferrite=material("ferrite", (0.12, 0.12, 0.13), rough=0.7),
        ceramic_w=material("alumina", (0.93, 0.92, 0.88), rough=0.35, subsurface=0.1),
        chip=material("chip_package", (0.05, 0.05, 0.06), rough=0.35),
        metal=material("metal", (0.8, 0.8, 0.8), metallic=1.0, rough=0.2),
        copper=material("copper", (0.95, 0.5, 0.3), metallic=1.0, rough=0.25),
        ceramic=material("zirconia", (0.92, 0.92, 0.9), rough=0.3, alpha=0.55),
        lead=material("polyimide", (0.85, 0.52, 0.10), rough=0.3, alpha=0.9),
        silicon=material("silicon_parylene", (0.35, 0.37, 0.42), metallic=0.6, rough=0.3),
        site=glow_material("platinum_tip", (0.85, 0.85, 0.82), (1.0, 0.8, 0.2), k=80.0),
        tissue=material("tissue", (0.85, 0.55, 0.55), rough=0.6, alpha=0.08),
        layer=material("layer_boundary", (0.9, 0.9, 1.0), alpha=0.18),
        label=material("label", (1, 1, 1), emission=(1, 1, 1), strength=1.5),
        pyr=glow_material("pyramidal", (0.08, 0.12, 0.25), (0.35, 0.75, 1.0), k=12.0),
        inter=glow_material("interneuron", (0.25, 0.06, 0.08), (1.0, 0.35, 0.3), k=12.0),
        halo=[material(f"halo_{n}", c, emission=c, strength=12.0, alpha=0.7)
              for n, c in zip(("unit0", "unit1", "unit2", "unit3", "unsorted"),
                              UNIT_COLOURS + [UNSORTED_COLOUR])],
        dendrite=material("dendrite", (0.45, 0.6, 0.85), rough=0.5, alpha=0.22),
        vessel=material("blood_vessel", (0.55, 0.05, 0.06), rough=0.35, alpha=0.85, subsurface=0.2),
        skull=material("bone", (0.90, 0.86, 0.76), rough=0.55, subsurface=0.05),
        bone_cut=material("bone_diploe", (0.80, 0.62, 0.48), rough=0.9),
        scalp=material("scalp_skin", (0.80, 0.55, 0.44), rough=0.5, subsurface=0.2),
        scalp_cut=material("scalp_section", (0.78, 0.38, 0.36), rough=0.7),
        dura=material("dura_mater", (0.88, 0.86, 0.80), rough=0.35, alpha=0.75, subsurface=0.2),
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
    mri = brain_path is None and os.path.exists(HEAD_MRI) and not args.procedural_head
    if mri:
        brain_objs, mri_skull, mri_scalp = import_mri_head(HEAD_MRI, c_brain, c_skull, bmat, mats)
        procedural = False
        if args.target is None:
            args.target = MRI_TARGET
    elif brain_path:
        brain_objs = import_brain(brain_path, args.brain_rot, c_brain, bmat)
        procedural = False
    else:
        print(f"[brain] procedural brain (subdiv {args.detail}); drop a mesh in blender/assets/ to replace")
        brain_objs = [hemisphere(-1, args.detail, c_brain, bmat), hemisphere(1, args.detail, c_brain, bmat),
                      cerebellum(c_brain, bmat), brainstem(c_brain, bmat)]
        procedural = True

    if not mri:
        O = head_origin(brain_objs)
        conform_brain(brain_objs, O)
    P, n = find_target(brain_objs[:1] if procedural else brain_objs, args.target, procedural)
    print(f"[target] implant target on cortex: {tuple(round(c, 1) for c in P)}  normal {tuple(round(c, 2) for c in n)}")
    M = frame_from_normal(P, n)
    t1 = M.col[0].xyz
    t2 = M.col[1].xyz

    if mri:
        cut_head(mri_skull, mri_scalp, P, n, mats, z_floor=-48.0, top=100.0)
    else:
        head(brain_objs, c_skull, mats, P, n, O)
    dura_patch(brain_objs[:1] if procedural else brain_objs, c_skull, mats["dura"], P, n)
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

    cam_over = camera("CAM_overview", Vector((-300, 210, 250)), Vector((-8, -4, 4)), lens=46, up=Vector((0, 0, 1)))
    cam_impl = camera("CAM_implant", P + n * 50 - t1 * 22 - t2 * 34, P + n * 6.0 - t2 * 1.0, lens=44, up=n)
    cam_arr = camera("CAM_array", P - n * 0.9 - t1 * 3.6 - t2 * 4.4, P - n * 1.35, lens=40,
                     clip=(0.01, 500), up=n)
    c_expl = collection("ImplantExploded")
    EX = Vector((260.0, 0.0, 0.0))
    exploded_implant(c_expl, mats, EX)
    cam_expl = camera("CAM_exploded", EX + Vector((-52, -66, 40)), EX + Vector((7, 0, 11.0)), lens=42,
                      up=Vector((0, 0, 1)))
    g = 4.2
    lab = [("Ceramic lid (RF + charging window)", (16, 0, 5 * g + CAN_H + 0.3), (8, 0, 5 * g + CAN_H + 0.3)),
           ("Charging coil + ferrite", (16, 0, 4 * g + COIL_Z), (10.4, 0, 4 * g + COIL_Z)),
           ("Board: nRF52832 radio, antenna, power", (16, 0, 3 * g + PCB_Z + 0.6), (10.0, 0, 3 * g + PCB_Z + 0.6)),
           ("Li-ion cell", (16, 0, 2 * g + 1.3), (8.6, 0, 2 * g + 1.3)),
           ("Feedthrough (Pt pins in alumina)", (16, 0, 1 * g + 0.3), (8.4, 0, 1 * g + 0.3)),
           ("Titanium can, 23 mm", (18, 0, -1.5), (11.6, 0, 1.0)),
           ("Underside:\nRHD2132 front end\niCE40 FPGA", Vector(UNDER_AT) + Vector((-12, -10, 17)),
            Vector(UNDER_AT) + Vector((-6, -5, 0.6)))]
    labels(c_expl, [(t, EX + Vector(a) + Vector((0, 0, 0)), EX + Vector(b)) for t, a, b in lab], cam_expl,
           size=1.25)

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
    ev = data["chip_events"]
    for t, ch, u in zip(ev["t"], ev["ch"], ev.get("unit", [UNSORTED] * len(ev["t"]))):
        per_ch.setdefault((ch, u), []).append(to_frame(t))
    for ch, halos in enumerate(sites):
        for u, o in halos.items():
            animate_glow(o, per_ch.get((ch, u), []), n_frames, tau=3.0,
                         paths=(("scale", 0), ("scale", 1), ("scale", 2)))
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
    if args.live:
        print("[live] built into scene", sc.name)
        return
    blend_path = os.path.join(os.path.abspath(args.out), "fpgaxon_scene.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    print(f"[save] {blend_path}")
    if args.no_render:
        return

    shots = {
        "overview": (cam_over, dict(tissue=False, labels=False)),
        "implant": (cam_impl, dict(tissue=False, labels=True)),
        "array": (cam_arr, dict(tissue=True, labels=False, hide_big=True)),
        "exploded": (cam_expl, dict(tissue=False, labels=False, hide_big=True, exploded=True)),
    }
    label_objs = [o for o in c_impl.objects if o.name.startswith("label_")]
    rdir = os.path.join(os.path.abspath(args.out), "renders")
    os.makedirs(rdir, exist_ok=True)
    def apply_shot(opt):
        c_tissue.hide_render = not opt["tissue"]
        for o in label_objs:
            o.hide_render = not opt["labels"]
        big = opt.get("hide_big", False)
        c_brain.hide_render = big
        c_skull.hide_render = big
        for o in impl_parts:
            o.hide_render = big
        c_expl.hide_render = not opt.get("exploded", False)
        c_array.hide_render = opt.get("exploded", False)

    for name, (cam, opt) in ({} if args.no_stills else shots).items():
        c_tissue.hide_render = not opt["tissue"]
        for o in label_objs:
            o.hide_render = not opt["labels"]
        big = opt.get("hide_big", False)
        c_brain.hide_render = big
        c_skull.hide_render = big
        for o in impl_parts:
            o.hide_render = big
        c_expl.hide_render = not opt.get("exploded", False)
        c_array.hide_render = opt.get("exploded", False)
        sc.camera = cam
        sc.render.filepath = os.path.join(rdir, f"{name}.png")
        bpy.ops.render.render(write_still=True)
        print(f"[render] {sc.render.filepath}")

    if args.render_anim:
        apply_shot(shots["array"][1])
        sc.camera = cam_arr
        w, h = (int(v) for v in args.anim_res.split("x"))
        sc.render.resolution_x, sc.render.resolution_y = w, h
        sc.cycles.samples = args.anim_samples
        if args.anim_frames:
            sc.frame_start, sc.frame_end = (int(v) for v in args.anim_frames.split(","))
        sc.frame_step = args.anim_step
        sc.render.filepath = os.path.join(rdir, "array_anim", "frame_")
        bpy.ops.render.render(animation=True)


if __name__ == "__main__" and "--live-import" not in sys.argv:
    main()
