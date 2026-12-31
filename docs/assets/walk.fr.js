// Tanit XR - The Collection. The simple one.
// One artifact at a time, centred in soft light. Scroll moves to the next, drag turns it.
// No room, no floor, no plinths: nothing for an object to sink into or collide with.
// Real measurements live in the label, where they belong.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';

const CFG = window.WALK_CFG || { items: [] };
const MODEL_BASE = new URL('models/', import.meta.url).href;
// thumbnails are stored as 'assets/img/x.jpg'; resolve them beside this script, not beside
// the page, or a pretty URL like /walk/ turns them into /walk/assets/img/x.jpg
const ASSET_BASE = new URL('./', import.meta.url).href;
const assetUrl = p => p ? new URL(p.replace(/^assets\//, ''), ASSET_BASE).href : '';
// Links in the config are site-root relative, like 'archive/x.html'. The build rewrites
// such paths in real markup but cannot see inside a JSON blob, so from a pretty URL like
// /walk/ they would resolve to /walk/archive/x.html and 404. Resolve them off the root.
const SITE_ROOT = new URL('../', import.meta.url).href;
const AUDIO_BASE = new URL('audio/', import.meta.url).href;
const linkUrl = p => p ? new URL(p, SITE_ROOT).href : '';
const stage = document.getElementById('walk-stage');
const canvas = document.getElementById('walk-canvas');
const cueEl = document.getElementById('rotate-cue');
const sections = [...document.querySelectorAll('.wst[data-i]')];

function useFallback() {
  // the Sketchfab players only start loading now; with a src from the start, 75 hidden
  // viewers would download behind the page and starve the models on a slow connection
  document.querySelectorAll('.wst-fallback iframe[data-src]').forEach(f => { f.src = f.dataset.src; });
  document.body.classList.add('walk-fallback');
  document.querySelectorAll('.wst-fallback').forEach(el => { el.hidden = false; });
}
let gl = null;
// three r169 draws with WebGL2 only; a WebGL1 device gets the Sketchfab players instead
try { gl = canvas.getContext('webgl2'); } catch (e) { gl = null; }
if (!gl || !CFG.items.length) { useFallback(); }
else {
  try { window.WALK_STARTED = true; start(); }
  catch (e) { console.error('walk: could not start', e); useFallback(); }
}

function start() {
  // Every object is shown at one comfortable size; the real measurement is in the label.
  // Nura is a companion, not a ruler: she floats nearby, faces you, and says a line.
  const FIT = 2.15, NURA_H = 1.25;
  // ?class=1: a classroom. Nura never asks for money or a share, the donate button is away,
  // the objects and the stories stay. For teachers who cannot put a page that asks pupils
  // for money in front of a class.
  const CLASS_MODE = /[?&]class=1/.test(location.search);
  if (CLASS_MODE) document.body.classList.add('classroom');
  // ?embed=1: this page inside somebody else's article. The site's own header, nav and footer
  // go away, because a reader should not be able to wander off into Opportunities inside a
  // 600 pixel box, and one link out is added in their place. Everything that makes the thing
  // worth embedding stays, Donate included: an embed in an article is a donation surface.
  const EMBED = /[?&]embed=1/.test(location.search);
  if (EMBED) {
    document.body.classList.add('embed');
    const back = document.getElementById('embed-out');
    if (back) {
      try {                                   // the same object, on the real site, no ?embed
        const u = new URL(location.href);
        u.searchParams.delete('embed');
        back.href = u.toString();
      } catch (e) { back.href = location.origin + location.pathname + location.hash; }
    }
  }
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true,
                                             preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.1;

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
  const narrow = () => camera.aspect < 0.8;
  function homeCamera() {
    camera.fov = narrow() ? 46 : 36;
    camera.updateProjectionMatrix();
    // closer than before: the object is the point, the chrome around it is small now
    if (narrow()) { camera.position.set(0, -0.2, 6.1); camera.lookAt(0, -0.2, 0); }
    else { camera.position.set(0, 0.1, 6.2); camera.lookAt(0, 0, 0); }
  }
  homeCamera();

  // soft, even light from a few directions so any object reads without a set around it
  const amb = new THREE.AmbientLight(0xf3ece0, 1.15);
  const l1 = new THREE.DirectionalLight(0xfff3e0, 1.9); l1.position.set(-4, 5, 6);
  const l2 = new THREE.DirectionalLight(0xe8f0f6, 0.8); l2.position.set(5, 1, -3);
  const l3 = new THREE.DirectionalLight(0xfff6ea, 0.5); l3.position.set(0, -4, 4);
  scene.add(amb, l1, l2, l3);
  // one shaft of light for the entrance, so the first object comes out of the dark
  const shaft = new THREE.SpotLight(0xffe9c4, 90, 14, Math.PI / 9, 0.62, 1.5);
  shaft.position.set(-1.7, 4.4, 3.2);
  scene.add(shaft, shaft.target);
  const LIT = { amb: 1.15, l1: 1.9, l2: 0.8, l3: 0.5 };
  // the page opens straight into the experience; the light just eases up over the first
  // moment so the first object arrives rather than snapping on
  let entryK = 0;

  // a soft shadow beneath, so an object sits in space instead of floating in a void
  const shadowTex = (() => {
    const c = document.createElement('canvas'); c.width = c.height = 256;
    const x = c.getContext('2d');
    const g = x.createRadialGradient(128, 128, 0, 128, 128, 128);
    g.addColorStop(0, 'rgba(92,68,44,.34)');
    g.addColorStop(.55, 'rgba(92,68,44,.11)');
    g.addColorStop(1, 'rgba(92,68,44,0)');
    x.fillStyle = g; x.fillRect(0, 0, 256, 256);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  })();

  const dust = new THREE.Group();
  for (let i = 0; i < 90; i++) {
    const m = new THREE.Mesh(new THREE.SphereGeometry(0.008 + Math.random() * 0.018, 6, 5),
      new THREE.MeshBasicMaterial({ color: 0xffe6bb, transparent: true, opacity: 0.5 }));
    m.position.set((Math.random() - 0.5) * 9, (Math.random() - 0.5) * 6, (Math.random() - 0.5) * 5);
    m.userData.s = 0.1 + Math.random() * 0.35;
    dust.add(m);
  }
  scene.add(dust);

  const slots = CFG.items.map((it, i) => {
    const wrap = new THREE.Group();          // position + fade
    const pivot = new THREE.Group();         // drag turns this
    const shadow = new THREE.Mesh(new THREE.PlaneGeometry(FIT * 1.6, FIT * 1.6),
      new THREE.MeshBasicMaterial({ map: shadowTex, transparent: true, depthWrite: false }));
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.y = -FIT * 0.6;
    wrap.add(pivot, shadow);
    wrap.visible = false;
    scene.add(wrap);
    return { it, i, wrap, pivot, shadow, mats: [], loaded: false, loading: false };
  });

  // ---- Gaussian splats. A splat is not a surface but a cloud of soft points, so it needs its
  // own renderer (Spark, which draws into this same three.js scene). The renderer is about
  // half a megabyte and most visits never reach a splat, so it is imported the first time one
  // comes within reach and not before. Everything else on the page treats the result like any
  // other object: it sits in the same pivot, fades with the same opacity, turns with a drag.
  let sparkLib = null;
  function loadSplat(s) {
    s.loading = true;
    if (!sparkLib) sparkLib = import('@sparkjsdev/spark');
    sparkLib.then(async ({ SplatMesh }) => {
      const mesh = new SplatMesh({ url: MODEL_BASE + s.it.splat });
      await mesh.initialized;
      // .spz (what Scaniverse exports) is written y-up, like this scene. The older formats
      // (.ply, .splat, .ksplat) are written y-down and need standing up.
      const flip = !/\.spz$/i.test(s.it.splat);
      if (flip) mesh.quaternion.set(1, 0, 0, 0);
      const sg = flip ? -1 : 1;
      // A phone capture always carries strays far from the subject, and one of them would
      // shrink the object to a dot if the box were taken from every point. So the box comes
      // from the middle 96 percent along each axis, read from a sample of the points.
      const xs = [], ys = [], zs = [];
      const n = mesh.packedSplats.numSplats || 1, step = Math.max(1, Math.floor(n / 40000));
      mesh.forEachSplat((i, c) => { if (i % step === 0) { xs.push(c.x); ys.push(sg * c.y); zs.push(sg * c.z); } });
      const span = a => {
        if (!a.length) return [-0.5, 0.5];
        a.sort((p, q) => p - q);
        return [a[Math.floor(a.length * 0.02)], a[Math.min(a.length - 1, Math.floor(a.length * 0.98))]];
      };
      const bx = span(xs), by = span(ys), bz = span(zs);
      const size = new THREE.Vector3(bx[1] - bx[0], by[1] - by[0], bz[1] - bz[0]);
      mesh.position.set(-(bx[0] + bx[1]) / 2, -(by[0] + by[1]) / 2, -(bz[0] + bz[1]) / 2);
      const fit = new THREE.Group();
      fit.add(mesh);
      // an unseen box the size of the subject answers the pointer, so hovering does not have
      // to test a million points on every mouse move
      mesh.raycast = () => {};
      const hit = new THREE.Mesh(new THREE.BoxGeometry(size.x || 1, size.y || 1, size.z || 1),
        new THREE.MeshBasicMaterial({ visible: false }));
      fit.add(hit);
      s.fileMax = Math.max(size.x, size.y, size.z) || 1;
      const k = FIT / s.fileMax;
      fit.scale.setScalar(k);
      if (s.it.rotate) {
        const r = s.it.rotate;
        fit.rotation.set((r[0] || 0) * Math.PI / 180, (r[1] || 0) * Math.PI / 180,
                         (r[2] || 0) * Math.PI / 180);
      }
      s.fit = fit; s.splatMesh = mesh;
      s.fitH = size.y * k; s.fitMin = -s.fitH / 2;
      const ratio = s.fitH / (Math.max(size.x, size.z, 0.001) * k);
      s.tilt = s.it.tilt !== undefined ? s.it.tilt * Math.PI / 180
             : ratio >= 0.8 ? 0 : clamp((1 - ratio) * 0.65, 0, 0.6);
      if (onPhone() && !roomMode) s.pivot.rotation.x = s.tilt;
      // the fades write .opacity on every material of an object; this stands in for one
      s.mats.push({ get opacity() { return mesh.opacity; }, set opacity(v) { mesh.opacity = v; },
                    side: THREE.FrontSide, needsUpdate: false });
      mesh.opacity = 0;
      s.pivot.add(fit);
      s.loaded = true; s.loading = false;
      placeIfInRoom(s);
      if (s.i === 0) document.body.classList.add('first-loaded');
    }).catch(e => {
      console.warn('walk: splat did not load', s.it.slug, e);
      s.loading = false; s.dead = true;       // do not ask again on every scroll
    });
  }

  const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  function load(s) {
    if (!s || s.loaded || s.loading || s.dead) return;
    if (s.it.splat) { loadSplat(s); return; }
    s.loading = true;
    loader.load(MODEL_BASE + s.it.slug + '.glb', (gltf) => {
      const o = gltf.scene;
      o.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(o);
      const size = box.getSize(new THREE.Vector3());
      const mid = box.getCenter(new THREE.Vector3());
      o.position.set(-mid.x, -mid.y, -mid.z);            // centred on itself
      const fit = new THREE.Group();
      fit.add(o);
      s.fileMax = Math.max(size.x, size.y, size.z) || 1;
      s.fit = fit;
      fit.scale.setScalar(FIT / s.fileMax);
      if (s.it.rotate) {
        const r = s.it.rotate;
        fit.rotation.set((r[0] || 0) * Math.PI / 180, (r[1] || 0) * Math.PI / 180,
                         (r[2] || 0) * Math.PI / 180);
      } else if (size.y < 0.08 * Math.max(size.x, size.z)) {   // only truly flat: mosaics, rugs, slabs
        // a mosaic, rug or slab scanned lying flat: stand it up so its face looks at you.
        // Ines: stood up this way both mosaics hung upside down, birds and rabbit on their
        // heads, so it is then turned a half circle in the picture plane.
        fit.rotation.x = -Math.PI / 2;
        fit.rotateOnWorldAxis(new THREE.Vector3(0, 0, 1), Math.PI);
        s.stood = true;
      }
      // the real fitted extent, after any turn, so a piece can stand exactly on a plinth
      fit.updateMatrixWorld(true);
      const fb = new THREE.Box3().setFromObject(fit);
      s.fitH = fb.max.y - fb.min.y;
      s.fitMin = fb.min.y;
      // Ines: a phone only turns things sideways now, so a bowl, a basin or a row of low
      // stelae would never show its top. Anything wider than it is tall starts tipped a
      // little towards you there, the flatter the more, up to about 35 degrees; a statue or
      // a column stands straight. A "tilt" in degrees on the object overrides the guess.
      const wide = Math.max(fb.max.x - fb.min.x, fb.max.z - fb.min.z, 0.001);
      const ratio = s.fitH / wide;
      s.tilt = s.it.tilt !== undefined ? s.it.tilt * Math.PI / 180
             : (s.stood || ratio >= 0.8) ? 0 : clamp((1 - ratio) * 0.65, 0, 0.6);
      if (onPhone() && !roomMode) s.pivot.rotation.x = s.tilt;
      o.traverse(n => {
        if (!n.isMesh || !n.material) return;
        // scans are exported unlit with light baked into the texture; relighting them
        // without normals renders them black, so leave unlit materials as they are
        if (!n.material.isMeshBasicMaterial && !n.geometry.attributes.normal) {
          n.geometry.computeVertexNormals();
        }
        n.material.transparent = true;
        s.mats.push(n.material);
      });
      s.pivot.add(fit);
      s.loaded = true; s.loading = false;
      placeIfInRoom(s);
      if (s.i === 0) document.body.classList.add('first-loaded');   // lifts the loading glow
    }, undefined, () => {
      s.loading = false;
      const fb = sections[s.i] && sections[s.i].querySelector('.wst-fallback');
      if (fb) {
        const f = fb.querySelector('iframe[data-src]');
        if (f && !f.src) f.src = f.dataset.src;
        fb.hidden = false;
        fb.style.pointerEvents = 'auto';
      }
    });
  }

  // where the pointer is, so Nura can look at it
  const ptr = { x: 0, y: 0, tx: 0, ty: 0, over: false };
  stage.addEventListener('pointermove', e => {
    const r = stage.getBoundingClientRect();
    ptr.tx = clamp(((e.clientX - r.left) / r.width) * 2 - 1, -1, 1);
    ptr.ty = clamp(((e.clientY - r.top) / r.height) * 2 - 1, -1, 1);
  }, { passive: true });
  stage.addEventListener('pointerleave', () => { ptr.tx = 0; ptr.ty = 0; });
  // show the turn cursor only when the pointer is actually over an object
  let hoverRaf = 0;
  stage.addEventListener('pointermove', e => {
    if (hoverRaf) return;
    hoverRaf = requestAnimationFrame(() => {
      hoverRaf = 0;
      if (dragging) return;
      const s = current();
      if (!s || !s.loaded) return;
      const r = stage.getBoundingClientRect();
      ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      camera.updateMatrixWorld();          // the ray needs a current camera matrix
    ray.setFromCamera(ndc, camera);
      stage.classList.toggle('on-object', ray.intersectObject(s.wrap, true).length > 0);
    });
  }, { passive: true });

  // ---- Nura: a companion who floats nearby, faces you, and has something to say
  let nura = null, mixer = null, clips = null, idleAction = null, happyAction = null,
      nuraBaseYaw = 0, flare = 0, glance = 0, watch = 0;
  const nuraHolder = new THREE.Group();
  nuraHolder.position.set(2.15, -0.15, 1.1);
  scene.add(nuraHolder);
  const sparks = new THREE.Group();
  const sparkMat = new THREE.MeshBasicMaterial({ color: 0xffd76a, transparent: true, opacity: .85 });
  for (let i = 0; i < 7; i++) {
    const m = new THREE.Mesh(new THREE.SphereGeometry(0.018 + Math.random() * 0.016, 7, 6), sparkMat);
    m.userData = { a: Math.random() * Math.PI * 2, r: .34 + Math.random() * .3,
                   y: .2 + Math.random() * .9, sp: .5 + Math.random() * .9 };
    sparks.add(m);
  }
  nuraHolder.add(sparks);
  loader.load(MODEL_BASE + 'nura.glb', (gltf) => {
    const o = gltf.scene;
    o.updateMatrixWorld(true);
    const b = new THREE.Box3().setFromObject(o);
    const sz = b.getSize(new THREE.Vector3());
    const c = b.getCenter(new THREE.Vector3());
    o.position.set(-c.x, -b.min.y, -c.z);
    const g = new THREE.Group();
    g.add(o);
    g.scale.setScalar(NURA_H / (sz.y || 1));
    // turn her to face the viewer; CFG.nuraYaw lets this be corrected without a code change
    g.rotation.y = (CFG.nuraYaw != null ? CFG.nuraYaw : 180) * Math.PI / 180;
    nuraBaseYaw = g.rotation.y;
    nuraHolder.add(g);
    nura = g;
    if (gltf.animations && gltf.animations.length) {
      mixer = new THREE.AnimationMixer(o);
      clips = {};
      gltf.animations.forEach(a => { clips[a.name.toLowerCase()] = a; });
      const float = gltf.animations.find(a => /float/i.test(a.name)) || gltf.animations[0];
      idleAction = mixer.clipAction(float);
      idleAction.play();
    }
  }, undefined, () => { /* Nura is optional, the page still works without her */ });

  function beHappy() {
    if (!mixer || !clips) return;
    const c = clips['happy'];
    if (!c || (happyAction && happyAction.isRunning())) return;
    happyAction = mixer.clipAction(c);
    happyAction.setLoop(THREE.LoopOnce, 1);
    happyAction.clampWhenFinished = false;
    happyAction.reset().fadeIn(0.2).play();
    if (idleAction) idleAction.crossFadeTo(happyAction, 0.2, false);
    setTimeout(() => {
      if (idleAction) { idleAction.reset().fadeIn(0.3).play(); }
      if (happyAction) happyAction.fadeOut(0.3);
    }, Math.max(900, c.duration * 1000));
  }

  const bubble = document.getElementById('nura-bubble');
  const bubbleText = document.getElementById('nura-text');
  const bubbleLong = document.getElementById('nura-long');
  const moreBtn = document.getElementById('nura-more');
  const speakBtn = document.getElementById('nura-speak');
  const closeBtn = document.getElementById('nura-close');
  const dot = document.getElementById('nura-dot');
  let speaking = false, bubbleOpen = false, expanded = false;

  let voiceEl = null;
  function sayLine(text, item) {
    hushNura();
    duckMusic(true);
    const it = item || (slots[shown] && slots[shown].it);
    if (it && it.voice) {                          // her own recorded line
      voiceEl = new Audio(AUDIO_BASE + it.voice);
      voiceEl.onended = () => { speaking = false; duckMusic(false); if (speakBtn) speakBtn.classList.remove('on'); };
      voiceEl.onerror = () => { speaking = false; duckMusic(false); if (speakBtn) speakBtn.classList.remove('on'); };
      speaking = true;
      if (speakBtn) speakBtn.classList.add('on');
      voiceEl.play().catch(() => { speaking = false; duckMusic(false); if (speakBtn) speakBtn.classList.remove('on'); });
      return;
    }
    if (!('speechSynthesis' in window) || !text) return;
    const u = new SpeechSynthesisUtterance(text);
    u.rate = 0.98; u.pitch = 1.08;
    u.lang = document.documentElement.lang || 'en';
    u.onend = () => { speaking = false; duckMusic(false); if (speakBtn) speakBtn.classList.remove('on'); };
    speaking = true;
    if (speakBtn) speakBtn.classList.add('on');
    speechSynthesis.speak(u);
  }
  function hushNura() {
    duckMusic(false);
    if (voiceEl) { voiceEl.pause(); voiceEl = null; }
    if ('speechSynthesis' in window) speechSynthesis.cancel();
    speaking = false;
    if (speakBtn) speakBtn.classList.remove('on');
  }
  // Bety and Ines, on phones: four things were on screen at once five seconds in. Whenever
  // Nura's bubble is open the body says so, and the volunteer card, the scroll cue and the
  // badge toast stay out of the way. Watching the attribute catches every way a bubble opens.
  if (bubble && window.MutationObserver) {
    const sayTalking = () => document.body.classList.toggle('nura-talking', !bubble.hidden);
    new MutationObserver(sayTalking).observe(bubble, { attributes: true, attributeFilter: ['hidden'] });
    sayTalking();
  }
  function openBubble() {
    sfx('pop');
    const s = slots[shown];
    if (!s || !bubble) return;
    bubbleOpen = true; expanded = false;
    bubble.hidden = false;
    if (moreBtn) { moreBtn.dataset.offer = ''; moreBtn.classList.remove('nb-offer'); }
    if (dot) dot.classList.remove('in');
    if (bubbleText) bubbleText.textContent = s.it.hi || s.it.title;
    if (speakBtn) speakBtn.title = s.it.voice ? 'Écouter Nura' : 'Lire à voix haute';
    if (speakBtn) speakBtn.classList.toggle('real', !!s.it.voice);
    if (bubbleLong) { bubbleLong.textContent = s.it.note || ''; bubbleLong.hidden = true; }
    if (moreBtn) {
      moreBtn.textContent = 'Dis-m’en plus';
      moreBtn.hidden = !(s.it.note && s.it.note !== s.it.hi);
    }
    beHappy();
    flare = 1;
  }
  function closeBubble() {
    bubbleOpen = false;
    if (bubble) bubble.hidden = true;
    hushNura();
  }
  if (closeBtn) closeBtn.addEventListener('click', () => { closeBubble(); if (typeof tourStep !== 'undefined' && tourStep >= 0 && !tourWait) tourDone(); });
  // Ilano, on phones: a bubble Nura opens by herself is too much on a small screen. There
  // she holds it, a "!" appears beside her, and it opens when you tap it. Anything you ask
  // for yourself, by tapping her or an object, still opens at once. Moving on to another
  // object drops what she was holding; it was about the moment, not the object.
  let pendingSay = null, quietCount = 0, quietCloser = 0;
  const openedAt = Date.now();
  const onPhone = () => matchMedia('(max-width:760px)').matches;
  function quietly(open) {
    if (!onPhone() || !dot) { open(); return; }
    // and not more than three of these in the first minute: after that she only has
    // something when you come to her
    if (Date.now() - openedAt < 60000 && ++quietCount > 3) return;
    pendingSay = open;
    dot.classList.add('in', 'ask');
  }
  function dropPending() { pendingSay = null; if (dot) dot.classList.remove('ask'); }
  if (dot) dot.addEventListener('click', () => {
    if (pendingSay) {
      const f = pendingSay; dropPending(); f();
      // what she was holding closes by itself; the X is a small target on a phone
      clearTimeout(quietCloser);
      const said = bubbleText ? bubbleText.textContent : '';
      quietCloser = setTimeout(() => { if (bubbleOpen && bubbleText && bubbleText.textContent === said) closeBubble(); }, 9000);
      return;
    }
    openBubble();
  });
  // the first thing you do here, a turn or a move to another object, is what some of her
  // lines wait for on a phone: nothing lands while you are still just looking
  let onFirstAct = null;
  const firstAct = () => { if (onFirstAct) { const f = onFirstAct; onFirstAct = null; f(); } };
  if (moreBtn) moreBtn.addEventListener('click', () => {
    if (moreBtn.dataset.offer === '1') {          // she offered the demo, you said yes
      moreBtn.dataset.offer = '';
      moreBtn.classList.remove('nb-offer');
      closeBubble();
      goToScanDemo();
      return;
    }
    if (moreBtn.dataset.offer === 'tour') { moreBtn.dataset.offer = ''; moreBtn.classList.remove('nb-offer'); tourAct(); return; }
    if (moreBtn.dataset.offer) {                  // one of her asks, and you said yes
      const n = NUDGES.find(x => x.id === moreBtn.dataset.offer);
      moreBtn.dataset.offer = '';
      moreBtn.classList.remove('nb-offer');
      closeBubble();
      if (n) { if (window.tx) tx('nura_ask_yes', { ask: n.id }); n.act(nudgeItem || slots[shown].it); }
      return;
    }
    expanded = !expanded;
    if (expanded && window.tx) tx('nura_more', { object: slots[shown] && slots[shown].it.slug });
    if (bubbleLong) bubbleLong.hidden = !expanded;
    moreBtn.textContent = expanded ? 'Merci, Nura' : 'Dis-m’en plus';
    // she reads the longer line too, in her own voice where it has been recorded
    const cur = slots[shown];
    if (expanded && cur && cur.it.note) sayLine(cur.it.note, { voice: cur.it.voiceMore });
    else hushNura();
    if (expanded) bump(p => { p.more++; });
  });
  if (speakBtn) speakBtn.addEventListener('click', () => {
    if (speaking) { hushNura(); return; }
    const s = slots[shown];
    if (!s) return;
    sayLine(expanded ? (s.it.hi + ' ' + s.it.note) : (s.it.hi || s.it.title),
            expanded ? { voice: s.it.voiceMore } : undefined);
  });

  // ---- the closing demo: how a scan is actually made, three circles around the object
  const scanPanel = document.getElementById('scan-panel');
  let demoOn = false;
  function goToScanDemo() {
    demoOn = true;                                   // runs around the object you are on
    if (scanPanel) scanPanel.hidden = false;
    closeBubble();
    if (window.tx) tx('scan_demo_opened');
  }
  function endScanDemo() {
    demoOn = false;
    if (scanPanel) scanPanel.hidden = true;
    tourEvent('demo');
  }
  const scanBtn = document.getElementById('scan-entry');
  if (scanBtn) scanBtn.addEventListener('click', () => demoOn ? endScanDemo() : goToScanDemo());
  const scanDone = document.getElementById('scan-done');
  if (scanDone) scanDone.addEventListener('click', endScanDemo);
  addEventListener('keydown', e => { if (e.key === 'Escape' && demoOn) endScanDemo(); });
  let scanT = 0, scanTarget = 0, phone = null, demoObj = null, demoAngle = 0, demoY = 0;
  const demo = new THREE.Group();
  demo.visible = false;
  scene.add(demo);

  const RINGS = [-0.75, 0.05, 0.85];                 // low pass, eye level, high pass
  RINGS.forEach(y => {
    const pts = [];
    for (let i = 0; i <= 96; i++) {
      const a = (i / 96) * Math.PI * 2;
      pts.push(new THREE.Vector3(Math.cos(a) * 1.75, y, Math.sin(a) * 1.75));
    }
    const geo = new THREE.BufferGeometry().setFromPoints(pts);
    const line = new THREE.Line(geo, new THREE.LineDashedMaterial({
      color: 0xa35f3f, dashSize: 0.1, gapSize: 0.08, transparent: true, opacity: 0.55 }));
    line.computeLineDistances();
    demo.add(line);
  });

  (function buildPhone() {
    phone = new THREE.Group();
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.15, 0.3, 0.022),
      new THREE.MeshStandardMaterial({ color: 0x2e2724, roughness: 0.42, metalness: 0.25 }));
    const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.128, 0.265),
      new THREE.MeshBasicMaterial({ color: 0xbfd8e6 }));
    screen.position.z = -0.013;
    screen.rotation.y = Math.PI;                     // the screen faces the object
    const lens = new THREE.Mesh(new THREE.CircleGeometry(0.023, 18),
      new THREE.MeshStandardMaterial({ color: 0x14110d, roughness: 0.3 }));
    lens.position.set(0.042, 0.09, 0.013);
    phone.add(body, screen, lens);
    demo.add(phone);
  })();

  // three bodies of work, each with its own switch: scanned in Tunisia, made by volunteers, and
  // on a class day the scans the students just sent in (tools/class_drop.py), at the very end
  function trackOf(it) { return it.away ? 'away' : it.cls ? 'class' : (it.real ? 'scans' : 'made'); }
  function jumpTo(pred) {
    const i = CFG.items.findIndex(pred);
    if (i < 0 || !sections[i]) return;
    // this can be forty screens away, which a smooth scroll never finishes in time
    target = i;
    cursor = i;
    scrollTo({ top: midOf(sections[i]), behavior: 'instant' });
    readScroll();
  }
  // a persistent switch between the two bodies of work, not a gate in front of them
  document.querySelectorAll('.tsw').forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll('.tsw').forEach(o => {
      o.classList.toggle('on', o === b);
      o.setAttribute('aria-pressed', o === b ? 'true' : 'false');
    });
    const tr = b.dataset.track;
    jumpTo(it => trackOf(it) === tr);
    if (window.tx) tx('track_' + tr);
  }));

  // ---- scroll moves along the list, one object per section
  let cursor = 0, target = 0;
  const midOf = el => el.offsetTop + el.offsetHeight / 2 - innerHeight / 2;
  function readScroll() {
    if (!sections.length) return;
    const y = scrollY;
    if (y <= midOf(sections[0])) target = 0;
    else if (y >= midOf(sections[sections.length - 1])) target = sections.length - 1;
    else for (let i = 0; i < sections.length - 1; i++) {
      const a = midOf(sections[i]), b = midOf(sections[i + 1]);
      if (y >= a && y <= b) { target = i + (y - a) / (b - a || 1); break; }
    }
    const c = Math.round(target);
    for (let i = c - 1; i <= c + 2; i++) load(slots[i]);
  }
  // Bety: on a phone the object often came to rest half off the screen. When scrolling stops
  // between two objects, settle gently on the nearer one. Never while a finger is down, never
  // in a room, never during the demo.
  let snapT = 0;
  addEventListener('scroll', () => {
    clearTimeout(snapT);
    snapT = setTimeout(() => {
      if (dragging || roomMode || xrMode || demoOn || !sections.length) return;
      const m = midOf(sections[Math.round(target)]);
      const d = Math.abs(scrollY - m);
      if (d > 18 && d < innerHeight * 0.6) scrollTo({ top: m, behavior: 'smooth' });
    }, 180);
  }, { passive: true });

  // A model far from where you are is let go, geometry and textures, and loads again on
  // the way back. Without this a phone that scrolled the whole collection held every model.
  function unload(s) {
    if (!s || !s.loaded || !s.fit) return;
    s.pivot.remove(s.fit);
    s.fit.traverse(n => {
      if (!n.isMesh) return;
      if (n.geometry) n.geometry.dispose();
      (Array.isArray(n.material) ? n.material : [n.material]).forEach(m => {
        if (!m) return;
        for (const k in m) { const v = m[k]; if (v && v.isTexture) v.dispose(); }
        m.dispose();
      });
    });
    if (s.splatMesh) { s.splatMesh.dispose(); s.splatMesh = null; }
    s.fit = null; s.mats = []; s.loaded = false; s.loading = false;
  }

  // ---- drag to turn whichever object is in front
  let dragging = false, lastX = 0, lastY = 0, idle = 0;
  // A finger can mean two things here and the page cannot know which until it has moved a
  // little: turn this object, or scroll past it. It used to assume "turn" from the first
  // event, so a scroll swipe tilted whatever it went past, because the stage allows vertical
  // panning and the browser scrolls AND sends the same movement here. Now nothing turns until
  // the direction is clear. 'x' turns, 'y' means the page is scrolling and we keep out of it.
  // A mouse is never ambiguous, so it starts locked to turning, as before.
  let axis = 'x';
  const AXIS_WAIT = 8;      // pixels of travel before deciding
  const AXIS_BIAS = 1.2;    // a tie goes to scrolling: losing a scroll is worse than a turn
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  const current = () => slots[Math.round(clamp(cursor, 0, slots.length - 1))];
  let pressed = false, downX = 0, downY = 0;
  let claimed = false;
  // Ines's rule for a phone: sideways turns the object, up or down moves to the next or
  // the previous one, and that is all a finger can do here. Every single-finger touch on
  // the stage is ours from the start, so the browser never scrolls under it and nothing
  // gets confused halfway. Two fingers still pinch-zoom the page.
  stage.addEventListener('touchstart', e => {
    if (roomMode || e.touches.length !== 1) { claimed = false; return; }
    claimed = true;
    e.preventDefault();
  }, { passive: false });
  stage.addEventListener('pointerdown', e => {
    dragging = true; pressed = true; idle = 0;
    // in a room the page cannot scroll at all, so a finger there is always looking around
    axis = (e.pointerType === 'touch' && !roomMode) ? null : 'x';
    lastX = downX = e.clientX; lastY = downY = e.clientY;
    stage.classList.add('grabbing');
    moved = 0;
    if (cueEl) { cueEl.classList.remove('show'); cueEl.classList.add('gone'); }
  });
  // A tap, as opposed to a drag, selects. In a gallery room it picks a piece; in the normal
  // view it picks the object under the cursor so Nura can talk about it.
  stage.addEventListener('pointerup', e => {
    if (!pressed) return;
    pressed = false;
    if (Math.abs(e.clientX - downX) > 5 || Math.abs(e.clientY - downY) > 5) return;
    if (roomMode) { pickInRoom(e); return; }
    const r = stage.getBoundingClientRect();
    ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    camera.updateMatrixWorld();
    ray.setFromCamera(ndc, camera);
    if (nura && ray.intersectObject(nuraHolder, true).length) {
      bubbleOpen ? closeBubble() : openBubble();
      return;
    }
    const s = current();
    if (s && s.loaded && ray.intersectObject(s.wrap, true).length) openBubble();
  });
  addEventListener('pointermove', e => {
    if (!dragging) return;
    if (axis === null) {
      const dx = Math.abs(e.clientX - downX), dy = Math.abs(e.clientY - downY);
      if (dx + dy < AXIS_WAIT) { lastX = e.clientX; lastY = e.clientY; return; }
      // on the object the benefit of the doubt goes to turning; on the background, to scrolling
      axis = dx > dy * (claimed ? 0.8 : AXIS_BIAS) ? 'x' : 'y';
      lastX = e.clientX; lastY = e.clientY;      // start from here, so nothing jumps
      return;
    }
    if (axis === 'y') {
      // We claimed this touch at touchstart so the browser is not scrolling. If the finger
      // went up or down anyway, scroll for it, so a swipe on the object still moves you on.
      if (claimed) lastY = e.clientY;
      return;
    }
    moved += Math.abs(e.clientX - lastX);
    if (moved > 8 && window.cueTurned) cueTurned();
    if (moved > 24 && !turned) {
      turned = true;
      firstAct();
      if (window.tx) tx('collection_rotate');
      bump(p => { p.rotated++; });
      maybeOfferDemo();
      maybeReact();
    }
    const s = roomMode ? roomFocus : current();
    if (s) {
      s.pivot.rotation.y += (e.clientX - lastX) * 0.01;
      if (!claimed) s.pivot.rotation.x = clamp(s.pivot.rotation.x + (e.clientY - lastY) * 0.005, -0.7, 0.7);
    } else if (roomMode) {                    // look around the room
      roomYawT -= (e.clientX - lastX) * 0.005;
      roomPitchT = clamp(roomPitchT + (e.clientY - lastY) * 0.003, -0.35, 0.3);
    }
    lastX = e.clientX; lastY = e.clientY;
  }, { passive: true });
  const stopDrag = () => {
    // a vertical swipe on the object is one swipe, one object: up for the next, down for the
    // one before. Scrolling it by hand had no momentum, so the snap pulled it straight back.
    if (dragging && claimed && axis === 'y' && Math.abs(lastY - downY) > 60) {
      // Ines: leaving a place by swiping was a struggle. Step out first, in the same gesture,
      // rather than leaving it to the scroll that follows.
      if (inside) stepOutside();
      jump(lastY < downY ? 1 : -1);
    }
    claimed = false;
    dragging = false;
    stage.classList.remove('grabbing');
  };
  addEventListener('pointerup', stopDrag);
  addEventListener('pointercancel', stopDrag);

  // ---- the label follows whichever object is in front
  const uiTitle = document.getElementById('wf-title');
  const uiId = document.getElementById('wf-id');
  const uiSave = document.getElementById('wf-save');
  const uiRecord = document.getElementById('wf-record');
  const SAVED = 'tanitxr.saved';
  const readSaved = () => { try { return JSON.parse(localStorage.getItem(SAVED) || '[]'); }
                            catch (e) { return []; } };
  const writeSaved = l => { try { localStorage.setItem(SAVED, JSON.stringify(l)); }
                            catch (e) { /* private mode */ } };

  // ---- where it was scanned: one OpenStreetMap tile, the pin at the exact spot, a link out
  const mapA = document.getElementById('wf-map');
  const mapImg = document.getElementById('wf-map-img');
  const mapPin = document.querySelector('.wf-pin');
  function paintMap(it) {
    if (!mapA) return;
    if (!it.gps) { mapA.hidden = true; return; }
    const [lat, lon] = it.gps, z = 15, n = Math.pow(2, z);
    const xf = (lon + 180) / 360 * n;
    const la = lat * Math.PI / 180;
    const yf = (1 - Math.log(Math.tan(la) + 1 / Math.cos(la)) / Math.PI) / 2 * n;
    const x = Math.floor(xf), y = Math.floor(yf);
    const px = (xf - x) * 256, py = (yf - y) * 256;
    mapImg.src = 'https://tile.openstreetmap.org/' + z + '/' + x + '/' + y + '.png';
    // slide the tile so the pin sits in the middle of the little window
    mapImg.style.left = (32 - px) + 'px';
    mapImg.style.top = (22 - py) + 'px';
    mapPin.style.left = '32px'; mapPin.style.top = '22px';
    mapA.href = 'https://www.openstreetmap.org/?mlat=' + lat + '&mlon=' + lon + '#map=17/' + lat + '/' + lon;
    mapA.hidden = false;
  }

  // ---- how many people have seen and saved this object, from the public counter, so the
  // page itself shows the numbers a report would ask for. Silent until analytics is on.
  const statsEl = document.getElementById('wf-stats');
  const statCache = {};
  // count, the total number of views, not count_unique. "Seen 8 times" was ambiguous, so the
  // label says views outright. Saves are not shown: a save lives in one browser's storage
  // until it is cleared, so it measures nothing anybody should be judged on.
  function counter(path) {
    if (!CFG.gc) return Promise.resolve(null);
    if (!statCache[path]) {
      statCache[path] = fetch('https://' + CFG.gc + '.goatcounter.com/counter/' + path + '.json')
        .then(r => r.ok ? r.json() : null)
        .then(j => j ? (parseInt(String(j.count).replace(/\D/g, ''), 10) || 0) : null)
        .catch(() => null);
    }
    return statCache[path];
  }
  // An exact count next to an object is only worth showing once it is worth reading. Eight
  // views reads as nobody is looking; a hundred reads as a hundred. So nothing is shown until
  // the object passes a mark, and then the mark is what is shown, not the exact figure.
  function milestone(n) {
    let m = 0;
    for (const step of [100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000, 100000]) {
      if (n >= step) m = step;
    }
    return m;
  }

  // The Collection's own view count, the way a video has one: every visit, not every visitor,
  // read live so it is right now rather than right at the last build.
  // How many times this has been opened. Our own counter, because GoatCounter records one
  // hit per visitor per day by design: opening the Collection again today does not move its
  // number, so it counts people, not views. Where our counter is not reachable the page falls
  // back to GoatCounter's figure and says plainly that it is people, not views.


  function paintStats(it) {
    if (!statsEl) return;
    if (!CFG.gc) { statsEl.hidden = true; return; }
    counter('collection_view/' + it.slug).then((v) => {
      if (!slots[shown] || slots[shown].it.slug !== it.slug) return;
      const m = milestone(v || 0);
      statsEl.textContent = m ? 'vu ' + m.toLocaleString() + '+ fois' : '';
      statsEl.hidden = !m;
    });
  }

  // ---- paint(): everything that has to change when a different object comes to the front.
  // This is the hinge of the page, so keep it in one place.
  let shown = -1, turned = false, moved = 0;
  function paint(i) {
    const s = slots[i];
    if (!s || shown === i) return;
    const wasShown = shown;
    shown = i;
    const it = s.it;
    if (wasShown >= 0) { sfx('whoosh'); dropPending(); firstAct(); }

    if (uiTitle) uiTitle.textContent = it.title;
    if (uiId) uiId.textContent = [it.place, it.size].filter(Boolean).join(' \u00b7 ');
    if (uiRecord) uiRecord.href = linkUrl(it.href || 'archive.html');
    const by = document.getElementById('wf-by');
    if (by) {
      by.innerHTML = creditHtml(it.credit || '');
      // on a phone the volunteer's card is folded into their line: a small photo that opens
      // their room, instead of a card sliding over the object
      const p = it.person;
      if (p && p.photo && onPhone()) {
        by.insertAdjacentHTML('afterbegin', '<button type="button" class="wf-ava" data-who="'
          + escHtml(p.name) + '" aria-label="' + escHtml(p.name) + '"><img src="' + assetUrl(p.photo) + '" alt=""></button>');
      }
    }
    paintSave(it);
    paintInside(it);
    document.body.classList.toggle('wf-on-splat', !!it.splat);
    document.body.classList.toggle('wf-away', !!it.away);   // phones: no track is lit, so all three pills would show   // a splat cannot go to AR, so the button steps aside
    paintMap(it);
    paintStats(it);

    // the switch follows where you actually are
    document.querySelectorAll('.tsw').forEach(b =>
      b.classList.toggle('on', b.dataset.track === trackOf(it)));

    // Nura goes quiet on a new object and glances over at it
    if (cameo) cameo.hidden = true;
    clearTimeout(cameoTimer);
    if (!(tourStep >= 0 && bubbleOpen && tourBubbleSlug === it.slug)) closeBubble();
    if (dot) dot.classList.add('in');
    glance = 1.6;
    showCameo(it);

    paintStrip();
    bump(p => {
      if (!p.seen.includes(it.slug)) p.seen.push(it.slug);
      if (it.real && it.place && !p.places.includes(it.place)) p.places.push(it.place);
    });
    if (window.tx) tx('collection_view', { object: it.slug });
    window.dispatchEvent(new CustomEvent('tanitxr:view', { detail: it.slug }));
    try { history.replaceState(null, '', '#' + it.slug); } catch (e) { /* Safari rate limit */ }
    maybeNudge(it);
  }

  // ---- badges: a quiet scavenger hunt through the collection
  // ---- sound. Small cues and a quiet background, all made in the browser, nothing
  // downloaded. One tap turns it all off, and the choice is remembered.
  let audioCtx = null, music = null, gestured = false;
  const SOUND_KEY = 'tanitxr.sound';
  let soundOn = true;
  try { soundOn = localStorage.getItem(SOUND_KEY) !== 'off'; } catch (e) { /* private mode */ }
  function actx() {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    return audioCtx;
  }
  function tone(c, f, t0, dur, peak, type, dest) {
    const o = c.createOscillator(), g = c.createGain();
    o.type = type; o.frequency.value = f;
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(peak, t0 + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    o.connect(g).connect(dest || c.destination);
    o.start(t0); o.stop(t0 + dur + 0.05);
  }
  function sfx(kind) {
    if (!soundOn || !gestured) return;
    try {
      const c = actx(), now = c.currentTime;
      if (kind === 'badge') [523.25, 659.25, 783.99].forEach((f, i) => tone(c, f, now + i * 0.11, 0.5, 0.14, 'sine'));
      else if (kind === 'save') [659.25, 783.99].forEach((f, i) => tone(c, f, now + i * 0.11, 0.5, 0.13, 'sine'));
      else if (kind === 'tap') tone(c, 987.77, now, 0.14, 0.09, 'triangle');
      else if (kind === 'pop') {                     // a bubble opening: one quick upward blip
        const o = c.createOscillator(), g = c.createGain();
        o.type = 'sine';
        o.frequency.setValueAtTime(620, now);
        o.frequency.exponentialRampToValueAtTime(1180, now + 0.07);
        g.gain.setValueAtTime(0.0001, now);
        g.gain.exponentialRampToValueAtTime(0.16, now + 0.012);
        g.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);
        o.connect(g).connect(c.destination); o.start(now); o.stop(now + 0.18);
      } else if (kind === 'whoosh') {                // an object arriving: a breath of air
        const n = Math.floor(c.sampleRate * 0.36), buf = c.createBuffer(1, n, c.sampleRate);
        const d = buf.getChannelData(0);
        for (let i = 0; i < n; i++) d[i] = Math.random() * 2 - 1;
        const src = c.createBufferSource(); src.buffer = buf;
        const bp = c.createBiquadFilter(); bp.type = 'bandpass'; bp.Q.value = 0.9;
        bp.frequency.setValueAtTime(300, now);
        bp.frequency.exponentialRampToValueAtTime(1500, now + 0.17);
        bp.frequency.exponentialRampToValueAtTime(450, now + 0.36);
        const g = c.createGain();
        g.gain.setValueAtTime(0.0001, now);
        g.gain.exponentialRampToValueAtTime(0.07, now + 0.08);
        g.gain.exponentialRampToValueAtTime(0.0001, now + 0.36);
        src.connect(bp).connect(g).connect(c.destination); src.start(now); src.stop(now + 0.37);
      }
    } catch (e) { /* no audio here */ }
  }
  const chime = kind => sfx(kind === 'badge' ? 'badge' : 'save');

  // The background: a low drone and sparse plucked notes in maqam Hijaz, the scale under
  // much Tunisian music, generated live so nothing is downloaded and nothing needs a licence.
  // It stands in until a recorded track we have the rights to takes its place.
  const HIJAZ = [146.83, 155.56, 185.0, 196.0, 220.0, 233.08, 261.63, 293.66, 311.13, 369.99, 392.0, 440.0];
  let track = null;
  function duckMusic(on) {
    if (track) track.volume = on ? 0.08 : 0.26;
    if (music && music.duck) music.duck(on);
  }
  function startMusic() {
    if (music || !soundOn || !gestured) return;
    if (stopping) { clearTimeout(stopping); stopping = 0; }
    if (CFG.music && CFG.music.src) {           // a recording we hold the rights to
      try {
        track = new Audio(AUDIO_BASE + CFG.music.src);
        track.loop = true; track.volume = 0.0001;
        track.play().then(() => {
          let v = 0.0001;
          const up = setInterval(() => { v = Math.min(0.26, v + 0.012); track.volume = v; if (v >= 0.26) clearInterval(up); }, 120);
        }).catch(() => { track = null; music = null; });   // refused now, try again on the next tap
        music = { stop() { const t = track; track = null; if (!t) return;
                           const down = setInterval(() => { t.volume = Math.max(0, t.volume - 0.02); if (t.volume <= 0.001) { clearInterval(down); t.pause(); } }, 80); } };
      } catch (e) { music = null; track = null; }
      return;
    }
    try {
      const c = actx();
      const master = c.createGain();
      master.gain.setValueAtTime(0.0001, c.currentTime);
      master.gain.exponentialRampToValueAtTime(0.5, c.currentTime + 5);
      const lp = c.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 1500;
      master.connect(lp).connect(c.destination);
      const drone = [73.42, 73.42 * 1.004, 110.0].map((f, i) => {
        const o = c.createOscillator(), g = c.createGain();
        o.type = i === 2 ? 'sine' : 'triangle'; o.frequency.value = f;
        g.gain.value = i === 2 ? 0.05 : 0.03;
        o.connect(g).connect(master); o.start(); return o;
      });
      let timer = null, last = -1;
      const pluck = () => {
        if (!music) return;
        if (c.state !== 'running') { timer = setTimeout(pluck, 1500); return; }
        let k; do { k = Math.floor(Math.random() * HIJAZ.length); } while (k === last);
        last = k;
        const f = HIJAZ[k], t0 = c.currentTime;
        const o = c.createOscillator(), g = c.createGain(), fl = c.createBiquadFilter();
        o.type = 'sawtooth'; o.frequency.value = f;
        fl.type = 'lowpass';
        fl.frequency.setValueAtTime(f * 6, t0);
        fl.frequency.exponentialRampToValueAtTime(f * 1.5, t0 + 0.9);
        g.gain.setValueAtTime(0.0001, t0);
        g.gain.exponentialRampToValueAtTime(0.1, t0 + 0.008);
        g.gain.exponentialRampToValueAtTime(0.0001, t0 + 1.7);
        o.connect(fl).connect(g).connect(master); o.start(t0); o.stop(t0 + 1.8);
        if (Math.random() < 0.4) tone(c, f * 2, t0 + 0.26, 1.1, 0.025, 'triangle', master);
        timer = setTimeout(pluck, 1900 + Math.random() * 3400);
      };
      music = {
        duck(on) { const t = c.currentTime; master.gain.cancelScheduledValues(t);
                   master.gain.setValueAtTime(Math.max(master.gain.value, 0.0001), t);
                   master.gain.exponentialRampToValueAtTime(on ? 0.15 : 0.5, t + 0.6); },
        stop() {
          clearTimeout(timer);
          const t = c.currentTime;
          master.gain.cancelScheduledValues(t);
          master.gain.setValueAtTime(Math.max(master.gain.value, 0.0001), t);
          master.gain.exponentialRampToValueAtTime(0.0001, t + 1.2);
          setTimeout(() => drone.forEach(o => { try { o.stop(); } catch (e) { /* done */ } }), 1400);
        }
      };
      timer = setTimeout(pluck, 1400);
    } catch (e) { music = null; }
  }
  let stopping = 0;
  function stopMusic() { if (music) { const m = music; music = null; m.stop(); clearTimeout(stopping); stopping = setTimeout(() => { stopping = 0; }, 900); } }
  const sndBtn = document.getElementById('sound-toggle');
  // phones fold the top buttons into one small menu that drives the originals
  const moreBtn2 = document.getElementById('more-toggle'), moreSheet = document.getElementById('more-sheet');
  function paintMore() {
    if (!moreSheet) return;
    moreSheet.querySelectorAll('.ms-track').forEach(x => {
      const orig = document.querySelector('.tsw[data-track="' + x.dataset.track + '"]');
      x.classList.toggle('on', !!(orig && orig.classList.contains('on')));
      if (orig) x.textContent = orig.textContent.replace(/\s+\d+$/, '');
    });
    const snd = moreSheet.querySelector('.ms-sound');
    if (snd) snd.textContent = soundOn ? 'Son : activé' : 'Son : coupé';
    const arRow = moreSheet.querySelector('.ms-ar'), arB = document.getElementById('ar-button');
    if (arRow) arRow.hidden = !(arB && !arB.hidden) || document.body.classList.contains('wf-on-splat');     // only where the phone can actually do it
  }
  if (moreBtn2 && moreSheet) {
    moreBtn2.addEventListener('click', () => {
      const open = moreSheet.hidden;
      moreSheet.hidden = !open; moreBtn2.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) paintMore();
    });
    moreSheet.addEventListener('click', e => {
      const t = e.target.closest('button'); if (!t) return;
      if (t.dataset.track) { const o = document.querySelector('.tsw[data-track="' + t.dataset.track + '"]'); if (o) o.click(); }
      else if (t.dataset.for) { const o = document.getElementById(t.dataset.for); if (o) o.click(); }
      if (t.classList.contains('ms-sound')) { paintMore(); return; }
      moreSheet.hidden = true; moreBtn2.setAttribute('aria-expanded', 'false');
    });
    stage.addEventListener('pointerdown', () => { moreSheet.hidden = true; moreBtn2.setAttribute('aria-expanded', 'false'); });
  }
  function paintSound() {
    if (!sndBtn) return;
    sndBtn.classList.toggle('off', !soundOn);
    sndBtn.setAttribute('aria-pressed', soundOn ? 'true' : 'false');
    const cr = CFG.music && CFG.music.credit ? ' ' + CFG.music.credit : '';
    sndBtn.title = (soundOn ? 'Le son est activé. Touchez pour couper.' : 'Le son est coupé. Touchez pour l’activer.') + cr;
  }
  paintSound();
  if (sndBtn) sndBtn.addEventListener('click', () => {
    soundOn = !soundOn;
    try { localStorage.setItem(SOUND_KEY, soundOn ? 'on' : 'off'); } catch (e) { /* private mode */ }
    paintSound();
    if (soundOn) { gestured = true; startMusic(); sfx('tap'); } else stopMusic();
    if (window.tx) tx('sound_toggle', { on: soundOn });
  });
  // browsers only allow sound after a real gesture, so everything waits for the first one
  const firstGesture = e => {
    // Bety: tapping the speaker started the music here and muted it a moment later in the
    // button's own handler, so the tap looked dead and the next one played two copies.
    if (e && e.target && e.target.closest && e.target.closest('#sound-toggle, #more-sheet')) return;
    gestured = true; startMusic();
    ['pointerdown', 'keydown', 'touchstart'].forEach(ev => removeEventListener(ev, firstGesture));
  };
  ['pointerdown', 'keydown', 'touchstart'].forEach(ev =>
    addEventListener(ev, firstGesture, { passive: true }));

  const PROG = 'tanitxr.progress';
  const BADGES = [
    { id: 'first-turn', icon: '\u21bb', name: 'Premier tour',
      how: 'Faites tourner un objet avec le curseur', test: p => p.rotated >= 1 },
    { id: 'curator', icon: '\u2665', name: 'Conservateur',
      how: 'Aimez cinq objets', test: p => p.saved.length >= 5 },
    { id: 'listener', icon: '\u25cf', name: 'Bonne oreille',
      how: 'Demandez à Nura d’en dire plus sur dix objets', test: p => p.more >= 10 },
    { id: 'surveyor', icon: '\u25c8', name: 'Arpenteur des sites',
      how: 'Voyez un objet de chaque lieu que nous avons numérisé',
      test: p => PLACES.every(pl => p.places.includes(pl)) },
    { id: 'guardian', icon: '\u2691', name: 'Gardien',
      how: 'Partagez un objet pour que d’autres le voient', test: p => p.shared >= 1 },
    { id: 'completionist', icon: '\u2726', name: 'Collection complète',
      how: 'Regardez chaque objet', test: p => p.seen.length >= CFG.items.length },
  ];
  // only the places we scanned on location count as sites; the hand-made shelf is not one
  const PLACES = Array.from(new Set(CFG.items.filter(i => i.real).map(i => i.place).filter(Boolean)));
  const blank = { seen: [], places: [], saved: [], rotated: 0, more: 0, shared: 0, badges: [] };
  const KNOWN = new Set(CFG.items.map(i => i.slug));
  function readProg() {
    let p;
    try { p = Object.assign({}, blank, JSON.parse(localStorage.getItem(PROG) || '{}')); }
    catch (e) { p = Object.assign({}, blank); }
    // objects renamed or retired since an earlier visit must not count towards the total
    if (Array.isArray(p.seen)) p.seen = p.seen.filter(s => KNOWN.has(s));
    if (Array.isArray(p.saved)) p.saved = p.saved.filter(s => KNOWN.has(s));
    return p;
  }
  function writeProg(p) {
    try { localStorage.setItem(PROG, JSON.stringify(p)); } catch (e) { /* private mode */ }
  }
  let badgeNew = false;
  const toast = document.getElementById('badge-toast');
  const toastName = document.getElementById('bt-name');
  let lastBadge = null;
  function award(p) {
    BADGES.forEach(b => {
      if (p.badges.includes(b.id) || !b.test(p)) return;
      p.badges.push(b.id);
      lastBadge = b;
      chime('badge');
      if (onPhone()) {
        // Ines: one less thing landing on a phone. The heart chip shows it has something new
        // and the badge waits in the tray, where the Badges tab opens on it.
        badgeNew = true;
        paintTray();
      } else if (toast && toastName) {
        toast.querySelector('.bt-icon').textContent = b.icon;
        toastName.textContent = b.name;
        const showToast = (tries) => {
          if (narrow() && bubbleOpen && tries > 0) { toast._w = setTimeout(() => showToast(tries - 1), 2000); return; }
          toast.hidden = false;
          clearTimeout(toast._t);
          toast._t = setTimeout(() => { toast.hidden = true; }, narrow() ? 5000 : 9000);
        };
        clearTimeout(toast._w);
        showToast(4);
      }
      if (window.tx) tx('badge_earned', { badge: b.id });
    });
  }
  function roomKey(it) { return it.artist ? 'artist:' + it.artist : 'place:' + it.place; }
  function checkRoomDone(p, it) {
    if (tourStep >= 0) return;                     // the guided visit keeps the floor
    const key = roomKey(it);
    p.rooms = p.rooms || [];
    if (p.rooms.includes(key)) return;
    const members = CFG.items.filter(x => roomKey(x) === key);
    if (members.length < 2 || !members.every(x => p.seen.includes(x.slug))) return;
    p.rooms.push(key);
    flare = 1.6;
    beHappy();
    if (bubble && bubbleText) quietly(() => {
      if (bubbleOpen) return;
      bubbleOpen = true; bubble.hidden = false;
      if (dot) dot.classList.remove('in');
      bubbleText.textContent = it.artist
        ? 'Voilà tout ce que ' + it.artist.split(' ')[0] + ' a réalisé jusqu’ici.'
        : 'Voilà toutes les pièces que nous avons de ' + it.place + '. ' + (CFG.items.length - p.seen.length)
          + ' restantes dans toute la collection.';
      if (bubbleLong) bubbleLong.hidden = true;
      if (moreBtn) moreBtn.hidden = true;
    });
    chime('badge');
    if (window.tx) tx('room_complete', { room: key });
  }
  function bump(fn) {
    const p = readProg();
    fn(p);
    award(p);
    const cur = slots[shown] && slots[shown].it;
    if (cur) checkRoomDone(p, cur);
    writeProg(p);
    paintChip(p);
    paintBadges(p);
  }
  function paintChip(p) {
    p = p || readProg();
    if (chipCount) chipCount.textContent = p.saved.length;
    const prog = document.querySelector('#saved-chip .sc-prog');
    if (prog) prog.textContent = p.seen.length + '/' + CFG.items.length;
    if (chip) chip.style.display = (p.saved.length || p.seen.length > 2) ? '' : 'none';
  }
  function paintBadges(p) {
    p = p || readProg();
    const list = document.getElementById('badge-list');
    if (!list) return;
    list.innerHTML = '';
    BADGES.forEach(b => {
      const got = p.badges.includes(b.id);
      const d = document.createElement('div');
      d.className = 'bd' + (got ? '' : ' verrouillé');
      d.innerHTML = '<span class="bi">' + b.icon + '</span><span><b>' + b.name
        + '</b><span>' + b.how + '</span></span>';
      list.appendChild(d);
    });
  }
  document.querySelectorAll('.st-tab').forEach(tb => tb.addEventListener('click', () => {
    document.querySelectorAll('.st-tab').forEach(o => o.classList.toggle('on', o === tb));
    const badges = tb.dataset.tab === 'badges';
    const sl = document.getElementById('saved-list'), bl = document.getElementById('badge-list');
    if (sl) sl.hidden = badges;
    if (bl) bl.hidden = !badges;
    if (badges) paintBadges();
  }));
  const btClose = document.getElementById('bt-close');
  if (btClose) btClose.addEventListener('click', () => { toast.hidden = true; });
  // LinkedIn cannot be handed a caption or an image by a link, so do the three things a
  // person would otherwise do by hand: save the picture, copy the words, open the composer.
  async function shareToLinkedIn(caption, badge) {
    makePoster(badge);                                   // the picture lands in Downloads
    let copied = false;
    try { await navigator.clipboard.writeText(caption); copied = true; } catch (e) { copied = false; }
    const url = 'https://www.linkedin.com/sharing/share-offsite/?url='
      + encodeURIComponent(location.origin + location.pathname);
    window.open(url, '_blank', 'noopener');
    return copied;
  }
  const btShare = document.getElementById('bt-share');
  if (btShare) btShare.addEventListener('click', async () => {
    const p = readProg(), b = lastBadge;
    toast.hidden = true;
    const pic = await makePoster(b);
    openShare({
      title: b ? b.name : 'Badge obtenu',
      caption: 'J’ai obtenu le badge « ' + (b ? b.name : 'explorer') + ' » dans la '
        + 'collection Tanit XR : ' + p.seen.length + ' sur ' + CFG.items.length + ' objets du patrimoine tunisien, '
        + 'tous numérisés par des bénévoles avec leur téléphone.',
      link: pageLink(),
      picture: pic,
    });
  });

  // ---- introduce each volunteer once, when you first meet their work
  const cameo = document.getElementById('vol-cameo');
  const cameoPhoto = document.getElementById('vc-photo');
  const cameoLine = document.getElementById('vc-line');
  const cameoLink = document.getElementById('vc-link');
  const metPeople = new Set();
  let cameoTimer = null;
  function showCameo(it) {
    if (roomMode || onPhone()) return;      // on a phone the volunteer is in the credit line
    const p = it.person;
    if (!cameo || !p || metPeople.has(p.name)) return;
    metPeople.add(p.name);
    clearTimeout(cameoTimer);
    const forSlug = it.slug;                        // remember which object this belongs to
    cameoTimer = setTimeout(() => {
      if (document.body.classList.contains('demoing')) return;
      // if you have scrolled on, this card would name the wrong person for what is on screen
      const now = slots[shown];
      if (!now || now.it.slug !== forSlug) { metPeople.delete(p.name); return; }
      // Nura is already talking. Two cards in the same corner of a phone read as a fault, so
      // this one waits for another object rather than landing on top of her.
      if (bubbleOpen || (toast && !toast.hidden && narrow())) { metPeople.delete(p.name); return; }
      cameoPhoto.src = assetUrl(p.photo);
      cameoPhoto.alt = p.name;
      cameoLine.textContent = 'C’est moi qui l’ai ' + p.verb + '.';
      const who = document.getElementById('vc-who');
      if (who) who.textContent = p.name;
      cameoLink.href = linkUrl(p.href);
      // Two ways on from here, and they are not the same kind of thing at all: the room keeps
      // you inside the Collection with everything of theirs around you, the profile leaves it
      // for a page on the website. Said in the same words and the same weight, as they were,
      // nobody could tell which was which, and the quieter one was the one that ended the
      // visit. So the room is the button, the profile is a plain link, and each says where it
      // goes. No "what else they made" either: this one optimized the object, she did not
      // make it, which is a distinction the rest of the site is careful about.
      const roomBtn = document.getElementById('vc-room');
      const first = p.name.split(' ')[0];
      if (roomBtn) {
        const n = CFG.items.filter(x => inRoomOf(x, p.name)).length;
        roomBtn.hidden = n < 2;
        roomBtn.textContent = 'Voir les ' + n + ' ensemble dans une salle';
        roomBtn.onclick = () => {
          cameo.hidden = true;
          openRoom(p.name);            // the real room: everything of theirs in one space
        };
      }
      cameoLink.textContent = first + "'s page";
      cameo.hidden = false;
      if (narrow()) { clearTimeout(cameoTimer); cameoTimer = setTimeout(() => { cameo.hidden = true; }, 6500); }
      if (window.tx) tx('volunteer_cameo', { person: p.name });
    }, 1400);
  }


  // ---- the one thing nothing told anybody: that this page scrolls.
  // Shown a few seconds after the first object has settled, to anybody who has not scrolled
  // yet, and taken away for good the moment they do. It never comes back in that visit.
  // It used to skip anybody who had been through the Collection before, which made it
  // invisible to Ines and to every returning visitor. That check earned nothing: you only
  // see this by sitting still for nearly four seconds, and somebody who knows the page
  // scrolls has scrolled long before then.
  // ---- The two signs. Ines: "both should show up when needed, when the user doesn't rotate
  // for a while or doesn't scroll for a while." So neither is tied to the first seconds of a
  // visit, to the address bar or to where the page was opened, which is what kept the swipe
  // sign from ever appearing on a reload. The ring comes whenever the object in front has sat
  // unturned for a few seconds, the swipe pill whenever the page has sat unscrolled a little
  // longer, and each goes the moment you do the thing it asks for, and comes back later.
  (function cues() {
    const scue = document.getElementById('scroll-cue');
    const now = () => performance.now();
    let lastTurn = now(), lastScroll = now();
    const RING_AFTER = 5000;
    const SWIPE_AFTER = innerWidth <= 760 ? 7000 : 9000;
    // on a phone the label is a sheet across the bottom and the object fills the middle, so
    // the pill is placed in the band between them rather than at a guessed height
    const place = () => {
      if (!scue) return;
      if (innerWidth > 760) { scue.style.bottom = ''; scue.style.top = ''; return; }
      const panel = document.querySelector('.wf-panel');
      if (!panel) return;
      const gap = Math.max(10, innerHeight - panel.getBoundingClientRect().top + 12);
      scue.style.top = 'auto';
      scue.style.bottom = gap + 'px';
    };
    let ringOn = false, swipeOn = false, hideT = 0;
    const ring = on => {
      if (!cueEl || ringOn === on) return;
      ringOn = on;
      cueEl.classList.toggle('show', on);
      cueEl.classList.toggle('gone', !on);
    };
    const swipe = on => {
      if (!scue || swipeOn === on) return;
      swipeOn = on;
      clearTimeout(hideT);
      if (on) { place(); scue.hidden = false; void scue.offsetWidth; scue.classList.add('in'); }
      else { scue.classList.remove('in'); hideT = setTimeout(() => { if (!swipeOn) scue.hidden = true; }, 700); }
    };
    window.cueTurned = () => { lastTurn = now(); ring(false); };
    const scrolled = () => { lastScroll = now(); swipe(false); };
    addEventListener('scroll', scrolled, { passive: true });
    addEventListener('wheel', scrolled, { passive: true });
    addEventListener('keydown', e => { if (/^Arrow|Page|Home|End| $/.test(e.key)) scrolled(); });
    addEventListener('resize', place);
    setInterval(() => {
      const busy = dragging || roomMode || xrMode || demoOn || inside
        || document.body.classList.contains('at-end') || document.body.classList.contains('walk-fallback');
      if (busy) { ring(false); swipe(false); return; }
      const t = now();
      if (swipeOn) place();                     // the sheet under it does not hold still
      ring(t - lastTurn > RING_AFTER && t - lastScroll > 1500);
      swipe(t - lastScroll > SWIPE_AFTER && t - lastTurn > 2500);
    }, 300);
  })();

  // ---- Standing inside a place, rather than looking at it from across the street.
  // Five of these scans are not objects: the underground passageways are 16 by 20 metres, the
  // sacred niche at Zaghouan 13 by 11. Shown like everything else they are a grey lump you
  // orbit. This puts the model at its real size with the camera in the middle of it at eye
  // height, so dragging looks around instead of turning a thing. Nothing about the camera rig
  // changes: the model is scaled and moved, which is the same thing seen from inside, and the
  // walls are made double sided because from within you are looking at their backs.
  const insideBtn = document.getElementById('wf-inside');
  const EYE = 1.6;                       // where a person's eyes are, in metres
  let inside = null;

  function canGoInside(it) {
    // wide enough to be a place, and tall enough to stand up in. Neapolis is 7 metres across
    // but only 1.6 high, so standing in it would put your eyes above its walls.
    return !!(it && (it.real || it.away) && it.dims
              && Math.max(it.dims[0], it.dims[2]) >= 6 && it.dims[1] >= 2.2);
  }

  function paintInside(it) {
    if (!insideBtn) return;
    insideBtn.hidden = !canGoInside(it);
    insideBtn.textContent = inside ? 'Ressortir' : 'Entrer';
  }

  function stepInside(s) {
    if (!s || !s.loaded || inside || !canGoInside(s.it)) return;
    const it = s.it;
    // how many metres one unit of the file is: we know the height in both, so divide
    const tall = new THREE.Box3().setFromObject(s.fit).getSize(new THREE.Vector3()).y / s.fit.scale.y;
    const perUnit = (it.dims[1] || 1) / (tall || 1);
    inside = {
      s,
      scale: s.fit.scale.x,
      wrapScale: s.wrap.scale.x,
      pos: s.wrap.position.clone(),
      rot: { x: s.pivot.rotation.x, y: s.pivot.rotation.y },
      fov: camera.fov,
      shadow: s.shadow.visible,
      sides: s.mats.map(m => m.side),
    };
    s.fit.scale.setScalar(perUnit);
    s.wrap.scale.setScalar(1);
    // drop the room so the camera, which never moves, sits at eye height in the middle of it
    s.wrap.position.set(camera.position.x, camera.position.y - EYE + it.dims[1] / 2, camera.position.z);
    s.pivot.rotation.set(0, 0, 0);
    s.shadow.visible = false;
    s.mats.forEach(m => { m.side = THREE.DoubleSide; m.needsUpdate = true; });
    camera.fov = 72;                     // an interior needs a wider eye than an object does
    camera.updateProjectionMatrix();
    document.body.classList.add('in-place');
    if (nuraHolder) nuraHolder.visible = false;
    paintInside(it);
    if (window.tx) tx('stepped_inside', { object: it.slug });
  }

  function stepOutside() {
    if (!inside) return;
    const { s } = inside;
    s.fit.scale.setScalar(inside.scale);
    s.wrap.scale.setScalar(inside.wrapScale);
    s.wrap.position.copy(inside.pos);
    s.pivot.rotation.set(inside.rot.x, inside.rot.y, 0);
    s.shadow.visible = inside.shadow;
    s.mats.forEach((m, i) => { m.side = inside.sides[i]; m.needsUpdate = true; });
    camera.fov = inside.fov;
    camera.updateProjectionMatrix();
    document.body.classList.remove('in-place');
    if (nuraHolder) nuraHolder.visible = true;
    const was = s.it;
    inside = null;
    paintInside(was);
  }

  if (insideBtn) {
    insideBtn.addEventListener('click', () => {
      if (inside) { stepOutside(); return; }
      stepInside(current());
    });
  }
  // scrolling on to another object leaves the room behind
  addEventListener('scroll', () => { if (inside) stepOutside(); }, { passive: true });
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && inside) stepOutside(); });
  addEventListener('resize', () => { if (inside) stepOutside(); });   // the camera is re-aimed on resize

  // ---- the Love button, its label, and the one-time offer of the scan demo.
  // The word is Love, not Save: the heart was always a heart, and Save promises the object
  // will be waiting later, which is a promise browser storage does not keep. The stored key
  // and the counted event are still called saved, so the numbers stay comparable.
  // These definitions were lost in an earlier refactor while their call sites survived,
  // which threw ReferenceError and stopped the scene from ever drawing.
  function paintSave(it) {
    if (!uiSave) return;
    const on = it && it.slug ? readSaved().includes(it.slug) : false;
    uiSave.classList.toggle('on', on);
    // the word is its own span so a phone can show the heart alone and still read the word
    // to a screen reader
    uiSave.innerHTML = '<span class="wf-word">' + (on ? 'Aimé' : 'Aimer') + '</span> ' + (on ? '\u2665' : '\u2661');
  }
  if (uiSave) uiSave.addEventListener('click', () => {
    const s0 = slots[shown];
    if (!s0) return;
    const l = readSaved(), i = l.indexOf(s0.it.slug);
    i >= 0 ? l.splice(i, 1) : l.push(s0.it.slug);
    writeSaved(l);
    paintSave(s0.it);
    paintTray();
    if (i < 0) chime('save');
    bump(p => { p.saved = l.slice(); });
    if (window.tx && i < 0) tx('collection_save', { object: s0.it.slug });
  });

  const shareBtn = document.getElementById('wf-share');
  if (shareBtn) shareBtn.addEventListener('click', async () => {
    const s0 = slots[shown];
    if (!s0) return;
    const pic = await makePoster();
    openShare({
      title: 'Partagez pour le protéger',
      // a scan and a hand-made piece deserve different words
      caption: s0.it.away
        ? s0.it.title + ', numérisé par un bénévole de Tanit XR. Partagez-le pour aider à protéger des lieux comme celui-ci.'
        : s0.it.real
        ? s0.it.title + ', numérisé en Tunisie par les bénévoles de Tanit XR pour qu’il ne soit jamais perdu. Partagez-le pour aider à le protéger.'
        : s0.it.title + ', modélisé par ' + (s0.it.artist || 'un bénévole de Tanit XR') + ' pour le musée virtuel de Tanit XR. '
          + 'Des bénévoles de Tunisie et du monde entier apprennent la culture tunisienne ensemble et créent des pièces qui s’en inspirent. Partagez-la pour aider le musée à grandir.',
      link: pageLink() + '#' + s0.it.slug,
      picture: pic,
    });
    bump(p => { p.shared++; });
  });

  // She offers the demo once, after you have turned a few things, and never nags again.
  const OFFERED = 'tanitxr.demoOffered';
  function maybeOfferDemo() {
    let done = false;
    try { done = localStorage.getItem(OFFERED) === '1'; } catch (e) { done = true; }
    if (done || readProg().rotated < 3 || !bubble || tourStep >= 0) return;
    try { localStorage.setItem(OFFERED, '1'); } catch (e) { /* private mode */ }
    quietly(() => {
    if (bubbleOpen) return;              // Bety: bubbles were landing on top of each other
    bubbleOpen = true;
    bubble.hidden = false;
    if (dot) dot.classList.remove('in');
    if (bubbleText) bubbleText.textContent = 'Vous voulez voir comment nous les fabriquons ?';
    if (bubbleLong) bubbleLong.hidden = true;
    if (moreBtn) {
      moreBtn.textContent = 'Montre-moi';
      moreBtn.hidden = false;
      moreBtn.classList.add('nb-offer');
      moreBtn.dataset.offer = '1';
    }
    beHappy();
    flare = 1;
    });
  }


  // ---- she notices you turning things: a word at the second and the sixth object you turn,
  // gone by itself, never over a line she is already saying
  const REACTIONS = [
    'Regarde l’arrière maintenant. Un bénévole en a fait tout le tour avec un téléphone.',
    'Prends le temps des détails. La texture, ce sont les photos du téléphone, assemblées.',
    'Chaque face est vraie. Rien ici n’a été inventé pour combler un trou.',
  ];
  let reactTimer = null;
  function maybeReact() {
    if (CLASS_MODE || !bubble || bubbleOpen || demoOn || roomMode || xrMode || tourStep >= 0) return;
    let n = 0;
    try { n = +(sessionStorage.getItem('tanitxr.turned') || 0) + 1; sessionStorage.setItem('tanitxr.turned', n); }
    catch (e) { return; }
    const idx = n === 2 ? 0 : n === 6 ? 1 : n === 14 ? 2 : -1;
    if (idx < 0) return;
    quietly(() => {
    if (bubbleOpen) return;              // Bety: bubbles were landing on top of each other
    bubbleOpen = true;
    bubble.hidden = false;
    if (dot) dot.classList.remove('in');
    if (bubbleText) bubbleText.textContent = REACTIONS[idx];
    if (bubbleLong) bubbleLong.hidden = true;
    if (moreBtn) { moreBtn.hidden = true; moreBtn.dataset.offer = ''; }
    beHappy(); flare = 1;
    clearTimeout(reactTimer);
    reactTimer = setTimeout(() => { if (bubbleOpen && bubbleText && REACTIONS.includes(bubbleText.textContent)) closeBubble(); }, 7000);
    });
  }

  // ---- Nura asks, now and then: share, donate, join, subscribe, save, a gallery, a headset.
  // Never before you have seen a few objects, never two asks close together, never the same
  // ask twice in a visit, and at most four in a visit. One line, one button.
  function friendThumbs() {
    const cur = slots[shown] && slots[shown].it.slug;
    const picks = readProg().seen.slice().reverse().filter(s => s !== cur)
      .map(s => CFG.items.find(i => i.slug === s)).filter(i => i && i.thumb).slice(0, 3);
    if (picks.length < 2) return '';
    return '<div class="nb-picks">' + picks.map(i =>
      '<button class="nb-pick" data-slug="' + i.slug + '"><img src="' + assetUrl(i.thumb) + '" alt="">'
      + '<span>' + i.title.replace(/[<>&]/g, '') + '</span></button>').join('') + '</div>';
  }
  const NUDGES = [
    { id: 'friend', when: () => friendThumbs() !== '', btn: null, html: friendThumbs,
      line: () => 'Lequel dois-je montrer à ton ami ? Touche-le et je prépare la carte.',
      act: () => {} },
    { id: 'share', when: () => true, btn: 'Partager',
      line: () => 'Vous connaissez quelqu’un qui aimerait celui-ci ? Partagez-le. Chaque partage le garde vivant.',
      act: () => { const b = document.getElementById('wf-share'); if (b) b.click(); } },
    { id: 'donate', when: () => true, btn: 'Faire un don',
      line: () => 'Tout ici est gratuit et fait par des bénévoles. Si cela compte pour vous, un petit don permet de continuer.',
      act: () => window.open(CFG.links.donate, '_blank', 'noopener') },
    { id: 'gallery', when: it => !!it.artist && CFG.items.filter(x => x.artist === it.artist).length > 2, btn: 'Visiter la galerie',
      line: it => 'C’est l’une des ' + CFG.items.filter(x => x.artist === it.artist).length + ' pièces que ' + it.artist.split(' ')[0] + ' a réalisées. Vous voulez les voir toutes ensemble ?',
      act: it => openRoom(it.artist) },
    { id: 'volunteer', when: () => true, btn: 'Rejoignez-nous',
      line: () => 'Nous faisons cela chaque jeudi, ensemble, depuis quatre continents. Vous pourriez être des nôtres.',
      act: () => { location.href = linkUrl(CFG.links.volunteer); } },
    { id: 'newsletter', when: () => true, btn: 'S’abonner',
      line: () => 'Toutes les deux semaines, nous envoyons des bourses et des appels à candidatures pour artistes et créateurs XR. Vous les voulez dans votre boîte mail ?',
      act: () => { location.href = linkUrl(CFG.links.newsletter); } },
    { id: 'save', when: () => readSaved().length === 0, btn: 'Aimer celui-ci',
      line: () => 'Si l’un d’eux vous touche, appuyez sur Aimer. Ils se rassemblent au même endroit pour vous.',
      act: () => { if (uiSave) uiSave.click(); } },
    { id: 'vr', when: () => !!document.getElementById('vr-button'), btn: 'Le voir en VR',
      line: () => 'Vous pouvez vous tenir à côté de celui-ci dans votre casque.',
      act: () => { const b = document.getElementById('vr-button'); if (b) b.click(); } },
  ];
  const NUDGED = 'tanitxr.nudged';
  let nudgeLast = -99, nudgeCount = 0, nudgeItem = null;
  function nudgedIds() { try { return JSON.parse(sessionStorage.getItem(NUDGED) || '[]'); } catch (e) { return []; } }
  function maybeNudge(it) {
    if (CLASS_MODE) return;
    if (!bubble || bubbleOpen || demoOn || roomMode || xrMode || tourStep >= 0) return;
    const seen = readProg().seen.length;
    if (seen < 4 || seen - nudgeLast < 6 || nudgeCount >= 4) return;
    if (Math.random() < 0.4) return;                 // not on a rhythm you can feel
    const done = nudgedIds();
    const n = NUDGES.find(x => !done.includes(x.id) && x.when(it));
    if (!n) return;
    nudgeLast = seen; nudgeCount++; nudgeItem = it;
    try { sessionStorage.setItem(NUDGED, JSON.stringify(done.concat(n.id))); } catch (e) { /* private mode */ }
    quietly(() => {
    if (bubbleOpen) return;              // Bety: bubbles were landing on top of each other
    bubbleOpen = true;
    bubble.hidden = false;
    if (dot) dot.classList.remove('in');
    if (bubbleText) bubbleText.textContent = n.line(it);
    if (bubbleLong) {
      bubbleLong.hidden = true;
      if (n.html) {
        bubbleLong.innerHTML = n.html();
        bubbleLong.hidden = false;
        bubbleLong.querySelectorAll('.nb-pick').forEach(b => b.addEventListener('click', () => {
          if (window.tx) tx('nura_ask_yes', { ask: n.id });
          closeBubble();
          goTo(b.dataset.slug);
          setTimeout(() => { const sh = document.getElementById('wf-share'); if (sh) sh.click(); }, 1100);
        }));
      }
    }
    if (moreBtn) {
      moreBtn.textContent = n.btn || '';
      moreBtn.hidden = !n.btn;
      moreBtn.classList.toggle('nb-offer', !!n.btn);
      moreBtn.dataset.offer = n.btn ? n.id : '';
    }
    beHappy(); flare = 1; sfx('pop');
    if (window.tx) tx('nura_ask', { ask: n.id });
    });
  }


  // ---- the guided visit, for the link we send to donors and partners: ?tour=1
  // Nura walks a first-time visitor through five stops in about four minutes: a scan and
  // how it is made, a volunteer's piece and her gallery, the city the sea gave back, the
  // museum being built, and what a donation does. Close her bubble at any point to stop.
  let TOUR_ON = /[?&]tour=1/.test(location.search) || /tour/.test(location.hash);
  // the flag lives for the visit: a redirect or reload keeps it, finishing or closing ends it
  try {
    if (TOUR_ON) sessionStorage.setItem('tanitxr.tour', '1');
    else TOUR_ON = sessionStorage.getItem('tanitxr.tour') === '1';
  } catch (e) { /* private mode */ }
  const tourDone = () => { tourStep = -1; clearTimeout(tourTimer); try { sessionStorage.setItem('tanitxr.tour', 'done'); } catch (e) { /* private mode */ } };
  let tourStep = -1, tourWait = null, tourTimer = null, tourBubbleSlug = null;
  const findSlot = pred => slots.find(s => pred(s.it));
  const TOUR = [
    { pick: it => it.slug.startsWith('tanit-stela'),
      line: 'Bienvenue. Je suis Nura. Laissez-moi vous montrer ce qu’une centaine de bénévoles ont construit avec leur téléphone. Cette pierre a été posée à Carthage il y a plus de deux mille ans. Un bénévole l’a numérisée en quelques minutes.',
      btn: 'Comment numérise-t-on une pierre ?', act: 'demo' },
    { pick: it => it.artist === 'Rachel West',
      line: 'Tout ici n’est pas une numérisation. Rachel n’est jamais allée en Tunisie. Elle a appris son histoire lors de nos appels du jeudi et a modélisé ceci pour notre musée. Chaque bénévole a sa propre galerie.',
      btn: "Visit Rachel’s gallery", act: 'room' },
    { pick: it => it.slug.includes('neapolis'),
      line: 'En janvier, une tempête a mis au jour cette cité antique pendant quelques jours. Un bénévole a rejoint la plage et l’a numérisée avant que la mer ne la reprenne. C’est le seul relevé 3D qui existe. Voilà pourquoi nous nous pressons.',
      btn: 'Suivant', act: 'next' },
    { pick: it => it.slug === 'patrick-museum-main-hall',
      line: 'Les bénévoles construisent un musée entier pour ces objets, salle après salle, sur leur temps libre. Patrick a modélisé cette salle, d’autres la meublent.',
      btn: 'Suivant', act: 'next' },
    { pick: it => it.slug.startsWith('tanit-stela'),
      line: (CFG.stats ? CFG.stats.scans + ' numérisations, ' + CFG.stats.sites + ' sites, ' + CFG.stats.volunteers
              + ' bénévoles sur quatre continents, et pas une seule personne payée. '
            : 'Des numérisations, des sites, des bénévoles sur quatre continents, et pas une seule personne payée. ')
            + 'Tout ce que vous avez vu est gratuit, pour toujours. Voilà ce que fait votre soutien.',
      btn: null, act: 'end' },
  ];
  function tourBubble(step) {
    if (!bubble) return;
    bubbleOpen = true;
    bubble.hidden = false;
    if (dot) dot.classList.remove('in');
    if (bubbleText) bubbleText.textContent = step.line;
    if (bubbleLong) {
      if (step.act === 'end') {
        bubbleLong.innerHTML = '<span class="tour-ends">'
          + '<a class="wf-btn gold" href="' + CFG.links.donate + '" target="_blank" rel="noopener">Faire un don</a>'
          + '<a class="wf-btn" href="' + linkUrl(CFG.links.volunteer) + '">Devenir bénévole</a>'
          + '<a class="wf-btn" href="' + linkUrl(CFG.links.newsletter) + '">S’abonner</a></span>';
        bubbleLong.hidden = false;
      } else { bubbleLong.innerHTML = ''; bubbleLong.hidden = true; }
    }
    if (moreBtn) {
      moreBtn.hidden = !step.btn;
      if (step.btn) { moreBtn.textContent = step.btn; moreBtn.classList.add('nb-offer'); moreBtn.dataset.offer = 'tour'; }
    }
    beHappy(); flare = 1;
    sayLine(step.line, { voice: null });
    if (window.tx) tx('tour_step', { step: tourStep });
    if (step.act === 'end') { if (window.tx) tx('tour_done'); try { sessionStorage.setItem('tanitxr.tour', 'done'); } catch (e) { /* private mode */ } }
  }
  function tourGo(k) {
    clearTimeout(tourTimer);
    while (k < TOUR.length && !findSlot(TOUR[k].pick)) k++;
    if (k >= TOUR.length) { tourDone(); return; }
    tourStep = k;
    const step = TOUR[k];
    jumpTo(step.pick);
    const target = findSlot(step.pick);
    let tries = 0;
    const settle = () => {
      if (tourStep !== k) return;
      const here = slots[shown] === target && Math.abs(cursor - target.i) < 0.03 && target.loaded;
      tries++;
      if (!here && tries % 10 === 0 && slots[shown] !== target) jumpTo(step.pick);   // a scroll can be swallowed while the demo winds down
      if (here || tries > 150) { tourBubbleSlug = target.it.slug; tourBubble(step); }
      else tourTimer = setTimeout(settle, 100);
    };
    tourTimer = setTimeout(settle, 400);
  }
  function tourAdvance() { if (tourStep >= 0) tourGo(tourStep + 1); }
  function tourAct() {
    const step = TOUR[tourStep]; if (!step) return;
    closeBubble();
    if (step.act === 'demo') { tourWait = 'demo'; goToScanDemo(); }
    else if (step.act === 'room') { tourWait = 'room'; openRoom(slots[shown].it.artist); }
    else if (step.act === 'next') tourAdvance();
  }
  function tourEvent(what) {
    if (tourStep < 0 || tourWait !== what) return;
    tourWait = null;
    setTimeout(tourAdvance, 600);
  }
  window.tanitxrTour = () => ({ step: tourStep, wait: tourWait, on: TOUR_ON });
  if (TOUR_ON) {
    document.body.classList.add('touring');
    setTimeout(() => tourGo(0), 2200);
  }

  const cameoClose = document.getElementById('vc-close');
  if (cameoClose) cameoClose.addEventListener('click', () => { cameo.hidden = true; });

  // ---- the map: every object as a thumbnail, the one you are on marked, click to jump
  const strip = document.getElementById('filmstrip');
  const stripBtn = document.getElementById('map-toggle');
  let stripBuilt = false;
  function buildStrip() {
    if (!strip || stripBuilt) return;
    stripBuilt = true;
    const frag = document.createDocumentFragment();
    let lastRoom = null;
    CFG.items.forEach((it, i) => {
      const room = it.artist || it.place;
      if (room !== lastRoom) {
        const h = document.createElement('div');
        h.className = 'fs-room'; h.textContent = room;
        frag.appendChild(h); lastRoom = room;
      }
      const b = document.createElement('button');
      b.className = 'fs-item'; b.dataset.i = i; b.title = it.title;
      b.innerHTML = it.thumb ? '<img src="' + assetUrl(it.thumb) + '" alt="' + it.title.replace(/"/g,'') + '">' : '';
      b.addEventListener('click', () => {
        target = i; cursor = i;
        if (sections[i]) scrollTo({ top: midOf(sections[i]), behavior: 'instant' });
        readScroll();
        if (window.tx) tx('map_jump', { object: it.slug });
      });
      frag.appendChild(b);
    });
    strip.appendChild(frag);
  }
  function paintStrip() {
    if (!strip || strip.hidden) return;
    const p = readProg();
    strip.querySelectorAll('.fs-item').forEach(b => {
      const it = CFG.items[+b.dataset.i];
      b.classList.toggle('on', +b.dataset.i === shown);
      b.classList.toggle('seen', p.seen.includes(it.slug));
    });
    const on = strip.querySelector('.fs-item.on');
    if (on) on.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' });
  }
  addEventListener('keydown', e => {
    if (e.key === 'Escape' && strip && !strip.hidden && stripBtn) stripBtn.click();
  });
  if (stripBtn && strip) stripBtn.addEventListener('click', () => {
    buildStrip();
    strip.hidden = !strip.hidden;
    stripBtn.classList.toggle('on', !strip.hidden);
    paintStrip();
    if (window.tx && !strip.hidden) tx('map_opened');
  });

  // ---- the tray of loved objects, so pressing the heart leads somewhere
  const chip = document.getElementById('saved-chip');
  const chipCount = document.getElementById('saved-count');
  const tray = document.getElementById('saved-tray');
  const trayList = document.getElementById('saved-list');
  function goTo(slug) {
    const i = slots.findIndex(x => x.it.slug === slug);
    if (i >= 0 && sections[i]) scrollTo({ top: midOf(sections[i]), behavior: 'smooth' });
  }
  function paintTray() {
    const list = readSaved();
    if (chipCount) chipCount.textContent = list.length;
    if (chip) { chip.style.display = (list.length || badgeNew) ? '' : 'none'; chip.classList.toggle('new', badgeNew); }
    const progLine = document.getElementById('st-prog');
    if (progLine) {
      const pr = readProg(), left = CFG.items.length - pr.seen.length;
      progLine.textContent = pr.seen.length > 1 && left > 0 ? pr.seen.length + ' vus jusqu’ici, ' + left + ' restants.' : '';
      progLine.hidden = !progLine.textContent;
    }
    if (!trayList) return;
    trayList.innerHTML = '';
    if (!list.length) {
      trayList.innerHTML = '<p>Nothing here yet. Press Love on any object.</p>';
      return;
    }
    list.forEach(slug => {
      const it = (CFG.items.find(x => x.slug === slug));
      if (!it) return;
      const b = document.createElement('button');
      b.className = 'si';
      b.innerHTML = (it.thumb ? '<img src="' + assetUrl(it.thumb) + '" alt="">' : '<img alt="">')
        + '<span><b>' + it.title.replace(/[<>&]/g, '') + '</b>'
        + '<span>' + (it.place || '').replace(/[<>&]/g, '') + '</span></span>';
      b.addEventListener('click', () => { if (tray) tray.hidden = true; goTo(slug); });
      trayList.appendChild(b);
    });
  }
  if (chip) chip.addEventListener('click', () => {
    tray.hidden = !tray.hidden;
    if (!tray.hidden) {
      const toBadges = badgeNew;
      badgeNew = false;
      paintTray();
      const tab = document.querySelector('.st-tab[data-tab="' + (toBadges ? 'badges' : 'saved') + '"]');
      if (tab) tab.click();
    }
  });
  const closeTray = document.getElementById('saved-close');
  if (closeTray) closeTray.addEventListener('click', () => { tray.hidden = true; });
  const clearBtn = document.getElementById('saved-clear');
  if (clearBtn) clearBtn.addEventListener('click', () => {
    writeSaved([]); paintTray(); paintSave(slots[shown] ? slots[shown].it : {});
  });
  const shareColl = document.getElementById('saved-share');
  if (shareColl) shareColl.addEventListener('click', async () => {
    const list = readSaved();
    if (!list.length) return;
    const pic = await makePoster();
    openShare({
      title: 'Ma collection',
      caption: 'Ma collection de patrimoine tunisien numérisé par les bénévoles de Tanit XR, '
        + list.length + ' objets. Partagez-les pour aider à les protéger.',
      link: pageLink() + '#saved=' + list.join(','),
      picture: pic,
    });
  });


  const jump = d => {
    if (roomMode) { roomStep(d); return; }
    // from where the page is, not from where the eased cursor has got to: two quick swipes
    // used to land on the same object because the cursor was still catching up
    const i = clamp(Math.round(target) + d, 0, sections.length - 1);
    const el = sections[i];
    if (el) scrollTo({ top: midOf(el), behavior: 'smooth' });
  };
  const bindClick = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('click', fn);
  };
  bindClick('wf-prev', () => jump(-1));
  bindClick('wf-next', () => jump(1));
  addEventListener('keydown', e => {
    const t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
    if (sheet && !sheet.hidden) return;
    if (XR_PREVIEW) {
      if (e.key === 'ArrowLeft') xrStep(-1);
      if (e.key === 'ArrowRight') xrStep(1);
      return;
    }
    if (e.key === 'ArrowLeft') jump(-1);
    if (e.key === 'ArrowRight') jump(1);
  });

  // ---- a square post image of whatever you are looking at, ready for LinkedIn
  function makePoster(badge) {
    const s = slots[shown];
    if (!s || !s.loaded) return;
    const S = 1200;
    const oldW = stage.clientWidth, oldH = stage.clientHeight, oldFov = camera.fov;
    const wasDot = dot ? dot.className : '';
    // Nura comes along, small, beside the object, looking at whoever gets the picture
    const nuraWas = { vis: nuraHolder.visible, pos: nuraHolder.position.clone(),
                      scale: nuraHolder.scale.x, rot: nura ? nura.rotation.clone() : null };
    const camWas = camera.position.clone();
    camera.position.set(0, 0.1, 6.2); camera.lookAt(0, 0, 0);
    if (nura) {
      nuraHolder.visible = true;
      nuraHolder.scale.setScalar(0.62);
      nuraHolder.position.set(1.05, -0.55, 0.9);
      nura.rotation.set(0, nuraBaseYaw - 0.25, 0);
    }
    renderer.setSize(S, S, false);
    camera.aspect = 1; camera.fov = 34; camera.updateProjectionMatrix();
    const held = slots.map(x => [x, x.wrap.visible, x.wrap.position.clone()]);
    slots.forEach(x => { x.wrap.visible = (x === s); });
    s.wrap.position.set(-0.25, 0, 0);
    s.mats.forEach(m => { m.opacity = 1; });
    renderer.render(scene, camera);

    const out = document.createElement('canvas');
    out.width = out.height = S;
    const x = out.getContext('2d');
    const g = x.createRadialGradient(S * .5, S * .38, 0, S * .5, S * .38, S * .8);
    g.addColorStop(0, '#fdf8ef'); g.addColorStop(.5, '#f2e9da'); g.addColorStop(1, '#e2d4bd');
    x.fillStyle = g; x.fillRect(0, 0, S, S);
    x.drawImage(renderer.domElement, 0, -40, S, S);

    const pad = 70;
    x.textAlign = 'left';
    const p = readProg();
    const eyebrow = badge ? 'BADGE OBTENU'
      : [s.it.place, s.it.size].filter(Boolean).join('  \u00b7  ').toUpperCase();
    const heading = badge ? badge.name : s.it.title;
    const under = badge
      ? p.seen.length + ' sur ' + CFG.items.length + ' objets vus dans la collection Tanit XR'
      : (s.it.credit || 'Numérisé par un bénévole de Tanit XR');
    x.fillStyle = badge ? '#a35f3f' : '#8a735c';
    x.font = '700 22px Roboto, Helvetica, Arial, sans-serif';
    x.fillText(eyebrow, pad, S - 190);
    x.fillStyle = '#2e2118';
    let size = 62;
    x.font = '400 ' + size + 'px "Yeseva One", Georgia, serif';
    while (x.measureText(heading).width > S - pad * 2 && size > 30) {
      size -= 3;
      x.font = '400 ' + size + 'px "Yeseva One", Georgia, serif';
    }
    x.fillText(heading, pad, S - 130);
    x.fillStyle = '#5d4c3c';
    x.font = '400 24px Roboto, Helvetica, Arial, sans-serif';
    x.fillText(under, pad, S - 88);
    x.fillStyle = '#a35f3f';
    x.font = '700 22px Roboto, Helvetica, Arial, sans-serif';
    x.fillText('TANIT XR', pad, S - 44);
    x.fillStyle = '#8a735c';
    x.font = '400 22px Roboto, Helvetica, Arial, sans-serif';
    x.fillText('tanitxr.org/explore', pad + 130, S - 44);

    held.forEach(([o, vis, pos]) => { o.wrap.visible = vis; o.wrap.position.copy(pos); });
    nuraHolder.visible = nuraWas.vis; nuraHolder.position.copy(nuraWas.pos); nuraHolder.scale.setScalar(nuraWas.scale);
    if (nura && nuraWas.rot) nura.rotation.copy(nuraWas.rot);
    camera.position.copy(camWas); camera.lookAt(0, camWas.y - 0.1, 0);
    if (dot) dot.className = wasDot;
    camera.fov = oldFov; camera.aspect = oldW / oldH; camera.updateProjectionMatrix();
    renderer.setSize(oldW, oldH, false);

    if (window.tx) tx('collection_poster', { object: s.it.slug });
    return new Promise(res => out.toBlob(b => res({
      blob: b,
      name: 'tanitxr-' + (badge ? 'badge-' + badge.id : s.it.slug) + '.png',
    }), 'image/png'));
  }

  // ---- one share sheet for everything: the picture, the words, and where it can go
  const sheet = document.getElementById('share-sheet');
  const ssPreview = document.getElementById('ss-preview');
  const ssCaption = document.getElementById('ss-caption');
  const ssTitle = document.getElementById('ss-title');
  let ssUrlObj = null;
  function closeSheet() {
    if (!sheet) return;
    sheet.hidden = true;
    if (ssUrlObj) { URL.revokeObjectURL(ssUrlObj); ssUrlObj = null; }
  }
  const ssClose = document.getElementById('ss-close');
  if (ssClose) ssClose.addEventListener('click', closeSheet);
  if (sheet) sheet.addEventListener('click', e => { if (e.target === sheet) closeSheet(); });
  addEventListener('keydown', e => { if (e.key === 'Escape' && sheet && !sheet.hidden) closeSheet(); });

  const ssHint = document.getElementById('ss-hint');
  async function openShare({ title, caption, link, picture }) {
    if (!sheet) return;
    ssTitle.textContent = title || 'Partager';
    ssCaption.value = caption;
    if (ssHint) ssHint.textContent = '';
    if (ssUrlObj) URL.revokeObjectURL(ssUrlObj);
    ssUrlObj = picture && picture.blob ? URL.createObjectURL(picture.blob) : null;
    ssPreview.src = ssUrlObj || '';
    ssPreview.hidden = !ssUrlObj;
    const text = () => ssCaption.value.trim();
    const enc = encodeURIComponent;
    const hint = m => { if (ssHint) ssHint.textContent = m; };
    const copy = async what => { try { await navigator.clipboard.writeText(what); return true; } catch (e) { return false; } };
    const el = net => sheet.querySelector('[data-net="' + net + '"]');
    const saveImage = () => {
      if (!ssUrlObj) return false;
      const aEl = document.createElement('a'); aEl.href = ssUrlObj; aEl.download = picture.name; aEl.click();
      return true;
    };

    // LinkedIn and Facebook ignore any text we send, so the caption goes to the clipboard
    // first and the post opens ready for a paste. X and WhatsApp carry the words themselves.
    const opens = {
      linkedin: () => 'https://www.linkedin.com/sharing/share-offsite/?url=' + enc(link),
      facebook: () => 'https://www.facebook.com/sharer/sharer.php?u=' + enc(link),
      x: () => 'https://twitter.com/intent/tweet?text=' + enc(text()) + '&url=' + enc(link),
      whatsapp: () => 'https://wa.me/?text=' + enc(text() + ' ' + link),
    };
    Object.keys(opens).forEach(net => {
      const a2 = el(net); if (!a2) return;
      a2.href = opens[net]();
      a2.onclick = async () => {
        a2.href = opens[net]();
        if (net === 'linkedin' || net === 'facebook') {
          const ok = await copy(text());
          hint(ok ? 'Légende copiée. Collez-la dans votre publication quand elle s’ouvre.' : 'Collez la légende ci-dessus dans votre publication.');
        } else hint('Ouverture de ' + a2.textContent.trim() + ' avec la légende pré-remplie.');
        bump(p => { p.shared++; });
        if (window.tx) tx('collection_share', { net, object: slots[shown] && slots[shown].it.slug });
      };
    });

    // the device's own sheet reaches every app installed, Instagram included
    let file = null;
    if (picture && picture.blob && window.File) {
      try { file = new File([picture.blob], picture.name, { type: 'image/png' }); } catch (e) { file = null; }
    }
    const canFiles = !!(file && navigator.canShare && navigator.canShare({ files: [file] }));
    const nativeBtn = el('native');
    if (nativeBtn) {
      nativeBtn.hidden = !navigator.share;
      nativeBtn.onclick = async () => {
        try {
          // the link rides inside the text: with a picture attached, phones drop a separate url
          if (canFiles) await navigator.share({ files: [file], text: text() + '\n' + link });
          else await navigator.share({ text: text() + '\n' + link, url: link });
          bump(p => { p.shared++; });
          if (window.tx) tx('collection_share', { net: 'device', object: slots[shown] && slots[shown].it.slug });
        } catch (e) { /* dismissed */ }
      };
    }
    // Instagram has no web posting: on a phone the device sheet does it, elsewhere the picture
    // is saved and the caption copied, ready for the app
    const igBtn = el('instagram');
    if (igBtn) igBtn.onclick = async () => {
      if (canFiles) { nativeBtn.onclick(); return; }
      const saved = saveImage();
      const ok = await copy(text() + '\n' + link);
      hint((saved ? 'Image enregistrée' : 'Enregistrez l’image') + (ok ? ' et légende copiée. ' : '. ')
           + 'Ouvrez Instagram sur votre téléphone, créez une publication, choisissez l’image, collez la légende.');
      bump(p => { p.shared++; });
      if (window.tx) tx('collection_share', { net: 'instagram', object: slots[shown] && slots[shown].it.slug });
    };
    const copyBtn = el('copy');
    if (copyBtn) copyBtn.onclick = async () => {
      const ok = await copy(link);
      hint(ok ? 'Lien copié.' : link);
    };
    // the snippet an editor pastes. One object, not all sixty nine: in an article a single
    // stela that turns is stronger than a forty thousand pixel scroll, and far lighter on the
    // reader. No camera in the permission list, because the page never asks for one and a
    // careful editor will refuse an embed that does.
    const embedBtn = el('embed');
    if (embedBtn) embedBtn.onclick = async () => {
      // the object link ends in #slug, so the query has to go in before the fragment or it
      // lands inside it and location.search never sees it
      let src;
      try { const u = new URL(link, location.href); u.searchParams.set('embed', '1'); src = u.toString(); }
      catch (e) { const h = link.indexOf('#');
        src = h < 0 ? link + (link.indexOf('?') < 0 ? '?' : '&') + 'embed=1'
                    : link.slice(0, h) + (link.indexOf('?') < 0 ? '?' : '&') + 'embed=1' + link.slice(h); }
      const code = '<iframe src="' + src + '" style="width:100%;height:70vh;border:0" '
        + 'title="' + ((slots[shown] && slots[shown].it.title) || 'Tanit XR') + ' in 3D" '
        + 'loading="lazy" allow="xr-spatial-tracking; fullscreen; gyroscope; accelerometer" '
        + 'allowfullscreen></iframe>';
      const ok = await copy(code);
      hint(ok ? 'Embed code copied. Paste it into the article.' : code);
      if (window.tx) tx('embed_code_copied', { object: slots[shown] && slots[shown].it.slug });
    };
    const saveBtn = el('save');
    if (saveBtn) {
      saveBtn.hidden = !(picture && picture.blob);
      saveBtn.onclick = () => { saveImage(); hint('Image enregistrée dans vos téléchargements.'); };
    }
    sheet.hidden = false;
    setTimeout(() => { const f = el(navigator.share ? 'native' : 'linkedin'); if (f) f.focus(); }, 50);
    if (window.tx) tx('share_sheet_opened');
  }
  const pageLink = () => location.origin + location.pathname;
  const posterBtn = document.getElementById('wf-poster');
  if (posterBtn) posterBtn.addEventListener('click', async () => {
    const s0 = slots[shown];
    if (!s0) return;
    posterBtn.disabled = true;
    const pic = await makePoster();
    posterBtn.disabled = false;
    openShare({
      title: s0.it.title,
      caption: s0.it.title + ', ' + s0.it.place + (s0.it.size ? ', ' + s0.it.size : '')
        + (s0.it.away ? '. Numérisé par un bénévole de Tanit XR. '
          : s0.it.real ? '. Scanned in Tunisia by Tanit XR volunteers. ' : '. Modelled by a Tanit XR volunteer for our virtual museum. ') + (s0.it.credit || ''),
      link: pageLink() + '#' + s0.it.slug,
      picture: pic,
    });
  });

  // ---- immersive mode: the same experience as the page, in a headset. One object in front
  // of you at a comfortable size, Nura beside it, the label as a panel in the world. Push
  // the thumbstick, or pull the trigger on empty space, for the next object; squeeze for
  // the one before; hold the trigger on the object and swing to turn it; point at the
  // label and pull to save it; point at Nura and pull to hear her.
  let xrMode = false, arMode = false, xrCursor = 0, xrTarget = 0;
  const XR_EYE = 1.55, XR_DIST = 2.8, XR_SCALE = 0.62;
  // in passthrough the object stands on your real floor at its real size where we know it
  const xrDist = () => arMode ? 1.7 : XR_DIST;
  const xrScaleOf = s => arMode
    ? ((s.it.real && s.it.dims) ? Math.max(0.25, Math.min(2.6, Math.max(...s.it.dims))) : 0.9) / FIT
    : XR_SCALE;
  const xrBottom = s => (s.fitMin !== undefined ? s.fitMin : -FIT * 0.3);
  const xrRoot = new THREE.Group();
  xrRoot.visible = false;
  scene.add(xrRoot);
  const xrEnv = new THREE.Group();
  xrRoot.add(xrEnv);
  const xrLight = new THREE.DirectionalLight(0xfff3e0, 1.2);
  xrLight.position.set(2, 5, 3);
  xrRoot.add(xrLight);
  // the same warm room as the page: a soft gradient all round and a floor to stand on
  const skyTex = (() => {
    const c = document.createElement('canvas'); c.width = 4; c.height = 256;
    const x = c.getContext('2d');
    const g = x.createLinearGradient(0, 0, 0, 256);
    g.addColorStop(0, '#e6d8c0'); g.addColorStop(0.5, '#f7f1e6'); g.addColorStop(1, '#d6c5a8');
    x.fillStyle = g; x.fillRect(0, 0, 4, 256);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  })();
  xrEnv.add(new THREE.Mesh(new THREE.SphereGeometry(30, 24, 12),
    new THREE.MeshBasicMaterial({ map: skyTex, side: THREE.BackSide })));
  const xrFloor = new THREE.Mesh(new THREE.CircleGeometry(14, 40),
    new THREE.MeshBasicMaterial({ color: 0xe2d3b9 }));
  xrFloor.rotation.x = -Math.PI / 2; xrFloor.position.y = 0.001;
  xrEnv.add(xrFloor);
  const xrShade = new THREE.Mesh(new THREE.PlaneGeometry(5, 5),
    new THREE.MeshBasicMaterial({ map: shadowTex, transparent: true, depthWrite: false }));
  xrShade.rotation.x = -Math.PI / 2; xrShade.position.set(0, 0.004, -XR_DIST);
  xrRoot.add(xrShade);

  // A headset renders only the 3D scene, so the label has to exist as an object in the
  // world. This paints one onto a canvas. With `saved` given it also shows the save state.
  function makeLabel(it, saved) {
    const W = 1024, H = 420;
    const c = document.createElement('canvas');
    c.width = W; c.height = H;
    const x = c.getContext('2d');
    x.fillStyle = 'rgba(253,249,242,0.96)';
    x.strokeStyle = 'rgba(74,53,43,0.25)';
    x.lineWidth = 4;
    const rr = (a, b, w, h, r) => {
      x.beginPath();
      x.moveTo(a + r, b); x.lineTo(a + w - r, b); x.quadraticCurveTo(a + w, b, a + w, b + r);
      x.lineTo(a + w, b + h - r); x.quadraticCurveTo(a + w, b + h, a + w - r, b + h);
      x.lineTo(a + r, b + h); x.quadraticCurveTo(a, b + h, a, b + h - r);
      x.lineTo(a, b + r); x.quadraticCurveTo(a, b, a + r, b); x.closePath();
    };
    rr(6, 6, W - 12, H - 12, 26); x.fill(); x.stroke();
    x.fillStyle = '#8a735c';
    x.font = '600 30px Roboto, Helvetica, Arial, sans-serif';
    x.fillText([it.place, it.size].filter(Boolean).join('   ·   ').toUpperCase(), 44, 84);
    x.fillStyle = '#2e2118';
    let size = 74;
    x.font = '400 ' + size + 'px "Yeseva One", Georgia, serif';
    while (x.measureText(it.title).width > W - 88 && size > 34) {
      size -= 4; x.font = '400 ' + size + 'px "Yeseva One", Georgia, serif';
    }
    x.fillText(it.title, 44, 190);
    x.fillStyle = '#5d4c3c';
    x.font = '400 32px Roboto, Helvetica, Arial, sans-serif';
    const words = (it.credit || '').split(' ');
    let line = '', y = 260;
    for (const w of words) {
      if (x.measureText(line + w + ' ').width > W - 88) { x.fillText(line, 44, y); line = w + ' '; y += 42; }
      else line += w + ' ';
    }
    x.fillText(line, 44, y);
    x.fillStyle = '#a35f3f';
    x.font = '700 28px Roboto, Helvetica, Arial, sans-serif';
    x.fillText('TANIT XR', 44, H - 40);
    if (saved !== undefined) {
      x.textAlign = 'right';
      x.fillStyle = saved ? '#a35f3f' : '#8a735c';
      x.font = '600 26px Roboto, Helvetica, Arial, sans-serif';
      x.fillText(saved ? '♥  ENREGISTRÉ' : 'VISEZ ICI ET PRESSEZ LA GÂCHETTE POUR ENREGISTRER', W - 44, H - 40);
      x.textAlign = 'left';
    }
    const tex = new THREE.CanvasTexture(c);
    tex.colorSpace = THREE.SRGBColorSpace;
    return new THREE.Mesh(new THREE.PlaneGeometry(1.06, 0.435),
      new THREE.MeshBasicMaterial({ map: tex, transparent: true }));
  }

  // one label, repainted for each object, hung low and to the left like the page's panel
  let xrLabel = null, xrLabelSlug = null;
  function paintXRLabel(it) {
    if (xrLabel) { xrRoot.remove(xrLabel); xrLabel.material.map.dispose(); xrLabel = null; }
    xrLabel = makeLabel(it, readSaved().includes(it.slug));
    if (arMode) {
      const f = xrCurrent(), h = f && f.fitH ? f.fitH * xrScaleOf(f) : 1;
      xrLabel.position.set(-0.45, h + 0.32, -xrDist() + 0.15);
      xrLabel.rotation.y = 0.2;
      xrLabel.scale.setScalar(0.6);
    } else {
      xrLabel.position.set(-1.15, 0.95, -XR_DIST + 0.45);
      xrLabel.rotation.y = 0.36;
    }
    xrLabelSlug = it.slug;
    xrRoot.add(xrLabel);
  }

  // A way to inspect the immersive layout without a headset: ?xrpreview=1 builds the same
  // scene and puts the camera where a standing viewer's eyes would be. Drag to look around.
  const XR_PREVIEW = /[?&]xrpreview=1/.test(location.search);
  let previewYaw = 0;
  const xrCurrent = () => slots[Math.round(clamp(xrCursor, 0, slots.length - 1))];
  function xrStep(n) {
    if (xrInside) xrStepOutside();                 // the next object is outside this one
    xrTarget = clamp(Math.round(xrTarget) + n, 0, slots.length - 1);
  }
  // Ines, 23 Oct: the places you can step inside on the page (canGoInside) open in the headset
  // too, from the grip menu. The place is scaled to its real metres and set down so its floor
  // is the real floor and you stand in the middle, in VR and in passthrough alike.
  let xrInside = null;
  function xrStepInside(s) {
    if (!s || !s.loaded || xrInside || !canGoInside(s.it)) return;
    const it = s.it;
    const tall = new THREE.Box3().setFromObject(s.fit).getSize(new THREE.Vector3()).y / s.fit.scale.y;
    const perUnit = (it.dims[1] || 1) / (tall || 1);
    xrInside = { s, scale: s.fit.scale.x, rot: { x: s.pivot.rotation.x, y: s.pivot.rotation.y },
                 sides: s.mats.map(m => m.side), cx: 0, cz: 0, floorY: 0 };
    s.fit.scale.setScalar(perUnit);
    s.pivot.rotation.set(0, 0, 0);
    s.wrap.scale.setScalar(1);
    s.wrap.position.set(0, 0, 0);
    s.wrap.updateMatrixWorld(true);
    const b = new THREE.Box3().setFromObject(s.wrap);
    xrInside.cx = -(b.min.x + b.max.x) / 2;
    xrInside.cz = -(b.min.z + b.max.z) / 2;
    xrInside.floorY = -b.min.y;
    s.mats.forEach(m => { m.side = THREE.DoubleSide; m.needsUpdate = true; });
    xrGrab = null;
    if (xrLabel) xrLabel.visible = false;
    nuraHolder.visible = false;
    xrFloor.visible = false; xrShade.visible = false;
    if (window.tx) tx('stepped_inside', { object: it.slug });
  }
  function xrStepOutside() {
    if (!xrInside) return;
    const { s } = xrInside;
    s.fit.scale.setScalar(xrInside.scale);
    s.pivot.rotation.set(xrInside.rot.x, xrInside.rot.y, 0);
    s.mats.forEach((m, i) => { m.side = xrInside.sides[i]; m.needsUpdate = true; });
    xrInside = null;
    xrFloor.visible = true; xrShade.visible = !arMode;
    if (xrLabel) { xrLabel.visible = true; xrLabelSlug = null; }
  }
  let xrStickCool = 0;
  function xrPollInput(dt) {
    xrStickCool = Math.max(0, xrStickCool - dt);
    const sess = renderer.xr.getSession();
    if (!sess || xrStickCool > 0) return;
    for (const src of sess.inputSources) {
      const gp = src.gamepad;
      if (!gp || !gp.axes) continue;
      const x = gp.axes[2] || gp.axes[0] || 0, y = gp.axes[3] || gp.axes[1] || 0;
      if (Math.abs(x) > 0.6 || Math.abs(y) > 0.6) {
        xrStep(Math.abs(y) > Math.abs(x) ? (y > 0 ? 1 : -1) : (x > 0 ? 1 : -1));
        xrStickCool = 0.6;
        return;
      }
    }
  }

  let pendingAR = false, arOK = false, xrSwitching = false;
  const AR_INIT = { requiredFeatures: ['local-floor'], optionalFeatures: ['hit-test', 'hand-tracking'] };
  const VR_INIT = { optionalFeatures: ['local-floor', 'bounded-floor', 'hand-tracking', 'layers'] };
  // Ines, 23 Oct: "once I'm inside I want to be able to switch to passthrough". A browser will
  // only open a session on a user's action, and a trigger pull in the headset counts as one, so
  // this runs from the menu: end the session you are in, then open the other kind straight away.
  async function switchXR(toAR) {
    const sess = renderer.xr.getSession();
    if (!sess || xrSwitching) return;
    xrSwitching = true;
    try {
      await sess.end();
      pendingAR = toAR;
      const next = await navigator.xr.requestSession(toAR ? 'immersive-ar' : 'immersive-vr', toAR ? AR_INIT : VR_INIT);
      await renderer.xr.setSession(next);
      if (window.tx) tx(toAR ? 'ar_entered' : 'xr_entered', { object: slots[shown] && slots[shown].it.slug });
    } catch (e) { pendingAR = false; }                // back on the page, where both buttons are
    xrSwitching = false;
  }
  function enterXR() {
    xrMode = true;
    const sess = renderer.xr.getSession();
    arMode = pendingAR || !!(sess && sess.environmentBlendMode && sess.environmentBlendMode !== 'opaque');
    pendingAR = false;
    document.body.classList.add('in-xr');
    document.body.classList.toggle('in-ar', arMode);
    xrRoot.visible = true;
    xrEnv.visible = !arMode;
    xrShade.visible = !arMode;
    dust.visible = false;
    xrCursor = xrTarget = Math.max(0, shown);
    xrLabelSlug = null;
    sparks.visible = false;                       // one less thing per frame in the headset
    if (nuraPanel) { nuraHolder.remove(nuraPanel); nuraPanel = null; }
    if (window.tx) tx('xr_entered', { object: slots[shown] && slots[shown].it.slug });
  }
  function exitXR() {
    if (xrInside) xrStepOutside();
    xrMode = false; arMode = false; xrRoomFocus = null;
    closeXRMenu();
    document.body.classList.remove('in-xr', 'in-ar');
    xrRoot.visible = false;
    nuraHolder.scale.setScalar(1);
    if (nuraPanel) nuraPanel.scale.setScalar(0.9);
    xrGrab = null;
    if (xrLabel) { xrRoot.remove(xrLabel); xrLabel = null; xrLabelSlug = null; }
    if (nuraPanel) { nuraHolder.remove(nuraPanel); nuraPanel = null; }
    slots.forEach(s => { s.shadow.material.opacity = 0.8; s.pivot.rotation.x = onPhone() && !roomMode ? (s.tilt || 0) : 0; });
    sparks.visible = true;
    homeCamera();
    // carry on down the page from the object you were looking at in the headset
    const i = Math.round(clamp(xrCursor, 0, slots.length - 1));
    if (sections[i]) scrollTo({ top: midOf(sections[i]), behavior: 'instant' });
  }

  // Controllers: a visible ray. What the trigger does depends on what it points at.
  const xrCtrl = [], xrRay = new THREE.Raycaster();
  let xrGrab = null;
  function wireXRControllers() {
    for (const i of [0, 1]) {
      const c = renderer.xr.getController(i);
      const line = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(
          [new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, -1)]),
        new THREE.LineBasicMaterial({ color: 0xffcd05, transparent: true, opacity: 0.75 }));
      line.scale.z = 3;
      c.add(line);
      c.addEventListener('selectstart', () => {
        if (!xrMode) return;
        const m = xrMenuHit(c);
        if (m) { closeXRMenu(); m.act(); return; }
        if (roomMode) {
          const rs = xrRoomHit(c);
          if (!rs) { xrRoomFocus = null; return; }
          if (xrRoomFocus === rs) { xrGrab = { slot: rs, ctrl: c, lastYaw: ctrlYaw(c), lastPitch: ctrlPitch(c) }; return; }
          xrRoomFocus = rs; paintXRLabel(rs.it); paint(rs.i);
          return;
        }
        if (xrInside) return;                       // inside a place: look around, use the menu
        const hit = xrPick(c);
        if (!hit) { xrStep(1); return; }
        if (hit.kind === 'nura') {
          if (nuraPanel) { nuraHolder.remove(nuraPanel); nuraPanel = null; hushNura(); }
          else { showNuraLine(hit.slot.it); bump(p => { p.more++; }); }
          return;
        }
        if (hit.kind === 'label') {
          if (uiSave) uiSave.click();
          paintXRLabel(hit.slot.it);
          return;
        }
        xrGrab = { slot: hit.slot, ctrl: c, lastYaw: ctrlYaw(c), lastPitch: ctrlPitch(c) };
        if (!turned) { turned = true; bump(p => { p.rotated++; }); }
      });
      c.addEventListener('selectend', () => { xrGrab = null; });
      c.addEventListener('squeezestart', () => { if (xrMode) toggleXRMenu(); });
      xrRoot.add(c);
      xrCtrl.push(c);
    }
  }
  function ctrlYaw(c) {
    const d = new THREE.Vector3(0, 0, -1).applyQuaternion(c.quaternion);
    return Math.atan2(d.x, d.z);
  }
  function ctrlPitch(c) {
    const d = new THREE.Vector3(0, 0, -1).applyQuaternion(c.quaternion);
    return Math.asin(clamp(d.y, -1, 1));
  }
  // Ines, 23 Oct: the page turns an object sideways only, because a finger on a phone also
  // scrolls. In a headset the hand is free, so a held object tumbles too: raise or lower the
  // controller and it tips toward you, short of upside down so swinging sideways stays sideways.
  function xrTurn() {
    if (!xrGrab) return;
    const y = ctrlYaw(xrGrab.ctrl), p = ctrlPitch(xrGrab.ctrl), piv = xrGrab.slot.pivot;
    piv.rotation.y += (y - xrGrab.lastYaw) * 2.2;
    piv.rotation.x = clamp(piv.rotation.x - (p - xrGrab.lastPitch) * 2.2, -1.4, 1.4);
    xrGrab.lastYaw = y; xrGrab.lastPitch = p;
  }
  function xrPick(c) {
    const o = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
    const d = new THREE.Vector3(0, 0, -1).applyQuaternion(c.quaternion).normalize();
    xrRay.set(o, d);
    const slot = xrCurrent();
    if (nura && nuraHolder.visible && xrRay.intersectObject(nuraHolder, true).length) return { kind: 'nura', slot };
    if (xrLabel && xrRay.intersectObject(xrLabel).length) return { kind: 'label', slot };
    if (slot && slot.loaded && xrRay.intersectObject(slot.wrap, true).length) return { kind: 'object', slot };
    return null;
  }
  // Nura's line, as a panel above her head, and read aloud if the headset browser allows it
  let nuraPanel = null;
  function showNuraLine(it) {
    if (nuraPanel) { nuraHolder.remove(nuraPanel); nuraPanel = null; }
    const p = makeLabel({ title: it.title, place: it.place, size: it.size, credit: it.hi || '' });
    p.position.set(0, NURA_H * 1.18, 0.02);
    p.scale.setScalar(arMode ? 1.2 : 1.6);         // relative to a Nura who is small in here
    nuraPanel = p;
    nuraHolder.add(p);
    sayLine(it.hi || it.title, it);
    if (window.tx) tx('xr_pick', { object: it.slug });
  }

  // Only offer this where a headset can actually answer. On a laptop three.js would
  // otherwise render a dead "VR NOT SUPPORTED" chip, which reads as a broken feature.
  // ---- the headset menu. Squeeze the grip and a panel appears where you are looking: the
  // two tracks, every maker's gallery, your saved objects, and the way out. Point and pull.
  let xrMenu = null, xrMenuRows = [], xrRoomFocus = null;
  function xrHead() {
    const cam = renderer.xr.isPresenting ? renderer.xr.getCamera() : camera;
    cam.updateMatrixWorld();
    const pos = new THREE.Vector3().setFromMatrixPosition(cam.matrixWorld);
    const dir = new THREE.Vector3(0, 0, -1).applyQuaternion(cam.quaternion);
    return { pos, dir };
  }
  function xrMenuItems() {
    const items = [];
    if (roomMode) items.push({ label: 'Retour à la collection', act: () => closeRoom() });
    if (xrInside) items.push({ label: 'Ressortir', act: () => xrStepOutside() });
    else if (!roomMode) {
      const fr = xrCurrent();
      if (fr && fr.loaded && canGoInside(fr.it)) items.push({ label: 'Entrer', act: () => xrStepInside(fr) });
    }
    const firstReal = slots.findIndex(s => s.it.real), firstMade = slots.findIndex(s => trackOf(s.it) === 'made');
    const firstClass = slots.findIndex(s => s.it.cls);
    if (firstClass >= 0) items.push({ label: 'From our workshops', act: () => { if (roomMode) closeRoom(); xrTarget = xrCursor = firstClass; } });
    if (firstReal >= 0) items.push({ label: 'Numérisé en Tunisie', act: () => { if (roomMode) closeRoom(); xrTarget = xrCursor = firstReal; } });
    if (firstMade >= 0) items.push({ label: 'Réalisé par des bénévoles', act: () => { if (roomMode) closeRoom(); xrTarget = xrCursor = firstMade; } });
    Array.from(new Set(CFG.items.map(i => i.artist).filter(Boolean))).forEach(m =>
      items.push({ label: m.split(' ')[0] + "’s gallery", act: () => openRoom(m, { hall: arMode }) }));
    const saved = readSaved();
    if (saved.length) items.push({ label: 'Vos objets enregistrés (' + saved.length + ')',
      act: () => openRoom('Votre collection', { hall: arMode, plain: true, list: slots.filter(s => saved.includes(s.it.slug)) }) });
    if (arOK) items.push({ label: arMode ? 'Switch to VR' : 'Switch to passthrough', act: () => switchXR(!arMode) });
    items.push({ label: arMode ? 'Quitter la vue mixte' : 'Quitter la VR', act: () => { const ss = renderer.xr.getSession(); if (ss) ss.end(); } });
    return items;
  }
  function closeXRMenu() {
    if (!xrMenu) return;
    xrRoot.remove(xrMenu); xrMenu.material.map.dispose(); xrMenu = null; xrMenuRows = [];
  }
  function toggleXRMenu() {
    if (xrMenu) { closeXRMenu(); return; }
    const items = xrMenuItems();
    const W = 900, RH = 84, H = 110 + items.length * RH + 20;
    const c = document.createElement('canvas'); c.width = W; c.height = H;
    const x = c.getContext('2d');
    x.fillStyle = 'rgba(253,249,242,0.97)';
    x.beginPath(); x.roundRect(0, 0, W, H, 36); x.fill();
    x.fillStyle = '#a35f3f'; x.font = '700 28px Roboto, Helvetica, Arial, sans-serif';
    x.fillText('O Ù   A L L E R', 48, 66);
    xrMenuRows = [];
    items.forEach((it, k) => {
      const y0 = 96 + k * RH;
      if (k % 2) { x.fillStyle = 'rgba(74,53,43,0.05)'; x.fillRect(24, y0, W - 48, RH); }
      x.fillStyle = '#2e2118'; x.font = '400 42px "Yeseva One", Georgia, serif';
      x.fillText(it.label, 48, y0 + 56);
      xrMenuRows.push({ v0: 1 - (y0 + RH) / H, v1: 1 - y0 / H, act: it.act });
    });
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
    const w = 0.9;
    xrMenu = new THREE.Mesh(new THREE.PlaneGeometry(w, w * H / W),
      new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthTest: false }));
    xrMenu.renderOrder = 10;
    const { pos, dir } = xrHead();
    dir.y = 0; dir.normalize();
    xrMenu.position.copy(pos).addScaledVector(dir, 1.25);
    xrMenu.position.y = pos.y - 0.12;
    xrMenu.lookAt(pos.x, xrMenu.position.y, pos.z);
    xrRoot.add(xrMenu);
  }
  function xrMenuHit(c) {
    if (!xrMenu) return null;
    const o = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
    const d = new THREE.Vector3(0, 0, -1).applyQuaternion(c.quaternion).normalize();
    xrRay.set(o, d);
    const h = xrRay.intersectObject(xrMenu)[0];
    if (!h || !h.uv) return null;
    return xrMenuRows.find(r => h.uv.y >= r.v0 && h.uv.y < r.v1) || { act: () => {} };
  }
  // a gallery in the headset: you stand in the middle of the ring; point at a piece and pull
  // and it floats over to you, pull again to turn it, pull on nothing to send it back
  function xrRoomHit(c) {
    const o = new THREE.Vector3().setFromMatrixPosition(c.matrixWorld);
    const d = new THREE.Vector3(0, 0, -1).applyQuaternion(c.quaternion).normalize();
    xrRay.set(o, d);
    const hits = xrRay.intersectObjects(roomMode.list.filter(s => s.loaded).map(s => s.wrap), true);
    if (!hits.length) return null;
    let n = hits[0].object;
    while (n && !roomMode.list.some(s => s.wrap === n)) n = n.parent;
    return roomMode.list.find(s => s.wrap === n) || null;
  }
  function xrRoomFrame(dt) {
    slots.forEach(s => { s.wrap.visible = false; });
    xrEnv.visible = false; xrShade.visible = false;
    if (nuraHolder) nuraHolder.visible = false;
    const { pos, dir } = xrHead();
    roomMode.list.forEach(s => {
      if (!s.loaded || !s.roomPos) return;
      s.wrap.visible = true;
      const isF = xrRoomFocus === s;
      let want = s.roomPos;
      if (isF) {
        const f = dir.clone(); f.y = 0; f.normalize();
        want = pos.clone().addScaledVector(f, 1.6);
        want.y = pos.y - 0.25;
      }
      s.wrap.position.lerp(want, 0.1);
      const sc = isF ? s.roomScale * 1.15 : s.roomScale;
      s.wrap.scale.lerp(new THREE.Vector3(sc, sc, sc), 0.1);
      if (isF) {
        s.wrap.rotation.y = Math.atan2(pos.x - s.wrap.position.x, pos.z - s.wrap.position.z);
        if (!reduce && !xrGrab) s.pivot.rotation.y += dt * 0.15;
      } else s.wrap.rotation.y = -s.roomAng;
      s.mats.forEach(m => { m.opacity = 1; });
      s.shadow.material.opacity = 0;
    });
    xrTurn();
    if (xrLabel) {
      if (xrRoomFocus) {
        const f = xrRoomFocus, h = (f.fitH || 1) * f.wrap.scale.y;
        xrLabel.visible = true;
        xrLabel.position.set(f.wrap.position.x, f.wrap.position.y + h / 2 + 0.3, f.wrap.position.z);
        xrLabel.lookAt(pos);
        xrLabel.scale.setScalar(0.7);
      } else xrLabel.visible = false;
    }
    if (mixer) mixer.update(dt);
    renderer.render(scene, camera);
  }

  let xrWired = false;
  function readyXR() {
    if (xrWired) return;
    xrWired = true;
    renderer.xr.enabled = true;
    renderer.xr.setReferenceSpaceType('local-floor');
    // a little cheaper per frame: a slightly smaller eye buffer and fixed foveation
    try { renderer.xr.setFramebufferScaleFactor(0.9); renderer.xr.setFoveation(1); } catch (e) { /* older browser */ }
    wireXRControllers();
    renderer.xr.addEventListener('sessionstart', enterXR);
    renderer.xr.addEventListener('sessionend', exitXR);
  }
  const arBtn = document.getElementById('ar-button');
  // on a phone the row has room for two letters, not five words
  const arShort = () => { if (arBtn && onPhone()) { arBtn.setAttribute('aria-label', arBtn.textContent); arBtn.textContent = 'AR'; } };
  // Ilano: "See it in VR" was showing on an Android phone, over Donate and Read more, because
  // Chrome there counts a cardboard viewer as VR. The button is for headsets, and for a
  // desktop with one plugged in; a phone in a hand is neither.
  const phoneNotHeadset = /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent)
    && !/OculusBrowser|Quest|Pico|Wolvic|VisionOS|Vision Pro|XR/i.test(navigator.userAgent);
  if (navigator.xr && navigator.xr.isSessionSupported) {
    // the VR button stays off phones; camera AR below is exactly what a phone is for
    navigator.xr.isSessionSupported('immersive-vr').then(ok => {
      if (!ok || phoneNotHeadset) return;
      return import('three/addons/webxr/VRButton.js').then(mod => {
        readyXR();
        const btn = mod.VRButton.createButton(renderer);
        btn.id = 'vr-button';
        document.body.classList.add('has-vr');
        btn.textContent = 'Le voir en VR';
        document.body.appendChild(btn);
        renderer.xr.addEventListener('sessionstart', () => { btn.textContent = arMode ? 'Le voir en VR' : 'Quitter la VR'; });
        renderer.xr.addEventListener('sessionend', () => { btn.textContent = 'Le voir en VR'; });
      });
    }).catch(() => { /* no immersive mode here, the flat page is unaffected */ });
    // passthrough on a headset, camera AR on an Android phone: the same session type
    navigator.xr.isSessionSupported('immersive-ar').then(ok => {
      if (!ok || !arBtn) return;
      arOK = true;
      arBtn.hidden = false;
      arShort();
      const startAR = async () => {
        if (renderer.xr.isPresenting) { renderer.xr.getSession().end(); return; }
        readyXR();
        try {
          pendingAR = true;
          const session = await navigator.xr.requestSession('immersive-ar', AR_INIT);
          await renderer.xr.setSession(session);
          if (window.tx) tx('ar_entered', { object: slots[shown] && slots[shown].it.slug });
        } catch (e) { pendingAR = false; }
      };
      arBtn.addEventListener('click', startAR);
      if (/OculusBrowser|Quest|Pico|Wolvic|VisionOS|Vision Pro/i.test(navigator.userAgent)) {
        const fb = document.createElement('button');
        fb.id = 'ar-fixed'; fb.textContent = 'See it in passthrough';
        fb.addEventListener('click', startAR);
        document.body.appendChild(fb);
        document.body.classList.add('has-ar');
      }
    }).catch(() => {});
  }
  // iPhones have no WebXR; Apple's Quick Look shows the object in the room instead
  if (arBtn && arBtn.hidden && /iPad|iPhone|iPod/.test(navigator.userAgent)) {
    arBtn.hidden = false;
      arShort();
    let mv = null;
    const ensureMV = () => {
      if (mv) return mv;
      const sc = document.createElement('script');
      sc.type = 'module';
      sc.src = 'https://cdn.jsdelivr.net/npm/@google/model-viewer@4/dist/model-viewer.min.js';
      document.head.appendChild(sc);
      mv = document.createElement('model-viewer');
      mv.setAttribute('ar', ''); mv.setAttribute('ar-modes', 'quick-look');
      mv.setAttribute('ar-scale', 'auto'); mv.setAttribute('loading', 'eager');
      mv.style.cssText = 'position:fixed;width:1px;height:1px;left:-10px;top:-10px;opacity:0';
      document.body.appendChild(mv);
      return mv;
    };
    const syncMV = () => { const s0 = slots[shown]; if (s0 && mv && !s0.it.splat) mv.setAttribute('src', MODEL_BASE + s0.it.slug + '.glb'); };
    ensureMV(); syncMV();
    addEventListener('hashchange', syncMV);
    // a ready-made USDZ opens Quick Look straight from the tap; converting the model on the
    // phone first takes long enough that iOS drops the tap and nothing opens
    let arReady = new Set();
    fetch(MODEL_BASE + 'ar/index.json').then(r => r.ok ? r.json() : []).then(l => { arReady = new Set(l); }).catch(() => {});
    arBtn.addEventListener('click', () => {
      if (slots[shown] && slots[shown].it.splat) return;   // Quick Look opens solid models only
      const slugAR = slots[shown] && slots[shown].it.slug;
      if (slugAR && arReady.has(slugAR)) {
        const a = document.createElement('a');
        a.rel = 'ar'; a.href = MODEL_BASE + 'ar/' + slugAR + '.usdz';
        a.appendChild(document.createElement('img'));
        a.click();
        if (window.tx) tx('ar_quicklook', { object: slugAR });
        return;
      }
      syncMV();
      const go = () => { try { mv.activateAR(); } catch (e) { /* not ready yet */ } };
      if (mv.loaded) go(); else mv.addEventListener('load', go, { once: true });
      if (window.tx) tx('ar_quicklook', { object: slots[shown] && slots[shown].it.slug });
    });
  }

  // ---- gallery room: a small round gallery you stand inside. One maker's pieces on plinths
  // around you, what they modelled on one side and the scans they optimized on the other,
  // warm plaster walls, pools of light on the floor, a card on every plinth. Drag to look
  // around, tap a piece to walk up to it. Built from primitives on purpose: simple, quiet,
  // and a place rather than a menu.
  const roomBar = document.getElementById('room-bar');
  const roomTitle = document.getElementById('room-title');
  const roomCount = document.getElementById('room-count');
  const roomEyebrow = document.getElementById('room-eyebrow');
  const roomPlinths = new THREE.Group();
  scene.add(roomPlinths);
  let roomMode = null, roomFocus = null, roomHover = null;
  const ROOM_SCALE = 1.35 / FIT, ROOM_EYE = 1.55;
  const PL_COL = [0xf1e9db, 0x39647f, 0x3b372c, 0xb4735a];   // plaster, indigo, ink, terracotta
  let roomYaw = 0, roomYawT = 0, roomPitch = 0, roomPitchT = 0, roomOuterR = 6;
  const roomCamPos = new THREE.Vector3(0, ROOM_EYE, 0);

  const glowTex = (() => {
    const c = document.createElement('canvas'); c.width = c.height = 256;
    const x = c.getContext('2d');
    const g = x.createRadialGradient(128, 128, 0, 128, 128, 128);
    g.addColorStop(0, 'rgba(255,241,214,.95)'); g.addColorStop(.5, 'rgba(255,241,214,.35)');
    g.addColorStop(1, 'rgba(255,241,214,0)');
    x.fillStyle = g; x.fillRect(0, 0, 256, 256);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  })();
  const wallTex = (() => {
    const c = document.createElement('canvas'); c.width = 8; c.height = 256;
    const x = c.getContext('2d');
    const g = x.createLinearGradient(0, 0, 0, 256);
    g.addColorStop(0, '#f6efe3'); g.addColorStop(0.55, '#ecdfc9'); g.addColorStop(1, '#d9c7a8');
    x.fillStyle = g; x.fillRect(0, 0, 8, 256);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  })();
  function textPlane(draw, w, h, pxW, pxH) {
    const c = document.createElement('canvas'); c.width = pxW; c.height = pxH;
    draw(c.getContext('2d'), pxW, pxH);
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
    return new THREE.Mesh(new THREE.PlaneGeometry(w, h),
      new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false }));
  }
  function roomSign(text, sub) {
    return textPlane((x, W, H) => {
      x.textAlign = 'center';
      x.fillStyle = '#a35f3f'; x.font = '700 46px Roboto, Helvetica, Arial, sans-serif';
      x.fillText(text.toUpperCase().split('').join(' '), W / 2, 74);
      x.fillStyle = '#7d6a58'; x.font = '400 36px Roboto, Helvetica, Arial, sans-serif';
      x.fillText(sub, W / 2, 138);
    }, 3.6, 0.76, 1200, 254);
  }
  function plinthCard(title) {
    return textPlane((x, W, H) => {
      x.fillStyle = 'rgba(253,249,242,.96)'; x.fillRect(0, 0, W, H);
      x.fillStyle = '#2e2118'; x.textAlign = 'center';
      let size = 44; x.font = '400 ' + size + 'px "Yeseva One", Georgia, serif';
      while (x.measureText(title).width > W - 40 && size > 22) { size -= 2; x.font = '400 ' + size + 'px "Yeseva One", Georgia, serif'; }
      x.fillText(title, W / 2, H / 2 + size * 0.36);
    }, 0.62, 0.16, 620, 160);
  }
  // where a piece stands: on the ring at its angle, its bottom on the plinth top
  const ringPos = (R, a, y) => new THREE.Vector3(R * Math.sin(a), y, -R * Math.cos(a));
  const standY = (s, top) => top - (s.fitMin !== undefined ? s.fitMin : -FIT * 0.3) * ROOM_SCALE + 0.02;

  function layoutRoom(list, opts) {
    roomPlinths.clear();
    const who = roomMode.artist, first = who.split(' ')[0];
    const plain = !!(opts && opts.plain);
    const made = plain ? list.slice() : list.filter(s => s.it.artist === who);
    const opt = plain ? [] : list.filter(s => s.it.artist !== who);
    const order = made.concat(opt);
    roomMode.list = order; roomMode.made = made.length; roomMode.opt = opt.length;
    const n = order.length;
    // one ring up to twelve pieces, two rings beyond; with both kinds present the inner ring
    // holds the modelled work and the outer the optimized scans
    let inner, outer;
    if (n <= 12) { inner = order; outer = []; }
    else if (made.length && opt.length && made.length <= 14) { inner = made; outer = opt; }
    else { inner = order.slice(0, Math.ceil(n / 2)); outer = order.slice(Math.ceil(n / 2)); }
    const rings = [{ items: inner, R: n <= 12 ? 6.2 : 6.6, top: 0.95, col: [0, 1] },
                   { items: outer, R: 10.2, top: 1.25, col: [2, 3] }];
    roomOuterR = outer.length ? 10.2 : 6.2;
    const signAt = [];
    rings.forEach((ring, ri) => {
      const m = ring.items.length; if (!m) return;
      const step = Math.min(2 * Math.PI / m, 2.7 / ring.R);       // never sparser than 2.7 m
      const span = step * (m - 1);
      const start = -span / 2 + (ri === 1 && inner.length ? step / 2 : 0);
      ring.items.forEach((s, k) => {
        const a = start + k * step;
        s.roomAng = a; s.roomR = ring.R; s.roomTop = ring.top;
        const w = 0.82;
        const box = new THREE.Mesh(new THREE.BoxGeometry(w, ring.top, w),
          new THREE.MeshStandardMaterial({ color: PL_COL[ring.col[k % 2]], roughness: 0.7 }));
        box.position.copy(ringPos(ring.R, a, ring.top / 2)); box.rotation.y = -a;
        roomPlinths.add(box);
        const pool = new THREE.Mesh(new THREE.PlaneGeometry(3.6, 3.6),
          new THREE.MeshBasicMaterial({ map: glowTex, transparent: true, depthWrite: false, opacity: 0.75 }));
        pool.rotation.x = -Math.PI / 2; pool.position.copy(ringPos(ring.R, a, 0.004));
        roomPlinths.add(pool);
        const card = plinthCard(s.it.title);
        card.position.copy(ringPos(ring.R - w / 2 - 0.012, a, ring.top - 0.17)); card.rotation.y = -a;
        roomPlinths.add(card);
        s.pivot.rotation.set(0, 0, 0);                 // upright, however it was left
        s.roomPos = ringPos(ring.R, a, standY(s, ring.top));
        s.roomScale = ROOM_SCALE;
        s.wrap.position.copy(s.roomPos); s.wrap.rotation.y = -a;
        s.wrap.scale.setScalar(ROOM_SCALE); s.wrap.visible = s.loaded;
        s.mats.forEach(mm => { mm.opacity = 1; }); s.shadow.material.opacity = 0;
        if ((made.length && s === made[0]) || (opt.length && s === opt[0])) signAt.push({ s, isMade: s === made[0] && made.length > 0 });
      });
    });
    signAt.forEach(({ s, isMade }) => {
      const cnt = isMade ? made.length : opt.length;
      const sg = plain ? roomSign(who, cnt + (cnt === 1 ? ' objet' : ' objets') + ' enregistrés')
        : roomSign(isMade ? 'Modélisé par ' + first : 'Optimisé par ' + first,
        cnt + (isMade ? (cnt === 1 ? ' pièce' : ' pièces') + ' créées de zéro' : (cnt === 1 ? ' numérisation' : ' numérisations') + ' préparées pour le web'));
      sg.position.copy(ringPos(s.roomR + 1.2, s.roomAng, s.roomTop + 2.35)); sg.rotation.y = -s.roomAng;
      roomPlinths.add(sg);
    });
    if (!(opts && opts.hall)) {
      // the room itself: a warm plaster drum, a stone floor, a haze that softens the far side
      const RW = roomOuterR + 3.6;
      const wall = new THREE.Mesh(new THREE.CylinderGeometry(RW, RW, 9, 72, 1, true),
        new THREE.MeshBasicMaterial({ map: wallTex, side: THREE.BackSide }));
      wall.position.y = 4.5; roomPlinths.add(wall);
      const floor = new THREE.Mesh(new THREE.CircleGeometry(RW + 0.05, 72),
        new THREE.MeshStandardMaterial({ color: 0xd6c4a5, roughness: 0.95 }));
      floor.rotation.x = -Math.PI / 2; roomPlinths.add(floor);
      const skirt = new THREE.Mesh(new THREE.CylinderGeometry(RW - 0.01, RW - 0.01, 0.12, 72, 1, true),
        new THREE.MeshBasicMaterial({ color: 0xb59f7e, side: THREE.BackSide }));
      skirt.position.y = 0.06; roomPlinths.add(skirt);
    }
    roomYaw = roomYawT = made.length ? made[0].roomAng : order[0].roomAng;
    roomPitch = roomPitchT = 0;
    roomCamPos.set(0, ROOM_EYE, 0);
  }

  function placeIfInRoom(s) {
    if (!roomMode || !s.roomPos) return;
    s.roomPos.y = standY(s, s.roomTop);
    s.wrap.position.copy(s.roomPos); s.wrap.rotation.y = -s.roomAng;
    s.wrap.scale.setScalar(s.roomScale); s.wrap.visible = true;
    s.mats.forEach(m => { m.opacity = 1; }); s.shadow.material.opacity = 0;
  }
  // Who you are standing with. Their role and the opening of their own profile text, never
  // anything written for them, and nothing at all for the saved-objects room, which is yours.
  function paintRoomWho() {
    const box = document.getElementById('room-who');
    if (!box) return;
    const p = roomMode && CFG.people && CFG.people[roomMode.artist];
    if (!p || roomFocus) { box.hidden = true; return; }
    const line = document.getElementById('room-line');
    const prof = document.getElementById('room-prof');
    if (line) { line.textContent = p.line || ''; line.hidden = !p.line; }
    if (prof) { prof.href = linkUrl(p.href); prof.hidden = !p.href; }
    box.hidden = false;
  }
  function paintRoomBar() {
    if (!roomMode) return;
    document.body.classList.toggle('room-focus', !!roomFocus);
    if (roomTitle) roomTitle.textContent = roomMode.artist;
    if (roomEyebrow) {
      // the eyebrow carries their role, so the sentence below it gets the whole width
      const who = CFG.people && CFG.people[roomMode.artist];
      roomEyebrow.textContent = roomFocus ? 'De près'
        : 'Galerie' + (who && who.role ? ' \u00b7 ' + who.role : '');
    }
    paintRoomWho();
    if (roomCount) {
      const bits = [];
      if (roomMode.made) bits.push(roomMode.made + ' modélisés');
      if (roomMode.opt) bits.push(roomMode.opt + ' optimisés');
      roomCount.textContent = bits.join(' · ');
    }
    if (roomFocus) paint(roomFocus.i);
  }
  function setFocus(s) {
    roomFocus = s;
    if (s) { s.pivot.rotation.x = onPhone() ? (s.tilt || 0) : 0; load(s); roomYawT = s.roomAng; roomPitchT = 0; }
    paintRoomBar();
  }
  // the piece nearest to where you are looking, and the one after it in either direction
  function roomNearest() {
    const L = roomMode.list; let best = 0;
    const d = (a, b) => Math.abs(Math.atan2(Math.sin(a - b), Math.cos(a - b)));
    L.forEach((s, k) => { if (d(s.roomAng, roomYawT) < d(L[best].roomAng, roomYawT)) best = k; });
    return best;
  }
  function roomStep(dir) {
    const L = roomMode.list.slice().sort((a, b) => a.roomAng - b.roomAng);
    const cur = L.indexOf(roomMode.list[roomNearest()]);
    const nxt = L[clamp(cur + dir, 0, L.length - 1)];
    if (roomFocus) setFocus(nxt); else { roomYawT = nxt.roomAng; roomPitchT = 0; }
  }

  // Everybody with a gallery: exactly the two fields a room is built from, so a name is only
  // ever made clickable when there is somewhere for it to go.
  const ROOM_PEOPLE = Array.from(new Set(CFG.items
    .flatMap(i => [i.artist, i.person && i.person.name]).filter(Boolean)))
    .sort((a, b) => b.length - a.length);      // longest first: "Ann" must not eat "Ann Marie"
  const escHtml = t => String(t).replace(/[&<>"]/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const escRe = t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // One pass over the line, never a replace per name: a second pass would find the names it
  // had just written into the markup. Same trap as the translation table.
  const WHO_RE = ROOM_PEOPLE.length
    ? new RegExp('(' + ROOM_PEOPLE.map(escRe).join('|') + ')', 'g') : null;
  function creditHtml(credit) {
    const safe = escHtml(credit);
    if (!WHO_RE) return safe;
    return safe.replace(WHO_RE, n =>
      '<button type="button" class="wf-who" data-who="' + n + '">' + n + '</button>');
  }
  const byLine = document.getElementById('wf-by');
  if (byLine) byLine.addEventListener('click', e => {
    const b = e.target.closest && e.target.closest('.wf-who,.wf-ava');
    if (!b) return;
    openRoom(b.dataset.who);
    if (window.tx) tx('room_from_credit', { artist: b.dataset.who });
  });

  const inRoomOf = (it, who) => it.artist === who || (it.person && it.person.name === who);
  function openRoom(artist, opts) {
    const list = opts && opts.list ? opts.list : slots.filter(s => inRoomOf(s.it, artist));
    if (!list.length) return;
    if (roomMode) { roomPlinths.clear(); slots.forEach(s => { s.roomPos = null; }); }
    list.forEach(load);
    list.forEach(x => { x.pivot.rotation.x = 0; });     // on a plinth everything stands straight
    roomMode = { artist, list };
    roomFocus = null; roomHover = null;
    layoutRoom(list, opts);
    // the page underneath sits at the top while a room is open; leaving the room scrolls
    // back to the piece you were nearest to, so nothing is lost
    scrollTo({ top: 0, behavior: 'instant' });
    scene.fog = new THREE.Fog(0xefe5d4, 9, 34);
    document.body.classList.add('in-room');
    if (roomBar) roomBar.hidden = false;
    paintRoomBar();
    if (cameo) cameo.hidden = true;
    closeBubble();
    if (window.tx) tx('room_opened', { artist });
  }
  function closeRoom() {
    if (!roomMode) return;
    const back = roomFocus || roomMode.list[roomNearest()];
    roomMode = null; roomFocus = null; roomHover = null; xrRoomFocus = null;
    roomPlinths.clear();
    scene.fog = null;
    if (xrMode) { xrEnv.visible = !arMode; xrShade.visible = !arMode; xrLabelSlug = null; if (xrLabel) xrLabel.visible = true; }
    document.body.classList.remove('in-room', 'room-focus');
    if (roomBar) roomBar.hidden = true;
    stage.classList.remove('can-pick');
    slots.forEach(s => { s.roomPos = null; s.wrap.rotation.y = 0; });
    homeCamera();
    if (back) jumpTo(x => x.slug === back.it.slug);
    tourEvent('room');
  }
  document.querySelectorAll('.room-open').forEach(b =>
    b.addEventListener('click', () => openRoom(b.dataset.artist)));
  const roomBack = document.getElementById('room-back');
  if (roomBack) roomBack.addEventListener('click', () => {
    if (roomFocus) { setFocus(null); return; }
    closeRoom();
  });
  addEventListener('keydown', e => {
    if (!roomMode) return;
    if (e.key === 'Escape') { if (roomFocus) setFocus(null); else closeRoom(); }
  });
  // the wheel turns you round the room instead of scrolling a page that is not there
  addEventListener('wheel', e => {
    if (!roomMode) return;
    e.preventDefault();
    if (roomFocus) return;
    const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    roomYawT += d * 0.0022;
  }, { passive: false });

  function roomHit(e) {
    const r = stage.getBoundingClientRect();
    ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    camera.updateMatrixWorld();
    ray.setFromCamera(ndc, camera);
    const hits = ray.intersectObjects(roomMode.list.filter(s => s.loaded).map(s => s.wrap), true);
    if (!hits.length) return null;
    let n = hits[0].object;
    while (n && !roomMode.list.some(s => s.wrap === n)) n = n.parent;
    return roomMode.list.find(x => x.wrap === n) || null;
  }
  stage.addEventListener('pointermove', e => {
    if (!roomMode || dragging) return;
    roomHover = roomHit(e);
    stage.classList.toggle('can-pick', !!roomHover && roomHover !== roomFocus);
  }, { passive: true });
  // tap a piece to walk up to it, tap another to move on, tap the room to step back
  function pickInRoom(e) {
    const s = roomHit(e);
    if (!s) { if (roomFocus) setFocus(null); return; }
    setFocus(roomFocus === s ? null : s);
    if (roomFocus && window.tx) tx('room_pick', { object: s.it.slug });
  }

  // For curiosity only: ?hall=1 puts the same ring of scans inside Patrick's museum hall
  // instead of the plaster drum. The real museum is a separate project.
  if (/[?&]hall=1/.test(location.search)) {
    const hallList = slots.filter(s => s.it.real).slice(0, 14);
    setTimeout(() => {
      openRoom('Dans la salle du musée, un aperçu', { hall: true, list: hallList });
      loader.load(MODEL_BASE + 'patrick-museum-main-hall.glb', g => {
        const o = g.scene;
        const box = new THREE.Box3().setFromObject(o);
        const size = box.getSize(new THREE.Vector3()), mid = box.getCenter(new THREE.Vector3());
        const k = 38 / Math.max(size.x, size.z);          // the hall as a real building
        o.scale.setScalar(k);
        o.position.set(-mid.x * k, -box.min.y * k, -mid.z * k);
        roomPlinths.add(o);
      });
    }, 600);
  }

  // Ines: on a phone the Share button is just "Share", so four actions fit on one line. An
  // iPad or anything wider keeps the whole line, which is the point of the button.
  const shareFull = shareBtn ? shareBtn.textContent : '';
  function resize() {
    if (shareBtn) shareBtn.textContent = matchMedia('(max-width:760px)').matches ? 'Partager' : shareFull;
    const w = stage.clientWidth, h = stage.clientHeight;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.fov = w < 760 ? 46 : 36;
    camera.updateProjectionMatrix();
    if (!roomMode && !xrMode) homeCamera();
    readScroll();
  }
  addEventListener('resize', resize, { passive: true });
  addEventListener('scroll', readScroll, { passive: true });
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    document.documentElement.style.scrollSnapType = 'y proximity';
  }
  // a backgrounded tab freezes the animation loop, so re-sync when it comes back
  document.addEventListener('visibilitychange', () => { if (!document.hidden) readScroll(); });
  resize();
  cursor = target;
  load(slots[0]);

  if (XR_PREVIEW) {
    // no headset: hold the same scene and stand where the viewer would stand
    setTimeout(enterXR, 900);
    stage.addEventListener('pointermove', e => {
      if (dragging) previewYaw -= (e.clientX - lastX) * 0.004;
    }, { passive: true });
  }

  // she introduces herself once, so the opening screen does not have to
  const GREETED = 'tanitxr.greeted';
  setTimeout(() => {
    // greet on the first visit, and welcome back on later ones once there is progress to note
    let seenBefore = false;
    try { seenBefore = localStorage.getItem(GREETED) === '1'; } catch (e) { seenBefore = true; }
    const returning = seenBefore && readProg().seen.length > 3;
    if ((seenBefore && !returning) || !bubble || demoOn || TOUR_ON) return;
    // on a phone the welcome back is a line in the heart tray instead, see paintTray
    if (returning && onPhone()) return;
    try { localStorage.setItem(GREETED, '1'); } catch (e) { /* private mode */ }
    const greet = () => quietly(() => {
    if (bubbleOpen) return;
    bubbleOpen = true;
    bubble.hidden = false;
    if (dot) dot.classList.remove('in');
    const prog = readProg();
    const left = CFG.items.length - prog.seen.length;
    if (bubbleText) bubbleText.textContent = prog.seen.length > 3 && left > 0
      ? 'Content de vous revoir ! ' + prog.seen.length + ' vus jusqu’ici, ' + left + ' restants.'
      : 'Bonjour, je suis Nura. Faites glisser un objet pour le tourner, enregistrez ce qui vous plaît, et voyez combien de '
        + 'badges vous pouvez collectionner en chemin.';
    if (bubbleLong) bubbleLong.hidden = true;
    if (moreBtn) { moreBtn.hidden = true; moreBtn.dataset.offer = ''; }
    beHappy();
    flare = 1;
    });
    if (onPhone()) onFirstAct = greet; else greet();
  }, 4200);

  let wanted = '';
  try { wanted = decodeURIComponent(location.hash.slice(1)); } catch (e) { wanted = ''; }
  // --- the numbers a grant asks for: who came, how long they stayed, how deep they went ---
  if (window.tx) {
    const ua = navigator.userAgent;
    const device = /OculusBrowser|Quest|Pico|VisionOS|Vision Pro/i.test(ua) ? 'headset'
      : /Mobi|Android|iPhone|iPad/i.test(ua) ? 'phone' : 'desktop';
    tx('explore_open', { device });
    if (wanted && wanted !== 'class' && !wanted.startsWith('saved=') && !/^tour/.test(wanted)) tx('share_landing', { object: wanted });
    if (wanted.startsWith('saved=')) tx('share_landing', { object: 'saved-collection' });
    if (TOUR_ON) tx('tour_start');
    // minutes spent, as milestones (reliable, unlike a beacon at exit); the clock pauses in another tab
    const MARKS = [[60, '1-min'], [180, '3-min'], [600, '10-min'], [1200, '20-min']];
    let active = 0, last = performance.now(), mi = 0;
    setInterval(() => {
      const now = performance.now();
      if (document.visibilityState === 'visible') active += (now - last) / 1000;
      last = now;
      while (mi < MARKS.length && active >= MARKS[mi][0]) { tx('dwell', { step: MARKS[mi][1] }); mi++; }
    }, 5000);
    // distinct objects looked at in this visit, as milestones
    const DEPTH = [3, 10, 25, 50];
    const seenNow = new Set(); let di = 0;
    window.addEventListener('tanitxr:view', e => {
      seenNow.add(e.detail);
      while (di < DEPTH.length && seenNow.size >= DEPTH[di]) { tx('depth', { step: DEPTH[di] + '-objects' }); di++; }
      if (seenNow.size === CFG.items.length) tx('depth', { step: 'everything' });
    });
  }
  if (wanted.startsWith('saved=')) {              // someone shared their collection
    const list = wanted.slice(6).split(',').filter(sl => CFG.items.some(x => x.slug === sl));
    if (list.length) {
      writeSaved(Array.from(new Set(readSaved().concat(list))));
      paintTray();
      if (tray) tray.hidden = false;
      goTo(list[0]);
    }
  } else if (wanted === 'class') {                // explore/#class: straight to the class's scans
    jumpTo(it => it.cls);
  } else if (wanted) {
    const i = slots.findIndex(x => x.it.slug === wanted);
    if (i >= 0 && sections[i]) {
      // straight to it: the eased cursor used to walk through every object on the way,
      // naming each in the address bar and counting a view for each
      target = cursor = i;
      scrollTo({ top: midOf(sections[i]), behavior: 'instant' });
      readScroll();
    }
  }
  paintTray();

  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let dimK = 1;
  const clock = new THREE.Clock();
  let headingWas = false, unloadTick = 0;
  function frame() {
    const dt = Math.min(clock.getDelta(), 0.05);
    if (xrMode) {                                   // the headset owns the camera
      if (XR_PREVIEW) {                             // no headset: stand where a viewer stands
        camera.position.set(0, XR_EYE, 0);
        camera.rotation.set(0, previewYaw, 0);
        camera.fov = 70;
        camera.updateProjectionMatrix();
        camera.updateMatrixWorld();
      }
      if (roomMode) { xrRoomFrame(dt); return; }
      if (xrLabel && !xrLabel.visible) { xrLabel.visible = true; xrLabelSlug = null; }
      xrPollInput(dt);
      xrCursor += (xrTarget - xrCursor) * (reduce ? 1 : 0.1);
      cursor = target = xrCursor;                   // so save, share and Nura agree on the object
      const front = xrCurrent();
      paint(front.i);
      if (xrLabelSlug !== front.it.slug && Math.abs(xrCursor - front.i) < 0.3) paintXRLabel(front.it);
      const te = clock.elapsedTime;
      if (xrInside) {
        slots.forEach(s => {
          if (s !== xrInside.s) { s.wrap.visible = false; return; }
          s.wrap.visible = true;
          s.wrap.scale.setScalar(1);
          s.wrap.position.set(xrInside.cx, xrInside.floorY, xrInside.cz);
          s.mats.forEach(m => { m.opacity = 1; });
          s.shadow.material.opacity = 0;
        });
        xrShade.material.opacity = 0;
        if (mixer) mixer.update(dt);
        renderer.render(scene, camera);
        return;
      }
      slots.forEach(s => {
        const d = s.i - xrCursor, ad = Math.abs(d);
        const a = Math.max(0, 1 - ad * 1.3);
        if (ad < 1.6) load(s);
        s.wrap.visible = s.loaded && a > 0.005;
        if (!s.wrap.visible) return;
        // the same rise and settle as the page, in front of you instead of down the screen
        const e = 1 - Math.pow(1 - Math.min(1, ad), 2);
        const sc = xrScaleOf(s) * (arMode ? 1 : (0.78 + 0.22 * a));
        const baseY = arMode ? -xrBottom(s) * sc : XR_EYE - 0.3;
        s.wrap.position.set(0, baseY - Math.sign(d) * e * (arMode ? 1.2 : 2.4), -xrDist() - e * 2.2);
        s.wrap.scale.setScalar(sc);
        s.mats.forEach(m => { m.opacity = a; });
        s.shadow.material.opacity = 0;              // the floor carries the shadow in here
        if (!reduce && !xrGrab && ad < 0.5) s.pivot.rotation.y += dt * 0.1;
      });
      xrShade.material.opacity = 0.9;
      xrTurn();                                     // hold the trigger and move the hand to turn it
      if (mixer) mixer.update(dt);
      if (nura) {
        nuraHolder.visible = true;
        // Ines, 23 Oct: she used to swing round as the object turned, which read as lag in the
        // headset. In here she stands in one spot beside the object, breathing, facing you.
        nuraHolder.scale.setScalar(arMode ? 0.36 : 0.48);
        const R = arMode ? 0.8 : 1.35;
        nuraHolder.position.set(R * 0.92 + Math.sin(te * 0.43) * 0.03,
                                (arMode ? 0.95 : XR_EYE - 0.9) + Math.sin(te * 1.05) * 0.03,
                                -xrDist() + (arMode ? 0.25 : 0.45) + R * 0.3);
        nura.rotation.y = nuraBaseYaw + Math.atan2(-nuraHolder.position.x, -nuraHolder.position.z)
                          + Math.sin(te * 0.5) * 0.05;
        nura.rotation.x = 0;
        nura.rotation.z = Math.sin(te * 0.8) * 0.02;
      }
      renderer.render(scene, camera);
      return;
    }
    entryK = Math.min(1, entryK + dt * 0.9);        // a short warm-up, nothing to click
    amb.intensity = LIT.amb * (0.25 + 0.75 * entryK);
    l1.intensity = LIT.l1 * (0.2 + 0.8 * entryK);
    l2.intensity = LIT.l2 * entryK;
    l3.intensity = LIT.l3 * entryK;
    shaft.intensity = 40 * (1 - entryK);
    shaft.target.position.set(0, 0, 0);
    dust.visible = entryK < 0.99;
    dust.children.forEach((m, i) => {
      m.material.opacity = 0.45 * (1 - entryK);
      if (!reduce) m.position.y += Math.sin(clock.elapsedTime * m.userData.s + i) * 0.0009;
    });
    const t = clock.elapsedTime;
    if (roomMode) {
      slots.forEach(s => { s.wrap.visible = false; });
      roomYaw += (roomYawT - roomYaw) * (reduce ? 1 : 0.1);
      roomPitch += (roomPitchT - roomPitch) * (reduce ? 1 : 0.1);
      const F = roomFocus;
      // where you stand: the middle of the room, or two and a half metres from the piece
      const wantPos = F ? ringPos(F.roomR - 2.5, F.roomAng, ROOM_EYE - 0.05) : new THREE.Vector3(0, ROOM_EYE, 0);
      roomCamPos.lerp(wantPos, reduce ? 1 : 0.08);
      camera.position.copy(roomCamPos);
      const wantFov = F ? (narrow() ? 52 : 40) : (narrow() ? 72 : 58);
      if (Math.abs(camera.fov - wantFov) > 0.05) { camera.fov += (wantFov - camera.fov) * 0.1; camera.updateProjectionMatrix(); }
      if (F) camera.lookAt(F.roomPos.x, F.roomPos.y + 0.05, F.roomPos.z);
      else camera.lookAt(roomCamPos.x + Math.sin(roomYaw) * Math.cos(roomPitch),
                         roomCamPos.y + Math.sin(roomPitch) - 0.08,
                         roomCamPos.z - Math.cos(roomYaw) * Math.cos(roomPitch));
      roomMode.list.forEach(s => {
        if (!s.loaded || !s.roomPos) return;
        s.wrap.visible = true;
        const isF = F === s, isH = roomHover === s && !F;
        const sc = isF ? s.roomScale * 1.06 : (isH ? s.roomScale * 1.05 : s.roomScale);
        s.wrap.scale.lerp(new THREE.Vector3(sc, sc, sc), 0.12);
        if (s.fitMin !== undefined) s.wrap.position.y = s.roomTop - s.fitMin * s.wrap.scale.y + 0.02;
        s.mats.forEach(m => { m.opacity = 1; });
        s.shadow.material.opacity = 0;
        if (!reduce && (isF || isH)) s.pivot.rotation.y += dt * (isF ? 0.16 : 0.3);
        else if (!isF && Math.abs(s.pivot.rotation.y) > 0.001 && !dragging) s.pivot.rotation.y *= 0.9;
      });
      if (mixer) mixer.update(dt);
      if (nuraHolder) nuraHolder.visible = false;
      renderer.render(scene, camera);
      return;
    }
    if (nuraHolder) nuraHolder.visible = true;
    cursor += (target - cursor) * (reduce ? 1 : 0.12);
    if (!dragging) idle += dt;
    paint(Math.round(clamp(cursor, 0, slots.length - 1)));
    const headingOn = !!document.querySelector('.warea.on');
    if (headingOn !== headingWas) {
      headingWas = headingOn;
      document.body.classList.toggle('heading-on', headingOn);   // phones: the chips step aside
    }
    dimK += ((headingOn ? 0.3 : 1) - dimK) * (reduce ? 1 : 0.1);
    if (!roomMode && !xrMode && !inside && (++unloadTick % 90) === 0) {
      const c0 = Math.round(cursor);
      slots.forEach(s => { if (s.loaded && Math.abs(s.i - c0) > 8) unload(s); });
    }

    slots.forEach(s => {
      // the room you are standing in is placed by stepInside, not by the layout, or the next
      // frame would put it back across the street
      if (inside && inside.s === s) {
        s.wrap.visible = true;
        s.mats.forEach(m => { m.opacity = 1; });
        s.shadow.material.opacity = 0;
        return;
      }
      const d = s.i - cursor;                       // 0 = front and centre
      const ad = Math.abs(d);
      const a = Math.max(0, 1 - ad * 1.3);
      s.wrap.visible = s.loaded && a > 0.005;
      if (!s.wrap.visible) return;
      // ease the travel so an object rises and settles rather than sliding past
      const e = 1 - Math.pow(1 - Math.min(1, ad), 2);
      s.wrap.position.set(0, -Math.sign(d) * e * 3.6, -e * 3.0);
      s.wrap.scale.setScalar(0.78 + 0.22 * a);
      const breathe = ad < 0.5 && !reduce ? Math.sin(t * 0.8) * 0.012 : 0;
      s.wrap.position.y += breathe;                 // the faintest float, so it feels alive
      s.mats.forEach(m => { m.opacity = a * dimK; });
      s.shadow.material.opacity = a * 0.8 * dimK;
      if (!reduce && !dragging && idle > 2.2 && ad < 0.5) s.pivot.rotation.y += dt * 0.14;
    });

    scanTarget = demoOn ? 1 : 0;
    scanT += (scanTarget - scanT) * (reduce ? 1 : 0.1);
    demo.visible = scanT > 0.01;
    document.body.classList.toggle('demoing', scanT > 0.5);
    if (demo.visible) {
      demo.scale.setScalar(1.0);
      demo.position.set(0, 0, 0);                    // centred on the object you are viewing
      demo.children.forEach(ch => {
        if (ch.material && ch.material.isLineDashedMaterial) ch.material.opacity = 0.9 * scanT;
      });

      // one full circle per pass, stepping up a ring each time
      const per = 5.0;
      const loop = (t % (per * RINGS.length)) / per;
      const ring = Math.floor(loop) % RINGS.length;
      const a2 = (loop % 1) * Math.PI * 2;
      const y = RINGS[ring];
      demoAngle = a2; demoY = y;
      if (phone) {
        phone.position.set(Math.cos(a2) * 1.75, y, Math.sin(a2) * 1.75);
        phone.lookAt(0, y * 0.45, 0);
        phone.visible = scanT > 0.15;
      }
    }
    if (mixer) mixer.update(dt);
    if (nura) {
      // park her a fixed fraction across the frame, so she is never cut off
      const halfH = Math.tan(camera.fov * Math.PI / 360) * camera.position.z;
      const halfW = halfH * camera.aspect;
      ptr.x += (ptr.tx - ptr.x) * 0.06;
      ptr.y += (ptr.ty - ptr.y) * 0.06;
      // on a phone she is smaller and stands up in the top corner, under the chips, so the
      // middle of the screen is the object's alone
      const ph = narrow();
      nuraHolder.scale.setScalar(ph ? 0.48 : 1);
      const homeX = ph ? halfW * 0.74 : clamp(halfW * 0.52, 1.0, 2.9);   // Ilano: further from the object
      // when you turn the object, she swings around it with you, within a comfortable arc
      const frontObj = slots[shown];
      const spin = frontObj ? frontObj.pivot.rotation.y : 0;
      const swing = clamp(spin * 0.3, -0.65, 0.65);
      const hx = Math.cos(swing) * homeX + Math.sin(t * 0.43) * 0.07 + ptr.x * 0.16;
      const hz = (ph ? 0.2 : 0.9) + Math.sin(swing) * homeX * 0.55;
      const hy = (ph ? camera.position.y + halfH * 0.34 : -halfH * 0.16) + Math.sin(t * 1.05) * 0.075 - ptr.y * 0.1;
      if (scanT > 0.05) {
        // she flies the circle herself, just behind the phone, and shows you how
        const R = 1.75 * (demo.scale.x || 1) + 0.7;
        const ox = demo.position.x + Math.cos(demoAngle - 0.42) * R;
        const oz = demo.position.z + Math.sin(demoAngle - 0.42) * R;
        const oy = demo.position.y + demoY * (demo.scale.y || 1) + 0.1;
        nuraHolder.position.x += ((1 - scanT) * hx + scanT * ox - nuraHolder.position.x) * 0.12;
        nuraHolder.position.y += ((1 - scanT) * hy + scanT * oy - nuraHolder.position.y) * 0.12;
        nuraHolder.position.z += ((1 - scanT) * hz + scanT * oz - nuraHolder.position.z) * 0.12;
      } else {
        nuraHolder.position.x += (hx - nuraHolder.position.x) * 0.1;
        nuraHolder.position.y += (hy - nuraHolder.position.y) * 0.14;
        nuraHolder.position.z += (hz - nuraHolder.position.z) * 0.1;
      }
      // she looks at the new object for a moment, then back at you and your cursor
      glance = Math.max(0, glance - dt);
      const look = Math.min(1, glance) * 0.75;
      // ...and while you are actually turning something, she watches the thing you are
      // turning. Tracking the cursor at that moment reads as her hanging off the end of the
      // mouse. She holds the look for about half a second after you let go, because snapping
      // straight back is the tell that it was a rule and not attention.
      watch = clamp(watch + (dragging && axis === 'x' && !roomMode ? dt * 5 : -dt * 1.8), 0, 1);
      if (scanT > 0.5) {
        // turn inward and watch the object as she circles it.
        // At yaw = nuraBaseYaw she faces +Z, which is the camera, so the yaw that points
        // her at a target is simply that base plus the bearing to it.
        const dx = demo.position.x - nuraHolder.position.x;
        const dz = demo.position.z - nuraHolder.position.z;
        const want = nuraBaseYaw + Math.atan2(dx, dz);
        let diff = want - nura.rotation.y;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        nura.rotation.y += diff * 0.16;
      } else {
        const idleYaw = nuraBaseYaw + ptr.x * 0.5 + Math.sin(t * 0.5) * 0.06 + look
                        - clamp(spin * 0.3, -0.65, 0.65);
        let yaw = idleYaw;
        if (watch > 0.001 && frontObj) {
          const dx = frontObj.wrap.position.x - nuraHolder.position.x;
          const dz = frontObj.wrap.position.z - nuraHolder.position.z;
          // She floats in front of the object and off to one side, so facing it squarely is a
          // 113 degree turn, which puts her back to you at the moment you are using the page.
          // Stopping at a three quarter turn still reads as looking at the thing, and you keep
          // her face. Raise this toward Math.PI if you want the full head turn.
          let d = Math.atan2(dx, dz);
          while (d > Math.PI) d -= Math.PI * 2;      // turn the short way round
          while (d < -Math.PI) d += Math.PI * 2;
          // A fixed direction, not an offset from where the cursor has her: at full watch she
          // holds still and looks at the object, instead of drifting along with the drag.
          const watchYaw = nuraBaseYaw + clamp(d, -0.9, 0.9);
          let diff = watchYaw - idleYaw;
          while (diff > Math.PI) diff -= Math.PI * 2;
          while (diff < -Math.PI) diff += Math.PI * 2;
          yaw = idleYaw + diff * watch;
        }
        nura.rotation.y = yaw;
      }
      nura.rotation.x = -ptr.y * 0.16 * (1 - watch);
      nura.rotation.z = Math.sin(t * 0.8) * 0.03;
      sparks.children.forEach(m => {
        m.userData.a += dt * m.userData.sp;
        m.position.set(Math.cos(m.userData.a) * m.userData.r,
                       m.userData.y + Math.sin(t * m.userData.sp + m.userData.a) * 0.09,
                       Math.sin(m.userData.a) * m.userData.r * 0.7);
        m.material.opacity = clamp(0.3 + 0.5 * (0.5 + 0.5 * Math.sin(t * 2 + m.userData.a))
                                   + flare * 0.7, 0, 1);
        m.scale.setScalar(1 + flare * 1.4);
      });
      flare = Math.max(0, flare - dt * 1.1);
      const head = new THREE.Vector3(0, NURA_H * 1.02, 0);
      nuraHolder.localToWorld(head);
      head.project(camera);
      const r = stage.getBoundingClientRect();
      const sx = r.left + (head.x * 0.5 + 0.5) * r.width;
      const sy = r.top + (-head.y * 0.5 + 0.5) * r.height;
      if (bubble && !bubble.hidden) {
        const bw = bubble.offsetWidth || 290;
        const lx = clamp(sx, r.left + bw / 2 + 12, r.right - bw / 2 - 12);
        // Keep the whole bubble clear of the fixed header. Its transform anchors the bottom
        // edge, so the floor is the header's bottom plus the bubble's own height. Without this
        // the bubble slides under the header on a short window and the Donate button covers
        // the text, which is what it looked like on a 14 inch screen.
        const hdr = document.querySelector('header.site');
        const hb = (hdr && !hdr.hidden) ? hdr.getBoundingClientRect().bottom : 0;
        const floor = Math.max(r.top, hb) + bubble.offsetHeight + 12;
        // on a phone she stands in the top right corner, so the bubble sits beside her, to
        // her left, like speech in a comic, rather than above her under the header
        const beside = narrow();
        bubble.classList.toggle('beside', beside);
        bubble.style.left = Math.round(beside ? r.left + 12 : lx) + 'px';
        bubble.style.top = Math.round(beside ? Math.max(sy - 14, hb + 8) : Math.max(sy - 10, floor)) + 'px';
        // Ilano: the tail sat at a fixed spot on the bubble and pointed at nothing once the
        // bubble had been pulled in from the edge. It follows her now.
        if (!beside) bubble.style.setProperty('--tail', Math.round(clamp(sx - (lx - bw / 2) - 7, 16, bw - 30)) + 'px');
      }
      if (dot) {
        dot.style.left = Math.round(sx) + 'px';
        dot.style.top = Math.round(sy) + 'px';
      }
    }

    renderer.render(scene, camera);
  }
  // one frame on demand, for a picture of the page taken from outside
  window.tanitxrFrame = () => { try { frame(); } catch (e) { /* reported below */ } };
  // An exception inside setAnimationLoop silently kills the loop, so never let one escape.
  let loopFault = null;
  renderer.setAnimationLoop(() => {
    try { frame(); }
    catch (e) {
      if (!loopFault) { loopFault = e; console.error('walk: frame failed', e); }
    }
  });


  // The closing card sits over the scene, so while it is up the object's own label and the
  // track switch step out of the way: two sets of words in the same place read as neither.
  const io = new IntersectionObserver(es => es.forEach(e => {
    const on = e.isIntersecting && e.intersectionRatio > 0.5;
    e.target.classList.toggle('on', on);
    if (e.target.classList.contains('wst-end')) {
      // measured against the screen, not against the card: the card is taller than the
      // screen, so "half of the card is showing" can never be true on a short window
      const fills = e.intersectionRect.height / Math.min(innerHeight, e.boundingClientRect.height || 1);
      document.body.classList.toggle('at-end', e.isIntersecting && fills > 0.6);
    }
  }), { threshold: [0, 0.25, 0.5, 0.75, 1] });
  document.querySelectorAll('.wst-intro,.wst-end,.warea').forEach(s => io.observe(s));
}


// ---- How many times this page has been opened. Outside start() on purpose: a visitor whose
// browser cannot run the 3D still opened the page, and was not being counted at all.
// GoatCounter counts people, one hit per visitor per day, so it can never be this number.
(function views() {
  const top = document.getElementById('exp-views');
  const end = document.getElementById('wnum-views');
  const paint = (n, word) => {
    if (end) end.textContent = n.toLocaleString();
    if (!top) return;
    top.querySelector('b').textContent = n.toLocaleString();
    top.querySelector('span').textContent = word;
    top.hidden = false;
  };
  const vc = (CFG && CFG.views) || {};
  const num = (j) => {
    const n = Number(j && (j.value !== undefined ? j.value : j.views));
    return isFinite(n) && n > 0 ? n : 0;
  };
  const ask = (url) => fetch(url).then(r => r.ok ? r.json() : null).then(num).catch(() => 0);
  const peopleInstead = () => {
    if (!CFG.gc) return;
    fetch('https://' + CFG.gc + '.goatcounter.com/counter//explore/.json')
      .then(r => r.ok ? r.json() : null)
      .then(j => {
        const n = parseInt(String((j || {}).count_unique).replace(/\D/g, ''), 10) || 0;
        if (n) paint(n, n === 1 ? 'personne' : 'personnes');
      }).catch(() => {});
  };
  if (!vc.hit) { peopleInstead(); return; }
  ask(vc.hit)
    .then((n) => n || (vc.get ? ask(vc.get) : 0))     // rate limited: read without adding
    .then((n) => { if (n) paint(n, n === 1 ? 'vue' : 'vues'); else peopleInstead(); });
})();
