import bpy,sys,os,glob
src,out=sys.argv[sys.argv.index('--')+1:]
os.makedirs(out,exist_ok=True)
for f in sorted(glob.glob(src+'/*.glb')):
    name=os.path.basename(f)[:-4]
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=f)
        bpy.ops.wm.usd_export(filepath=os.path.join(out,name+'.usdz'),export_textures=True,generate_preview_surface=True,export_materials=True,export_animation=False,export_lights=False,export_cameras=False,evaluation_mode='RENDER')
        print('OKUSDZ',name,round(os.path.getsize(os.path.join(out,name+'.usdz'))/1e6,1),flush=True)
    except Exception as e:
        print('FAILUSDZ',name,e,flush=True)
