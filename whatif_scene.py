#!/usr/bin/env python3
"""3D scene kit for the "whatif" format: renders one still per scene with Blender (pip `bpy`, Cycles on CPU).

Usage: python3 whatif_scene.py scenes.json OUTDIR
scenes.json = [scene, scene, ...]; writes OUTDIR/s00.png, s01.png ... (RGBA, transparent where nothing was drawn;
whatif.py paints the background `env` behind it and adds bloom).

Frame coordinates (portrait 9:16): x -1 (left) .. 1 (right), y -1 (bottom) .. 1 (top), at depth 0.
`size` = fraction of the frame WIDTH (diameter for round things, height for people/buildings).
`z` = depth: negative = closer to the camera (bigger), positive = further away.

scene = {"objects": [obj, ...], "light": "left" | "right" | "top" | "front" | "back" (default left),
         "light_color": "#ffffff", "cam_tilt": 0 (degrees, positive looks down)}
objects (all take x, y, size, z, rot [deg x,y,z] where it makes sense):
  planet    kind: earth | moon | mars | sun | jupiter | ice | lava | rocky | venus | neptune, "cracked": true, "clouds": false
  blackhole tilt (deg, default 75), "disk": "#ffb347"
  asteroid  "fire": true (glowing entry trail), "dir": deg of travel (default 225 = towards bottom-left)
  person    pose: stand | wave | scared | float | point | sit | run, color "#3a7bd5" (shirt), pants "#2b2f3a",
            skin "#f1c27d", "face": "front" | "left" | "right"
  crowd     n people in a row (uses person), spread
  city      n buildings (default 9), night true/false, width (fraction of frame)
  ground    color "#4a7a3a" (grass) or kind: grass | sand | rock | snow | mars | moon (fills the lower part of the frame at y)
  ocean     y (water line), color "#1d5f8a"
  text      text "100°C", color "#ffffff", glow 0..5 (big extruded 3D text)
  explosion color "#ff8a2a"
  ring      color, tilt (orbit/shockwave ring)
  tree      (low-poly tree)
  cube | sphere | cylinder | cone   color, metal 0..1, rough 0..1, glass true, glow 0..10
  rocket    (stylized rocket, "flame": true)
  sun_lamp is automatic; "glow" on any object makes it emissive.
"""
import json, math, os, random, sys
import bpy

CAM_D = 10.0
HALF_W = CAM_D * 18 / 50           # 36 mm sensor, 50 mm lens -> half frame width at depth 0
HALF_H = HALF_W * 16 / 9
RES = (int(os.environ.get("WHATIF_W", 1296)), int(os.environ.get("WHATIF_H", 2304)))   # 1.2x 1080x1920 for camera moves
SAMPLES = int(os.environ.get("WHATIF_SAMPLES", 28))


def hexc(s, a=1.0):
    s = s.lstrip("#")
    c = [int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return (*[x ** 2.2 for x in c], a)   # sRGB -> linear


def wpos(o):
    """frame coords -> world location (camera at -y looking +y; x right, z up)."""
    z = o.get("z", 0.0)
    k = (CAM_D + z) / CAM_D
    return (o.get("x", 0.0) * HALF_W * k, z, o.get("y", 0.0) * HALF_H * k)


def wsize(o, default=0.3):
    return o.get("size", default) * HALF_W * 2 * (CAM_D + o.get("z", 0.0)) / CAM_D


# ------------------------------------------------------------------ materials
def nodes_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    return m, nt, nt.nodes["Principled BSDF"], nt.nodes["Material Output"]


def basic(name, color, rough=0.45, metal=0.0, glass=False, glow=0.0, coat=0.0):
    m, nt, b, _ = nodes_mat(name)
    c = hexc(color) if isinstance(color, str) else color
    b.inputs["Base Color"].default_value = c
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if coat:
        b.inputs["Coat Weight"].default_value = coat
    if glass:
        b.inputs["Transmission Weight"].default_value = 1.0
        b.inputs["Roughness"].default_value = 0.03
    if glow:
        b.inputs["Emission Color"].default_value = c
        b.inputs["Emission Strength"].default_value = glow
    return m


def ramp(nt, stops):
    r = nt.nodes.new("ShaderNodeValToRGB")
    els = r.color_ramp.elements
    while len(els) > 2:
        els.remove(els[-1])
    for i, (pos, col) in enumerate(stops):
        e = els[i] if i < 2 else els.new(pos)
        e.position = pos
        e.color = hexc(col)
    return r


def noise(nt, scale=3.0, detail=8.0, rough=0.55, coord=None):
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = scale
    n.inputs["Detail"].default_value = min(detail, 4.0)
    n.inputs["Roughness"].default_value = rough
    if coord is not None:
        nt.links.new(coord, n.inputs["Vector"])
    return n


def bump(nt, height_out, strength=0.4, dist=0.05):
    b = nt.nodes.new("ShaderNodeBump")
    b.inputs["Strength"].default_value = strength
    b.inputs["Distance"].default_value = dist
    nt.links.new(height_out, b.inputs["Height"])
    return b


PLANETS = {
    "earth": None,
    "moon": [(0.0, "#4a4a4c"), (0.45, "#8d8b88"), (0.7, "#b9b6b0"), (1.0, "#d8d4cc")],
    "mars": [(0.0, "#5e2412"), (0.45, "#a4472a"), (0.7, "#c8693e"), (1.0, "#e0a070")],
    "rocky": [(0.0, "#3b3530"), (0.5, "#6f655b"), (1.0, "#a2968a")],
    "ice": [(0.0, "#7fa9c9"), (0.5, "#cfe6f5"), (1.0, "#ffffff")],
    "venus": [(0.0, "#a0702a"), (0.5, "#d9ab5c"), (1.0, "#f3dca0")],
    "neptune": [(0.0, "#1b3d9c"), (0.5, "#2f68d8"), (1.0, "#7fb2ff")],
}


def planet_mat(kind, cracked=False):
    m, nt, b, out = nodes_mat("planet_" + kind)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    L = nt.links
    if kind == "earth":
        n = noise(nt, 1.3, 5, 0.5, tc.outputs["Object"])
        r = ramp(nt, [(0.0, "#08214d"), (0.52, "#1660a8"), (0.55, "#d8c08a"), (0.57, "#4c8f3a"), (0.66, "#2f6a2a"),
                      (0.75, "#8a7550")])
        L.new(n.outputs["Fac"], r.inputs["Fac"])
        L.new(r.outputs["Color"], b.inputs["Base Color"])
        # oceans shiny, land rough
        lr = nt.nodes.new("ShaderNodeMapRange")
        lr.inputs["From Min"].default_value = 0.53; lr.inputs["From Max"].default_value = 0.56
        lr.inputs["To Min"].default_value = 0.18; lr.inputs["To Max"].default_value = 0.8
        L.new(n.outputs["Fac"], lr.inputs["Value"]); L.new(lr.outputs["Result"], b.inputs["Roughness"])
        # clouds mixed into the surface colour
        cn = noise(nt, 3.4, 4, 0.6, tc.outputs["Object"])
        cr = ramp(nt, [(0.52, "#000000"), (0.66, "#ffffff")])
        L.new(cn.outputs["Fac"], cr.inputs["Fac"])
        mx = nt.nodes.new("ShaderNodeMix"); mx.data_type = "RGBA"
        L.new(cr.outputs["Color"], mx.inputs["Factor"]); L.new(r.outputs["Color"], mx.inputs["A"])
        mx.inputs["B"].default_value = (0.95, 0.96, 1.0, 1)
        L.new(mx.outputs["Result"], b.inputs["Base Color"])
        add_rim(nt, b, out, "#4f9dff", 4.0, 2.5)
    elif kind == "sun":
        n = noise(nt, 6, 10, 0.6, tc.outputs["Object"])
        r = ramp(nt, [(0.3, "#ff3a00"), (0.55, "#ff8a00"), (0.8, "#ffd060")])
        L.new(n.outputs["Fac"], r.inputs["Fac"])
        L.new(r.outputs["Color"], b.inputs["Emission Color"])
        L.new(r.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Emission Strength"].default_value = 2.2
    elif kind == "jupiter":
        w = nt.nodes.new("ShaderNodeTexWave")
        w.wave_type = "BANDS"; w.bands_direction = "Z"
        w.inputs["Scale"].default_value = 2.5; w.inputs["Distortion"].default_value = 6; w.inputs["Detail"].default_value = 6
        L.new(tc.outputs["Object"], w.inputs["Vector"])
        r = ramp(nt, [(0.0, "#7a4a2a"), (0.35, "#c79a6a"), (0.6, "#efe0c4"), (0.85, "#b86a3a")])
        L.new(w.outputs["Fac"], r.inputs["Fac"]); L.new(r.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Roughness"].default_value = 0.6
    elif kind == "lava":
        v = nt.nodes.new("ShaderNodeTexVoronoi"); v.feature = "DISTANCE_TO_EDGE"
        v.inputs["Scale"].default_value = 5
        L.new(tc.outputs["Object"], v.inputs["Vector"])
        r = ramp(nt, [(0.0, "#ffd04a"), (0.04, "#ff4a00"), (0.08, "#1a1210"), (1.0, "#2a2220")])
        L.new(v.outputs["Distance"], r.inputs["Fac"])
        L.new(r.outputs["Color"], b.inputs["Base Color"])
        e = ramp(nt, [(0.0, "#ff7a1a"), (0.06, "#000000")])
        L.new(v.outputs["Distance"], e.inputs["Fac"]); L.new(e.outputs["Color"], b.inputs["Emission Color"])
        b.inputs["Emission Strength"].default_value = 6.0
        b.inputs["Roughness"].default_value = 0.8
    else:
        n = noise(nt, 4.5, 14, 0.62, tc.outputs["Object"])
        r = ramp(nt, PLANETS.get(kind) or PLANETS["rocky"])
        L.new(n.outputs["Fac"], r.inputs["Fac"]); L.new(r.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Roughness"].default_value = 0.85
        hgt = n.outputs["Fac"]
        if kind in ("moon", "rocky", "mars"):
            v = nt.nodes.new("ShaderNodeTexVoronoi"); v.inputs["Scale"].default_value = 7
            L.new(tc.outputs["Object"], v.inputs["Vector"])
            mx = nt.nodes.new("ShaderNodeMath"); mx.operation = "ADD"
            L.new(n.outputs["Fac"], mx.inputs[0]); L.new(v.outputs["Distance"], mx.inputs[1]); hgt = mx.outputs[0]
        if kind in ("moon", "rocky", "mars"):
            L.new(bump(nt, hgt, 0.6).outputs["Normal"], b.inputs["Normal"])
        rim = {"venus": "#ffd58a", "neptune": "#6f9bff", "ice": "#bfe4ff", "mars": "#ff9a6a"}.get(kind)
        if rim:
            add_rim(nt, b, out, rim, 2.0, 3.0)
    if cracked:
        v = nt.nodes.new("ShaderNodeTexVoronoi"); v.feature = "DISTANCE_TO_EDGE"
        v.inputs["Scale"].default_value = 3.5
        L.new(tc.outputs["Object"], v.inputs["Vector"])
        e = ramp(nt, [(0.0, "#ffb020"), (0.035, "#000000")])
        L.new(v.outputs["Distance"], e.inputs["Fac"]); L.new(e.outputs["Color"], b.inputs["Emission Color"])
        b.inputs["Emission Strength"].default_value = 10.0
    return m


def add_rim(nt, b, out, color, strength=3.0, power=3.0):
    """Atmosphere glow on the planet surface itself (no transparent shell: much faster in Cycles)."""
    lw = nt.nodes.new("ShaderNodeLayerWeight"); lw.inputs["Blend"].default_value = 0.5
    pw = nt.nodes.new("ShaderNodeMath"); pw.operation = "POWER"; pw.inputs[1].default_value = power
    nt.links.new(lw.outputs["Facing"], pw.inputs[0])
    st = nt.nodes.new("ShaderNodeMath"); st.operation = "MULTIPLY"; st.inputs[1].default_value = strength
    nt.links.new(pw.outputs[0], st.inputs[0])
    em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Color"].default_value = hexc(color)
    nt.links.new(st.outputs[0], em.inputs["Strength"])
    add = nt.nodes.new("ShaderNodeAddShader")
    nt.links.new(b.outputs[0], add.inputs[0]); nt.links.new(em.outputs[0], add.inputs[1])
    nt.links.new(add.outputs[0], out.inputs["Surface"])


def atmo_mat(color="#6fb6ff", strength=2.5):
    m, nt, b, out = nodes_mat("atmo")
    nt.nodes.remove(b)
    lw = nt.nodes.new("ShaderNodeLayerWeight"); lw.inputs["Blend"].default_value = 0.35
    em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Color"].default_value = hexc(color)
    em.inputs["Strength"].default_value = strength
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    pw = nt.nodes.new("ShaderNodeMath"); pw.operation = "POWER"; pw.inputs[1].default_value = 2.2
    nt.links.new(lw.outputs["Facing"], pw.inputs[0])
    nt.links.new(pw.outputs[0], mix.inputs["Fac"])
    nt.links.new(tr.outputs[0], mix.inputs[1]); nt.links.new(em.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs["Surface"])
    m.blend_method = "BLEND" if hasattr(m, "blend_method") else None
    return m


def clouds_mat():
    m, nt, b, out = nodes_mat("clouds")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n = noise(nt, 3.2, 10, 0.6, tc.outputs["Object"])
    r = ramp(nt, [(0.5, "#000000"), (0.68, "#ffffff")])
    nt.links.new(n.outputs["Fac"], r.inputs["Fac"])
    b.inputs["Base Color"].default_value = (1, 1, 1, 1)
    b.inputs["Roughness"].default_value = 0.9
    nt.links.new(r.outputs["Color"], b.inputs["Alpha"])
    return m


# ------------------------------------------------------------------ objects
def link(ob, mat):
    if mat:
        ob.data.materials.append(mat)
    return ob


def sphere(loc, r, mat=None, seg=96):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=seg, ring_count=seg // 2)
    ob = bpy.context.object
    bpy.ops.object.shade_smooth()
    return link(ob, mat)


def add_planet(o):
    loc, r = wpos(o), wsize(o, 0.5) / 2
    kind = o.get("kind", "earth")
    p = sphere(loc, r, planet_mat(kind, o.get("cracked")))
    p.rotation_euler = [math.radians(a) for a in o.get("rot", [15, 0, random.uniform(0, 360)])]
    if o.get("rings") or kind == "saturn":
        ring_obj(loc, r * 2.1, r * 0.5, o.get("ring_color", "#d8c49a"), o.get("tilt", 70))


def ring_obj(loc, R, w, color, tilt, glow=0.0):
    bpy.ops.mesh.primitive_torus_add(major_radius=R, minor_radius=max(0.02, w / 2), location=loc)
    t = bpy.context.object
    t.scale = (1, 1, 0.04 if w > 0.1 else 1)
    t.rotation_euler = (math.radians(tilt), 0, 0)
    bpy.ops.object.shade_smooth()
    return link(t, basic("ring", color, 0.5, glow=glow))


def add_blackhole(o):
    loc, r = wpos(o), wsize(o, 0.6) / 2
    sphere(loc, r * 0.32, basic("hole", (0, 0, 0, 1), 1.0), seg=64)
    # accretion disk: flattened torus with radial emission gradient
    m, nt, b, out = nodes_mat("disk")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    ln = nt.nodes.new("ShaderNodeVectorMath"); ln.operation = "LENGTH"
    nt.links.new(tc.outputs["Object"], ln.inputs[0])
    dv = nt.nodes.new("ShaderNodeMath"); dv.operation = "DIVIDE"; dv.inputs[1].default_value = r
    nt.links.new(ln.outputs["Value"], dv.inputs[0])          # 0 at centre .. 1 at the rim
    n = noise(nt, 14, 6, 0.6, tc.outputs["Object"])
    mx = nt.nodes.new("ShaderNodeMath"); mx.operation = "MULTIPLY_ADD"
    nt.links.new(n.outputs["Fac"], mx.inputs[0]); mx.inputs[1].default_value = 0.25
    nt.links.new(dv.outputs[0], mx.inputs[2])
    col = o.get("disk", "#ffb347")
    rr = ramp(nt, [(0.3, "#fff6dc"), (0.5, col), (0.85, "#7a2a05"), (1.1, "#000000")])
    nt.links.new(mx.outputs[0], rr.inputs["Fac"])
    nt.links.new(rr.outputs["Color"], b.inputs["Emission Color"])
    b.inputs["Base Color"].default_value = (0, 0, 0, 1)
    b.inputs["Emission Strength"].default_value = 3.5
    bpy.ops.mesh.primitive_torus_add(major_radius=r * 0.62, minor_radius=r * 0.36, location=loc,
                                     major_segments=128, minor_segments=24)
    d = bpy.context.object; d.scale = (1, 1, 0.03)
    d.rotation_euler = (math.radians(o.get("tilt", 14)), math.radians(o.get("roll", 6)), 0)
    bpy.ops.object.shade_smooth()
    link(d, m)
    # photon ring (thin bright halo seen face-on)
    # lensed light: the far side of the disk bent over and under the shadow, seen face-on
    bpy.ops.mesh.primitive_torus_add(major_radius=r * 0.42, minor_radius=r * 0.07, location=(loc[0], loc[1] + r * 0.05, loc[2]),
                                     major_segments=128, minor_segments=16)
    h = bpy.context.object; h.rotation_euler = (math.radians(90), 0, 0); h.scale = (1, 1, 0.25)
    link(h, m)
    bpy.ops.mesh.primitive_torus_add(major_radius=r * 0.335, minor_radius=r * 0.008, location=(loc[0], loc[1] - r * 0.02, loc[2]))
    h2 = bpy.context.object; h2.rotation_euler = (math.radians(90), 0, 0)
    link(h2, basic("photon", "#fff0d0", glow=6))


def add_asteroid(o):
    loc, r = wpos(o), wsize(o, 0.25) / 2
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=5, radius=r, location=loc)
    a = bpy.context.object
    tex = bpy.data.textures.new("ast", "CLOUDS"); tex.noise_scale = 0.6
    mod = a.modifiers.new("d", "DISPLACE"); mod.texture = tex; mod.strength = r * 0.35
    a.scale = (1.0, 0.85, 0.75)
    a.rotation_euler = (random.uniform(0, 6), random.uniform(0, 6), random.uniform(0, 6))
    bpy.ops.object.shade_smooth()
    m = planet_mat("rocky", False)
    link(a, m)
    if o.get("fire"):
        ang = math.radians(o.get("dir", 225))
        dx, dz = -math.cos(ang), -math.sin(ang)      # trail points opposite to travel
        for i in range(16):
            k = (i + 1) / 16
            col = "#ffd070" if i < 2 else ("#ff8a20" if i < 7 else "#d8400a")
            sphere((loc[0] + dx * r * (0.6 + 5.5 * k), loc[1] + r * 0.6, loc[2] + dz * r * (0.6 + 5.5 * k)),
                   r * (0.95 - 0.8 * k), basic(f"fire{i}", col, glow=4.5 * (1 - k * 0.6)), seg=32)


SKIN = "#f1c27d"


def _capsule(p0, p1, r):
    """cylinder + 2 end spheres between world points p0 and p1."""
    import mathutils
    a, b = mathutils.Vector(p0), mathutils.Vector(p1)
    d = b - a
    objs = []
    if d.length > 1e-4:
        bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=d.length, location=(a + b) / 2, vertices=24)
        c = bpy.context.object
        c.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
        objs.append(c)
    for q in (a, b):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=q, segments=24, ring_count=12)
        objs.append(bpy.context.object)
    return objs


def _ellipsoid(c, sx, sy, sz):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1, location=c, segments=32, ring_count=16)
    o = bpy.context.object; o.scale = (sx, sy, sz)
    return [o]


def _merge(objs, color, voxel, name, rough=0.55):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    bpy.ops.object.join()
    ob = bpy.context.object; ob.name = name
    m = ob.modifiers.new("r", "REMESH"); m.mode = "VOXEL"; m.voxel_size = voxel
    sm = ob.modifiers.new("s", "SMOOTH"); sm.iterations = 6; sm.factor = 0.8
    bpy.ops.object.shade_smooth()
    ob.data.materials.clear(); ob.data.materials.append(basic(name + "m", color, rough, coat=0.25))
    return ob


def add_person(o):
    """Clay-style figure: primitives merged with a voxel remesh, one object per colour (skin / shirt / pants / shoes)."""
    hgt = wsize(o, 0.4)
    u = hgt / 7.2                       # head units
    bx, by, bz = wpos(o)
    bz -= hgt / 2                       # feet
    pose = o.get("pose", "stand")
    # (left arm, right arm) angles from straight down, + = outwards; (left leg, right leg); lean
    A = {"stand": (10, 10, 4, 4, 0), "wave": (10, 150, 4, 4, 0), "scared": (145, 145, 12, 12, 0),
         "float": (75, 105, 28, 18, 20), "point": (10, 85, 4, 4, 0), "sit": (25, 25, 0, 0, 0),
         "run": (35, 35, 22, 8, 6), "shrug": (55, 55, 4, 4, 0)}.get(pose, (10, 10, 4, 4, 0))
    al, ar, ll, lr, lean = A
    lean_r = math.radians(lean)

    def P(x, z, y=0.0):   # local (x right, z up, y depth) -> world, with lean around the hips
        hz = u * 3.4
        dz = z - hz
        xx = x * math.cos(lean_r) - dz * math.sin(lean_r)
        zz = hz + x * math.sin(lean_r) + dz * math.cos(lean_r)
        return (bx + xx, by + y, bz + zz)

    skin_o, shirt_o, pants_o, shoe_o = [], [], [], []
    skin_o += _ellipsoid(P(0, u * 6.55), u * 0.78, u * 0.8, u * 0.92)            # head
    skin_o += _capsule(P(0, u * 5.4), P(0, u * 5.85), u * 0.28)                 # neck
    shirt_o += _ellipsoid(P(0, u * 4.55), u * 1.15, u * 0.68, u * 1.25)          # chest
    shirt_o += _ellipsoid(P(0, u * 3.65), u * 0.95, u * 0.62, u * 0.6)           # belly
    for side, ang in ((-1, al), (1, ar)):
        sh = (side * u * 1.05, u * 5.25)
        r = math.radians(ang)
        dx, dz = side * math.sin(r), -math.cos(r)
        el = (sh[0] + dx * u * 1.35, sh[1] + dz * u * 1.35)
        if pose == "run":
            el = (sh[0] + dx * u * 1.2, sh[1] + dz * u * 1.2)
        ha = (el[0] + dx * u * 1.25, el[1] + dz * u * 1.25)
        shirt_o += _capsule(P(*sh), P(*el), u * 0.34)
        skin_o += _capsule(P(*el), P(*ha), u * 0.28)
        skin_o += _ellipsoid(P(ha[0] + dx * u * 0.15, ha[1] + dz * u * 0.15), u * 0.3, u * 0.22, u * 0.34)
    for side, ang in ((-1, ll), (1, lr)):
        hip = (side * u * 0.5, u * 3.3)
        if pose == "sit":
            kn = (hip[0], hip[1]); kn_y = -u * 1.7
            pants_o += _capsule(P(*hip), P(hip[0], hip[1], kn_y), u * 0.42)
            pants_o += _capsule(P(hip[0], hip[1], kn_y), P(hip[0], hip[1] - u * 1.6, kn_y), u * 0.38)
            shoe_o += _ellipsoid(P(hip[0], hip[1] - u * 1.75, kn_y - u * 0.2), u * 0.32, u * 0.5, u * 0.22)
            continue
        r = math.radians(ang)
        dx, dz = side * math.sin(r), -math.cos(r)
        kn = (hip[0] + dx * u * 1.5, hip[1] + dz * u * 1.5)
        an = (kn[0] + dx * u * 1.45, kn[1] + dz * u * 1.45)
        pants_o += _capsule(P(*hip), P(*kn), u * 0.44)
        pants_o += _capsule(P(*kn), P(*an), u * 0.38)
        shoe_o += _ellipsoid(P(an[0], an[1] - u * 0.12, -u * 0.18), u * 0.34, u * 0.55, u * 0.24)
    pants_o += _ellipsoid(P(0, u * 3.25), u * 0.95, u * 0.6, u * 0.5)            # hips
    vox = u * 0.07
    _merge(skin_o, o.get("skin", SKIN), vox, "skin")
    _merge(shirt_o, o.get("color", "#3a7bd5"), vox, "shirt")
    _merge(pants_o, o.get("pants", "#2b2f3a"), vox, "pants")
    _merge(shoe_o, o.get("shoes", "#1e1e22"), vox, "shoes", 0.4)
    # face
    face = o.get("face", "front")
    off = {"front": 0.0, "left": -0.4, "right": 0.4}[face]
    eye_z = u * 6.7
    for ex in (-0.3, 0.3):
        sphere(P(u * (ex + off), eye_z, -u * 0.74), u * 0.15, basic("eyew", "#ffffff", 0.2), seg=24)
        sphere(P(u * (ex + off) * 1.0, eye_z, -u * 0.86), u * 0.085, basic("eye", "#111111", 0.15), seg=16)
    if pose == "scared":
        sphere(P(u * off, u * 6.05, -u * 0.72), u * 0.17, basic("mouth", "#3a1010", 0.4), seg=24)
    else:
        bpy.ops.mesh.primitive_torus_add(major_radius=u * 0.2, minor_radius=u * 0.04, location=P(u * off, u * 6.15, -u * 0.74))
        t = bpy.context.object; t.rotation_euler = (math.radians(90), 0, 0); t.scale = (1, 0.5, 1)
        link(t, basic("smile", "#5a2a20", 0.4))
    # hair cap
    if o.get("hair", True):
        h = _ellipsoid(P(0, u * 6.95, u * 0.08), u * 0.82, u * 0.84, u * 0.62)[0]
        h.data.materials.append(basic("hair", o.get("hair_color", "#2a1d15"), 0.6))
        bpy.ops.object.shade_smooth()


def add_crowd(o):
    n = int(o.get("n", 5)); sp = o.get("spread", 1.6)
    cols = ["#e74c3c", "#3a7bd5", "#2ecc71", "#f1c40f", "#9b59b6", "#e67e22", "#1abc9c"]
    skins = ["#f1c27d", "#c68642", "#8d5524", "#e0ac69", "#ffdbac"]
    for i in range(n):
        p = dict(o); p["x"] = o.get("x", 0) + (i - (n - 1) / 2) * sp / max(1, n - 1) * 1.0
        p["color"] = cols[i % len(cols)]; p["skin"] = skins[i % len(skins)]
        p["z"] = o.get("z", 0) + (0.6 if i % 2 else 0)
        add_person(p)


def add_city(o):
    n = int(o.get("n", 9)); width = o.get("width", 1.8)
    night = o.get("night", True)
    rng = random.Random(o.get("seed", 3))
    x0, by, bz = wpos(dict(o, x=o.get("x", 0) - width / 2))
    span = width * HALF_W
    hmax = wsize(o, 0.5)
    for i in range(n):
        w = span / n * rng.uniform(0.75, 0.95)
        h = hmax * rng.uniform(0.35, 1.0)
        x = x0 + (i + 0.5) * span / n
        bpy.ops.mesh.primitive_cube_add(size=1, location=(x, by + rng.uniform(0, 1.5), bz + h / 2))
        b = bpy.context.object; b.scale = (w, w * 0.9, h)
        m, nt, bs, out = nodes_mat("bld")
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        bk = nt.nodes.new("ShaderNodeTexBrick")
        bk.inputs["Scale"].default_value = 1.0; bk.inputs["Mortar Size"].default_value = 0.035
        bk.inputs["Brick Width"].default_value = 0.22; bk.inputs["Row Height"].default_value = 0.3
        bk.offset = 0.0
        bk.inputs["Color1"].default_value = (1, 1, 1, 1); bk.inputs["Color2"].default_value = (0, 0, 0, 1)
        sep = nt.nodes.new("ShaderNodeSeparateXYZ"); cmb = nt.nodes.new("ShaderNodeCombineXYZ")
        nt.links.new(geo.outputs["Position"], sep.inputs[0])
        adx = nt.nodes.new("ShaderNodeMath"); adx.operation = "ADD"
        nt.links.new(sep.outputs["X"], adx.inputs[0]); nt.links.new(sep.outputs["Y"], adx.inputs[1])
        nt.links.new(adx.outputs[0], cmb.inputs["X"]); nt.links.new(sep.outputs["Z"], cmb.inputs["Y"])
        nt.links.new(cmb.outputs[0], bk.inputs["Vector"])
        lit = ramp(nt, [(0.55, "#000000"), (0.56, "#ffffff")]); lit.color_ramp.interpolation = "CONSTANT"
        nt.links.new(bk.outputs["Color"], lit.inputs["Fac"])
        win = nt.nodes.new("ShaderNodeMath"); win.operation = "SUBTRACT"
        nt.links.new(lit.outputs["Color"], win.inputs[0]); nt.links.new(bk.outputs["Fac"], win.inputs[1])
        mixc = nt.nodes.new("ShaderNodeMix"); mixc.data_type = "RGBA"
        mixc.inputs["A"].default_value = hexc("#1d2230" if night else "#b9c6d6")
        mixc.inputs["B"].default_value = hexc("#ffcf6a" if night else "#6f93b8")
        nt.links.new(win.outputs[0], mixc.inputs["Factor"])
        nt.links.new(mixc.outputs["Result"], bs.inputs["Base Color"])
        if night:
            nt.links.new(mixc.outputs["Result"], bs.inputs["Emission Color"])
            em = nt.nodes.new("ShaderNodeMath"); em.operation = "MULTIPLY"; em.inputs[1].default_value = 3.0
            nt.links.new(win.outputs[0], em.inputs[0]); nt.links.new(em.outputs[0], bs.inputs["Emission Strength"])
        bs.inputs["Roughness"].default_value = 0.35
        link(b, m)


GROUNDS = {"grass": "#4f8a3a", "sand": "#d9b77a", "rock": "#6b625a", "snow": "#eef3f7", "mars": "#b5502c",
           "moon": "#9a9790", "dirt": "#6e4f33"}


def add_ground(o):
    _, _, gz = wpos(dict(o, y=o.get("y", -0.55)))
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 60, gz))
    g = bpy.context.object
    kind = o.get("kind", "grass")
    col = o.get("color", GROUNDS.get(kind, "#4f8a3a"))
    m, nt, b, _ = nodes_mat("ground")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n = noise(nt, 0.6, 10, 0.6, tc.outputs["Object"])
    c1 = hexc(col); c2 = tuple(min(1, x * 0.6) for x in c1[:3]) + (1,)
    r = nt.nodes.new("ShaderNodeValToRGB"); r.color_ramp.elements[0].color = c2; r.color_ramp.elements[1].color = c1
    nt.links.new(n.outputs["Fac"], r.inputs["Fac"]); nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.9
    nt.links.new(bump(nt, n.outputs["Fac"], 0.5).outputs["Normal"], b.inputs["Normal"])
    link(g, m)


def add_ocean(o):
    _, _, gz = wpos(dict(o, y=o.get("y", -0.5)))
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 60, gz))
    g = bpy.context.object
    m, nt, b, _ = nodes_mat("ocean")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    w = nt.nodes.new("ShaderNodeTexWave"); w.inputs["Scale"].default_value = 0.8; w.inputs["Distortion"].default_value = 8
    nt.links.new(tc.outputs["Object"], w.inputs["Vector"])
    b.inputs["Base Color"].default_value = hexc(o.get("color", "#1d5f8a"))
    b.inputs["Roughness"].default_value = 0.08
    nt.links.new(bump(nt, w.outputs["Fac"], 0.25).outputs["Normal"], b.inputs["Normal"])
    link(g, m)


def add_text(o):
    loc = wpos(o)
    bpy.ops.object.text_add(location=loc)
    t = bpy.context.object
    t.data.body = o.get("text", "?")
    t.data.align_x = "CENTER"; t.data.align_y = "CENTER"
    fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "Anton-Regular.ttf")
    if os.path.exists(fp):
        t.data.font = bpy.data.fonts.load(fp)
    t.data.extrude = 0.08; t.data.bevel_depth = 0.02
    t.rotation_euler = (math.radians(90), 0, math.radians(o.get("rot", [0, 0, 0])[2] if isinstance(o.get("rot"), list) else 0))
    bpy.context.view_layer.update()
    w = max(t.dimensions.x, 1e-3)
    s = wsize(o, 0.6) / w
    t.scale = (s, s, s)
    link(t, basic("txt", o.get("color", "#ffffff"), 0.3, glow=o.get("glow", 0.6), coat=0.5))


def add_tree(o):
    x, y, z = wpos(o); h = wsize(o, 0.3)
    bpy.ops.mesh.primitive_cylinder_add(radius=h * 0.05, depth=h * 0.4, location=(x, y, z - h * 0.3))
    link(bpy.context.object, basic("trunk", "#6b4423", 0.8))
    for i, (s, zz) in enumerate(((0.32, -0.05), (0.26, 0.15), (0.19, 0.33))):
        bpy.ops.mesh.primitive_cone_add(radius1=h * s, depth=h * 0.35, location=(x, y, z + h * zz), vertices=10)
        link(bpy.context.object, basic("leaf", o.get("color", "#2f7a3a"), 0.7))


def add_rocket(o):
    x, y, z = wpos(o); h = wsize(o, 0.4)
    rot = math.radians(o.get("angle", 0))
    parts = []
    bpy.ops.mesh.primitive_cylinder_add(radius=h * 0.11, depth=h * 0.6, location=(0, 0, 0)); parts.append((bpy.context.object, "#eeeeee", 0))
    bpy.ops.mesh.primitive_cone_add(radius1=h * 0.11, depth=h * 0.25, location=(0, 0, h * 0.42)); parts.append((bpy.context.object, o.get("color", "#e74c3c"), 0))
    for k in range(3):
        a = k * 2 * math.pi / 3
        bpy.ops.mesh.primitive_cube_add(size=1, location=(math.cos(a) * h * 0.13, math.sin(a) * h * 0.13, -h * 0.25))
        f = bpy.context.object; f.scale = (h * 0.12, h * 0.02, h * 0.16); f.rotation_euler = (0, 0, a)
        parts.append((f, o.get("color", "#e74c3c"), 0))
    sphere((0, -h * 0.1, h * 0.12), h * 0.045, None, 32); parts.append((bpy.context.object, "#5ad1ff", 3))
    if o.get("flame", True):
        bpy.ops.mesh.primitive_cone_add(radius1=h * 0.09, depth=h * 0.35, location=(0, 0, -h * 0.48))
        fl = bpy.context.object; fl.rotation_euler = (math.pi, 0, 0); parts.append((fl, "#ffb040", 20))
    for ob, c, g in parts:
        ob.data.materials.clear(); link(ob, basic("rk", c, 0.35, glow=g, coat=0.4))
        bpy.ops.object.select_all(action="DESELECT")
    # move as a group
    for ob, _, _ in parts:
        lx, ly, lz = ob.location
        cx = lx * math.cos(rot) + lz * math.sin(rot); cz = -lx * math.sin(rot) + lz * math.cos(rot)
        ob.location = (x + cx, y + ly, z + cz)
        ob.rotation_euler[1] += rot
    bpy.ops.object.shade_smooth() if False else None


def add_turtle(o):
    x, y, z = wpos(o); L = wsize(o, 0.15)
    sh = sphere((x, y, z), L * 0.5, basic("shell", o.get("color", "#3f7a3a"), 0.45, coat=0.4), seg=48)
    sh.scale = (1.0, 0.85, 0.42)
    sp = sphere((x, y, z - L * 0.02), L * 0.47, basic("belly", "#d8c98a", 0.7), seg=32); sp.scale = (0.98, 0.83, 0.25)
    d = 1 if o.get("face", "right") == "right" else -1
    sphere((x + d * L * 0.6, y, z + L * 0.03), L * 0.17, basic("head", "#8fbf6a", 0.5), seg=32)
    for ex in (-1, 1):
        sphere((x + d * L * 0.7, y - L * 0.1 * ex, z + L * 0.08), L * 0.035, basic("eye", "#111111", 0.2), seg=12)
    for fx, fy in ((0.38, -0.38), (0.38, 0.38), (-0.35, -0.33), (-0.35, 0.33)):
        f = sphere((x + d * fx * L, y + fy * L, z - L * 0.08), L * 0.14, basic("flip", "#7aab58", 0.5), seg=24)
        f.scale = (1.6, 0.6, 0.35)


def add_prim(o):
    t = o["type"]; loc = wpos(o); s = wsize(o, 0.3)
    if t == "cube":
        bpy.ops.mesh.primitive_cube_add(size=s, location=loc)
        bpy.ops.object.modifier_add(type="BEVEL"); bpy.context.object.modifiers[-1].width = s * 0.04
        bpy.context.object.modifiers[-1].segments = 4
    elif t == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(radius=s / 2, location=loc, segments=64, ring_count=32)
    elif t == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(radius=s / 4, depth=s, location=loc, vertices=64)
    elif t == "cone":
        bpy.ops.mesh.primitive_cone_add(radius1=s / 2, depth=s, location=loc, vertices=64)
    ob = bpy.context.object
    if "scale" in o:
        ob.scale = o["scale"]
    if "rot" in o:
        ob.rotation_euler = [math.radians(a) for a in o["rot"]]
    bpy.ops.object.shade_smooth()
    link(ob, basic(t, o.get("color", "#cccccc"), o.get("rough", 0.35), o.get("metal", 0.0), o.get("glass", False),
                   o.get("glow", 0.0), coat=0.3))


ADD = {"planet": add_planet, "blackhole": add_blackhole, "asteroid": add_asteroid, "person": add_person,
       "crowd": add_crowd, "city": add_city, "ground": add_ground, "ocean": add_ocean, "text": add_text,
       "tree": add_tree, "rocket": add_rocket, "turtle": add_turtle,
       "cube": add_prim, "sphere": add_prim, "cylinder": add_prim, "cone": add_prim,
       "ring": lambda o: ring_obj(wpos(o), wsize(o, 0.6) / 2, 0.03, o.get("color", "#ffffff"), o.get("tilt", 75),
                                  glow=o.get("glow", 4))}




# ================================================================== animation layer
# A shot = {"frames": N, "fps": 24, "objects": [obj...], "cam": {...}, "hits": [0.5], "light": ..., "seed": ...}
# Every object may carry "anim": [step, ...]; t values are FRACTIONS of the shot (0..1).
#   {"do":"move","to":[x,y],"z":0,"t":[a,b],"ease":"inout|in|out|linear"}   travel (chain several moves)
#   {"do":"pop","t":a}  scale in with overshoot (0.35 s)      {"do":"grow","t":[a,b]}  scale 0 -> 1
#   {"do":"scale","to":2.0,"t":[a,b]}   {"do":"shrink","t":[a,b]}  -> 0   {"do":"hide","t":a}  {"do":"show","t":a}
#   {"do":"spin","deg":360,"axis":"z","t":[a,b]}   {"do":"shake","amp":0.03,"t":[a,b]}   {"do":"bob","amp":0.02}
#   {"do":"orbit","around":[x,y],"deg":200,"t":[a,b]}  circles a point (passes behind it)
#   {"do":"crack","t":[a,b]}  planets: glowing cracks spread      {"do":"explode","t":a}  fireball, debris, shockwave
#   {"do":"pose","pose":"scared","t":a}  people: switch pose at a
# Standalone {"type":"explosion","x","y","size","t":a} also works. Planets spin a little and people breathe on their own.
# cam: {"move":"push|pull|static|whip","amount":0.25,"orbit":deg,"rise":deg,"roll":deg,"target":[x,y],"shake":amp}
#      "hits": [fractions] = camera shake moments (impacts); explode adds its own.
import mathutils

FPS = 24
ANIM_RES = (int(os.environ.get("WHATIF_AW", 540)), int(os.environ.get("WHATIF_AH", 960)))
ANIM_SAMPLES = int(os.environ.get("WHATIF_ASAMPLES", 8))


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease(p, kind="inout"):
    p = clamp(p)
    if kind == "linear":
        return p
    if kind == "in":
        return p ** 3
    if kind == "out":
        return 1 - (1 - p) ** 3
    return p * p * (3 - 2 * p) if kind == "smooth" else (4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2)


def back_out(p):
    p = clamp(p); c = 2.2
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


def tt(step, default=(0.0, 1.0)):
    t = step.get("t", default)
    if isinstance(t, (int, float)):
        return float(t), float(t)
    return float(t[0]), float(t[1])


def group(o, builder):
    before = set(bpy.data.objects)
    builder(o)
    new = [x for x in bpy.data.objects if x not in before]
    loc = wpos(o)
    e = bpy.data.objects.new("grp", None)
    bpy.context.collection.objects.link(e)
    e.location = loc
    bpy.context.view_layer.update()
    for x in new:
        if x.parent is None:
            x.parent = e
            x.matrix_parent_inverse = e.matrix_world.inverted()
    return e, new


class Track:
    """Per-frame transform of one object group, computed from its anim steps."""

    def __init__(self, o, n):
        self.o, self.n = o, n
        self.steps = o.get("anim", [])
        self.L0 = mathutils.Vector(wpos(o))
        self.size = wsize(o, 0.3)
        first = next((s for s in self.steps if s["do"] in ("pop", "grow", "show", "hide", "scale", "shrink")), None)
        self.s0 = 0.0 if first and first["do"] in ("pop", "grow", "show") else 1.0
        self.idle_spin = o["type"] in ("planet", "asteroid") and not o.get("still")
        self.breathe = o["type"] in ("person", "crowd") and not o.get("still")
        self.rng = random.Random(hash(json.dumps(o, sort_keys=True)) & 0xffff)

    def u(self, f):
        return f / max(1, self.n - 1)

    def loc(self, f):
        u = self.u(f)
        cur = self.L0.copy()
        pos = cur.copy()
        for s in self.steps:
            if s["do"] == "move":
                a, b = tt(s)
                T = mathutils.Vector(wpos({"x": s["to"][0], "y": s["to"][1], "z": s.get("z", self.o.get("z", 0))}))
                if u >= b:
                    pos = T
                elif u > a:
                    pos = cur.lerp(T, ease((u - a) / max(1e-6, b - a), s.get("ease", "inout")))
                    break
                else:
                    break
                cur = T
            elif s["do"] == "orbit":
                a, b = tt(s)
                C = mathutils.Vector(wpos({"x": s["around"][0], "y": s["around"][1]}))
                d = cur - C
                R = max(0.01, math.hypot(d.x, d.y))
                th0 = math.atan2(d.y, d.x)
                th = th0 + math.radians(s.get("deg", 180)) * ease((u - a) / max(1e-6, b - a), s.get("ease", "linear"))
                if u >= a:
                    pos = C + mathutils.Vector((R * math.cos(th), R * math.sin(th) * 1.2, R * math.sin(th) * s.get("incline", 0.18)))
        for s in self.steps:
            a, b = tt(s)
            if s["do"] == "shake" and a <= u <= b:
                amp = s.get("amp", 0.03) * HALF_W * 2
                pos = pos + mathutils.Vector((self.rng.uniform(-amp, amp), 0, self.rng.uniform(-amp, amp)))
            if s["do"] == "bob":
                pos = pos + mathutils.Vector((0, 0, math.sin(f / FPS * 2 * math.pi * s.get("hz", 1.2)) * s.get("amp", 0.02) * HALF_W * 2))
        if self.breathe:
            pos = pos + mathutils.Vector((0, 0, math.sin(f / FPS * 2 * math.pi * 0.7) * self.size * 0.006))
        return pos

    def scale(self, f):
        u = self.u(f)
        sc = self.s0
        for s in self.steps:
            a, b = tt(s)
            d = s["do"]
            if d == "pop":
                p = (u - a) * (self.n / FPS) / 0.35
                if u >= a:
                    sc = back_out(p) if p < 1 else 1.0
            elif d == "grow" and u >= a:
                sc = ease((u - a) / max(1e-6, b - a), "out")
            elif d == "show" and u >= a:
                sc = 1.0
            elif d == "hide" and u >= a:
                sc = 0.0
            elif d == "shrink" and u >= a:
                sc = sc * (1 - ease((u - a) / max(1e-6, b - a), "in"))
            elif d == "scale" and u >= a:
                k = ease((u - a) / max(1e-6, b - a), s.get("ease", "inout"))
                sc = sc * (1 + (s.get("to", 1.0) - 1) * k)
            elif d == "explode" and u >= a:
                sc = sc * clamp(1 - (u - a) * (self.n / FPS) / 0.08)
        return sc

    def rot(self, f):
        u = self.u(f)
        r = [0.0, 0.0, 0.0]
        if self.idle_spin:
            r[2] += math.radians(4.0) * f / FPS
        for s in self.steps:
            if s["do"] == "spin":
                a, b = tt(s)
                k = clamp((u - a) / max(1e-6, b - a))
                r["xyz".index(s.get("axis", "z"))] += math.radians(s.get("deg", 360)) * k
            if s["do"] == "wobble":
                r[1] += math.radians(s.get("deg", 8)) * math.sin(f / FPS * 2 * math.pi * s.get("hz", 1.5))
        return r


def key_group(e, tr, n, vis=None):
    for f in range(n):
        e.location = tr.loc(f)
        s = tr.scale(f)
        if vis is not None:
            s *= vis(f)
        s = max(s, 1e-4)
        e.scale = (s, s, s)
        e.rotation_euler = tr.rot(f)
        e.keyframe_insert("location", frame=f + 1)
        e.keyframe_insert("scale", frame=f + 1)
        e.keyframe_insert("rotation_euler", frame=f + 1)


def explosion(C, size, f0, n, color="#ff7a1a", seed=5):
    """Animated fireball + debris + shockwave starting at frame f0 (0-based)."""
    rng = random.Random(seed)
    R = size / 2
    parts = []

    def obj_keys(ob, fn):
        for f in range(n):
            tau = (f - f0) / FPS
            loc, s, rot = fn(tau)
            ob.location = loc; ob.scale = (max(s, 1e-4),) * 3 if not isinstance(s, tuple) else s
            ob.rotation_euler = rot
            for k in ("location", "scale", "rotation_euler"):
                ob.keyframe_insert(k, frame=f + 1)

    core = sphere(C, R * 0.5, basic("core", "#fff1b0", glow=9), seg=48)
    obj_keys(core, lambda t: (C, 0 if t < 0 else (ease(t / 0.12, "out") * 1.2 if t < 0.12 else 1.2 * clamp(1 - (t - 0.12) / 0.7)), (0, 0, 0)))
    cols = [color, "#ffb02a", "#ff3c0a", "#ffd25a"]
    for i in range(16):
        a = rng.uniform(0, 2 * math.pi); el = rng.uniform(-0.6, 0.6)
        dvec = mathutils.Vector((math.cos(a) * math.cos(el), math.sin(el) * 0.6, math.sin(a) * math.cos(el)))
        rr = R * rng.uniform(0.28, 0.5); dist = R * rng.uniform(0.6, 1.25); life = rng.uniform(0.7, 1.2)
        b = sphere(C, rr, basic(f"ex{i}", cols[i % 4], glow=rng.uniform(3, 6)), seg=32)
        obj_keys(b, lambda t, d=dvec, ds=dist, lf=life: (
            mathutils.Vector(C) + d * ds * ease(clamp(t / 0.45), "out"),
            0 if t < 0 else (ease(t / 0.1, "out") if t < 0.1 else clamp(1 - (t - 0.1) / lf) * 1.0 + 0.0), (0, 0, 0)))
    for i in range(26):
        a = rng.uniform(0, 2 * math.pi)
        v = mathutils.Vector((math.cos(a), rng.uniform(-0.4, 0.4), math.sin(a) + 0.4)) * R * rng.uniform(2.5, 5.0)
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=R * rng.uniform(0.04, 0.1), location=C)
        d = bpy.context.object; link(d, basic("deb", "#2a1d15", 0.9, glow=0.0) if i % 3 else basic("ember", "#ff8a20", glow=6))
        spin = [rng.uniform(-8, 8) for _ in range(3)]
        obj_keys(d, lambda t, v=v, sp=spin: (
            mathutils.Vector(C) + v * max(t, 0) + mathutils.Vector((0, 0, -4.0 * R * max(t, 0) ** 2)),
            0 if t < 0 else 1.0, [x * max(t, 0) for x in sp]))
    bpy.ops.mesh.primitive_torus_add(major_radius=R, minor_radius=R * 0.04, location=C, major_segments=96)
    ring = bpy.context.object; link(ring, basic("shock", "#ffe2a0", glow=5))
    obj_keys(ring, lambda t: (C, (0.0001,) * 3 if t < 0 else (0.3 + 3.2 * ease(t / 0.55, "out"),) * 2 + (0.25 * clamp(1 - t / 0.6) + 1e-4,),
                              (math.radians(80), 0, 0)))
    return core


def build_shot(shot):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
    n = int(shot["frames"])
    sc = bpy.context.scene
    sc.render.fps = FPS
    sc.frame_start, sc.frame_end = 1, n
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = ANIM_SAMPLES
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 3
    sc.cycles.diffuse_bounces = 1
    sc.cycles.glossy_bounces = 1
    sc.cycles.transmission_bounces = 3
    sc.cycles.transparent_max_bounces = 4
    sc.cycles.caustics_reflective = False
    sc.cycles.caustics_refractive = False
    sc.cycles.use_adaptive_sampling = False
    sc.render.use_persistent_data = True
    sc.render.resolution_x, sc.render.resolution_y = ANIM_RES
    sc.render.film_transparent = True
    sc.render.use_motion_blur = bool(int(os.environ.get("WHATIF_MBLUR", 0)))
    sc.render.motion_blur_shutter = 0.45
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "AgX"
    try:
        sc.view_settings.look = "AgX - Punchy"
    except Exception:
        pass
    w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
    w.node_tree.nodes["Background"].inputs["Color"].default_value = hexc(shot.get("ambient", "#20263a"))
    w.node_tree.nodes["Background"].inputs["Strength"].default_value = shot.get("ambient_strength", 0.6)
    random.seed(shot.get("seed", 1))
    # lights
    d = {"left": (45, -35), "right": (45, 35), "top": (10, 0), "front": (75, 0), "back": (-60, 20)}[shot.get("light", "left")]
    bpy.ops.object.light_add(type="SUN", rotation=(math.radians(d[0]), 0, math.radians(d[1])))
    s = bpy.context.object; s.data.energy = shot.get("sun", 5.5); s.data.angle = math.radians(3)
    s.data.color = hexc(shot.get("light_color", "#fff3e0"))[:3]
    bpy.ops.object.light_add(type="AREA", location=(0, -CAM_D * 0.8, HALF_H * 0.4))
    fl = bpy.context.object; fl.data.energy = 300; fl.data.size = 8
    fl.rotation_euler = (math.radians(70), 0, 0); fl.data.color = hexc(shot.get("fill_color", "#9fb8ff"))[:3]
    hits = list(shot.get("hits", []))
    # objects
    for o in shot.get("objects", []):
        if o["type"] == "explosion":
            a = float(o.get("t", 0.0))
            explosion(wpos(o), wsize(o, 0.5), int(a * (n - 1)), n, o.get("color", "#ff7a1a"), o.get("seed", 5))
            hits.append(a)
            continue
        steps = o.get("anim", [])
        b = ADD[o["type"]]
        oo = dict(o)
        if any(st["do"] == "crack" for st in steps):
            oo["cracked"] = True
        tr = Track(o, n)
        pose_step = next((st for st in steps if st["do"] == "pose"), None)
        e, objs = group(oo, b)
        if pose_step:
            fa = tt(pose_step)[0] * (n - 1)
            key_group(e, tr, n, vis=lambda f: 1.0 if f < fa else 0.0)
            e2, _ = group(dict(oo, pose=pose_step["pose"]), b)
            key_group(e2, tr, n, vis=lambda f: 0.0 if f < fa else 1.0)
        else:
            key_group(e, tr, n)
        for st in steps:
            if st["do"] == "crack":
                a, bb = tt(st)
                for ob in objs:
                    for m in getattr(ob.data, "materials", []) or []:
                        if m and m.name.startswith("planet_"):
                            inp = m.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
                            for f in range(n):
                                inp.default_value = 14.0 * ease((tr.u(f) - a) / max(1e-6, bb - a), "in")
                                inp.keyframe_insert("default_value", frame=f + 1)
            if st["do"] == "explode":
                a = tt(st)[0]
                f0 = int(a * (n - 1))
                explosion(tuple(tr.loc(f0)), tr.size * tr.scale(max(0, f0 - 1)) * 1.4, f0, n,
                          st.get("color", "#ff7a1a"), st.get("seed", 9))
                hits.append(a)
    # camera rig: pivot at target, camera at distance D looking +y
    cam_s = shot.get("cam", {})
    tgt = cam_s.get("target", [0, 0])
    piv = bpy.data.objects.new("pivot", None); bpy.context.collection.objects.link(piv)
    piv.location = wpos({"x": tgt[0], "y": tgt[1]})
    bpy.ops.object.camera_add(location=(0, 0, 0))
    cam = bpy.context.object
    cam.data.lens = cam_s.get("lens", 50); cam.data.sensor_width = 36; cam.data.sensor_fit = "HORIZONTAL"
    cam.parent = piv
    sc.camera = cam
    rng = random.Random(shot.get("seed", 1) + 7)
    move, amt = cam_s.get("move", "push"), cam_s.get("amount", 0.18)
    for f in range(n):
        u = f / max(1, n - 1)
        D = CAM_D
        if move == "push":
            D = CAM_D * (1 - amt * ease(u, "smooth"))
        elif move == "pull":
            D = CAM_D * (1 - amt * (1 - ease(u, "smooth")))
        elif move == "whip":
            D = CAM_D * (1 - amt * 0.5 * ease(u, "out"))
        orb = math.radians(cam_s.get("orbit", 0)) * (ease(u, "smooth") - 0.5)
        if move == "whip":
            orb += math.radians(cam_s.get("whip_deg", 35)) * (1 - ease(u / 0.3, "out"))
        rise = math.radians(cam_s.get("rise", 0)) * ease(u, "smooth")
        roll = math.radians(cam_s.get("roll", 0)) * (u - 0.5)
        sh = cam_s.get("shake", 0.0)
        for h in hits:
            dt = (u - h) * (n / FPS)
            if 0 <= dt < 0.6:
                sh += 0.035 * (1 - dt / 0.6) ** 2
        jx, jz = rng.uniform(-sh, sh), rng.uniform(-sh, sh)
        piv.rotation_euler = (-rise + jz, roll, orb + jx)
        cam.location = (0, -D, 0)
        cam.rotation_euler = (math.radians(90), 0, 0)
        piv.keyframe_insert("rotation_euler", frame=f + 1)
        cam.keyframe_insert("location", frame=f + 1)
        cam.keyframe_insert("rotation_euler", frame=f + 1)
    return n


def spec_hash(shot):
    import hashlib
    return hashlib.md5((json.dumps(shot, sort_keys=True) + str(ANIM_RES) + str(ANIM_SAMPLES)).encode()).hexdigest()[:12]


def render_shots(shots, outdir):
    for i, shot in enumerate(shots):
        d = os.path.join(outdir, f"shot{i:02d}")
        h = spec_hash(shot)
        stamp = os.path.join(d, "spec.txt")
        n = int(shot["frames"])
        if os.path.exists(stamp) and open(stamp).read() == h and len([x for x in os.listdir(d) if x.endswith(".png")]) >= n:
            continue
        os.makedirs(d, exist_ok=True)
        for x in os.listdir(d):
            os.remove(os.path.join(d, x))
        build_shot(shot)
        bpy.context.scene.render.filepath = os.path.join(d, "")
        bpy.ops.render.render(animation=True)
        open(stamp, "w").write(h)
        print(f"shot {i} done ({n} frames)", flush=True)


if __name__ == "__main__":
    data = json.load(open(sys.argv[1]))
    if isinstance(data, dict) and "shots" in data:
        render_shots(data["shots"], sys.argv[2])
    else:
        raise SystemExit("expected {\"shots\": [...]}")
