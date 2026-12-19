import bpy, os, traceback
out = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "out", "smoke"))
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=False)  # default cube + camera + light
sc = bpy.context.scene
sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 320, 240, 100
cube = bpy.data.objects["Cube"]
cube.shape_key_add(name="Basis")
inf = cube.shape_key_add(name="Inflate")
for d, v in zip(inf.data, cube.data.vertices):
    d.co = v.co * 1.5
inf.value = 0.0
inf.keyframe_insert("value", frame=1)
inf.value = 1.0
inf.keyframe_insert("value", frame=2)
sc.frame_set(2)
assert inf.value == 1.0, inf.value

sc.render.engine = "BLENDER_WORKBENCH"
for f in (1, 2):
    sc.frame_set(f)
    sc.render.filepath = os.path.join(out, f"f_{f:04d}.png")
    bpy.ops.render.render(write_still=True)

# Cycles CPU bake on a UV-unwrapped cube (shape keys removed: baking is unrelated)
bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
bc = bpy.context.object
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project()
bpy.ops.object.mode_set(mode="OBJECT")
img = bpy.data.images.new("bake", 256, 256)
mat = bpy.data.materials.new("m"); mat.use_nodes = True
n = mat.node_tree.nodes.new("ShaderNodeTexImage"); n.image = img
mat.node_tree.nodes.active = n
bc.data.materials.append(mat)
sc.render.engine = "CYCLES"; sc.cycles.device = "CPU"; sc.cycles.samples = 4
bc.select_set(True); bpy.context.view_layer.objects.active = bc
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"})
img.filepath_raw = os.path.join(out, "bake.png"); img.file_format = "PNG"; img.save()

# EEVEE: engine id differs per version, so pick it from the enum
ids = [e.identifier for e in sc.render.bl_rna.properties["engine"].enum_items]
ev = next(i for i in ids if i.startswith("BLENDER_EEVEE"))
try:
    sc.render.engine = ev
    sc.frame_set(1)
    sc.render.filepath = os.path.join(out, "eevee.png")
    bpy.ops.render.render(write_still=True)
    assert os.path.exists(sc.render.filepath)
    res = f"PASS engine={ev}"
except Exception:
    res = f"FAIL engine={ev}\n" + traceback.format_exc()
open(os.path.join(out, "eevee.txt"), "w").write(res + "\n")
print("EEVEE:", res)
