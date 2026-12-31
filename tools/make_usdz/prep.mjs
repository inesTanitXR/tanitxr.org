import { NodeIO } from '@gltf-transform/core';
import { ALL_EXTENSIONS } from '@gltf-transform/extensions';
import { dequantize, weld, simplify, flatten, join } from '@gltf-transform/functions';
import { MeshoptSimplifier } from 'meshoptimizer';
import { MeshoptDecoder, MeshoptEncoder } from 'meshoptimizer';
import sharp from 'sharp';
import fs from 'fs'; import path from 'path';
const src = process.argv[2], out = process.argv[3]; const CAP = 60000;
await MeshoptDecoder.ready; await MeshoptEncoder.ready;
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({ 'meshopt.decoder': MeshoptDecoder, 'meshopt.encoder': MeshoptEncoder });
fs.mkdirSync(out, { recursive: true });
for (const f of fs.readdirSync(src).filter(f => f.endsWith('.glb'))) {
  try {
    const doc = await io.read(path.join(src, f));
    await doc.transform(dequantize());
    let tris=0; for (const m of doc.getRoot().listMeshes()) for (const p of m.listPrimitives()) { const i=p.getIndices(); tris += (i? i.getCount(): p.getAttribute('POSITION').getCount())/3; }
    if (tris > CAP) { await MeshoptSimplifier.ready; await doc.transform(weld(), simplify({ simplifier: MeshoptSimplifier, ratio: CAP/tris, error: 0.01 })); }
    for (const ext of doc.getRoot().listExtensionsUsed()) {
      if (['EXT_meshopt_compression', 'KHR_mesh_quantization', 'KHR_materials_unlit'].includes(ext.extensionName)) ext.dispose();
    }
    for (const m of doc.getRoot().listMaterials()) { if (m.getMetallicFactor() === 1 && !m.getMetallicRoughnessTexture()) { m.setMetallicFactor(0); m.setRoughnessFactor(1); } }
    for (const t of doc.getRoot().listTextures()) {
      const img = t.getImage(); if (!img) continue;
      let s = sharp(img); const md = await s.metadata();
      if (Math.max(md.width, md.height) > 1536) s = s.resize(1536, 1536, { fit: 'inside' });
      const alpha = md.hasAlpha && !(await sharp(img).stats()).isOpaque;
      if (alpha) { t.setImage(await s.png().toBuffer()); t.setMimeType('image/png'); }
      else { t.setImage(await s.flatten().jpeg({ quality: 78 }).toBuffer()); t.setMimeType('image/jpeg'); }
    }
    for (const ext of doc.getRoot().listExtensionsUsed()) if (ext.extensionName === 'EXT_texture_webp') ext.dispose();
    await io.write(path.join(out, f), doc);
    console.log('ok', f, (fs.statSync(path.join(out, f)).size / 1e6).toFixed(1));
  } catch (e) { console.log('FAIL', f, e.message); }
}
