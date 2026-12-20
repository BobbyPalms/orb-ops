"""ORB OPS depot: converted military steel depot / trading floor. Builds, light-bakes and exports.

    python3 blender/depot.py                       (pip bpy module)
    blender --background --python blender/depot.py

Outputs: public/depot.glb (baked, unlit, lightmap JPEGs embedded), public/env.jpg (2048x1024 equirect
from web (0, 2.2, 1.0)), blender/preview.jpg (1600x900 from the web overview camera).
WARNING: starts from factory settings, so run it in a fresh Blender, not in a file you care about.

Env knobs (testing only): DEPOT_RES=0.25 scales bake resolution, DEPOT_SAMPLES=64 bake samples,
DEPOT_LOOKDEV=1 renders the fully lit (unbaked) scene to preview.jpg and stops.

All layout numbers are WEB coordinates (glTF Y-up metres); W() converts to Blender (x, -z, y).
Every static part is beveled in bmesh (no live modifiers), joined into one object per area, given a
packed lightmap UV, baked (Cycles diffuse direct+indirect+color+emission), denoised with OIDN using a
baked albedo pass, tone-mapped (AgX) into a JPEG, and exported with a KHR_materials_unlit material.
"""
import json
import math
import os
import shutil
import struct
import tempfile
import time

import bpy  # first: with the pip `bpy` module, importing bpy is what exposes bmesh/mathutils
import bmesh
from mathutils import Matrix, Vector

T0 = time.time()
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GLB = os.path.join(ROOT, "public", "depot.glb")
ENV = os.path.join(ROOT, "public", "env.jpg")
PREVIEW = os.path.join(HERE, "preview.jpg")
RES = float(os.environ.get("DEPOT_RES", "1"))
SAMPLES = int(os.environ.get("DEPOT_SAMPLES", "64"))
ALBEDO_SPP = int(os.environ.get("DEPOT_ALBEDO_SPP", "12"))
IRR_SCALE = 0.5  # irradiance is smooth: bake it at half res, albedo/emission at full res
LOOKDEV = bool(os.environ.get("DEPOT_LOOKDEV"))
MAX_TRIS, MAX_TEX, MAX_GLB_MB = 300_000, 10, 25.0

R = math.radians
I4 = Matrix.Identity(4)
C4 = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))  # web -> blender basis
C4I = C4.inverted()
C3 = C4.to_3x3()


def W(x, y, z):
    return Vector((x, -z, y))


def Tw(x, y, z):
    return Matrix.Translation((x, y, z))


def Ry(a):
    return Matrix.Rotation(a, 4, "Y")


def Rx(a):
    return Matrix.Rotation(a, 4, "X")


def Rz(a):
    return Matrix.Rotation(a, 4, "Z")


def Sw(x, y, z):
    return Matrix.Diagonal((x, y, z, 1.0))


def log(msg):
    print(f"[DEPOT {time.time() - T0:7.1f}s] {msg}", flush=True)


# ------------------------------------------------------------------ station layout (spec)
STATION_KEYS = ["FEED", "RANGE", "TRIGGER", "RISK", "EXEC", "LEDGER"]
TABLE = (0.0, 0.0, -1.5)


def station(i):
    th = R(-72 + 28.8 * i)
    cx, cz = 7.4 * math.sin(th), -1.6 - 4.9 * math.cos(th)
    yaw = math.atan2(TABLE[0] - cx, TABLE[2] - cz)  # local +z (web) faces the table
    return (cx, 0.0, cz), yaw


LAMPS = [(-6.5, 3.0), (6.5, 3.0), (-5.0, -4.5), (5.5, -4.5), (0.0, 1.5)]
BULB_Y = 4.05


# ------------------------------------------------------------------ scene reset
bpy.ops.wm.read_factory_settings(use_empty=True)
SC = bpy.context.scene
VL = bpy.context.view_layer


# ------------------------------------------------------------------ materials
class NB:
    """Tiny node-building helper: values or sockets accepted everywhere."""

    def __init__(self, mat):
        self.t = mat.node_tree
        self.t.nodes.clear()

    def node(self, typ, **kw):
        n = self.t.nodes.new(typ)
        for k, v in kw.items():
            setattr(n, k, v)
        return n

    def put(self, sock, val):
        if isinstance(val, bpy.types.NodeSocket):
            self.t.links.new(val, sock)
        elif isinstance(val, (tuple, list)) and len(val) == 3 and sock.type == "RGBA":
            sock.default_value = (*val, 1.0)
        else:
            sock.default_value = val

    def sock(self, socks, ident):
        return next(s for s in socks if s.identifier == ident or s.name == ident)

    def math(self, op, a, b=0.0, clamp=False):
        n = self.node("ShaderNodeMath", operation=op, use_clamp=clamp)
        self.put(n.inputs[0], a)
        self.put(n.inputs[1], b)
        return n.outputs[0]

    def mix(self, f, a, b, blend="MIX"):
        n = self.node("ShaderNodeMix", data_type="RGBA", blend_type=blend, clamp_factor=True)
        self.put(self.sock(n.inputs, "Factor_Float"), f)
        self.put(self.sock(n.inputs, "A_Color"), a)
        self.put(self.sock(n.inputs, "B_Color"), b)
        return self.sock(n.outputs, "Result_Color")

    def ramp(self, x, lo, hi):
        n = self.node("ShaderNodeMapRange", interpolation_type="SMOOTHSTEP", clamp=True)
        self.put(n.inputs["Value"], x)
        n.inputs["From Min"].default_value = lo
        n.inputs["From Max"].default_value = hi
        return n.outputs["Result"]

    def noise(self, vec, scale, detail=4.0, rough=0.55, dist=0.0):
        n = self.node("ShaderNodeTexNoise")
        self.put(n.inputs["Vector"], vec)
        n.inputs["Scale"].default_value = scale
        n.inputs["Detail"].default_value = detail
        n.inputs["Roughness"].default_value = rough
        n.inputs["Distortion"].default_value = dist
        return n.outputs["Fac"]

    def vmul(self, vec, s):
        n = self.node("ShaderNodeVectorMath", operation="MULTIPLY")
        self.put(n.inputs[0], vec)
        n.inputs[1].default_value = s
        return n.outputs[0]

    def sep(self, vec):
        n = self.node("ShaderNodeSeparateXYZ")
        self.put(n.inputs[0], vec)
        return n.outputs

    def finish(self, rich, cheap, normal=None, emit=None, emit_strength=1.0):
        """Rich shading for the baked (camera) ray, cheap diffuse for bounces: the expensive AO/noise
        branch is skipped by Cycles on indirect rays. The unconnected BAKE node is the bake target."""
        out = self.node("ShaderNodeOutputMaterial")
        if emit is not None:
            e = self.node("ShaderNodeEmission")
            self.put(e.inputs["Color"], emit)
            e.inputs["Strength"].default_value = emit_strength
            self.t.links.new(e.outputs[0], out.inputs["Surface"])
        else:
            d1 = self.node("ShaderNodeBsdfDiffuse")
            self.put(d1.inputs["Color"], rich)
            if normal is not None:
                self.t.links.new(normal, d1.inputs["Normal"])
            d0 = self.node("ShaderNodeBsdfDiffuse")
            self.put(d0.inputs["Color"], cheap)
            lp = self.node("ShaderNodeLightPath")
            sw = self.node("ShaderNodeValue")  # RICH: 0 during the irradiance bake -> rich branch folded away
            sw.name = "RICH"
            sw.outputs[0].default_value = 1.0
            ms = self.node("ShaderNodeMixShader")
            self.t.links.new(self.math("MULTIPLY", lp.outputs["Is Camera Ray"], sw.outputs[0]), ms.inputs[0])
            self.t.links.new(d0.outputs[0], ms.inputs[1])
            self.t.links.new(d1.outputs[0], ms.inputs[2])
            self.t.links.new(ms.outputs[0], out.inputs["Surface"])
        tex = self.node("ShaderNodeTexImage")
        tex.name = "BAKE"


def mul(c, k):
    return tuple(v * k for v in c)


def painted(name, base, wear=(0.2, 0.195, 0.185), rust=0.55, dirt=0.8, var=0.35, stripes=None,
            bump=0.35, floor_grime=True, ao_dist=0.45):
    """Worn painted steel: blotchy paint, bevel-edge wear (the 'wear' face attribute marks bevel
    strips), scratches, vertical rust runs, AO cavity grime, floor-level dirt, micro bump."""
    m = bpy.data.materials.new(name)
    b = NB(m)
    geo = b.node("ShaderNodeNewGeometry")
    pos = geo.outputs["Position"]
    attr = b.node("ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name="wear")
    ao = b.node("ShaderNodeAmbientOcclusion", samples=6)
    ao.inputs["Distance"].default_value = ao_dist
    cav = b.math("SUBTRACT", 1.0, ao.outputs["AO"])

    big = b.noise(pos, 0.45, 3, 0.5)
    fine = b.noise(pos, 26.0, 8, 0.62)
    mid = b.noise(pos, 4.0, 6, 0.6)
    col = base
    if stripes:  # hazard chevrons: 45 deg bands in the wall/floor plane
        s = b.sep(pos)
        diag = b.math("ADD", b.math("ADD", s[0], s[1]), s[2])
        fr = b.math("FRACT", b.math("MULTIPLY", diag, 2.4))
        band = b.ramp(fr, 0.47, 0.53)
        col = b.mix(band, stripes[0], stripes[1])
    col = b.mix(b.math("MULTIPLY", b.ramp(big, 0.3, 0.75), var), col, (0.55, 0.52, 0.48), "MULTIPLY")
    col = b.mix(b.math("MULTIPLY", b.ramp(mid, 0.45, 0.7), var * 0.6), col, (1.25, 1.22, 1.15), "MULTIPLY")
    # edge wear on bevel strips, broken by noise, plus sparse scratches everywhere
    edge = b.math("MULTIPLY", b.math("MULTIPLY", attr.outputs["Fac"], b.ramp(fine, 0.5, 0.62)), b.ramp(mid, 0.42, 0.62))
    scratch_n = b.noise(b.vmul(pos, (1.0, 1.0, 1.0)), 14.0, 2, 0.5, 2.0)
    scratch = b.math("MULTIPLY", b.ramp(scratch_n, 0.76, 0.78), b.ramp(mid, 0.55, 0.7))
    wmask = b.math("MAXIMUM", edge, b.math("MULTIPLY", scratch, 0.35))
    col = b.mix(wmask, col, wear)
    # rust runs: noise stretched vertically (Blender Z), seeded more in cavities
    streak = b.noise(b.vmul(pos, (7.0, 7.0, 0.55)), 1.0, 5, 0.6)
    rmask = b.math("MULTIPLY", b.ramp(streak, 0.62, 0.78), b.math("ADD", b.ramp(big, 0.45, 0.7), b.ramp(cav, 0.05, 0.5)))
    rmask = b.math("MULTIPLY", rmask, rust)
    rust_col = b.mix(b.ramp(fine, 0.4, 0.6), (0.05, 0.02, 0.008), (0.11, 0.04, 0.014))
    col = b.mix(rmask, col, rust_col)
    # cavity grime (heavy, the AO look) and oily floor-level dirt
    gmask = b.math("MULTIPLY", b.ramp(cav, 0.02, 0.55), dirt)
    col = b.mix(gmask, col, (0.1, 0.085, 0.07), "MULTIPLY")
    if floor_grime:
        z = b.sep(pos)[2]
        fl = b.math("MULTIPLY", b.math("SUBTRACT", 1.0, b.ramp(z, 0.0, 0.9)), b.ramp(mid, 0.3, 0.6))
        col = b.mix(b.math("MULTIPLY", fl, 0.7), col, (0.32, 0.27, 0.22), "MULTIPLY")
    bmp = b.node("ShaderNodeBump", invert=False)
    bmp.inputs["Strength"].default_value = bump
    bmp.inputs["Distance"].default_value = 0.004
    b.put(bmp.inputs["Height"], b.math("ADD", fine, b.math("MULTIPLY", scratch, -0.6)))
    b.finish(col, mul(base if not stripes else stripes[1], 0.8), bmp.outputs["Normal"])
    return m


def concrete_floor(name):
    m = bpy.data.materials.new(name)
    b = NB(m)
    pos = b.node("ShaderNodeNewGeometry").outputs["Position"]
    s = b.sep(pos)
    x, y = s[0], s[1]
    ao = b.node("ShaderNodeAmbientOcclusion", samples=8)
    ao.inputs["Distance"].default_value = 1.1
    cav = b.math("SUBTRACT", 1.0, ao.outputs["AO"])
    big = b.noise(pos, 0.22, 4, 0.55)
    mid = b.noise(pos, 2.2, 8, 0.6)
    fine = b.noise(pos, 30.0, 6, 0.6)
    col = b.mix(b.ramp(big, 0.3, 0.72), (0.07, 0.068, 0.065), (0.16, 0.152, 0.142))
    col = b.mix(b.math("MULTIPLY", b.ramp(mid, 0.35, 0.7), 0.5), col, (0.7, 0.68, 0.64), "MULTIPLY")
    col = b.mix(b.math("MULTIPLY", b.ramp(fine, 0.55, 0.7), 0.35), col, (1.3, 1.28, 1.24), "MULTIPLY")

    def saw(v, period, off):
        f = b.math("FRACT", b.math("ADD", b.math("DIVIDE", v, period), off))
        d = b.math("MULTIPLY", b.math("ABSOLUTE", b.math("SUBTRACT", f, 0.5)), period)
        return b.math("SUBTRACT", 1.0, b.ramp(d, 0.005, 0.016))

    cuts = b.math("MAXIMUM", saw(x, 3.0, 0.5), saw(y, 3.0, 0.5))
    # cracks: voronoi edges, only in patches
    vor = b.node("ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE")
    b.put(vor.inputs["Vector"], pos)
    vor.inputs["Scale"].default_value = 0.9
    crack = b.math("MULTIPLY", b.math("SUBTRACT", 1.0, b.ramp(vor.outputs["Distance"], 0.0, 0.012)),
                   b.ramp(b.noise(pos, 1.3, 3), 0.56, 0.66))
    col = b.mix(b.math("MAXIMUM", cuts, crack), col, (0.035, 0.032, 0.03))
    # oil stains (dark, warm) and tyre scuffs (stretched along web z = blender y)
    oil = b.math("MULTIPLY", b.ramp(b.noise(pos, 0.7, 5, 0.6), 0.56, 0.72), 0.9)
    col = b.mix(oil, col, (0.028, 0.024, 0.02))
    scuff = b.ramp(b.noise(b.vmul(pos, (2.5, 0.12, 2.5)), 1.0, 4, 0.5), 0.62, 0.75)
    col = b.mix(b.math("MULTIPLY", scuff, 0.5), col, (0.05, 0.048, 0.045))

    # painted markings (web): lane lines |x|=1.25 from the door to the table, octagon hazard ring
    # around the table, chevron band at the door. Paint is chipped by noise.
    ax = b.math("ABSOLUTE", x)
    lane = b.math("SUBTRACT", 1.0, b.ramp(b.math("ABSOLUTE", b.math("SUBTRACT", ax, 1.25)), 0.055, 0.07))
    lane = b.math("MULTIPLY", lane, b.ramp(b.math("MULTIPLY", y, -1.0), 0.75, 0.8))  # web z > 0.8
    az = b.math("ABSOLUTE", b.math("SUBTRACT", y, 1.5))  # table centre at blender y=+1.5
    octd = b.math("MAXIMUM", b.math("MAXIMUM", ax, az), b.math("MULTIPLY", b.math("ADD", ax, az), 0.7071))
    ring = b.math("MULTIPLY", b.ramp(octd, 2.5, 2.52), b.math("SUBTRACT", 1.0, b.ramp(octd, 2.78, 2.8)))
    door = b.math("MULTIPLY", b.ramp(b.math("MULTIPLY", y, -1.0), 6.9, 6.92),
                  b.math("SUBTRACT", 1.0, b.ramp(ax, 1.05, 1.07)))
    chev = b.ramp(b.math("FRACT", b.math("MULTIPLY", b.math("ADD", ax, y), 2.0)), 0.48, 0.52)
    yellow, black = (0.42, 0.27, 0.025), (0.02, 0.019, 0.018)
    chip = b.ramp(b.noise(pos, 9.0, 6, 0.6), 0.36, 0.5)
    paint_mask = b.math("MULTIPLY", b.math("MAXIMUM", b.math("MAXIMUM", lane, ring), door), chip)
    hz = b.mix(chev, yellow, black)
    paint_col = b.mix(b.math("MAXIMUM", ring, door), yellow, hz)
    col = b.mix(b.math("MULTIPLY", paint_mask, 0.92), col, paint_col)
    col = b.mix(b.math("MULTIPLY", b.ramp(cav, 0.0, 0.6), 0.92), col, (0.08, 0.07, 0.06), "MULTIPLY")
    bmp = b.node("ShaderNodeBump")
    bmp.inputs["Strength"].default_value = 0.4
    bmp.inputs["Distance"].default_value = 0.006
    b.put(bmp.inputs["Height"], b.math("SUBTRACT", b.math("MULTIPLY", fine, 0.3),
                                        b.math("MAXIMUM", cuts, crack)))
    b.finish(col, (0.16, 0.155, 0.15), bmp.outputs["Normal"])
    return m


def concrete_wall(name):
    m = bpy.data.materials.new(name)
    b = NB(m)
    pos = b.node("ShaderNodeNewGeometry").outputs["Position"]
    z = b.sep(pos)[2]
    ao = b.node("ShaderNodeAmbientOcclusion", samples=6)
    ao.inputs["Distance"].default_value = 0.6
    cav = b.math("SUBTRACT", 1.0, ao.outputs["AO"])
    big = b.noise(pos, 0.4, 4, 0.55)
    col = b.mix(b.ramp(big, 0.3, 0.7), (0.12, 0.118, 0.112), (0.21, 0.2, 0.19))
    band = b.math("FRACT", b.math("DIVIDE", z, 0.6))  # board-form pour lines
    line = b.math("SUBTRACT", 1.0, b.ramp(b.math("ABSOLUTE", b.math("SUBTRACT", band, 0.5)), 0.47, 0.5))
    line = b.math("SUBTRACT", 1.0, line)
    col = b.mix(b.math("MULTIPLY", line, 0.6), col, (0.05, 0.048, 0.045))
    stain = b.ramp(b.noise(b.vmul(pos, (3.0, 3.0, 0.25)), 1.0, 5, 0.6), 0.5, 0.72)
    col = b.mix(b.math("MULTIPLY", stain, 0.75), col, (0.35, 0.3, 0.26), "MULTIPLY")
    col = b.mix(b.math("MULTIPLY", b.ramp(cav, 0.0, 0.5), 0.9), col, (0.1, 0.09, 0.08), "MULTIPLY")
    bmp = b.node("ShaderNodeBump")
    bmp.inputs["Strength"].default_value = 0.3
    bmp.inputs["Distance"].default_value = 0.005
    b.put(bmp.inputs["Height"], b.noise(pos, 18.0, 6, 0.6))
    b.finish(col, (0.14, 0.135, 0.13), bmp.outputs["Normal"])
    return m


def grate(name):
    m = bpy.data.materials.new(name)
    b = NB(m)
    pos = b.node("ShaderNodeNewGeometry").outputs["Position"]
    s = b.sep(pos)
    ao = b.node("ShaderNodeAmbientOcclusion", samples=4)
    ao.inputs["Distance"].default_value = 0.3

    def bars(v, k):
        f = b.math("FRACT", b.math("MULTIPLY", v, k))
        return b.ramp(b.math("ABSOLUTE", b.math("SUBTRACT", f, 0.5)), 0.3, 0.36)

    bar = b.math("MAXIMUM", bars(s[0], 14.0), bars(s[1], 5.0))
    metal = b.mix(b.ramp(b.noise(pos, 6.0, 6), 0.3, 0.7), (0.07, 0.07, 0.068), (0.16, 0.155, 0.145))
    col = b.mix(bar, (0.008, 0.008, 0.008), metal)
    col = b.mix(b.math("SUBTRACT", 1.0, ao.outputs["AO"]), col, (0.2, 0.2, 0.2), "MULTIPLY")
    bmp = b.node("ShaderNodeBump")
    bmp.inputs["Strength"].default_value = 0.6
    bmp.inputs["Distance"].default_value = 0.01
    b.put(bmp.inputs["Height"], bar)
    b.finish(col, (0.05, 0.05, 0.05), bmp.outputs["Normal"])
    return m


def emissive(name, color, strength, temp=None):
    m = bpy.data.materials.new(name)
    b = NB(m)
    c = color
    if temp:
        bb = b.node("ShaderNodeBlackbody")
        bb.inputs["Temperature"].default_value = temp
        c = bb.outputs["Color"]
    b.finish(None, None, emit=c, emit_strength=strength)
    return m


def sky_panel(name, color, strength):
    """Emissive sky seen through the roof slits; transparent to shadow rays so the sun gets through."""
    m = bpy.data.materials.new(name)
    b = NB(m)
    out = b.node("ShaderNodeOutputMaterial")
    e = b.node("ShaderNodeEmission")
    e.inputs["Color"].default_value = (*color, 1)
    e.inputs["Strength"].default_value = strength
    tr = b.node("ShaderNodeBsdfTransparent")
    lp = b.node("ShaderNodeLightPath")
    ms = b.node("ShaderNodeMixShader")
    b.t.links.new(lp.outputs["Is Shadow Ray"], ms.inputs[0])
    b.t.links.new(e.outputs[0], ms.inputs[1])
    b.t.links.new(tr.outputs[0], ms.inputs[2])
    b.t.links.new(ms.outputs[0], out.inputs["Surface"])
    b.node("ShaderNodeTexImage").name = "BAKE"
    return m


def table_glass(name):
    """Dark command-table top with a faint amber tactical grid (emissive lines)."""
    m = bpy.data.materials.new(name)
    b = NB(m)
    pos = b.node("ShaderNodeNewGeometry").outputs["Position"]
    s = b.sep(pos)

    def lines(v, k):
        f = b.math("FRACT", b.math("MULTIPLY", v, k))
        return b.math("SUBTRACT", 1.0, b.ramp(b.math("ABSOLUTE", b.math("SUBTRACT", f, 0.5)), 0.44, 0.5))

    g = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", lines(s[0], 4.0), lines(s[1], 4.0)))
    out = b.node("ShaderNodeOutputMaterial")
    e = b.node("ShaderNodeEmission")
    b.put(e.inputs["Color"], b.mix(b.math("SUBTRACT", 1.0, g), (0.008, 0.008, 0.009), (0.9, 0.38, 0.06)))
    e.inputs["Strength"].default_value = 0.45
    d = b.node("ShaderNodeBsdfDiffuse")
    d.inputs["Color"].default_value = (0.015, 0.015, 0.016, 1)
    add = b.node("ShaderNodeAddShader")
    b.t.links.new(e.outputs[0], add.inputs[0])
    b.t.links.new(d.outputs[0], add.inputs[1])
    b.t.links.new(add.outputs[0], out.inputs["Surface"])
    b.node("ShaderNodeTexImage").name = "BAKE"
    return m


YEL, BLK = (0.42, 0.26, 0.02), (0.018, 0.017, 0.016)
M = {
    "paint": painted("M_PAINT_STEEL", (0.055, 0.058, 0.05)),         # dark olive-grey armour paint
    "steel": painted("M_STEEL_DARK", (0.032, 0.033, 0.034), wear=(0.17, 0.165, 0.155), rust=0.45),
    "plate": painted("M_PLATE_GREY", (0.085, 0.085, 0.08), wear=(0.22, 0.21, 0.2), rust=0.4),
    "hazard": painted("M_HAZARD", YEL, stripes=(YEL, BLK), rust=0.35, var=0.3),
    "yellow": painted("M_PAINT_YELLOW", YEL, rust=0.3, var=0.3),
    "oxide": painted("M_PAINT_OXIDE", (0.13, 0.03, 0.014), rust=0.3),  # fire-main red
    "crate": painted("M_CRATE_OLIVE", (0.06, 0.062, 0.035), wear=(0.2, 0.19, 0.17)),
    "crate2": painted("M_CRATE_RUST", (0.16, 0.06, 0.02), wear=(0.2, 0.19, 0.17), rust=0.8),
    "crate3": painted("M_CRATE_SLATE", (0.05, 0.06, 0.07), wear=(0.2, 0.19, 0.18)),
    "duct": painted("M_DUCT_GALV", (0.14, 0.145, 0.145), wear=(0.22, 0.22, 0.22), rust=0.3, var=0.5),
    "rubber": painted("M_RUBBER", (0.012, 0.012, 0.012), wear=(0.04, 0.04, 0.04), rust=0.0, bump=0.2),
    "armor": painted("M_ARMOR", (0.06, 0.062, 0.064), wear=(0.24, 0.235, 0.225), rust=0.15, dirt=0.6),
    "accent": painted("M_ARMOR_ACCENT", (0.2, 0.065, 0.014), wear=(0.24, 0.23, 0.22), rust=0.1),
    "floor": concrete_floor("M_CONCRETE_FLOOR"),
    "wall": concrete_wall("M_CONCRETE_WALL"),
    "grate": grate("M_GRATE"),
    "glass": table_glass("M_TABLE_TOP"),
    "sodium": emissive("E_SODIUM", None, 40.0, temp=2000),
    "amber": emissive("E_AMBER", (1.0, 0.32, 0.04), 1.4),
    "red": emissive("E_WARN_RED", (1.0, 0.06, 0.02), 14.0),
    "screen": emissive("E_SCREEN", (1.0, 0.62, 0.3), 2.2),
    "visor": emissive("E_VISOR", (1.0, 0.45, 0.1), 5.0),
    "sky": sky_panel("E_SKY", (0.62, 0.75, 1.0), 14.0),
}


# ------------------------------------------------------------------ geometry groups
class Group:
    def __init__(self, name, res):
        self.name, self.res = name, res
        self.co, self.faces, self.fmat, self.fwear, self.mats = [], [], [], [], []

    def add(self, bm, mat, wear_faces):
        if mat not in self.mats:
            self.mats.append(mat)
        mi = self.mats.index(mat)
        base = len(self.co)
        bm.verts.index_update()
        self.co.extend(v.co[:] for v in bm.verts)
        for f in bm.faces:
            self.faces.append([base + v.index for v in f.verts])
            self.fmat.append(mi)
            self.fwear.append(1.0 if f in wear_faces else 0.0)


GROUPS = {}


def group(name, res):
    GROUPS[name] = Group(name, res)
    return GROUPS[name]


FLOOR = group("FLOOR", 2048)
WALLS = group("WALLS", 2048)
STRUCT = group("STRUCTURE", 2048)
RANGE = group("RANGEWALL_FRAME", 2048)
PROPS = group("PROPS", 2048)
DESKS = group("DESKS", 2048)
COMMAND = group("COMMAND", 1024)


def _finish(g, bm, mat, bev, seg, ang, drop):
    wear = set()
    if bev > 0:
        edges = [e for e in bm.edges if e.is_manifold and e.calc_face_angle(0) > R(ang)]
        if edges:
            res = bmesh.ops.bevel(bm, geom=edges, offset=bev, offset_type="OFFSET", segments=seg,
                                  profile=0.5, affect="EDGES", clamp_overlap=True)
            wear = set(res["faces"])
    if drop:
        bm.normal_update()
        kill = [f for f in bm.faces if any(f.normal.dot(d) > 0.98 for d in drop)]
        if kill:
            bmesh.ops.delete(bm, geom=kill, context="FACES")
    g.add(bm, M[mat], wear)
    bm.free()


def box(g, mat, c, s, F=I4, yaw=0.0, tilt=None, bev=0.02, seg=2, drop=(), ang=30):
    """Box centred at local web point c with size s, in frame F; drop: local web normals to delete."""
    Mw = F @ Tw(*c) @ Ry(yaw) @ (tilt if tilt is not None else I4) @ Sw(*s)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=C4 @ Mw @ C4I)
    rot = C3 @ Mw.to_3x3()
    _finish(g, bm, mat, bev, seg, ang, [(rot @ Vector(d)).normalized() for d in drop])


def beam(g, mat, p0, p1, w, h, F=I4, up=(0, 1, 0), bev=0.0, seg=1):
    """Box from local web point p0 to p1, cross-section w (side) x h (up-ish)."""
    a, b_ = F @ Vector(p0), F @ Vector(p1)
    d = b_ - a
    x = d.normalized()
    z = x.cross(Vector(up))
    if z.length < 1e-4:
        z = x.cross(Vector((0, 0, 1)))
    z.normalize()
    y = z.cross(x)
    c = (a + b_) / 2
    xl, yh, zw = x * d.length, y * h, z * w
    Mw = Matrix(((xl.x, yh.x, zw.x, c.x), (xl.y, yh.y, zw.y, c.y), (xl.z, yh.z, zw.z, c.z), (0, 0, 0, 1)))
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=C4 @ Mw @ C4I)
    _finish(g, bm, mat, bev, seg, 30, [])


def cyl(g, mat, a, b_, r, F=I4, seg=12, r2=None, bev=0.0, bseg=1, caps=True, drop_a=False,
        drop_b=False, flip=False):
    A, B = W(*(F @ Vector(a))), W(*(F @ Vector(b_)))
    d = B - A
    q = Vector((0, 0, 1)).rotation_difference(d.normalized())
    Mb = Matrix.Translation((A + B) / 2) @ q.to_matrix().to_4x4()
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=caps, cap_tris=False, segments=seg, radius1=r,
                          radius2=r if r2 is None else r2, depth=d.length, matrix=Mb)
    if flip:
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
    n = d.normalized()
    drop = ([-n] if drop_a else []) + ([n] if drop_b else [])
    _finish(g, bm, mat, bev, bseg, 55, drop)


def sphere(g, mat, c, r, F=I4, u=12, v=8, scale=(1, 1, 1)):
    Mw = F @ Tw(*c) @ Sw(*scale)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=u, v_segments=v, radius=r, matrix=C4 @ Mw @ C4I)
    _finish(g, bm, mat, 0, 1, 90, [])


def bolts(g, p0, p1, n, axis, F=I4, r=0.024, h=0.022, mat="steel"):
    p0, p1, ax = Vector(p0), Vector(p1), Vector(axis)
    for i in range(n):
        p = p0.lerp(p1, (i + 0.5) / n)
        cyl(g, mat, p - ax * 0.005, p + ax * h, r, F=F, seg=6, drop_a=True)


def frame(x, z, yaw):
    return Tw(x, 0, z) @ Ry(yaw)


# ------------------------------------------------------------------ floor
def build_floor():
    box(FLOOR, "floor", (0, -0.1, 0.0), (24.5, 0.2, 16.5), bev=0, drop=[(0, -1, 0), (1, 0, 0), (-1, 0, 0),
                                                                           (0, 0, 1), (0, 0, -1)])
    # trench drains with steel frames, either side of the door lane
    for x0, x1 in ((-11.0, -2.2), (2.2, 9.6)):
        cx, w = (x0 + x1) / 2, x1 - x0
        box(FLOOR, "grate", (cx, 0.006, 4.4), (w, 0.012, 0.32), bev=0.004, seg=1, drop=[(0, -1, 0)])
        for dz in (-0.18, 0.18):
            box(FLOOR, "steel", (cx, 0.01, 4.4 + dz), (w, 0.02, 0.05), bev=0.006, seg=1, drop=[(0, -1, 0)])
    # door threshold tread plate + retracted blast door top edge in its floor slot
    box(FLOOR, "plate", (0, 0.012, 7.45), (2.2, 0.024, 1.3), bev=0.008, seg=1, drop=[(0, -1, 0)])
    box(FLOOR, "hazard", (0, 0.02, 8.2), (2.25, 0.04, 0.32), bev=0.012, seg=1, drop=[(0, -1, 0)])
    for x in (-1.0, -0.5, 0.0, 0.5, 1.0):
        box(FLOOR, "steel", (x, 0.035, 8.2), (0.08, 0.02, 0.26), bev=0.006, seg=1, drop=[(0, -1, 0)])
    # anchor plates for old rail cranes (flush steel strips)
    for z in (5.2, 6.6):
        for x0, x1 in ((-12.0, -1.6), (1.6, 10.3)):
            box(FLOOR, "steel", ((x0 + x1) / 2, 0.008, z), (x1 - x0, 0.016, 0.09), bev=0.005, seg=1,
                drop=[(0, -1, 0)])


# ------------------------------------------------------------------ walls
def pilaster(F, u):
    box(WALLS, "steel", (u, 3.15, 0.25), (0.72, 6.3, 0.5), F, bev=0.07, seg=3, drop=[(0, 0, -1), (0, -1, 0)])
    box(WALLS, "paint", (u, 3.2, 0.52), (0.5, 5.3, 0.06), F, bev=0.02, drop=[(0, 0, -1)])
    box(WALLS, "hazard", (u, 0.28, 0.32), (0.92, 0.56, 0.64), F, bev=0.05, seg=2, drop=[(0, -1, 0), (0, 0, -1)])
    box(WALLS, "steel", (u, 6.2, 0.38), (0.96, 0.42, 0.76), F, bev=0.06, seg=2, drop=[(0, 0, -1)])
    for du in (-0.17, 0.17):
        bolts(WALLS, (u + du, 0.75, 0.55), (u + du, 5.7, 0.55), 13, (0, 0, 1), F)


def panel_bay(F, u0, u1, k):
    w, cu = u1 - u0, (u0 + u1) / 2
    box(WALLS, "steel", (cu, 0.26, 0.1), (w, 0.52, 0.2), F, bev=0.03, drop=[(0, 0, -1), (0, -1, 0)])
    box(WALLS, "paint", (cu, 1.36, 0.07), (w - 0.06, 1.62, 0.14), F, bev=0.035, drop=[(0, 0, -1)])
    box(WALLS, "paint", (cu, 1.36, 0.16), (w - 0.5, 1.1, 0.06), F, bev=0.02, drop=[(0, 0, -1)])
    box(WALLS, "steel", (cu, 2.3, 0.11), (w, 0.16, 0.22), F, bev=0.03, drop=[(0, 0, -1)])
    box(WALLS, "paint", (cu, 3.48, 0.06), (w - 0.06, 2.12, 0.12), F, bev=0.035, drop=[(0, 0, -1)])
    box(WALLS, "steel", (cu, 4.64, 0.09), (w, 0.18, 0.18), F, bev=0.03, drop=[(0, 0, -1)])
    n = max(3, int(w / 0.32))
    for y, z in ((0.62, 0.145), (2.1, 0.145), (2.54, 0.125), (4.42, 0.125)):
        bolts(WALLS, (u0 + 0.12, y, z), (u1 - 0.12, y, z), n, (0, 0, 1), F)
    if k % 3 == 1:  # louvred vent
        box(WALLS, "steel", (cu, 3.55, 0.15), (1.3, 0.86, 0.08), F, bev=0.025, drop=[(0, 0, -1)])
        box(WALLS, "rubber", (cu, 3.55, 0.16), (1.12, 0.7, 0.06), F, bev=0, drop=[(0, 0, -1)])
        for j in range(6):
            box(WALLS, "steel", (cu, 3.27 + j * 0.112, 0.2), (1.12, 0.07, 0.025), F, tilt=Rx(R(-35)), bev=0)
    elif k % 3 == 2:  # junction box with conduit up to the tray
        box(WALLS, "plate", (cu - 0.3, 3.3, 0.24), (0.62, 0.84, 0.22), F, bev=0.03, drop=[(0, 0, -1)])
        box(WALLS, "steel", (cu - 0.3, 3.3, 0.36), (0.5, 0.7, 0.03), F, bev=0.01)
        box(WALLS, "yellow", (cu - 0.3, 3.55, 0.38), (0.22, 0.12, 0.01), F, bev=0)
        for du in (-0.15, 0.0, 0.15):
            cyl(WALLS, "steel", (cu - 0.3 + du, 3.72, 0.22), (cu - 0.3 + du, 4.5, 0.22), 0.025, F, seg=8)
    else:  # stencil ID plate
        box(WALLS, "hazard", (cu, 3.9, 0.13), (0.7, 0.3, 0.02), F, bev=0.006, seg=1)


def bulkhead(F, L, skip=None):
    box(WALLS, "wall", (L / 2, 3.75, -0.25), (L + 0.5, 7.5, 0.5), F, bev=0, drop=[(0, 0, -1), (0, -1, 0)])
    n = max(1, round(L / 2.75))
    step = L / n
    for k in range(n + 1):
        u = k * step
        if skip and skip[0] < u < skip[1]:
            continue
        pilaster(F, u)
    for k in range(n):
        u0, u1 = k * step + 0.36, (k + 1) * step - 0.36
        if skip:
            if u0 >= skip[0] and u1 <= skip[1]:
                continue
            if u1 > skip[0] > u0:
                u1 = skip[0]
            if u0 < skip[1] < u1:
                u0 = skip[1]
        if u1 - u0 > 0.4:
            panel_bay(F, u0, u1, k)


def build_walls():
    bulkhead(Tw(-12.25, 0, -8.25), 24.5, skip=(1.2, 23.3))                  # back (housing covers centre)
    bulkhead(Tw(-12.25, 0, 8.25) @ Ry(R(90)), 16.5)                          # left
    bulkhead(Tw(12.25, 0, -8.25) @ Ry(R(-90)), 16.5)                         # right
    # front parapet with doorway gap |x| < 1.1, blast-door frame
    for x0, x1 in ((-12.25, -1.75), (1.75, 12.25)):
        cx, w = (x0 + x1) / 2, x1 - x0
        box(WALLS, "steel", (cx, 0.65, 8.3), (w, 1.3, 0.6), bev=0.05, seg=2, drop=[(0, -1, 0)])
        box(WALLS, "hazard", (cx, 1.34, 8.3), (w + 0.04, 0.1, 0.68), bev=0.03, drop=[(0, -1, 0)])
        nseg = max(1, round(w / 2.6))
        for j in range(nseg):
            px = x0 + (j + 0.5) * w / nseg
            box(WALLS, "paint", (px, 0.7, 7.97), (w / nseg - 0.12, 0.95, 0.08), bev=0.025, drop=[(0, 0, 1)])
            bolts(WALLS, (px - w / nseg / 2 + 0.15, 1.08, 7.93), (px + w / nseg / 2 - 0.15, 1.08, 7.93),
                  max(3, int(w / nseg / 0.3)), (0, 0, -1))
    for sx in (-1, 1):
        box(WALLS, "steel", (sx * 1.42, 1.0, 8.3), (0.64, 2.0, 0.7), bev=0.08, seg=3, drop=[(0, -1, 0)])
        box(WALLS, "hazard", (sx * 1.105, 0.85, 8.3), (0.04, 1.6, 0.5), bev=0.01, seg=1)
        box(WALLS, "paint", (sx * 1.42, 1.0, 7.93), (0.5, 1.6, 0.06), bev=0.02)
        bolts(WALLS, (sx * 1.42 - 0.17, 0.3, 7.9), (sx * 1.42 - 0.17, 1.7, 7.9), 6, (0, 0, -1))
        bolts(WALLS, (sx * 1.42 + 0.17, 0.3, 7.9), (sx * 1.42 + 0.17, 1.7, 7.9), 6, (0, 0, -1))
        # door ram cylinders on the inner face
        cyl(WALLS, "steel", (sx * 1.85, 0.2, 7.9), (sx * 1.85, 1.75, 7.9), 0.09, seg=12, bev=0.015)
        cyl(WALLS, "plate", (sx * 1.85, 0.3, 7.9), (sx * 1.85, 1.2, 7.9), 0.055, seg=10)
    box(WALLS, "steel", (0, 1.84, 8.3), (3.5, 0.32, 0.7), bev=0.07, seg=3)
    box(WALLS, "hazard", (0, 1.66, 8.3), (2.2, 0.05, 0.5), bev=0.01, seg=1)


# ------------------------------------------------------------------ range wall housing
def build_rangewall():
    g = RANGE
    box(g, "rubber", (0, 3.15, -8.2), (19.5, 4.7, 0.06), bev=0, drop=[(0, 0, -1)])  # dark recess behind board
    box(g, "steel", (0, 5.9, -7.85), (21.9, 0.9, 0.8), bev=0.08, seg=3, drop=[(0, 0, -1)])    # top beam
    for j in range(5):
        x = -8.4 + j * 4.2
        box(g, "paint", (x, 5.92, -7.42), (4.0, 0.62, 0.07), bev=0.025, drop=[(0, 0, -1)])
        bolts(g, (x - 1.85, 6.17, -7.385), (x + 1.85, 6.17, -7.385), 12, (0, 0, 1))
        bolts(g, (x - 1.85, 5.67, -7.385), (x + 1.85, 5.67, -7.385), 12, (0, 0, 1))
    box(g, "hazard", (0, 6.31, -7.5), (21.9, 0.06, 0.7), bev=0.015, seg=1)
    box(g, "steel", (0, 0.45, -7.75), (21.9, 0.9, 1.0), bev=0.08, seg=3, drop=[(0, 0, -1), (0, -1, 0)])  # sill
    box(g, "hazard", (0, 0.88, -7.27), (21.9, 0.05, 0.1), bev=0.012, seg=1)
    for j in range(8):
        x = -8.75 + j * 2.5
        box(g, "plate", (x, 0.45, -7.24), (1.5, 0.42, 0.04), bev=0.012, seg=1, drop=[(0, 0, -1)])
        for s in range(5):
            box(g, "rubber", (x, 0.31 + s * 0.07, -7.215), (1.36, 0.03, 0.02), bev=0)
    for sx in (-1, 1):
        x = sx * 10.45
        box(g, "steel", (x, 3.18, -7.83), (1.0, 6.36, 0.84), bev=0.08, seg=3, drop=[(0, 0, -1), (0, -1, 0)])
        for j, y in enumerate((1.35, 3.2, 5.05)):
            box(g, "paint" if j != 1 else "plate", (x, y, -7.38), (0.76, 1.7, 0.08), bev=0.025, drop=[(0, 0, -1)])
            bolts(g, (x - 0.3, y - 0.75, -7.34), (x - 0.3, y + 0.75, -7.34), 6, (0, 0, 1))
            bolts(g, (x + 0.3, y - 0.75, -7.34), (x + 0.3, y + 0.75, -7.34), 6, (0, 0, 1))
        box(g, "hazard", (x, 0.28, -7.75), (1.12, 0.56, 1.06), bev=0.05, drop=[(0, -1, 0), (0, 0, -1)])
        # shutter guide channel at x = +-9.85 (U-channel, open toward the board)
        box(g, "steel", (sx * 9.85, 3.17, -8.0), (0.22, 4.56, 0.04), bev=0)
        for dx in (-0.095, 0.095):
            box(g, "steel", (sx * 9.85 + dx, 3.17, -7.87), (0.03, 4.56, 0.24), bev=0.008, seg=1)
        box(g, "amber", (sx * 9.985, 3.17, -7.43), (0.035, 4.6, 0.035), bev=0)
        for y in (2.2, 2.35, 2.5):
            box(g, "amber" if y != 2.35 else "red", (x - sx * 0.25, y, -7.33), (0.08, 0.05, 0.02), bev=0)
    # horizontal shutter tracks just outside the board rectangle (y 0.95..5.35)
    box(g, "steel", (0, 5.405, -7.8), (19.9, 0.1, 0.18), bev=0.012, seg=1)
    box(g, "steel", (0, 0.905, -7.8), (19.9, 0.07, 0.18), bev=0.012, seg=1)
    box(g, "amber", (0, 5.44, -7.46), (21.0, 0.035, 0.035), bev=0)
    box(g, "amber", (0, 0.93, -7.3), (21.0, 0.03, 0.03), bev=0)
    # cable looms over the header
    for j, (y, z) in enumerate(((6.5, -8.05), (6.62, -7.9), (6.5, -7.75))):
        cyl(g, "rubber", (-11.5, y, z), (11.5, y, z), 0.05 + 0.015 * j, seg=8, caps=False)


# ------------------------------------------------------------------ ceiling, girders, ducts, pipes, catwalk
SLITS = [-6.0, -2.8, 0.4, 3.6]   # roof vent slit centres (web z)
SLIT_W = 0.5
SLIT_X = [(-9.6, -1.4), (1.4, 9.6)]


def build_structure():
    g = STRUCT
    # roof deck with vent slits (daylight blades)
    edges = [-8.5]
    for z in SLITS:
        edges += [z - SLIT_W / 2, z + SLIT_W / 2]
    edges.append(8.6)
    for i in range(len(edges) - 1):
        z0, z1 = edges[i], edges[i + 1]
        if i % 2 == 0:
            box(g, "wall", (0, 7.4, (z0 + z1) / 2), (24.6, 0.16, z1 - z0), bev=0, drop=[(0, 1, 0)])
        else:  # slit band: deck only outside the openings
            xs = [-12.3] + [v for r in SLIT_X for v in r] + [12.3]
            for a, b_ in zip(xs[0::2], xs[1::2]):
                box(g, "wall", ((a + b_) / 2, 7.4, (z0 + z1) / 2), (b_ - a, 0.16, z1 - z0), bev=0,
                    drop=[(0, 1, 0)])
            for a, b_ in SLIT_X:  # slit frames
                for dz in (-SLIT_W / 2, SLIT_W / 2):
                    box(g, "steel", ((a + b_) / 2, 7.25, (z0 + z1) / 2 + dz), (b_ - a, 0.16, 0.06), bev=0.01, seg=1)
    for z in SLITS:  # bright overcast sky seen through the slits (also a cool skylight fill)
        for a, b_ in SLIT_X:
            box(g, "sky", ((a + b_) / 2, 7.7, z), (b_ - a + 0.4, 0.04, SLIT_W + 0.4), bev=0, drop=[(0, 1, 0)])
    # purlins crossing the slits (chop the blades)
    for k in range(21):
        x = -12 + k * 1.2
        box(g, "steel", (x, 7.23, 0.05), (0.08, 0.18, 16.6), bev=0.01, seg=1, drop=[(0, 1, 0)])
    # main girders along x
    for z in (-7.0, -4.4, -1.2, 2.0, 5.2, 7.95):
        box(g, "steel", (0, 6.8, z), (24.5, 0.74, 0.08), bev=0)
        for y in (6.43, 7.17):
            box(g, "steel", (0, y, z), (24.5, 0.06, 0.44), bev=0.012, seg=1)
        for k in range(17):
            x = -11.25 + k * 1.4
            for dz in (-0.11, 0.11):
                box(g, "steel", (x, 6.8, z + dz), (0.03, 0.68, 0.16), bev=0)
        for x in (-6.0, 6.0):  # bolted splice plates
            box(g, "paint", (x, 6.8, z), (0.5, 0.62, 0.14), bev=0.012, seg=1)
            bolts(g, (x - 0.18, 6.6, z + 0.07), (x + 0.18, 6.6, z + 0.07), 3, (0, 0, 1), r=0.02, h=0.02)
            bolts(g, (x - 0.18, 7.0, z + 0.07), (x + 0.18, 7.0, z + 0.07), 3, (0, 0, 1), r=0.02, h=0.02)
    box(g, "steel", (0, 6.95, 8.3), (24.6, 1.1, 0.6), bev=0.06, seg=2)   # front header (above camera view)
    # rectangular duct (right) and round duct (left) along z
    for k in range(11):
        z = -7.5 + k * 1.5
        box(g, "duct", (7.6, 6.08, z + 0.75), (1.0, 0.56, 1.5), bev=0.02, seg=1, drop=[(0, 0, 1), (0, 0, -1)])
        box(g, "duct", (7.6, 6.08, z), (1.08, 0.64, 0.06), bev=0.01, seg=1)
        cyl(g, "duct", (-7.8, 6.0, z), (-7.8, 6.0, z + 1.5), 0.38, seg=16, caps=False)
        cyl(g, "steel", (-7.8, 6.0, z - 0.03), (-7.8, 6.0, z + 0.03), 0.43, seg=16, bev=0.01)
        for x in (7.15, 8.05):
            box(g, "steel", (x, 6.4, z + 0.5), (0.04, 0.12, 0.05), bev=0)
        box(g, "steel", (-7.8, 6.41, z + 0.5), (0.05, 0.06, 0.05), bev=0)
    # pipe runs: back wall (over the housing), side walls
    for (y, z, r, mat) in ((6.62, -7.95, 0.12, "oxide"), (6.66, -7.55, 0.09, "steel"), (6.4, -7.25, 0.07, "yellow")):
        cyl(g, mat, (-12.2, y, z), (12.2, y, z), r, seg=12, caps=False)
        for x in range(-10, 11, 3):
            cyl(g, "steel", (x - 0.05, y, z), (x + 0.05, y, z), r + 0.04, seg=12, bev=0.01)
    for sx in (-1, 1):
        x0 = sx * 11.75
        for (y, r, mat) in ((5.05, 0.1, "oxide"), (5.38, 0.075, "steel")):
            cyl(g, mat, (x0, y, -8.2), (x0, y, 8.2), r, seg=12, caps=False)
            for z in range(-7, 8, 2):
                cyl(g, "steel", (x0, y, z - 0.05), (x0, y, z + 0.05), r + 0.035, seg=12, bev=0.01)
        for z in range(-6, 8, 3):
            box(g, "steel", (sx * 11.95, 5.2, z), (0.5, 0.06, 0.08), bev=0)
        # cable ladder tray
        tx = sx * 11.45
        for dx in (-0.24, 0.24):
            box(g, "steel", (tx + dx, 4.45, 0), (0.03, 0.1, 16.4), bev=0)
        for k in range(42):
            box(g, "steel", (tx, 4.41, -8.1 + k * 0.4), (0.48, 0.02, 0.04), bev=0)
        for j in range(4):
            cyl(g, "rubber", (tx - 0.15 + j * 0.1, 4.46, -8.2), (tx - 0.15 + j * 0.1, 4.46, 8.2), 0.03, seg=6, caps=False)
        # valve drops in the back corners
        cyl(g, "oxide", (x0, 5.05, -7.6), (x0, 0.4, -7.6), 0.1, seg=12)
        cyl(g, "steel", (x0, 1.5, -7.6), (x0, 1.62, -7.6), 0.16, seg=12, bev=0.015)
        cyl(g, "steel", (x0, 1.56, -7.6), (x0 - sx * 0.35, 1.56, -7.6), 0.03, seg=8)
        cyl(g, "oxide", (x0 - sx * 0.33, 1.56, -7.6), (x0 - sx * 0.37, 1.56, -7.6), 0.22, seg=16, bev=0.01)
        box(g, "plate", (x0, 0.2, -7.6), (0.5, 0.4, 0.5), bev=0.03)
    # catwalk on the right wall
    zc0, zc1 = -7.3, 1.3
    zm, zl = (zc0 + zc1) / 2, zc1 - zc0
    box(g, "grate", (11.2, 2.775, zm), (1.5, 0.05, zl), bev=0.01, seg=1)
    for x in (10.45, 11.95):
        box(g, "steel", (x, 2.69, zm), (0.08, 0.22, zl), bev=0.01, seg=1)
    box(g, "hazard", (10.42, 2.88, zm), (0.02, 0.12, zl), bev=0)
    for z in (-6.8, -4.6, -2.4, -0.2):
        box(g, "steel", (11.2, 2.6, z), (1.5, 0.12, 0.1), bev=0.01, seg=1)
        beam(g, "steel", (12.15, 1.6, z), (10.65, 2.55, z), 0.1, 0.12, bev=0.01)
        box(g, "plate", (12.1, 1.7, z), (0.1, 0.4, 0.3), bev=0.015, seg=1)
    for z in (-6.5, -3.5, -0.5):
        box(g, "steel", (10.55, 1.33, z), (0.18, 2.66, 0.18), bev=0.02, seg=1, drop=[(0, -1, 0)])
        box(g, "plate", (10.55, 0.02, z), (0.4, 0.04, 0.4), bev=0.01, seg=1, drop=[(0, -1, 0)])
    nposts = 7
    for k in range(nposts):
        z = zc0 + 0.1 + k * (zl - 0.2) / (nposts - 1)
        box(g, "steel", (10.48, 3.33, z), (0.05, 1.06, 0.05), bev=0.008, seg=1)
    for y in (3.86, 3.36):
        cyl(g, "yellow" if y > 3.5 else "steel", (10.48, y, zc0), (10.48, y, zc1), 0.025, seg=8)
    # stairs from the catwalk end down toward the front
    n, rise, run = 15, 2.8 / 15, 0.28
    zb = zc1 + n * run
    for x in (10.72, 11.88):
        beam(g, "steel", (x, 2.8, zc1), (x, 0.0, zb), 0.06, 0.3, bev=0.01)
    for i in range(n):
        box(g, "grate", (11.3, 2.8 - (i + 1) * rise + 0.02, zc1 + (i + 0.5) * run), (1.1, 0.04, 0.27), bev=0.006, seg=1)
        box(g, "yellow", (11.3, 2.8 - (i + 1) * rise + 0.03, zc1 + (i + 0.85) * run), (1.1, 0.02, 0.04), bev=0)
    beam(g, "yellow", (10.68, 3.86, zc1), (10.68, 1.06, zb), 0.05, 0.05)
    beam(g, "steel", (10.68, 3.36, zc1), (10.68, 0.56, zb), 0.035, 0.035)
    for t in (0.0, 0.5, 1.0):
        z, y = zc1 + t * (zb - zc1), 2.8 * (1 - t)
        box(g, "steel", (10.68, y + 0.53, z), (0.05, 1.06, 0.05), bev=0.008, seg=1)


# ------------------------------------------------------------------ props
def crate(x, z, w, h, d, y0=0.0, yaw=0.0, mat="crate", stencil=True):
    F = frame(x, z, yaw)
    g = PROPS
    cy = y0 + h / 2
    box(g, mat, (0, cy, 0), (w - 0.08, h - 0.08, d - 0.08), F, bev=0.02, seg=1,
        drop=[(0, -1, 0)] if y0 == 0 else [])
    for sx in (-1, 1):
        for sz in (-1, 1):
            box(g, "steel", (sx * (w / 2 - 0.06), cy, sz * (d / 2 - 0.06)), (0.13, h, 0.13), F, bev=0.025, seg=1)
    for yy in (y0 + 0.05, y0 + h - 0.05):
        for sz in (-1, 1):
            box(g, "steel", (0, yy, sz * (d / 2 - 0.05)), (w - 0.1, 0.1, 0.1), F, bev=0.015, seg=1)
        for sx in (-1, 1):
            box(g, "steel", (sx * (w / 2 - 0.05), yy, 0), (0.1, 0.1, d - 0.1), F, bev=0.015, seg=1)
    for sz in (-1, 1):  # side stiffener ribs
        for t in (-0.25, 0.25):
            box(g, mat, (t * w, cy, sz * (d / 2 - 0.03)), (0.07, h - 0.2, 0.04), F, bev=0.012, seg=1)
    if stencil:
        box(g, "hazard", (0, cy, d / 2 - 0.02), (min(0.6, w * 0.4), 0.22, 0.02), F, bev=0.005, seg=1)


def barrel(x, z, mat="oxide", y0=0.0):
    cyl(PROPS, mat, (x, y0, z), (x, y0 + 0.9, z), 0.29, seg=16, bev=0.02, drop_a=y0 == 0)
    for y in (0.3, 0.6):
        cyl(PROPS, "steel", (x, y0 + y - 0.02, z), (x, y0 + y + 0.02, z), 0.305, seg=16)
    cyl(PROPS, "steel", (x + 0.12, y0 + 0.9, z), (x + 0.12, y0 + 0.93, z), 0.04, seg=8)


def rack(x, z, yaw):
    F = frame(x, z, yaw)
    g = PROPS
    box(g, "plate", (0, 1.05, 0), (0.8, 2.1, 0.76), F, bev=0.03, seg=2, drop=[(0, -1, 0)])
    box(g, "steel", (0, 1.05, 0.39), (0.7, 1.9, 0.03), F, bev=0.012, seg=1)
    for j in range(9):
        box(g, "rubber", (0, 0.4 + j * 0.15, 0.41), (0.56, 0.05, 0.015), F, bev=0)
    for j in range(5):
        box(g, "amber" if j % 2 else "screen", (0.24, 1.75 - j * 0.07, 0.415), (0.04, 0.025, 0.01), F, bev=0)
    box(g, "steel", (0, 2.13, 0), (0.86, 0.06, 0.8), F, bev=0.015, seg=1)
    cyl(g, "rubber", (0.2, 2.15, -0.2), (0.2, 4.4, -0.2), 0.04, F, seg=6)


def cage_lamp(x, z):
    g = PROPS
    cyl(g, "steel", (x, 7.25, z), (x, 4.5, z), 0.016, seg=6, caps=False)
    box(g, "steel", (x, 4.53, z), (0.14, 0.1, 0.14), bev=0.01, seg=1)
    cyl(g, "steel", (x, 4.48, z), (x, 4.16, z), 0.11, r2=0.44, seg=16, caps=False)          # shade outer
    cyl(g, "plate", (x, 4.475, z), (x, 4.165, z), 0.1, r2=0.425, seg=16, caps=False, flip=True)  # inner
    cyl(g, "yellow", (x, 4.17, z), (x, 4.14, z), 0.45, seg=16, caps=False)
    for k in range(6):
        a = k * math.pi / 3
        beam(g, "steel", (x + 0.4 * math.cos(a), 4.16, z + 0.4 * math.sin(a)),
             (x + 0.13 * math.cos(a), 3.88, z + 0.13 * math.sin(a)), 0.012, 0.012)
    cyl(g, "steel", (x, 3.9, z), (x, 3.87, z), 0.14, seg=12, caps=False)
    sphere(g, "sodium", (x, BULB_Y, z), 0.085, u=12, v=8, scale=(1, 1.25, 1))
    cyl(g, "steel", (x, 4.13, z), (x, 4.48, z), 0.035, seg=8)


def beacon(x, y, z, mat="red"):
    g = PROPS
    cyl(g, "steel", (x, y, z), (x, y + 0.1, z), 0.11, seg=10, bev=0.01)
    cyl(g, mat, (x, y + 0.1, z), (x, y + 0.26, z), 0.085, seg=10, r2=0.06)
    for k in range(4):
        a = k * math.pi / 2 + 0.4
        beam(g, "steel", (x + 0.1 * math.cos(a), y + 0.1, z + 0.1 * math.sin(a)),
             (x + 0.07 * math.cos(a), y + 0.29, z + 0.07 * math.sin(a)), 0.012, 0.012)
    cyl(g, "steel", (x, y + 0.28, z), (x, y + 0.31, z), 0.07, seg=10)


WALL_LAMPS = [(-11.6, -5.2), (-11.6, -0.6), (-11.6, 4.0), (11.6, -5.8), (11.6, -1.5), (11.6, 4.6)]


def wall_lamp(x, z):
    """Caged sodium bulkhead fitting on the side wall at y 4.1 (spot light added in build_lights)."""
    g, sx = PROPS, (1 if x > 0 else -1)
    box(g, "steel", (x + sx * 0.32, 4.15, z), (0.08, 0.32, 0.26), bev=0.015, seg=1)
    beam(g, "steel", (x + sx * 0.3, 4.2, z), (x, 4.12, z), 0.06, 0.06)
    box(g, "steel", (x, 4.05, z), (0.3, 0.1, 0.24), bev=0.02, seg=1)
    box(g, "sodium", (x, 3.98, z), (0.2, 0.05, 0.14), bev=0)
    for dz in (-0.1, 0.0, 0.1):
        box(g, "steel", (x, 3.94, z + dz), (0.3, 0.015, 0.015), bev=0)


def build_props():
    for x, z in WALL_LAMPS:
        wall_lamp(x, z)
    # crate stacks: front-left, front-right, back corners, under the catwalk
    crate(-8.4, 6.6, 2.4, 1.2, 1.2, mat="crate")
    crate(-8.9, 6.6, 1.2, 1.1, 1.2, y0=1.2, yaw=R(6), mat="crate3")
    crate(-6.6, 6.9, 1.2, 1.0, 1.2, yaw=R(-12), mat="crate2")
    crate(-10.9, 2.8, 1.2, 1.0, 1.2, yaw=R(8), mat="crate")
    crate(-10.85, 2.8, 1.2, 1.0, 1.2, y0=1.0, yaw=R(14), mat="crate3")
    crate(-10.6, 4.6, 1.2, 1.2, 1.2, yaw=R(3), mat="crate2")
    crate(7.7, 6.7, 2.4, 1.2, 1.2, mat="crate3")
    crate(7.4, 6.7, 1.2, 1.1, 1.2, y0=1.2, yaw=R(-7), mat="crate")
    crate(9.6, 7.3, 1.2, 1.0, 1.2, yaw=R(10), mat="crate2")
    crate(-11.1, -7.3, 1.2, 1.2, 1.2, mat="crate")
    crate(-11.0, -7.3, 1.2, 1.0, 1.2, y0=1.2, yaw=R(9), mat="crate2")
    crate(11.2, -6.0, 1.1, 1.0, 1.1, yaw=R(-5), mat="crate2")
    crate(11.1, -4.4, 1.1, 1.0, 1.1, yaw=R(4), mat="crate3")
    for x, z, m in ((-6.4, 5.4, "oxide"), (-5.8, 5.75, "steel"), (-6.6, 4.8, "yellow"),
                    (8.2, 5.3, "oxide"), (8.8, 5.6, "oxide"), (11.3, -2.8, "steel"), (11.4, -2.15, "yellow")):
        barrel(x, z, m)
    # equipment racks along the left wall
    for k in range(7):
        rack(-11.55, -6.0 + k * 0.85, R(90))
    for x, z in LAMPS:
        cage_lamp(x, z)
    for sx in (-1, 1):
        beacon(sx * 1.42, 2.0, 8.3, "red")
        beacon(sx * 10.45, 6.36, -7.85, "amber")
    for z in (-4.0, 2.5):
        beacon(-11.95, 4.9, z, "amber")
        beacon(11.95, 4.9, z - 1.0, "amber")
    # floor cable covers from the dais toward each desk (stop 2 m short of the desk zone)
    for i in range(6):
        (cx, _, cz), _ = station(i)
        d = Vector((cx - TABLE[0], cz - TABLE[2]))
        L = d.length
        dn = d.normalized()
        a, b_ = 2.6, L - 2.2
        if b_ - a > 0.4:
            p0 = (TABLE[0] + dn.x * a, 0.025, TABLE[2] + dn.y * a)
            p1 = (TABLE[0] + dn.x * b_, 0.025, TABLE[2] + dn.y * b_)
            beam(PROPS, "hazard", p0, p1, 0.32, 0.05, bev=0.02, seg=2)


# ------------------------------------------------------------------ desks + operators
def operator(F):
    g = DESKS
    A, X = "armor", "accent"
    o = 0.85  # operator local z (desk frame); faces -z
    # chair
    box(g, "steel", (0, 0.03, o + 0.08), (0.62, 0.06, 0.1), F, yaw=R(45), bev=0.015, seg=1, drop=[(0, -1, 0)])
    box(g, "steel", (0, 0.03, o + 0.08), (0.62, 0.06, 0.1), F, yaw=R(-45), bev=0.015, seg=1, drop=[(0, -1, 0)])
    cyl(g, "steel", (0, 0.05, o + 0.08), (0, 0.42, o + 0.08), 0.055, F, seg=10)
    box(g, "rubber", (0, 0.46, o + 0.08), (0.58, 0.09, 0.54), F, bev=0.03)
    box(g, "steel", (0, 0.66, o + 0.34), (0.46, 0.26, 0.07), F, tilt=Rx(R(8)), bev=0.03)
    # legs
    for sx in (-1, 1):
        x = sx * 0.13
        box(g, A, (x, 0.6, o - 0.2), (0.19, 0.18, 0.5), F, bev=0.04)
        box(g, X, (x, 0.61, o - 0.46), (0.21, 0.2, 0.13), F, bev=0.05, seg=2)
        box(g, A, (x, 0.32, o - 0.48), (0.17, 0.5, 0.19), F, bev=0.04)
        box(g, "steel", (x, 0.08, o - 0.55), (0.21, 0.15, 0.34), F, bev=0.04, drop=[(0, -1, 0)])
    # torso, chest plate, backpack (faces the table)
    box(g, A, (0, 0.62, o + 0.06), (0.46, 0.22, 0.36), F, bev=0.05)
    box(g, "steel", (0, 0.83, o + 0.08), (0.4, 0.22, 0.3), F, bev=0.04)
    box(g, A, (0, 1.13, o + 0.08), (0.62, 0.46, 0.42), F, tilt=Rx(R(-10)), bev=0.07, seg=3)
    box(g, X, (0, 1.16, o - 0.14), (0.48, 0.3, 0.07), F, tilt=Rx(R(-10)), bev=0.03)
    box(g, "steel", (0, 1.12, o + 0.36), (0.5, 0.52, 0.2), F, bev=0.05, seg=2)
    for j in range(4):
        box(g, "rubber", (-0.12 + j * 0.08, 1.05, o + 0.465), (0.04, 0.3, 0.02), F, bev=0)
    box(g, "visor", (0, 1.32, o + 0.465), (0.3, 0.03, 0.02), F, bev=0)
    for sx in (-1, 1):
        cyl(g, "steel", (sx * 0.17, 1.2, o + 0.42), (sx * 0.17, 1.5, o + 0.42), 0.045, F, seg=8, bev=0.01)
    # shoulders + arms reaching to the desk
    for sx in (-1, 1):
        box(g, X, (sx * 0.42, 1.34, o + 0.07), (0.32, 0.24, 0.42), F, bev=0.08, seg=3)
        box(g, A, (sx * 0.47, 1.25, o + 0.07), (0.3, 0.08, 0.44), F, bev=0.03)
        box(g, A, (sx * 0.4, 1.08, o + 0.05), (0.16, 0.34, 0.16), F, bev=0.04)
        beam(g, A, (sx * 0.39, 0.95, o + 0.02), (sx * 0.3, 0.93, o - 0.38), 0.15, 0.15, F, bev=0.04, seg=2)
        box(g, "steel", (sx * 0.29, 0.925, o - 0.44), (0.17, 0.13, 0.17), F, bev=0.04)
    # helmet
    cyl(g, "steel", (0, 1.34, o + 0.07), (0, 1.46, o + 0.07), 0.12, F, seg=10, bev=0.02)
    box(g, A, (0, 1.6, o + 0.06), (0.31, 0.33, 0.35), F, bev=0.09, seg=3)
    box(g, X, (0, 1.79, o + 0.08), (0.07, 0.07, 0.32), F, bev=0.025)
    box(g, "steel", (0, 1.47, o - 0.08), (0.27, 0.11, 0.12), F, bev=0.04)
    box(g, "visor", (0, 1.6, o - 0.115), (0.23, 0.035, 0.02), F, bev=0)


def desk(i):
    (cx, _, cz), yaw = station(i)
    F = frame(cx, cz, yaw)
    g = DESKS
    box(g, "plate", (0, 0.015, 0.45), (2.8, 0.03, 2.3), F, bev=0.01, seg=1, drop=[(0, -1, 0)])  # floor plate
    box(g, "hazard", (0, 0.016, 1.62), (2.8, 0.032, 0.08), F, bev=0.006, seg=1, drop=[(0, -1, 0)])
    box(g, "steel", (0, 0.815, 0), (2.4, 0.07, 1.0), F, bev=0.025)
    box(g, "hazard", (0, 0.81, 0.5), (2.42, 0.05, 0.05), F, bev=0.012, seg=1)
    for sx in (-1, 1):
        x = sx * 0.93
        box(g, "paint", (x, 0.39, 0), (0.5, 0.78, 0.94), F, bev=0.035, seg=2, drop=[(0, -1, 0)])
        box(g, "plate", (x, 0.43, 0.48), (0.42, 0.6, 0.04), F, bev=0.015, seg=1)
        for j in range(4):
            box(g, "rubber", (x, 0.24 + j * 0.06, 0.505), (0.32, 0.025, 0.02), F, bev=0)
        bolts(g, (x - 0.18, 0.7, 0.5), (x + 0.18, 0.7, 0.5), 4, (0, 0, 1), F, r=0.018, h=0.015)
        # job-board support posts (board plane itself is drawn by the web)
        box(g, "steel", (sx * 0.9, 2.12, -0.43), (0.07, 2.5, 0.07), F, bev=0.012, seg=1)
        box(g, "plate", (sx * 0.9, 0.9, -0.43), (0.16, 0.1, 0.16), F, bev=0.015, seg=1)
        box(g, "steel", (sx * 0.9, 3.39, -0.43), (0.1, 0.05, 0.1), F, bev=0.01, seg=1)
    box(g, "paint", (0, 0.48, -0.45), (1.4, 0.62, 0.05), F, bev=0.015, seg=1)
    box(g, "steel", (0, 0.95, -0.32), (2.0, 0.2, 0.28), F, bev=0.03)        # console riser
    for x in (-0.62, 0.0, 0.62):
        box(g, "screen", (x, 0.96, -0.177), (0.5, 0.12, 0.01), F, bev=0)
    box(g, "rubber", (0, 0.862, 0.12), (0.62, 0.025, 0.22), F, bev=0.008, seg=1)
    box(g, "plate", (1.05, 0.858, 0.35), (0.18, 0.016, 0.18), F, bev=0.005, seg=1)   # beacon socket
    cyl(g, "rubber", (-1.0, 0.4, -0.5), (-1.0, 0.02, -0.75), 0.04, F, seg=6)
    operator(F)


def build_command():
    g = COMMAND
    F = Tw(*TABLE)
    oct_ = R(22.5)
    cyl(g, "hazard", (0, 0, 0), (0, 0.06, 0), 2.48, F, seg=8, bev=0.02, drop_a=True)
    cyl(g, "plate", (0, 0, 0), (0, 0.14, 0), 2.34, F, seg=8, bev=0.03, drop_a=True)
    cyl(g, "steel", (0, 0.14, 0), (0, 0.36, 0), 1.18, F, seg=8, bev=0.04, bseg=2)
    cyl(g, "paint", (0, 0.36, 0), (0, 0.86, 0), 0.76, F, seg=8, bev=0.03)
    for k in range(8):
        a = k * R(45) + oct_
        Fk = F @ Ry(a)
        box(g, "steel", (0, 0.61, 0.98), (0.1, 0.5, 0.42), Fk, bev=0.02)
        bolts(g, (-0.5, 0.25, 0.92), (0.5, 0.25, 0.92), 4, (0, 0, 1), Fk, r=0.02)
    cyl(g, "steel", (0, 0.86, 0), (0, 0.97, 0), 1.6, F, seg=8, bev=0.035, bseg=2)
    for k in range(8):
        a = k * R(45) + oct_
        Fk = F @ Ry(a)
        ap = 1.6 * math.cos(oct_)
        box(g, "paint", (0, 0.93, ap - 0.05), (1.24, 0.13, 0.15), Fk, bev=0.04)
        bolts(g, (-0.5, 0.995, ap - 0.05), (0.5, 0.995, ap - 0.05), 4, (0, 1, 0), Fk, r=0.02, h=0.015)
        box(g, "amber", (0, 0.845, ap - 0.12), (1.0, 0.025, 0.025), Fk, bev=0)
        box(g, "yellow", (0, 0.07, 2.34 * math.cos(oct_) + 0.02), (0.6, 0.05, 0.03), Fk, bev=0)
    cyl(g, "glass", (0, 0.95, 0), (0, 0.995, 0), 1.36, F, seg=8)
    for k in range(4):
        a = k * R(90) + R(45)
        cyl(g, "steel", (1.12 * math.sin(a), 0.99, 1.12 * math.cos(a)), (1.12 * math.sin(a), 1.03, 1.12 * math.cos(a)),
            0.05, F, seg=8, bev=0.01)


# ------------------------------------------------------------------ lights + empties
def light(name, typ, pos, energy, color=(1, 1, 1), temp=None, rot=(0, 0, 0), **kw):
    ld = bpy.data.lights.new(name, typ)
    ld.energy = energy
    ld.color = color
    if temp:
        ld.use_temperature = True
        ld.temperature = temp
    for k, v in kw.items():
        setattr(ld, k, v)
    ob = bpy.data.objects.new(name, ld)
    ob.location = W(*pos)
    ob.rotation_euler = rot
    SC.collection.objects.link(ob)
    return ob


def build_lights():
    for i, (x, z) in enumerate(LAMPS):
        light(f"L_SODIUM_{i}", "SPOT", (x, 3.93, z), 1100.0, temp=2000, spot_size=R(100), spot_blend=0.6,
              shadow_soft_size=0.05)
        light(f"L_SODIUM_UP_{i}", "POINT", (x, 4.3, z), 25.0, temp=2000, shadow_soft_size=0.05)
    for i, (x, z) in enumerate(WALL_LAMPS):
        light(f"L_WALLLAMP_{i}", "SPOT", (x, 3.9, z), 360.0, temp=2100, spot_size=R(125), spot_blend=0.7,
              shadow_soft_size=0.06)
    sun = light("L_DAYLIGHT", "SUN", (0, 10, 0), 9.0, color=(0.42, 0.62, 1.0), angle=R(0.6))
    d = W(-0.25, -1.0, 0.35).normalized()  # travel direction (web), into the room toward the front
    sun.rotation_euler = Vector((0, 0, -1)).rotation_difference(d).to_euler()
    light("L_LEDWALL", "AREA", (0, 3.15, -7.9), 220.0, color=(1.0, 0.6, 0.3), rot=(R(-90), 0, 0),
          shape="RECTANGLE", size=19.0, size_y=4.4)
    for sx in (-1, 1):
        light(f"L_DOORWARN_{sx}", "POINT", (sx * 1.42, 2.4, 8.1), 25.0, color=(1, 0.08, 0.03), shadow_soft_size=0.1)
        light(f"L_HOUSINGWARN_{sx}", "POINT", (sx * 10.45, 6.55, -7.6), 30.0, color=(1, 0.45, 0.1), shadow_soft_size=0.1)
    w = SC.world or bpy.data.worlds.new("World")
    SC.world = w
    bg = w.node_tree.nodes.get("Background") or w.node_tree.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.04, 0.055, 0.08, 1)
    bg.inputs["Strength"].default_value = 1.0
    out = next((n for n in w.node_tree.nodes if n.type == "OUTPUT_WORLD"), None) or w.node_tree.nodes.new("ShaderNodeOutputWorld")
    w.node_tree.links.new(bg.outputs[0], out.inputs[0])


def build_empties():
    def empty(name, pos, yaw):
        e = bpy.data.objects.new(name, None)
        e.empty_display_type = "ARROWS"
        e.location = W(*pos)
        e.rotation_euler = (0, 0, yaw)
        SC.collection.objects.link(e)

    empty("STATION_COMMAND", TABLE, 0.0)
    for i, key in enumerate(STATION_KEYS):
        p, yaw = station(i)
        empty(f"STATION_{key}", p, yaw)
    empty("RANGEWALL", (0, 3.15, -7.95), 0.0)


# ------------------------------------------------------------------ mesh objects
def make_object(g):
    me = bpy.data.meshes.new(g.name + "_src")
    me.from_pydata(g.co, [], g.faces)
    me.polygons.foreach_set("material_index", g.fmat)
    for m in g.mats:
        me.materials.append(m)
    me.attributes.new("wear", "FLOAT", "FACE").data.foreach_set("value", g.fwear)
    me.validate(clean_customdata=False)
    me.shade_smooth()
    me.set_sharp_from_angle(angle=R(48))
    ob = bpy.data.objects.new(g.name, me)
    SC.collection.objects.link(ob)
    mod = ob.modifiers.new("wn", "WEIGHTED_NORMAL")
    mod.keep_sharp = True
    mod.mode = "FACE_AREA"
    mod.weight = 50
    dg = bpy.context.evaluated_depsgraph_get()
    me2 = bpy.data.meshes.new_from_object(ob.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    ob.modifiers.clear()
    ob.data = me2
    bpy.data.meshes.remove(me)
    me2.name = g.name
    return ob


def tri_count(ob):
    return sum(len(p.vertices) - 2 for p in ob.data.polygons)


def lightmap_uv(ob, res):
    me = ob.data
    while me.uv_layers:
        me.uv_layers.remove(me.uv_layers[0])
    me.uv_layers.new(name="UVMap")
    for o in VL.objects:
        o.select_set(False)
    ob.select_set(True)
    VL.objects.active = ob
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=R(60), island_margin=0.0, area_weight=0.0, correct_aspect=True,
                             scale_to_bounds=False)
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(rotate=True, margin_method="FRACTION", margin=4.0 / res, shape_method="AABB" if len(me.polygons) < 3000 else "CONVEX")
    bpy.ops.object.mode_set(mode="OBJECT")
    uv = [0.0] * (len(me.loops) * 2)
    me.uv_layers[0].data.foreach_get("uv", uv)
    area = 0.0
    for p in me.polygons:  # shoelace over each face's UV polygon
        idx = range(p.loop_start, p.loop_start + p.loop_total)
        pts = [(uv[2 * i], uv[2 * i + 1]) for i in idx]
        area += abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]))) / 2
    return area


# ------------------------------------------------------------------ render settings
def cycles_setup(samples):
    SC.render.engine = "CYCLES"
    cy = SC.cycles
    cy.device = "CPU"
    cy.samples = samples
    cy.max_bounces = 4
    cy.diffuse_bounces = 3
    cy.glossy_bounces = 0
    cy.transmission_bounces = 0
    cy.volume_bounces = 0
    cy.transparent_max_bounces = 2
    cy.caustics_reflective = False
    cy.caustics_refractive = False
    cy.sample_clamp_indirect = 6.0
    vs = SC.view_settings
    vs.view_transform = "AgX"
    vs.look = "AgX - Medium High Contrast"
    vs.exposure = 0.15


def camera(name, pos, target, fov_y=None, pano=False):
    cd = bpy.data.cameras.new(name)
    ob = bpy.data.objects.new(name, cd)
    SC.collection.objects.link(ob)
    ob.location = W(*pos)
    if pano:
        cd.type = "PANO"
        cd.panorama_type = "EQUIRECTANGULAR"
        ob.rotation_euler = (R(90), 0, R(-90))  # image centre = web +X, u=0.25 = web -Z (three.js equirect)
    else:
        cd.sensor_fit = "VERTICAL"
        cd.angle_y = R(fov_y)
        cd.clip_start = 0.05
        cd.clip_end = 100
        ob.rotation_euler = (W(*target) - ob.location).to_track_quat("-Z", "Y").to_euler()
    return ob


def render_still(cam, w, h, path, samples):
    SC.camera = cam
    SC.render.resolution_x, SC.render.resolution_y, SC.render.resolution_percentage = w, h, 100
    SC.cycles.samples = samples
    SC.render.image_settings.file_format = "JPEG"
    SC.render.image_settings.quality = 92
    SC.render.filepath = path
    bpy.ops.render.render(write_still=True)


# ------------------------------------------------------------------ bake pipeline
def combine_scene():
    """Compositor: OIDN(irradiance) x albedo + emission, then the scene view transform -> JPEG."""
    dn = bpy.data.scenes.new("COMBINE")
    dn.render.engine = "CYCLES"
    dn.cycles.samples = 1
    ng = bpy.data.node_groups.new("COMBINE", "CompositorNodeTree")
    ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    dn.compositing_node_group = ng
    src = {k: ng.nodes.new("CompositorNodeImage") for k in ("irr", "alb", "emi")}
    d = ng.nodes.new("CompositorNodeDenoise")
    ng.links.new(src["irr"].outputs["Image"], d.inputs["Image"])
    up = ng.nodes.new("CompositorNodeScale")  # irradiance is baked at IRR_SCALE res, then upscaled
    up.name = "UP"
    ng.links.new(d.outputs[0], up.inputs["Image"])

    def mix(blend, a, b):
        n = ng.nodes.new("ShaderNodeMix")
        n.data_type, n.blend_type = "RGBA", blend
        next(x for x in n.inputs if x.identifier == "Factor_Float").default_value = 1.0
        ng.links.new(a, next(x for x in n.inputs if x.identifier == "A_Color"))
        ng.links.new(b, next(x for x in n.inputs if x.identifier == "B_Color"))
        return next(x for x in n.outputs if x.identifier == "Result_Color")

    lit = mix("MULTIPLY", up.outputs[0], src["alb"].outputs["Image"])
    out = ng.nodes.new("NodeGroupOutput")
    ng.links.new(mix("ADD", lit, src["emi"].outputs["Image"]), out.inputs[0])
    dn.render.image_settings.file_format = "JPEG"
    dn.render.image_settings.quality = 90
    return dn, src


def set_rich(v):
    for m in bpy.data.materials:
        n = m.node_tree.nodes.get("RICH") if m.node_tree else None
        if n:
            n.outputs[0].default_value = v


def bake_all(objs, tmp):
    """Per object: albedo (rich shaders, few spp), emission, then irradiance with every surface on its
    cheap diffuse (fast, smooth, denoises cleanly); combined in the compositor."""
    dn, src = combine_scene()
    for attr in ("view_transform", "look", "exposure", "gamma"):
        setattr(dn.view_settings, attr, getattr(SC.view_settings, attr))
    bk = SC.render.bake
    bk.margin = 4
    bk.margin_type = "EXTEND"
    bk.use_clear = True
    stats = []
    for ob in objs:
        res = max(64, int(GROUPS[ob.name].res * RES))
        t = time.time()
        ires = max(32, int(res * IRR_SCALE))
        imgs = {k: bpy.data.images.new(f"{ob.name}_{k}", ires if k == "irr" else res,
                                       ires if k == "irr" else res, float_buffer=True) for k in src}
        up = dn.compositing_node_group.nodes["UP"]
        up.inputs["X"].default_value = up.inputs["Y"].default_value = res / ires
        times = {}
        for o in VL.objects:
            o.select_set(False)
        ob.select_set(True)
        VL.objects.active = ob

        def bake(key, typ, spp, direct=False, indirect=False, color=False):
            for m in ob.data.materials:
                n = m.node_tree.nodes["BAKE"]
                n.image = imgs[key]
                m.node_tree.nodes.active = n
            SC.cycles.samples = spp
            bk.use_pass_direct, bk.use_pass_indirect, bk.use_pass_color = direct, indirect, color
            t1 = time.time()
            bpy.ops.object.bake(type=typ)
            times[key] = time.time() - t1

        set_rich(1.0)
        bake("alb", "DIFFUSE", ALBEDO_SPP, color=True)
        if any(any(n.type == "EMISSION" for n in m.node_tree.nodes) for m in ob.data.materials):
            bake("emi", "EMIT", 2)  # else the new image stays black
        set_rich(0.0)
        bake("irr", "DIFFUSE", SAMPLES, direct=True, indirect=True)
        set_rich(1.0)
        path = os.path.join(tmp, f"{ob.name}.jpg")
        for k, n in src.items():
            n.image = imgs[k]
        dn.render.resolution_x = dn.render.resolution_y = res
        dn.render.resolution_percentage = 100
        dn.render.filepath = path
        bpy.ops.render.render(write_still=True, scene=dn.name)
        for im in imgs.values():
            bpy.data.images.remove(im)
        dt = time.time() - t
        stats.append((ob.name, res, dt))
        log(f"baked {ob.name} {res}px (irradiance {ires}px) in {dt:.0f}s: "
            + ", ".join(f"{k} {v:.0f}s" for k, v in times.items()))
    bpy.data.scenes.remove(dn)
    return stats


def unlit_material(ob, path):
    img = bpy.data.images.load(path)
    img.pack()
    img.name = ob.name + "_lightmap"
    m = bpy.data.materials.new("BAKED_" + ob.name)
    nt = m.node_tree
    nt.nodes.clear()
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    em = nt.nodes.new("ShaderNodeEmission")
    lp = nt.nodes.new("ShaderNodeLightPath")
    ms = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(tex.outputs["Color"], em.inputs["Color"])
    nt.links.new(lp.outputs["Is Camera Ray"], ms.inputs[0])
    nt.links.new(em.outputs[0], ms.inputs[1])
    nt.links.new(em.outputs[0], ms.inputs[2])  # glTF exporter reads this as KHR_materials_unlit
    nt.links.new(ms.outputs[0], out.inputs["Surface"])
    me = ob.data
    me.materials.clear()
    me.materials.append(m)
    me.polygons.foreach_set("material_index", [0] * len(me.polygons))
    if "wear" in me.attributes:
        me.attributes.remove(me.attributes["wear"])
    return img


# ------------------------------------------------------------------ main
def main():
    log(f"build geometry (bake res x{RES}, {SAMPLES} spp)")
    build_floor()
    build_walls()
    build_rangewall()
    build_structure()
    build_props()
    for i in range(6):
        desk(i)
    build_command()
    objs = [make_object(g) for g in GROUPS.values()]
    tris = {ob.name: tri_count(ob) for ob in objs}
    total = sum(tris.values())
    log("triangles: " + ", ".join(f"{k} {v:,}" for k, v in tris.items()) + f" | total {total:,}")
    assert total <= MAX_TRIS, f"triangle budget blown: {total:,} > {MAX_TRIS:,}"
    assert len(objs) <= MAX_TEX
    build_lights()
    build_empties()
    cycles_setup(SAMPLES)
    cam = camera("CAM_PREVIEW", (-2.4, 4.9, 12.6), (1.9, 2.4, -3.6), fov_y=50)
    if LOOKDEV:
        if os.environ.get("DEPOT_CAM"):  # "x,y,z,tx,ty,tz" web coords, look-dev close-ups only
            v = [float(t) for t in os.environ["DEPOT_CAM"].split(",")]
            cam = camera("CAM_LOOK", v[:3], v[3:], fov_y=40)
        SC.cycles.use_denoising = True
        render_still(cam, 960, 540, PREVIEW, SAMPLES)
        log(f"lookdev preview -> {PREVIEW}")
        return
    for ob in objs:
        t = time.time()
        cov = lightmap_uv(ob, GROUPS[ob.name].res)  # margins sized for full res even in test bakes
        log(f"lightmap UV {ob.name}: {cov:.0%} of the texture used ({time.time() - t:.1f}s)")
    tmp = tempfile.mkdtemp(prefix="depot_bake_")
    try:
        tb = time.time()
        stats = bake_all(objs, tmp)
        bake_time = time.time() - tb
        for ob in objs:
            unlit_material(ob, os.path.join(tmp, f"{ob.name}.jpg"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for o in VL.objects:
        o.select_set(o.type in {"MESH", "EMPTY"})
    os.makedirs(os.path.dirname(GLB), exist_ok=True)
    bpy.ops.export_scene.gltf(filepath=GLB, export_format="GLB", use_selection=True, export_apply=True,
                              export_texcoords=True, export_normals=True, export_materials="EXPORT",
                              export_image_format="AUTO", export_cameras=False, export_lights=False,
                              export_yup=True, export_extras=False)
    log("exported " + GLB)
    # preview + env: render the BAKED scene (exactly what the web shows), Standard view, no tonemap
    vs = SC.view_settings
    vs.view_transform, vs.look, vs.exposure = "Standard", "None", 0.0
    SC.cycles.use_denoising = False
    SC.cycles.max_bounces = 0
    render_still(cam, 1600, 900, PREVIEW, 16)
    env_cam = camera("CAM_ENV", (0, 2.2, 1.0), None, pano=True)
    render_still(env_cam, 2048, 1024, ENV, 16)
    log("rendered preview + env")
    verify(tris, stats, bake_time)


def verify(tris, stats, bake_time):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=GLB)
    print("\n==== DEPOT SUMMARY ====")
    for name, res, dt in stats:
        print(f"  {name:10s} tris {tris[name]:7,d}  lightmap {res}x{res} JPEG  bake {dt:5.0f}s")
    print(f"  total tris {sum(tris.values()):,} (budget {MAX_TRIS:,}), textures {len(stats)} (budget {MAX_TEX})")
    print(f"  bake time {bake_time / 60:.1f} min, total run {(time.time() - T0) / 60:.1f} min")
    mb = os.path.getsize(GLB) / 1e6
    print(f"  {GLB}: {mb:.2f} MB (budget {MAX_GLB_MB} MB)")
    for p in (ENV, PREVIEW):
        print(f"  {p}: {os.path.getsize(p) / 1e6:.2f} MB")
    print("  empties (web coords, yaw deg):")
    for ob in sorted(bpy.context.scene.objects, key=lambda o: o.name):
        if ob.type == "EMPTY" and (ob.name.startswith("STATION_") or ob.name == "RANGEWALL"):
            x, y, z = ob.matrix_world.translation
            yaw = math.degrees(ob.matrix_world.to_euler().z)
            print(f"    {ob.name:16s} ({x:6.2f}, {z:5.2f}, {-y:6.2f})  yaw {yaw:7.1f}")
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    with open(GLB, "rb") as f:
        head = f.read(20)
        js = json.loads(f.read(struct.unpack("<I", head[12:16])[0]))
    unlit = sum("KHR_materials_unlit" in m.get("extensions", {}) for m in js["materials"])
    print(f"  re-imported meshes: {len(meshes)}, tris {sum(sum(len(p.vertices) - 2 for p in o.data.polygons) for o in meshes):,}"
          f", unlit materials {unlit}/{len(js['materials'])}, images {len(js.get('images', []))} "
          f"({', '.join(sorted({i.get('mimeType', '?') for i in js.get('images', [])}))})")
    assert mb <= MAX_GLB_MB


main()
