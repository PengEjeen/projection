import bpy,json
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.obj_import(filepath="/home/pengejeen/projection/out/blender_test/sofa_rest.obj")
o=bpy.context.selected_objects[0]; m=o.data
uv=m.uv_layers[0].data; us=[l.uv[0] for l in uv]; vs=[l.uv[1] for l in uv]
print("REIMPORT",json.dumps({"verts":len(m.vertices),"faces":len(m.polygons),"uv_layers":len(m.uv_layers),"uv_bounds":[min(us),min(vs),max(us),max(vs)],"dims":[round(x,4) for x in o.dimensions]}))
