# USDZ copies for iPhone AR

The "See it in your space" button on Explore opens Apple Quick Look on iPhone, which needs a
USDZ file per model. They live in `docs/assets/models/ar/`, listed in `index.json` there; a
model that is not in the list falls back to converting on the phone, which usually fails.

To make them again after adding models (needs Node and Blender):

1. In a scratch folder: `npm install @gltf-transform/core @gltf-transform/extensions @gltf-transform/functions meshoptimizer sharp`, copy `prep.mjs` there.
2. `node prep.mjs <repo>/docs/assets/models plain` unpacks meshopt and WebP, caps each model at 60,000 triangles and 1536 px textures.
3. `Blender -b --factory-startup --python conv.py -- plain out` writes one `.usdz` per model.
4. Copy `out/*.usdz` into `docs/assets/models/ar/` and rewrite `index.json` as the sorted list of names without the extension.
