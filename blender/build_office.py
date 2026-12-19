"""ORB OPS agent command office: procedural Blender 4.x scene build plus GLB export.

Headless:    blender --background --python-exit-code 1 --python build_office.py -- out.glb
Interactive: paste into the Text Editor and press Run Script. The GLB goes next to the
             saved .blend, else to ~/office.glb.
WARNING: step 1 deletes every object, mesh, material, light, camera and collection in the
open file. Run it in a new, empty file.

Units are metres, built Z-up in Blender and exported Y-up. bpy, bmesh and mathutils only.
"""
import math
import os
import sys

import bpy  # first: with the pip `bpy` module, importing bpy is what exposes bmesh/mathutils
import bmesh
from mathutils import Euler, Matrix, Vector

ROOM_X, ROOM_Y, ROOM_Z = 24.0, 16.0, 6.0
MAX_TRIS, MAX_MATS = 150_000, 40
DAIS_C = Vector((0.0, -0.5, 0.0))
STATION_RADIUS = 6.5
# Left to right as seen from the camera; angles in degrees around the dais.
STATIONS = [("FEED", 195), ("RANGE", 153), ("TRIGGER", 111),
            ("RISK", 69), ("EXEC", 27), ("LEDGER", -15)]

GUNMETAL, RED, TEAL, AMBER = "2a2d31", "c1272d", "19e3d6", "ffb000"
# name: (base hex, metallic, roughness, emission hex or None, emission strength)
MATERIALS = {
    "MAT_GUNMETAL": (GUNMETAL, 0.85, 0.45, None, 0.0),
    "MAT_GUNMETAL_DARK": ("16181b", 0.7, 0.6, None, 0.0),
    "MAT_BLACK": ("0b0c0d", 0.0, 0.8, None, 0.0),
    "MAT_RUST_RED": (RED, 0.4, 0.55, None, 0.0),
    "MAT_HAZARD_AMBER": (AMBER, 0.2, 0.5, None, 0.0),
    "MAT_NEON_TEAL": (TEAL, 0.0, 0.3, TEAL, 8.0),
    "MAT_WARN_AMBER": (AMBER, 0.0, 0.3, AMBER, 6.0),
    "MAT_SCREEN": ("0b3d3a", 0.0, 0.2, TEAL, 2.5),
}
for _key, _deg in STATIONS:
    MATERIALS[f"MAT_STATION_{_key}_LIGHT"] = (TEAL, 0.0, 0.3, TEAL, 6.0)
MATERIALS["MAT_COMMAND_LIGHT"] = (TEAL, 0.0, 0.3, TEAL, 10.0)

MATS = {}
COLL = None

def step(n, msg):
    print(f"[ORB-OFFICE] step {n}: {msg}")

def srgb_to_linear(h):
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (out[0], out[1], out[2], 1.0)

# ---------------------------------------------------------------- scene setup
def clear_scene():
    global COLL
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for blocks in (bpy.data.meshes, bpy.data.materials, bpy.data.lights,
                   bpy.data.cameras, bpy.data.curves):
        for block in list(blocks):
            blocks.remove(block)
    for coll in list(bpy.data.collections):
        bpy.data.collections.remove(coll)
    COLL = bpy.data.collections.new("ORB_OFFICE")
    bpy.context.scene.collection.children.link(COLL)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 1.0

def build_materials():
    for name, (base, metal, rough, emit, strength) in MATERIALS.items():
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            raise RuntimeError(f"{name}: no Principled BSDF node in new material")
        bsdf.inputs["Base Color"].default_value = srgb_to_linear(base)
        bsdf.inputs["Metallic"].default_value = metal
        bsdf.inputs["Roughness"].default_value = rough
        if emit:
            # Blender 4.x calls it "Emission Color"; 3.x called it "Emission".
            sock = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
            sock.default_value = srgb_to_linear(emit)
            bsdf.inputs["Emission Strength"].default_value = strength
        mat.diffuse_color = srgb_to_linear(emit or base)
        MATS[name] = mat

# ---------------------------------------------------------------- mesh helpers
def B(size, loc=(0, 0, 0), rot=(0, 0, 0), m=0, shear=0.0):
    """Box part: size (x, y, z), centre loc, Euler rot, material index, x-by-z shear."""
    return ("box", size, loc, rot, m, shear)

def C(r, depth, loc=(0, 0, 0), rot=(0, 0, 0), m=0, segs=12, r2=None, caps=True):
    """Cylinder/cone part along local Z."""
    return ("cyl", (r, r if r2 is None else r2, depth, segs, caps), loc, rot, m, 0.0)

def link(obj, parent=None, loc=(0, 0, 0), rot=(0, 0, 0)):
    COLL.objects.link(obj)
    obj.parent = parent
    obj.location = loc
    obj.rotation_euler = rot
    return obj

def empty(name, loc=(0, 0, 0), rot=(0, 0, 0), parent=None):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "PLAIN_AXES"
    return link(obj, parent, loc, rot)

def build_mesh(name, parts, mats, parent=None, loc=(0, 0, 0), rot=(0, 0, 0)):
    bm = bmesh.new()
    for kind, dims, p_loc, p_rot, m_idx, shear in parts:
        mtx = Matrix.LocRotScale(Vector(p_loc), Euler(p_rot), None)
        if kind == "box":
            verts = bmesh.ops.create_cube(
                bm, size=1.0, matrix=Matrix.Diagonal((dims[0], dims[1], dims[2], 1.0)))["verts"]
            for v in verts:
                v.co.x += v.co.z * shear
            bmesh.ops.transform(bm, matrix=mtx, verts=verts)
        else:
            r1, r2, depth, segs, caps = dims
            verts = bmesh.ops.create_cone(bm, cap_ends=caps, cap_tris=False, segments=segs,
                                          radius1=r1, radius2=r2, depth=depth, matrix=mtx)["verts"]
        for face in {f for v in verts for f in v.link_faces}:
            face.material_index = m_idx
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for mat_name in mats:
        me.materials.append(MATS[mat_name])
    return link(bpy.data.objects.new(name, me), parent, loc, rot)

def add_array(obj, count, offset):
    mod = obj.modifiers.new("Array", "ARRAY")
    mod.count = count
    mod.use_relative_offset = False
    mod.use_constant_offset = True
    mod.constant_offset_displace = offset
    return mod

def add_bevel(obj, width, segments=1):
    mod = obj.modifiers.new("Bevel", "BEVEL")
    mod.width = width
    mod.segments = segments
    mod.limit_method = "ANGLE"
    return mod

# ---------------------------------------------------------------- room shell
def build_wall(name, length, loc, rot_z, height):
    """Wall runs along local X; its inner (room) face looks down local -Y."""
    root = empty(name, loc, (0, 0, rot_z))
    n = max(1, int(round(length / 3.0)))
    pw = length / n
    panel = build_mesh(f"{name}_PANELS", [
        B((pw - 0.08, 0.4, height - 0.1), (0, 0, height / 2)),
        B((pw - 0.6, 0.06, height * 0.45), (0, -0.22, height * 0.55), m=1),
        B((0.12, 0.05, height * 0.7), (0, -0.25, height * 0.5), m=2),
    ], ["MAT_GUNMETAL", "MAT_GUNMETAL_DARK", "MAT_RUST_RED"], root, (-length / 2 + pw / 2, 0, 0))
    add_bevel(panel, 0.05)          # bevel first, then array, so every panel is chamfered
    add_array(panel, n, (pw, 0, 0))

    rows = (0.6, height - 0.35) if height > 3 else (height - 0.2,)
    for i, z in enumerate(rows):
        riv = build_mesh(f"{name}_RIVETS_{i}", [C(0.045, 0.04, (0, -0.2, 0), (math.pi / 2, 0, 0), segs=8)],
                         ["MAT_GUNMETAL_DARK"], root, (-length / 2 + 0.25, 0, z))
        add_array(riv, int(length / 0.5), (0.5, 0, 0))

    build_mesh(f"{name}_HAZARD_BASE", [B((length, 0.08, 0.45), (0, -0.24, 0.225))], ["MAT_BLACK"], root)
    stripes = build_mesh(f"{name}_HAZARD", [B((0.18, 0.02, 0.4), (0, -0.295, 0.225), shear=0.9)],
                         ["MAT_HAZARD_AMBER"], root, (-length / 2 + 0.3, 0, 0))
    add_array(stripes, int((length - 0.6) / 0.5) + 1, (0.5, 0, 0))

    neon_z = 4.6 if height > 3 else height - 0.15
    build_mesh(f"{name}_NEON", [B((length - 0.4, 0.05, 0.07), (0, -0.27, neon_z))], ["MAT_NEON_TEAL"], root)
    if height > 3:
        lamps = build_mesh(f"{name}_WARN_LAMPS", [
            B((0.4, 0.12, 0.3), (0, -0.25, 0), m=1),
            C(0.12, 0.18, (0, -0.36, 0), (math.pi / 2, 0, 0), segs=10),
        ], ["MAT_WARN_AMBER", "MAT_GUNMETAL_DARK"], root, (-length / 3, 0, 5.4))
        add_array(lamps, 3, (length / 3, 0, 0))
    return root

def build_blast_door(parent):
    """Gears-style blast door on the back wall (parent = back wall root, local space)."""
    build_mesh("BLAST_DOOR", [
        B((0.6, 0.5, 4.6), (-2.3, -0.3, 2.3)), B((0.6, 0.5, 4.6), (2.3, -0.3, 2.3)),
        B((5.2, 0.5, 0.6), (0, -0.3, 4.6)),
        B((1.98, 0.2, 4.2), (-1.0, -0.35, 2.1), m=1), B((1.98, 0.2, 4.2), (1.0, -0.35, 2.1), m=1),
        B((0.25, 0.05, 4.0), (-0.3, -0.47, 2.1), m=2), B((0.25, 0.05, 4.0), (0.3, -0.47, 2.1), m=2),
        B((4.0, 0.05, 0.3), (0, -0.47, 3.4), m=3),
        C(0.16, 0.2, (0, -0.6, 5.15), (math.pi / 2, 0, 0), m=4, segs=10),
    ], ["MAT_GUNMETAL", "MAT_GUNMETAL_DARK", "MAT_RUST_RED", "MAT_HAZARD_AMBER", "MAT_WARN_AMBER"], parent)

def build_floor():
    root = empty("FLOOR")
    build_mesh("FLOOR_SLAB", [B((ROOM_X + 0.8, ROOM_Y + 0.8, 0.2), (0, 0, -0.1))], ["MAT_BLACK"], root)
    r = 0.7
    h = math.sqrt(3) * r
    # Two staggered hex plates per cell, tiled by two arrays; the slab shows through the gaps.
    pair = [C(r * 0.94, 0.06, (0, 0, 0.03), segs=6), C(r * 0.94, 0.06, (1.5 * r, h / 2, 0.03), segs=6)]
    nx, ny = int(ROOM_X / (3 * r)), int(ROOM_Y / h)
    x0 = -((nx - 1) * 3 * r + 1.5 * r) / 2
    y0 = -((ny - 1) * h + h / 2) / 2
    tiles = build_mesh("FLOOR_HEX", pair, ["MAT_GUNMETAL"], root, (x0, y0, 0))
    add_array(tiles, nx, (3 * r, 0, 0))
    add_array(tiles, ny, (0, h, 0))
    build_mesh("FLOOR_DAIS_RING", [C(3.4, 0.02, (0, 0, 0.07), (0, 0, math.pi / 8), segs=8)], ["MAT_RUST_RED"], root,
               (DAIS_C.x, DAIS_C.y, 0))

def pipe_run(name, length, loc, rot_z, parent):
    """Three pipes along local X with arrayed clamps; one pipe in rust red."""
    specs = [(0.18, 0.0, 0.0, 0), (0.12, -0.5, -0.2, 0), (0.25, -1.1, 0.1, 1)]
    rx = (0, math.pi / 2, 0)
    build_mesh(f"{name}_PIPES", [C(r, length, (0, y, z), rx, m=m) for r, y, z, m in specs],
               ["MAT_GUNMETAL", "MAT_RUST_RED"], parent, loc, (0, 0, rot_z))
    clamps = build_mesh(f"{name}_CLAMPS", [C(r + 0.04, 0.12, (-length / 2 + 1, y, z), rx, segs=12)
                                           for r, y, z, _m in specs],
                        ["MAT_GUNMETAL_DARK"], parent, loc, (0, 0, rot_z))
    add_array(clamps, int(length / 2) - 1, (2.0, 0, 0))

def build_ceiling():
    root = empty("CEILING")
    girders = build_mesh("CEILING_GIRDERS", [
        B((0.35, ROOM_Y, 0.06), (0, 0, 0.27)), B((0.35, ROOM_Y, 0.06), (0, 0, -0.27)),
        B((0.06, ROOM_Y, 0.5), (0, 0, 0)),
    ], ["MAT_GUNMETAL"], root, (-ROOM_X / 2 + 1.5, 0, ROOM_Z - 0.35))
    add_array(girders, 8, (3.0, 0, 0))
    build_mesh("CEILING_SPINE", [B((ROOM_X, 0.3, 0.3), (0, 0, 0)), B((ROOM_X - 1, 0.06, 0.06), (0, 0, -0.2), m=1)],
               ["MAT_GUNMETAL_DARK", "MAT_NEON_TEAL"], root, (0, 0, ROOM_Z - 0.75))
    pipe_run("CEILING_BACK", ROOM_X, (0, 7.2, 5.0), 0.0, root)
    pipe_run("CEILING_LEFT", ROOM_Y, (-11.2, 0, 4.7), math.pi / 2, root)

# ---------------------------------------------------------------- characters and stations
def figure_parts(standing):
    """Blocky armored operator facing local +Y; origin on the floor under the hips."""
    dz = 0.32 if standing else 0.0
    if standing:
        legs = [B((0.18, 0.22, 0.5), (s * 0.13, 0, 0.75)) for s in (-1, 1)]
        legs += [B((0.2, 0.26, 0.52), (s * 0.13, 0.02, 0.26), m=3) for s in (-1, 1)]
    else:
        legs = [B((0.6, 0.6, 0.12), (0, 0, 0.5), m=3), B((0.6, 0.1, 0.8), (0, -0.32, 0.95), m=3),
                C(0.06, 0.45, (0, 0, 0.22), m=3)]
        legs += [B((0.18, 0.5, 0.18), (s * 0.12, 0.22, 0.62)) for s in (-1, 1)]
        legs += [B((0.17, 0.18, 0.5), (s * 0.12, 0.45, 0.32), m=3) for s in (-1, 1)]
    upper = [
        B((0.42, 0.32, 0.22), (0, 0, 0.68)),                               # pelvis
        B((0.56, 0.36, 0.5), (0, -0.02, 1.02), (0.15, 0, 0)),              # torso
        B((0.46, 0.08, 0.3), (0, 0.17, 1.08), (0.15, 0, 0), m=1),          # red chest plate
        B((0.4, 0.18, 0.4), (0, -0.26, 1.08)),                             # backpack
        B((0.3, 0.28, 0.12), (0, 0, 1.32), m=3),                           # collar
        B((0.24, 0.28, 0.26), (0, 0.02, 1.48)),                            # helmet
        B((0.2, 0.04, 0.06), (0, 0.17, 1.5), m=2),                         # teal visor
    ]
    for s in (-1, 1):
        upper += [
            B((0.26, 0.36, 0.2), (s * 0.38, 0, 1.25), (0, s * 0.35, 0)),   # pauldron
            B((0.14, 0.14, 0.34), (s * 0.36, 0.08, 1.02), (0.5, 0, 0)),    # upper arm
            B((0.13, 0.38, 0.13), (s * 0.3, 0.32, 0.93), m=3),             # forearm
        ]
    upper = [(k, d, (l[0], l[1], l[2] + dz), r, m, sh) for k, d, l, r, m, sh in upper]
    return legs + upper

FIG_MATS = ["MAT_GUNMETAL", "MAT_RUST_RED", "MAT_NEON_TEAL", "MAT_BLACK"]

def build_station(idx, key, deg):
    name = f"STATION_{key}"
    a = math.radians(deg)
    pos = DAIS_C + Vector((math.cos(a), math.sin(a), 0.0)) * STATION_RADIUS
    d = DAIS_C - pos
    root = empty(name, pos, (0, 0, math.atan2(-d.x, d.y)))   # local +Y faces the dais
    root["agent"], root["light"], root["index"] = key, f"{name}_LIGHT", idx

    slant = (-0.12, 0, 0)
    build_mesh(f"{name}_DESK", [
        B((1.9, 0.85, 0.08), (0, 0, 0.86)),
        B((1.9, 0.1, 0.8), (0, 0.4, 0.45), slant),
        B((0.12, 0.8, 0.82), (-0.9, 0, 0.41)), B((0.12, 0.8, 0.82), (0.9, 0, 0.41)),
        B((1.7, 0.03, 0.08), (0, 0.47, 0.25), slant, m=1),
        B((0.7, 0.25, 0.03), (0, -0.2, 0.915), m=2),
    ], ["MAT_GUNMETAL", "MAT_RUST_RED", "MAT_BLACK"], root)

    mon = [C(0.04, 0.4, (0, 0.25, 1.05), m=0)]
    for k in (-1, 0, 1):
        rot = (-0.2, 0, -k * 0.45)
        loc = Vector((k * 0.62, 0.2 - abs(k) * 0.12, 1.3))
        front = Euler(rot).to_matrix() @ Vector((0, -0.035, 0))
        mon += [B((0.6, 0.06, 0.4), loc, rot), B((0.54, 0.01, 0.34), loc + front, rot, m=1)]
    build_mesh(f"{name}_MONITORS", mon, ["MAT_GUNMETAL_DARK", "MAT_SCREEN"], root)

    build_mesh(f"{name}_LIGHT", [
        B((1.6, 0.03, 0.06), (0, 0.5, 0.72), slant),
        B((0.5, 0.05, 0.04), (0, 0.2, 1.56)),
    ], [f"MAT_{name}_LIGHT"], root)
    build_mesh(f"{name}_OPERATOR", figure_parts(False), FIG_MATS, root, (0, -0.95, 0))

def build_dais():
    root = empty("STATION_COMMAND", DAIS_C)
    root["agent"], root["light"], root["index"] = "COMMAND", "COMMAND_LIGHT", -1
    oct_rot = (0, 0, math.pi / 8)
    build_mesh("COMMAND_DAIS", [
        C(3.0, 0.25, (0, 0, 0.125), oct_rot, m=1, segs=8),
        C(2.4, 0.35, (0, 0, 0.425), oct_rot, segs=8),
        C(2.45, 0.08, (0, 0, 0.58), oct_rot, m=2, segs=8),
        C(0.35, 0.9, (0, 0, 1.05), segs=8, r2=0.25),                       # holo emitter
        B((1.2, 0.4, 0.9), (0, -0.9, 1.05)),                               # console pedestal
        B((1.4, 0.6, 0.08), (0, -0.95, 1.52), (-0.35, 0, 0), m=1),         # console top
    ], ["MAT_GUNMETAL", "MAT_GUNMETAL_DARK", "MAT_RUST_RED"], root)
    build_mesh("COMMAND_LIGHT", [
        C(1.7, 0.08, (0, 0, 2.3), segs=48, caps=False),
        C(1.3, 0.05, (0, 0, 2.7), (0.25, 0, 0), segs=48, caps=False),
        C(0.9, 0.04, (0, 0, 3.0), (0, -0.3, 0), segs=40, caps=False),
        C(0.12, 1.6, (0, 0, 2.3), segs=8),
        C(2.47, 0.03, (0, 0, 0.62), oct_rot, segs=8, caps=False),
    ], ["MAT_COMMAND_LIGHT"], root)
    build_mesh("COMMAND_OPERATOR", figure_parts(True), FIG_MATS, root, (0, 1.0, 0.6), (0, 0, math.pi))

# ---------------------------------------------------------------- camera, lights, render
def add_light(name, kind, loc, energy, color, size=(1, 1), rot=(0, 0, 0)):
    ld = bpy.data.lights.new(name, kind)
    ld.energy, ld.color = energy, color
    if kind == "AREA":
        ld.shape, ld.size, ld.size_y = "RECTANGLE", size[0], size[1]
    return link(bpy.data.objects.new(name, ld), None, loc, rot)

def build_camera_and_lights(scene):
    cam_data = bpy.data.cameras.new("CAM_OVERVIEW")
    cam_data.lens, cam_data.clip_end = 20.0, 200.0
    # Inside the room, under the girders (z 5.4+), so the beams do not block the 3/4 view.
    cam = link(bpy.data.objects.new("CAM_OVERVIEW", cam_data), None, (10.6, -7.3, 4.9))
    target = Vector((0.0, 1.5, 1.0))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    add_light("LIGHT_KEY", "AREA", (0, 0, 5.5), 2500, (0.9, 0.95, 1.0), (10, 6))
    add_light("LIGHT_FILL_L", "AREA", (-8, 0, 5.5), 1200, (0.75, 1.0, 0.98), (5, 8))
    add_light("LIGHT_FILL_R", "AREA", (8, 0, 5.5), 1200, (1.0, 0.85, 0.6), (5, 8))
    add_light("LIGHT_RIM_RED", "AREA", (0, 7.3, 3.0), 800, (1.0, 0.25, 0.2), (12, 2), (-math.pi / 2, 0, 0))
    add_light("LIGHT_HOLO", "POINT", (DAIS_C.x, DAIS_C.y, 2.6), 300, (0.1, 0.9, 0.85))

    engines = bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items.keys()
    scene.render.engine = next(e for e in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES") if e in engines)
    if hasattr(scene.eevee, "use_bloom"):       # removed in Eevee Next (4.2+)
        scene.eevee.use_bloom = True
    world = scene.world or bpy.data.worlds.new("WORLD")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.004, 0.005, 0.007, 1.0)

# ---------------------------------------------------------------- validation and export
def validate_budget(scene):
    """Count evaluated triangles and materials, check the name contract, fail loudly."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    rows, total, used = [], 0, set()
    errors = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        tris = len(me.loop_triangles)
        ev.to_mesh_clear()
        rows.append((obj.name, tris))
        total += tris
        for slot in obj.material_slots:
            if slot.material is None:
                errors.append(f"{obj.name}: empty material slot")
            else:
                used.add(slot.material.name)

    for key in [k for k, _d in STATIONS] + ["COMMAND"]:
        root_name = f"STATION_{key}"
        light_name = "COMMAND_LIGHT" if key == "COMMAND" else f"{root_name}_LIGHT"
        root, light = bpy.data.objects.get(root_name), bpy.data.objects.get(light_name)
        if root is None or root.type != "EMPTY":
            errors.append(f"{root_name}: missing or not an empty")
        if light is None or light.parent != root:
            errors.append(f"{light_name}: missing or not parented to {root_name}")
        elif light.material_slots[0].material.name != f"MAT_{light_name}":
            errors.append(f"{light_name}: material is not MAT_{light_name}")

    print(f"\n{'OBJECT':<34}{'TRIS':>9}")
    print("-" * 43)
    for name, tris in sorted(rows, key=lambda r: (-r[1], r[0])):
        print(f"{name:<34}{tris:>9,}")
    print("-" * 43)
    print(f"{'TOTAL (' + str(len(rows)) + ' meshes)':<34}{total:>9,}  limit {MAX_TRIS:,}")
    print(f"{'MATERIALS':<34}{len(used):>9}  limit {MAX_MATS}\n")

    if total > MAX_TRIS:
        errors.append(f"triangle budget exceeded: {total:,} > {MAX_TRIS:,}")
    if len(used) > MAX_MATS:
        errors.append(f"material budget exceeded: {len(used)} > {MAX_MATS}")
    if errors:
        raise RuntimeError("validation failed:\n  - " + "\n  - ".join(errors))
    return total, len(used)

def output_path():
    if "--" in sys.argv:
        rest = sys.argv[sys.argv.index("--") + 1:]
        path = rest[0] if rest else "office.glb"
    elif bpy.data.filepath:
        path = os.path.join(os.path.dirname(bpy.data.filepath), "office.glb")
    else:
        path = os.path.join(os.path.expanduser("~"), "office.glb")
    path = os.path.abspath(path)
    return path if path.lower().endswith(".glb") else path + ".glb"

def export_glb(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wanted = dict(filepath=path, export_format="GLB", use_selection=False, export_apply=True,
                  export_yup=True, export_cameras=True, export_lights=False, export_extras=True,
                  export_materials="EXPORT")
    allowed = set(bpy.ops.export_scene.gltf.get_rna_type().properties.keys())
    missing = [k for k in ("filepath", "export_apply", "export_yup") if k not in allowed]
    if missing:
        raise RuntimeError(f"glTF exporter lacks required options {missing}; is the glTF add-on enabled?")
    result = bpy.ops.export_scene.gltf(**{k: v for k, v in wanted.items() if k in allowed})
    if "FINISHED" not in result or not os.path.isfile(path):
        raise RuntimeError(f"glTF export did not finish ({result}); nothing written to {path}")
    return os.path.getsize(path)

def main():
    out = output_path()
    scene = bpy.context.scene
    step(1, "clearing objects, meshes, materials, lights, cameras, collections")
    clear_scene()
    step(2, f"creating {len(MATERIALS)} materials")
    build_materials()
    step(3, "building room shell: hex floor, armored walls, blast door, ceiling girders and pipes")
    build_floor()
    hx, hy = ROOM_X / 2, ROOM_Y / 2
    back = build_wall("WALL_BACK", ROOM_X, (0, hy, 0), 0.0, ROOM_Z)
    build_wall("WALL_LEFT", ROOM_Y, (-hx, 0, 0), math.pi / 2, ROOM_Z)
    build_wall("WALL_RIGHT", ROOM_Y, (hx, 0, 0), -math.pi / 2, ROOM_Z)
    build_wall("WALL_FRONT", ROOM_X, (0, -hy, 0), math.pi, 1.4)   # low parapet keeps the 3/4 view open
    build_blast_door(back)
    build_ceiling()
    step(4, "building COMMAND dais and holo-ring")
    build_dais()
    step(5, f"building {len(STATIONS)} sub-agent stations")
    for idx, (key, deg) in enumerate(STATIONS):
        build_station(idx, key, deg)
    step(6, "adding camera, area-light rig, Eevee settings")
    build_camera_and_lights(scene)
    step(7, "validating triangle/material budget and name contract")
    tris, mats = validate_budget(scene)
    step(8, f"exporting GLB to {out}")
    size = export_glb(out)
    print(f"[ORB-OFFICE] done: {tris:,} tris, {mats} materials, {size / 1024:.0f} KiB -> {out}")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ORB-OFFICE] FAILED: {exc}")
        if bpy.app.background:
            sys.exit(1)
        raise
