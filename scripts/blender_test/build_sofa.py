# PLACEHOLDER sofa: all dimensions are placeholders (real sofa unknown).
import bpy, bmesh, math, json, sys
from mathutils import Vector, Matrix
OUT="/home/pengejeen/projection/out/blender_test/"
bpy.ops.wm.read_factory_settings(use_empty=True)
sc=bpy.context.scene
# boxes: (name, min, max)  PLACEHOLDER dims, W=2.0 D=0.9 H=0.85
boxes=[("seat",(-0.7,-0.45,0.15),(0.7,0.45,0.45)),
       ("back",(-0.7,0.25,0.45),(0.7,0.45,0.85)),
       ("armL",(-1.0,-0.45,0.0),(-0.7,0.45,0.6)),
       ("armR",(0.7,-0.45,0.0),(1.0,0.45,0.6))]
bm=bmesh.new()
uvl=bm.loops.layers.uv.new("UVMap")
tag=bm.verts.layers.int.new("part")
cols,rows=6,4; m=0.01
for bi,(n,a,b) in enumerate(boxes):
    v=[bm.verts.new((x,y,z)) for z in (a[2],b[2]) for y in (a[1],b[1]) for x in (a[0],b[0])]
    for vv in v: vv[tag]=bi
    # index = x + 2*y + 4*z
    quads=[(0,2,3,1),(4,5,7,6),(0,1,5,4),(2,6,7,3),(0,4,6,2),(1,3,7,5)] # -z,+z,-y,+y,-x,+x
    for fi,q in enumerate(quads):
        f=bm.faces.new([v[i] for i in q])
        cx,cy=fi,bi
        u0,u1=cx/cols+m/cols*2, (cx+1)/cols-m/cols*2
        v0,v1=cy/rows+m/rows*2, (cy+1)/rows-m/rows*2
        for l,(uu,vv_) in zip(f.loops,[(u0,v0),(u1,v0),(u1,v1),(u0,v1)]):
            l[uvl].uv=(uu,vv_)
bmesh.ops.recalc_face_normals(bm,faces=bm.faces)
me=bpy.data.meshes.new("SofaMesh"); bm.to_mesh(me)
parts=[v[tag] if False else 0 for v in []]
bm.verts.ensure_lookup_table()
part=[v[tag] for v in bm.verts]; bm.free()
ob=bpy.data.objects.new("PlaceholderSofa",me); sc.collection.objects.link(ob)
mat=bpy.data.materials.new("SofaMat"); mat.use_nodes=True
mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value=(0.15,0.25,0.55,1)
me.materials.append(mat)
# shape keys
ob.shape_key_add(name="Basis",from_mix=False)
inf=ob.shape_key_add(name="Inflate",from_mix=False)
col=ob.shape_key_add(name="Collapse",from_mix=False)
for v in me.vertices:
    inf.data[v.index].co=v.co+v.normal*0.05
ang=math.radians(15)
for v in me.vertices:
    p=Vector(v.co); bi=part[v.index]
    if bi==0 and p.z>0.3: p.z-=0.12
    elif bi==1:
        piv=Vector((0,0.35,0.45)); d=p-piv
        # lean back = top moves toward +y
        y=d.y*math.cos(ang)-d.z*math.sin(ang)*-1*-1
        d2=Vector((d.x, d.y*math.cos(ang)-d.z*math.sin(ang), d.y*math.sin(ang)+d.z*math.cos(ang)))
        p=piv+d2; p.z-=0.12
    elif bi in (2,3) and p.z>0.3:
        s=-1 if bi==2 else 1
        p.x+=s*0.10; p.z-=0.05
    col.data[v.index].co=p
# animation
sc.render.fps=24; sc.frame_start=1; sc.frame_end=120
for key,pts in ((inf,[(1,0),(30,1),(60,0),(120,0)]),(col,[(1,0),(60,0),(90,1),(120,1)])):
    for f,val in pts:
        key.value=val; key.keyframe_insert("value",frame=f)
# floor, camera, light
bpy.ops.mesh.primitive_plane_add(size=8,location=(0,0,0))
fl=bpy.context.object; fm=bpy.data.materials.new("Floor"); fm.use_nodes=True
fm.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value=(0.6,0.6,0.6,1); fl.data.materials.append(fm)
tgt=bpy.data.objects.new("Target",None); sc.collection.objects.link(tgt); tgt.location=(0,0,0.4)
cam=bpy.data.objects.new("Cam",bpy.data.cameras.new("Cam")); sc.collection.objects.link(cam)
cam.location=(3.0,-4.0,1.9)
c=cam.constraints.new('TRACK_TO'); c.target=tgt; c.track_axis='TRACK_NEGATIVE_Z'; c.up_axis='UP_Y'
sc.camera=cam
sun=bpy.data.objects.new("Sun",bpy.data.lights.new("Sun",'SUN')); sc.collection.objects.link(sun)
sun.data.energy=4; sun.rotation_euler=(math.radians(50),math.radians(10),math.radians(30))
sc.world=bpy.data.worlds.new("W"); sc.world.use_nodes=True
sc.world.node_tree.nodes["Background"].inputs[0].default_value=(0.5,0.55,0.6,1)
sc.world.node_tree.nodes["Background"].inputs[1].default_value=1.0
eng=[e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items]
print("ENGINES",eng)
eevee=[e for e in eng if "EEVEE" in e][0]
sc.render.engine=eevee
sc.render.resolution_x=640; sc.render.resolution_y=360; sc.render.resolution_percentage=100
sc.render.image_settings.file_format='PNG'
bpy.ops.wm.save_as_mainfile(filepath=OUT+"sofa.blend")
# ---- verification
deps=bpy.context.evaluated_depsgraph_get()
def bbox():
    d=bpy.context.evaluated_depsgraph_get(); e=ob.evaluated_get(d); m_=e.to_mesh()
    ws=[ob.matrix_world@v.co for v in m_.vertices]; e.to_mesh_clear()
    return [[round(min(w[i] for w in ws),4) for i in range(3)],[round(max(w[i] for w in ws),4) for i in range(3)]]
res={"verts":len(me.vertices),"faces":len(me.polygons)}
sc.frame_set(1); res["bbox_f1"]=bbox()
res["keys"]={}
for f in (1,30,60,90,120):
    sc.frame_set(f); res["keys"][f]={"Inflate":round(inf.value,4),"Collapse":round(col.value,4)}
    if f==30: res["bbox_f30"]=bbox()
    if f==120: res["bbox_f120"]=bbox()
# UV
uv=me.uv_layers[0].data
us=[l.uv[0] for l in uv]; vs=[l.uv[1] for l in uv]
res["uv_bounds"]=[min(us),min(vs),max(us),max(vs)]
rects=[]
for p in me.polygons:
    pu=[uv[i].uv for i in p.loop_indices]
    rects.append((min(q[0] for q in pu),min(q[1] for q in pu),max(q[0] for q in pu),max(q[1] for q in pu)))
ov=0
for i in range(len(rects)):
    for j in range(i+1,len(rects)):
        a,b=rects[i],rects[j]
        if a[0]<b[2]-1e-9 and b[0]<a[2]-1e-9 and a[1]<b[3]-1e-9 and b[1]<a[3]-1e-9: ov+=1
res["uv_overlapping_face_pairs"]=ov
# rest-pose OBJ (all keys 0)
sc.frame_set(1)
for o in bpy.data.objects: o.select_set(False)
ob.select_set(True); bpy.context.view_layer.objects.active=ob
r=bpy.ops.wm.obj_export(filepath=OUT+"sofa_rest.obj",export_selected_objects=True,export_uv=True,export_normals=True,export_materials=False)
assert 'FINISHED' in r
# render
for f in range(1,121,4):
    sc.frame_set(f); sc.render.filepath=OUT+"frames/f%03d.png"%f
    bpy.ops.render.render(write_still=True)
res["engine"]=sc.render.engine
print("RESULT",json.dumps(res))
