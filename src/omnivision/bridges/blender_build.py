"""Executado DENTRO do Blender: `blender -b ... -P blender_build.py -- job.json relatorio.json`.

O job é só dados (já validados pelo OmniVision); nada dele é interpretado como código.
Modos: build, render, inspect, export, verify.
"""

import json
import math
import os
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

WARN: list[str] = []
EASING = {"constant": ("CONSTANT", "AUTO"), "linear": ("LINEAR", "AUTO"), "smooth": ("BEZIER", "AUTO"),
          "ease_in": ("CUBIC", "EASE_IN"), "ease_out": ("CUBIC", "EASE_OUT"), "ease_in_out": ("CUBIC", "EASE_IN_OUT"),
          "back": ("BACK", "EASE_OUT"), "bounce": ("BOUNCE", "EASE_OUT"), "elastic": ("ELASTIC", "EASE_OUT")}


def link(obj):
    bpy.context.scene.collection.objects.link(obj)
    return obj


def update():
    bpy.context.view_layer.update()


def select(*objs, active=None):
    update()  # sem sincronizar, a view layer pode devolver objetos inexistentes
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active or (objs[-1] if objs else None)


def fcurves(idblock):
    ad = getattr(idblock, "animation_data", None)
    if ad and ad.action:
        for layer in ad.action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield from bag.fcurves


def ease(idblock, name):
    interp, mode = EASING[name]
    for fc in fcurves(idblock):
        for k in fc.keyframe_points:
            k.interpolation, k.easing = interp, mode


def rad(v):
    return [math.radians(x) for x in v]


# ------------------------------------------------------------------ materiais e mundo
def material(name, m):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")

    def put(socket, value):
        bsdf.inputs[socket].default_value = value

    color = (*m["base_color"], 1)
    put("Base Color", color)
    put("Metallic", m["metallic"])
    put("Roughness", m["roughness"])
    put("IOR", m["ior"])
    put("Alpha", m["alpha"])
    put("Transmission Weight", m["transmission"])
    if m["transmission"]:
        mat.use_raytrace_refraction = True
        bpy.context.scene.eevee.use_raytracing = True
    if m["alpha"] < 1:
        mat.surface_render_method = "BLENDED"
    if m["emission"] is not None:
        put("Emission Color", (*m["emission"], 1))
        put("Emission Strength", m["emission_strength"])
    if m["flat"]:  # cor exata, sem depender de luz (letreiros 2D)
        put("Base Color", (0, 0, 0, 1))
        put("Specular IOR Level", 0)
        put("Emission Color", color)
        put("Emission Strength", 1)
    coords = None

    def mapped():
        nonlocal coords
        if coords is None:
            coords = nt.nodes.new("ShaderNodeTexCoord")
        return coords.outputs["Object"]

    if m["texture"]:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(m["texture"])
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    proc = m["procedural"]
    if proc:
        kind = proc["type"]
        tex = nt.nodes.new({"noise": "ShaderNodeTexNoise", "wave": "ShaderNodeTexWave", "brick": "ShaderNodeTexBrick"}[kind])
        tex.inputs["Scale"].default_value = proc["scale"]
        nt.links.new(mapped(), tex.inputs["Vector"])
        if kind == "brick":
            tex.inputs["Color1"].default_value = color
            tex.inputs["Color2"].default_value = color
            tex.inputs["Mortar"].default_value = (*proc["color2"], 1)
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        else:
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.35, 0.65
            ramp.color_ramp.elements[0].color = color
            ramp.color_ramp.elements[1].color = (*proc["color2"], 1)
            nt.links.new(tex.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        if proc["bump"]:
            bump = nt.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = proc["bump"]
            nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    mat.diffuse_color = color
    return mat


def world(w):
    wd = bpy.data.worlds.new("Mundo")
    wd.use_nodes = True
    bpy.context.scene.world = wd
    nt = wd.node_tree
    bg = next(n for n in nt.nodes if n.type == "BACKGROUND")
    bg.inputs["Strength"].default_value = w["strength"]
    if w.get("hdri"):
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(w["hdri"])
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    elif w.get("gradient"):
        top, bottom = w["gradient"]
        tc = nt.nodes.new("ShaderNodeTexCoord")
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*bottom, 1)
        ramp.color_ramp.elements[1].color = (*top, 1)
        nt.links.new(tc.outputs["Window"], sep.inputs[0])
        nt.links.new(sep.outputs["Y"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    else:
        bg.inputs["Color"].default_value = (*w["color"], 1)


# ------------------------------------------------------------------------- objetos
def load_font(path):
    if not path:
        return None
    for f in bpy.data.fonts:
        if f.filepath == path:
            return f
    return bpy.data.fonts.load(path)


def primitive(kind, name, size):
    r = size / 2
    if kind == "torus":
        bpy.ops.mesh.primitive_torus_add(major_radius=r * 0.75, minor_radius=r * 0.25,
                                         major_segments=64, minor_segments=24)
        o = bpy.context.object
        o.name = name
        for p in o.data.polygons:
            p.use_smooth = True
        return o
    bm = bmesh.new()
    if kind == "cube":
        bmesh.ops.create_cube(bm, size=size)
    elif kind == "plane":
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=r)
    elif kind == "sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=r)
    else:
        bmesh.ops.create_cone(bm, cap_ends=True, segments=48, radius1=r, radius2=0 if kind == "cone" else r, depth=size)
    for f in bm.faces:
        f.smooth = kind == "sphere" or (kind in ("cylinder", "cone") and abs(f.normal.z) < 0.9)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return link(bpy.data.objects.new(name, mesh))


def text_object(name, s):
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = s["text"]
    font = load_font(s.get("font"))
    if font:
        cu.font = font
    cu.size = s["size"]
    cu.align_x, cu.align_y = s["align"].upper(), "CENTER"
    cu.extrude = s["extrude"]
    cu.bevel_depth = s["bevel"]
    cu.bevel_resolution = 2
    cu.space_line = 0.95
    return link(bpy.data.objects.new(name, cu))


def svg_object(name, s):
    before = set(bpy.data.objects)
    bpy.ops.import_curve.svg(filepath=s["path"])
    parts = [o for o in bpy.data.objects if o not in before]
    if not parts:
        raise RuntimeError(f"O SVG não tem formas importáveis: {Path(s['path']).name}")
    update()
    # pelos pontos das curvas: bound_box de curva recém-importada não é confiável em modo background
    pts = [o.matrix_world @ v for o in parts for sp in o.data.splines
           for p in sp.bezier_points for v in (p.co, p.handle_left, p.handle_right)]
    pts += [o.matrix_world @ p.co.to_3d() for o in parts for sp in o.data.splines for p in sp.points]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), 0))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), 0))
    k = s["size"] / max(hi.x - lo.x, hi.y - lo.y, 1e-9)
    fix = Matrix.Scale(k, 4) @ Matrix.Translation(-(lo + hi) / 2)
    root = link(bpy.data.objects.new(name, None))
    for i, o in enumerate(parts):
        mw = fix @ o.matrix_world
        o.data.transform(mw)  # geometria normalizada: extrusão/bisel em unidades da cena
        o.matrix_world = Matrix.Identity(4)
        for sp in o.data.splines:  # transform() também escala o raio, que multiplica a extrusão e o bisel
            for p in [*sp.bezier_points, *sp.points]:
                p.radius = 1
        o.data.dimensions = "2D"
        o.data.extrude = s["extrude"]
        o.data.bevel_depth = s["bevel"]
        o.location.z = i * 1e-4  # evita z-fighting entre formas sobrepostas
        o.parent = root
    return root


def import_object(name, s):
    before = set(bpy.data.objects)
    path = s["path"]
    if path.lower().endswith(".obj"):
        bpy.ops.wm.obj_import(filepath=path)
    else:
        bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    if not new:
        raise RuntimeError(f"Nada foi importado de {Path(path).name}")
    update()
    pts = [o.matrix_world @ Vector(c) for o in new if o.type == "MESH" for c in o.bound_box]
    root = link(bpy.data.objects.new(name, None))
    center, k = Vector(), 1.0
    if pts:
        lo = Vector([min(p[i] for p in pts) for i in range(3)])
        hi = Vector([max(p[i] for p in pts) for i in range(3)])
        center, k = (lo + hi) / 2, s["size"] / max(max(hi - lo), 1e-9)
    fix = Matrix.Scale(k, 4) @ Matrix.Translation(-center)
    for o in [o for o in new if o.parent not in new]:
        mw = fix @ o.matrix_world
        o.parent = root
        o.matrix_world = mw
    return root


def counter_object(name, s, mat, frames):
    """Número animado feito só com Geometry Nodes (funciona sem scripts ao reabrir)."""
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    new, ln = ng.nodes.new, ng.links.new
    value = new("ShaderNodeValue")
    value.name = "valor"
    out = value.outputs[0]
    for frame, v in ((s["start_frame"], s["from"]), (s["end_frame"], s["to"])):
        out.default_value = v
        out.keyframe_insert("default_value", frame=min(frame, frames))
    ease(ng, "ease_out")
    text = new("FunctionNodeValueToString")
    text.inputs["Decimals"].default_value = s["decimals"]
    ln(out, text.inputs["Value"])
    join = new("GeometryNodeStringJoin")
    parts = []
    for fixed in (s["prefix"], None, s["suffix"]):
        if fixed is None:
            parts.append(text.outputs["String"])
        else:
            n = new("FunctionNodeInputString")
            n.string = fixed
            parts.append(n.outputs[0])
    for socket in reversed(parts):  # a entrada múltipla empilha na ordem inversa da ligação
        ln(socket, join.inputs["Strings"])
    curves = new("GeometryNodeStringToCurves")
    font = load_font(s.get("font"))
    if font:
        curves.inputs["Font"].default_value = font
    curves.inputs["Size"].default_value = s["size"]
    curves.inputs["Align X"].default_value = "Center"
    curves.inputs["Align Y"].default_value = "Middle"
    ln(join.outputs["String"], curves.inputs["String"])
    realize = new("GeometryNodeRealizeInstances")
    ln(curves.outputs["Curve Instances"], realize.inputs["Geometry"])
    fill = new("GeometryNodeFillCurve")
    ln(realize.outputs["Geometry"], fill.inputs["Curve"])
    setmat = new("GeometryNodeSetMaterial")
    setmat.inputs["Material"].default_value = mat
    ln(fill.outputs["Mesh"], setmat.inputs["Geometry"])
    ln(setmat.outputs["Geometry"], new("NodeGroupOutput").inputs[0])
    obj = link(bpy.data.objects.new(name, bpy.data.meshes.new(name)))
    obj.modifiers.new("Contador", "NODES").node_group = ng
    return obj


def to_mesh(obj):
    select(obj)
    bpy.ops.object.convert(target="MESH")
    return bpy.context.object


def modifiers(obj, mods):
    for i, m in enumerate(mods):
        kind = m["type"]
        if kind == "array":
            # o modificador Array clássico é suportado por malhas e não depende de assets externos
            mod = obj.modifiers.new(f"array{i}", "ARRAY")
            mod.count = m["count"]
            mod.relative_offset_displace = m["offset"]
        elif kind == "bevel":
            mod = obj.modifiers.new(f"bevel{i}", "BEVEL")
            mod.width, mod.segments = m["width"], m["segments"]
        elif kind == "subsurf":
            mod = obj.modifiers.new(f"subsurf{i}", "SUBSURF")
            mod.levels = mod.render_levels = m["levels"]
        else:
            mod = obj.modifiers.new(f"mirror{i}", "MIRROR")
            mod.use_axis = [a in m["axis"] for a in "xyz"]


def make_object(s, mats, frames):
    name, kind = s["name"], s["type"]
    mat = mats.get(s.get("material"))
    if kind == "text":
        obj = text_object(name, s)
    elif kind == "svg":
        obj = svg_object(name, s)
    elif kind == "import":
        obj = import_object(name, s)
    elif kind == "empty":
        obj = link(bpy.data.objects.new(name, None))
    elif kind == "counter":
        obj = counter_object(name, s, mat, frames)
    else:
        obj = primitive(kind, name, s["size"])
    obj.name = name
    if mat and kind != "counter":
        for o in [obj, *obj.children_recursive]:
            if o.type in ("MESH", "CURVE", "FONT"):
                o.data.materials.clear()
                o.data.materials.append(mat)
    if s["origin"] == "base" and obj.type == "MESH":
        obj.data.transform(Matrix.Translation((0, 0, -min(v.co.z for v in obj.data.vertices))))
    if s["modifiers"]:
        if obj.type in ("MESH", "CURVE", "FONT"):
            if obj.type != "MESH":
                obj = to_mesh(obj)
            modifiers(obj, s["modifiers"])
        else:
            WARN.append(f"{name}: modificadores ignorados (o objeto não é uma malha)")
    obj.location = s["location"]
    obj.rotation_euler = rad(s["rotation"])
    obj.scale = s["scale"]
    if s.get("fit"):
        update()
        if kind == "svg":  # já sai centrado com o maior lado igual a `size`
            w, h = s["size"] * obj.scale.x, s["size"] * obj.scale.y
        elif kind == "counter":
            ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            bpy.context.scene.frame_set(min(s["end_frame"], frames))
            update()
            w, h = ev.dimensions.x, ev.dimensions.y
        else:
            w, h = obj.dimensions.x, obj.dimensions.y
        k = min(1.0, s["fit"][0] / w if w else 1, s["fit"][1] / h if h else 1)
        obj.scale = [v * k for v in obj.scale]
    return obj


def animate(obj, s, mats):
    base = list(obj.scale)
    emissive = None
    if any("emission_strength" in k for k in s["keyframes"]):
        slot = next((o for o in [obj, *obj.children_recursive] if getattr(o.data, "materials", None)), None)
        if slot is None:
            WARN.append(f"{obj.name}: sem material para animar a emissão")
        else:
            mat = slot.data.materials[0].copy()  # animação só deste objeto
            slot.data.materials[0] = mat
            emissive = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Emission Strength"]
            tree = mat.node_tree
    for k in s["keyframes"]:
        f = k["frame"]
        if "location" in k:
            obj.location = k["location"]
            obj.keyframe_insert("location", frame=f)
        if "rotation" in k:
            obj.rotation_euler = rad(k["rotation"])
            obj.keyframe_insert("rotation_euler", frame=f)
        if "scale" in k:
            obj.scale = [a * b for a, b in zip(base, k["scale"])]
            obj.keyframe_insert("scale", frame=f)
        if "emission_strength" in k and emissive is not None:
            emissive.default_value = k["emission_strength"]
            emissive.keyframe_insert("default_value", frame=f)
    ease(obj, s["easing"])
    if emissive is not None:
        ease(tree, s["easing"])


def visibility(obj, span, frames):
    start, end = span
    keys = [(1, start > 1)] + ([(start, False)] if start > 1 else []) + ([(end + 1, True)] if end < frames else [])
    for o in [obj, *obj.children_recursive]:
        for frame, hidden in keys:
            o.hide_render = o.hide_viewport = hidden
            o.keyframe_insert("hide_render", frame=frame)
            o.keyframe_insert("hide_viewport", frame=frame)


# --------------------------------------------------------------- geometry nodes / rig
def gn_tree(name, with_input):
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    if with_input:
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return ng


def hide_source(obj):
    obj.hide_render = True
    obj.hide_viewport = True


def scatter(s, objs):
    surface, source = objs[s["surface"]], objs[s["instance"]]
    if surface.type != "MESH":
        raise RuntimeError(f"scatter: a superfície '{surface.name}' precisa ser uma malha")
    ng = gn_tree(s["name"], True)
    new, ln = ng.nodes.new, ng.links.new
    gin, gout = new("NodeGroupInput"), new("NodeGroupOutput")
    dist = new("GeometryNodeDistributePointsOnFaces")
    update()
    area = sum(p.area for p in surface.data.polygons) * abs(surface.scale.x * surface.scale.y)
    dist.inputs["Density"].default_value = s["count"] / max(area, 1e-9) if s["count"] else s["density"]
    dist.inputs["Seed"].default_value = s["seed"]
    ln(gin.outputs[0], dist.inputs["Mesh"])
    info = new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = source
    info.inputs["As Instance"].default_value = True
    inst = new("GeometryNodeInstanceOnPoints")
    ln(dist.outputs["Points"], inst.inputs["Points"])
    ln(info.outputs["Geometry"], inst.inputs["Instance"])
    rnd = new("FunctionNodeRandomValue")
    rnd.data_type = "FLOAT"
    rnd.inputs["Min"].default_value = s["scale"] * (1 - s["random_scale"])
    rnd.inputs["Max"].default_value = s["scale"] * (1 + s["random_scale"])
    rnd.inputs["Seed"].default_value = s["seed"]
    ln(rnd.outputs["Value"], inst.inputs["Scale"])
    join = new("GeometryNodeJoinGeometry")
    ln(inst.outputs["Instances"], join.inputs["Geometry"])
    ln(gin.outputs[0], join.inputs["Geometry"])
    ln(join.outputs["Geometry"], gout.inputs[0])
    surface.modifiers.new(s["name"], "NODES").node_group = ng
    hide_source(source)


def radial(s, objs, frames):
    source = objs[s["instance"]]
    ng = gn_tree(s["name"], False)
    new, ln = ng.nodes.new, ng.links.new
    circle = new("GeometryNodeMeshCircle")
    circle.inputs["Vertices"].default_value = s["count"]
    circle.inputs["Radius"].default_value = s["radius"]
    info = new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = source
    info.inputs["As Instance"].default_value = True
    inst = new("GeometryNodeInstanceOnPoints")
    ln(circle.outputs["Mesh"], inst.inputs["Points"])
    ln(info.outputs["Geometry"], inst.inputs["Instance"])
    align = new("FunctionNodeAlignRotationToVector")  # eixo X de cada cópia apontando para fora
    ln(new("GeometryNodeInputPosition").outputs[0], align.inputs["Vector"])
    ln(align.outputs["Rotation"], inst.inputs["Rotation"])
    ln(inst.outputs["Instances"], new("NodeGroupOutput").inputs[0])
    obj = link(bpy.data.objects.new(s["name"], bpy.data.meshes.new(s["name"])))
    obj.modifiers.new(s["name"], "NODES").node_group = ng
    obj.location = s["location"]
    obj.rotation_euler = rad(s["rotation"])
    if s["turns"]:
        obj.keyframe_insert("rotation_euler", frame=1)
        obj.rotation_euler.z += math.tau * s["turns"]
        obj.keyframe_insert("rotation_euler", frame=frames)
        ease(obj, "linear")
    hide_source(source)
    return obj


def rig(s, objs, mats, frames):
    n = s["bones"]
    if s.get("mesh"):
        mesh = objs[s["mesh"]]
        if mesh.type != "MESH":
            raise RuntimeError(f"rig: '{mesh.name}' precisa ser uma malha")
        update()
        pts = [mesh.matrix_world @ Vector(c) for c in mesh.bound_box]
        base = Vector((sum(p.x for p in pts) / 8, sum(p.y for p in pts) / 8, min(p.z for p in pts)))
        length = max(p.z for p in pts) - base.z
    else:
        base, length = Vector(s["location"]), s["length"]
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=24, radius1=s["radius"], radius2=s["radius"] * 0.6, depth=length)
        cuts = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > length / 2]
        bmesh.ops.subdivide_edges(bm, edges=cuts, cuts=n * 4, use_grid_fill=True)
        bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, length / 2))
        data = bpy.data.meshes.new(s["name"] + "_pele")
        bm.to_mesh(data)
        bm.free()
        mesh = link(bpy.data.objects.new(s["name"] + "_pele", data))
        mesh.location = base
        if mats.get(s.get("material")):
            data.materials.append(mats[s["material"]])
    arm = bpy.data.armatures.new(s["name"])
    rig_obj = link(bpy.data.objects.new(s["name"], arm))
    rig_obj.location = base
    select(rig_obj)
    bpy.ops.object.mode_set(mode="EDIT")
    parent = None
    for i in range(n):
        bone = arm.edit_bones.new(f"osso{i}")
        bone.head, bone.tail = (0, 0, length * i / n), (0, 0, length * (i + 1) / n)
        bone.parent, bone.use_connect = parent, parent is not None
        parent = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    update()
    select(mesh, rig_obj, active=rig_obj)
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    if not any(v.groups for v in mesh.data.vertices):
        raise RuntimeError(f"rig {s['name']}: o skin automático não gerou pesos (a malha está fechada e limpa?)")
    keys = s["keyframes"] or [{"frame": f, "bone": i, "rotation": [r, 0, 0]} for i in range(1, n)
                              for f, r in ((1, -s["bend"]), ((frames + 1) // 2, s["bend"]), (frames, -s["bend"]))]
    for k in keys:
        pb = rig_obj.pose.bones[f"osso{k['bone']}"]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = rad(k["rotation"])
        pb.keyframe_insert("rotation_euler", frame=k["frame"])
    ease(rig_obj, "smooth")
    return rig_obj


# -------------------------------------------------------------- partículas e física
def particles(s, objs, frames):
    emitter = objs[s["emitter"]]
    if emitter.type != "MESH":
        raise RuntimeError(f"particles: o emissor '{emitter.name}' precisa ser uma malha")
    select(emitter)
    bpy.ops.object.particle_system_add()
    ps = emitter.particle_systems[-1]
    st = ps.settings
    ps.seed = s["seed"]
    st.count = s["count"]
    st.frame_start, st.frame_end = s["start_frame"], s["end_frame"]
    st.lifetime = s["lifetime"]
    st.normal_factor = s["velocity"]
    st.factor_random = s["random"]
    st.brownian_factor = s["brownian"]
    st.effector_weights.gravity = s["gravity"]
    st.particle_size = s["size"]
    st.size_random = s["size_random"]
    if s.get("instance"):
        source = objs[s["instance"]]
        st.render_type = "OBJECT"
        st.instance_object = source
        hide_source(source)
    emitter.show_instancer_for_render = emitter.show_instancer_for_viewport = s["show_emitter"]
    ps.point_cache.frame_start = max(0, s["start_frame"])
    ps.point_cache.frame_end = frames


def physics(objs, specs, cfg, frames):
    wanted = [s for s in specs if s.get("physics")]
    if not wanted:
        return False
    bpy.ops.rigidbody.world_add()
    rw = bpy.context.scene.rigidbody_world
    rw.point_cache.frame_start, rw.point_cache.frame_end = 1, frames
    rw.substeps_per_frame = cfg["substeps"]
    for s in wanted:
        p, obj = s["physics"], objs[s["name"]]
        if obj.type in ("CURVE", "FONT"):
            obj = objs[s["name"]] = to_mesh(obj)
        if obj.type != "MESH":
            raise RuntimeError(f"physics: '{s['name']}' precisa ser uma malha")
        select(obj)
        bpy.ops.rigidbody.object_add(type="ACTIVE" if p["type"] == "active" else "PASSIVE")
        rb = obj.rigid_body
        rb.mass, rb.friction, rb.restitution = p["mass"], p["friction"], p["bounce"]
        default = {"cube": "BOX", "plane": "BOX", "sphere": "SPHERE"}.get(s["type"], "CONVEX_HULL")
        rb.collision_shape = p["shape"].upper() if p["shape"] else default
        if p["type"] == "passive" and s["type"] not in ("cube", "plane", "sphere"):
            rb.collision_shape = "MESH"
    return True


# ------------------------------------------------------------------- luzes e câmera
def aim(obj, target):
    c = obj.constraints.new("TRACK_TO")
    c.target, c.track_axis, c.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"


def empty(name, location):
    e = link(bpy.data.objects.new(name, None))
    e.location = location
    return e


def lights(items):
    for i, s in enumerate(items):
        data = bpy.data.lights.new(f"luz{i}", s["type"].upper())
        data.energy, data.color = s["energy"], s["color"]
        if s["type"] == "area":
            data.size = s["size"]
        elif s["type"] == "sun":
            data.angle = math.radians(min(s["size"], 90))
        else:
            data.shadow_soft_size = s["size"] / 4
        obj = link(bpy.data.objects.new(f"luz{i}", data))
        obj.location = s["location"]
        aim(obj, empty(f"alvo_luz{i}", s["target"]))


def camera(c, frames):
    scene = bpy.context.scene
    data = bpy.data.cameras.new("Camera")
    data.lens = c["lens"]
    cam = link(bpy.data.objects.new("Camera", data))
    scene.camera = cam
    target = empty("alvo_camera", c["target"])
    start, goal = Vector(c["location"]), Vector(c["target"])
    cam.location = start
    aim(cam, target)
    preset, amount = c.get("preset"), c.get("amount")
    if preset == "orbit":
        pivot = empty("pivo_camera", goal)
        cam.parent, cam.location = pivot, start - goal
        half = math.radians(amount) / 2
        for f, a in ((1, -half), (frames, half)):
            pivot.rotation_euler.z = a
            pivot.keyframe_insert("rotation_euler", frame=f)
        ease(pivot, "smooth")
    elif preset in ("dolly", "push_in"):
        for f, k in ((1, 1 + amount), (frames, 1.0)):
            cam.location = goal + (start - goal) * k
            cam.keyframe_insert("location", frame=f)
        ease(cam, "smooth" if preset == "dolly" else "ease_out")
    elif preset == "pan":
        side = (goal - start).cross(Vector((0, 0, 1))).normalized() * amount / 2
        for f, k in ((1, -1), (frames, 1)):
            cam.location, target.location = start + side * k, goal + side * k
            cam.keyframe_insert("location", frame=f)
            target.keyframe_insert("location", frame=f)
        ease(cam, "smooth")
        ease(target, "smooth")
    for k in c["keyframes"]:
        for key, obj, path in (("location", cam, "location"), ("target", target, "location"), ("lens", data, "lens")):
            if key in k:
                setattr(obj, path, k[key])
                obj.keyframe_insert(path, frame=k["frame"])
    if c["keyframes"]:
        for block in (cam, target, data):
            ease(block, c["easing"])
    if c.get("dof"):
        data.dof.use_dof = True
        data.dof.aperture_fstop = c["dof"]["fstop"]
        data.dof.focus_distance = c["dof"].get("distance") or (goal - start).length


# ---------------------------------------------------------------------------- modos
def stats():
    scene = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()
    return {"objects": [{"name": o.name, "type": o.type} for o in scene.objects],
            "materials": [m.name for m in bpy.data.materials if m.users],
            "instances": sum(1 for i in deps.object_instances if i.is_instance),
            "frame_start": scene.frame_start, "frame_end": scene.frame_end,
            "size": [scene.render.resolution_x, scene.render.resolution_y], "fps": scene.render.fps}


def engine_setup(engine, samples, gpu):
    scene = bpy.context.scene
    if engine == "cycles":
        scene.render.engine = "CYCLES"
        scene.cycles.samples = samples or 64
        scene.cycles.use_denoising = True
        device = "CPU"
        if gpu:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for kind in ("OPTIX", "CUDA"):
                try:
                    prefs.compute_device_type = kind
                    prefs.refresh_devices()
                except (TypeError, RuntimeError):
                    continue
                if any(d.type == kind for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = d.type == kind
                    device = "GPU"
                    break
        scene.cycles.device = device
        return device
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = samples or 32
    return "EEVEE"


def render_frame(path, fmt, alpha):
    r = bpy.context.scene.render
    r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "OPEN_EXR" if fmt == "exr" else "PNG"
    r.image_settings.color_mode = "RGBA" if alpha else "RGB"
    r.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def build(job):
    spec = job["spec"]
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    for block in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.worlds):
        for item in list(block):
            block.remove(item)
    scene = bpy.context.scene
    r = scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = *spec["size"], 100
    r.fps, r.fps_base = spec["fps"], 1
    frames = spec["frames"]
    scene.frame_start, scene.frame_end = 1, frames
    r.film_transparent = spec["transparent"]
    scene.view_settings.view_transform = {"agx": "AgX", "standard": "Standard"}[spec["view"]]
    world(spec["world"])
    mats = {name: material(name, m) for name, m in spec["materials"].items()}
    objs = {}
    for s in spec["objects"]:
        objs[s["name"]] = make_object(s, mats, frames)
    has_physics = physics(objs, spec["objects"], spec["physics"], frames)
    for s in spec["objects"]:
        obj = objs[s["name"]]
        if s["keyframes"]:
            animate(obj, s, mats)
        if s.get("visible"):
            visibility(obj, s["visible"], frames)
    for s in spec["scatter"]:
        scatter(s, objs)
    for s in spec["radial"]:
        objs[s["name"]] = radial(s, objs, frames)
    for s in spec["rigs"]:
        rig(s, objs, mats, frames)
    for s in spec["particles"]:
        particles(s, objs, frames)
    lights(spec["lights"])
    camera(spec["camera"], frames)
    scene.frame_set(1)
    if has_physics or spec["particles"]:
        bpy.ops.ptcache.bake_all(bake=True)
    engine_setup("eevee", None, False)
    try:
        bpy.ops.file.pack_all()
    except RuntimeError as exc:
        WARN.append(f"Nem todos os arquivos externos foram embutidos: {exc}")
    scene.frame_set(job["preview_frame"])
    out = stats()
    r.filepath = "//render_"
    bpy.ops.wm.save_as_mainfile(filepath=job["blend"], check_existing=False, compress=True)
    if job.get("preview"):
        r.resolution_percentage = job["preview_scale"]
        scene.eevee.taa_render_samples = 16
        render_frame(job["preview"], "png", spec["transparent"])
    return out


def mute_file_outputs():
    """Um .blend de terceiros não pode gravar arquivos fora da pasta de saída durante o render."""
    for ng in bpy.data.node_groups:
        for n in list(ng.nodes):
            if n.bl_idname == "CompositorNodeOutputFile":
                ng.nodes.remove(n)
                WARN.append("Nó 'File Output' do compositor removido nesta execução")


def render(job):
    scene = bpy.context.scene
    r = scene.render
    mute_file_outputs()
    if scene.camera is None:
        raise RuntimeError("O .blend não tem câmera ativa.")
    w, h = (max(2, round(v * job["scale"] / 100 / 2) * 2) for v in (r.resolution_x, r.resolution_y))
    r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100
    device = engine_setup(job["engine"], job["samples"], job["gpu"])
    fmt = job["fmt"]
    if fmt in ("webm_alpha", "mov_alpha"):
        r.film_transparent = True
    elif fmt == "mp4":
        r.film_transparent = False
    alpha = r.film_transparent
    first = scene.frame_start if job["start"] is None else job["start"]
    last = scene.frame_end if job["end"] is None else job["end"]
    if job["still"] is not None:
        first = last = job["still"]
    if last < first or last - first + 1 > job["max_frames"]:
        raise RuntimeError(f"Intervalo de quadros inválido: {first}..{last} (máximo {job['max_frames']} quadros)")
    ext = "exr" if fmt == "exr" else "png"
    step = 1 / (r.fps / r.fps_base)
    # simulações sem cache precisam passar pelos quadros anteriores
    for f in range(scene.frame_start, first):
        scene.frame_set(f)
    for i, f in enumerate(range(first, last + 1), 1):
        scene.frame_set(f)
        try:
            render_frame(Path(job["frames_dir"]) / f"f{i:05d}.{ext}", fmt, alpha)
        except RuntimeError:
            if device != "GPU":
                raise
            device = scene.cycles.device = "CPU"
            WARN.append("GPU falhou no Cycles; continuando na CPU")
            render_frame(Path(job["frames_dir"]) / f"f{i:05d}.{ext}", fmt, alpha)
    return {"frames": last - first + 1, "size": [w, h], "fps": 1 / step, "device": device, "alpha": alpha}


def inspect(job):
    missing = []
    for kind, blocks in (("imagem", bpy.data.images), ("fonte", bpy.data.fonts), ("som", bpy.data.sounds),
                         ("biblioteca", bpy.data.libraries), ("cache", bpy.data.cache_files),
                         ("clipe", bpy.data.movieclips), ("volume", bpy.data.volumes)):
        for b in blocks:
            path = getattr(b, "filepath", "")
            if not path or path == "<builtin>" or getattr(b, "packed_file", None):
                continue
            if kind == "imagem" and b.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED"):
                continue
            if not os.path.exists(bpy.path.abspath(path, library=getattr(b, "library", None))):
                missing.append({"type": kind, "name": b.name, "path": path})
    animated = []
    for o in bpy.data.objects:
        curves = [fc for block in (o, o.data) if block for fc in fcurves(block)]
        if curves:
            animated.append({"object": o.name, "channels": sorted({fc.data_path for fc in curves})})
    drivers = sum(len(o.animation_data.drivers) for o in bpy.data.objects if o.animation_data)
    scenes = [{"name": s.name, "objects": len(s.objects), "frame_start": s.frame_start, "frame_end": s.frame_end,
               "fps": s.render.fps / s.render.fps_base, "size": [s.render.resolution_x, s.render.resolution_y],
               "camera": s.camera.name if s.camera else None, "engine": s.render.engine} for s in bpy.data.scenes]
    return stats() | {"scenes": scenes, "animation": animated, "missing_files": missing,
                      "embedded_texts": [t.name for t in bpy.data.texts], "drivers": drivers,
                      "armatures": [{"name": a.name, "bones": len(a.bones)} for a in bpy.data.armatures],
                      "node_groups": [g.name for g in bpy.data.node_groups]}


def export(job):
    scene = bpy.context.scene
    fmt, target = job["fmt"], job["target"]
    # instâncias de Geometry Nodes viram malha real; protótipos ocultos não são exportados
    for ng in [g for g in bpy.data.node_groups if g.bl_idname == "GeometryNodeTree"]:
        for out in [n for n in ng.nodes if n.type == "GROUP_OUTPUT"]:
            for lk in list(out.inputs[0].links):
                node = ng.nodes.new("GeometryNodeRealizeInstances")
                ng.links.new(lk.from_socket, node.inputs["Geometry"])
                ng.links.new(node.outputs["Geometry"], out.inputs[0])
    scene.frame_set(scene.frame_end)  # contadores e revelações no estado final
    update()
    animated = {o for o in scene.objects if o.animation_data and o.animation_data.action}
    # primeiro converte (os protótipos ainda precisam existir), depois remove os ocultos
    for o in [o for o in scene.objects if (o in animated or not o.hide_render)
              and (o.type in ("CURVE", "FONT") or any(m.type == "NODES" for m in o.modifiers))]:
        o.hide_viewport = False
        to_mesh(o)
    for o in [o for o in scene.objects if o.hide_render and o not in animated]:
        bpy.data.objects.remove(o)
    update()
    if any(o.rigid_body and o.rigid_body.type == "ACTIVE" for o in scene.objects):
        WARN.append("A simulação de física não é exportada como animação")
    deps = bpy.context.evaluated_depsgraph_get()
    meshes = 0
    for o in scene.objects:
        if o.type == "MESH":
            data = o.evaluated_get(deps).to_mesh()
            meshes += bool(len(data.polygons))
    if not meshes:
        raise RuntimeError("A cena não tem geometria para exportar.")
    if fmt in ("glb", "gltf"):
        bpy.ops.export_scene.gltf(filepath=target, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE",
                                  use_renderable=True, export_apply=True)
    elif fmt == "obj":
        bpy.ops.wm.obj_export(filepath=target, apply_modifiers=True, path_mode="COPY")
    else:
        bpy.ops.export_scene.fbx(filepath=target, use_mesh_modifiers=True, path_mode="COPY", embed_textures=True)
    return {"meshes_exported": meshes}


def verify(job):
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    target = job["target"]
    if target.endswith((".glb", ".gltf")):
        bpy.ops.import_scene.gltf(filepath=target)
    elif target.endswith(".obj"):
        bpy.ops.wm.obj_import(filepath=target)
    else:
        bpy.ops.import_scene.fbx(filepath=target)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and o.data.polygons]
    return {"objects": len(bpy.context.scene.objects), "meshes": len(meshes),
            "polygons": sum(len(o.data.polygons) for o in meshes)}


def main():
    job_file, report_file = sys.argv[sys.argv.index("--") + 1:][:2]
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    mode = {"build": build, "render": render, "inspect": inspect, "export": export, "verify": verify}[job["mode"]]
    try:
        out = mode(job) | {"warnings": WARN}
    except Exception as exc:
        Path(report_file).write_text(json.dumps({"error": str(exc)[:500]}), encoding="utf-8")
        raise
    Path(report_file).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


main()
