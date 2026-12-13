import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

class ImageData {
  constructor(width, height, suppliedHeight) {
    if (typeof width !== 'number') {
      this.data = width;
      this.width = height;
      this.height = suppliedHeight;
      return;
    }
    this.width = width;
    this.height = height;
    this.data = new Uint8ClampedArray(width * height * 4);
  }
}

function createElement(tag) {
  const element = {style: {}, dataset: {}, children: [], setAttribute() {}, appendChild(child) {
    child.parentElement = this;
    this.children.push(child);
  }, remove() {
    if (this.parentElement) this.parentElement.children.splice(this.parentElement.children.indexOf(this), 1);
  }};
  if (tag !== 'canvas') return element;
  let width = 0, height = 0, pixels = new Uint8ClampedArray();
  Object.defineProperties(element, {
    width: {get: () => width, set(value) { width = value; pixels = new Uint8ClampedArray(width * height * 4); }},
    height: {get: () => height, set(value) { height = value; pixels = new Uint8ClampedArray(width * height * 4); }},
  });
  const context = {
    save() {}, restore() {},
    clearRect(x, y, w, h) {
      for (let row = Math.max(0, y); row < Math.min(height, y + h); row++) {
        pixels.fill(0, (row * width + Math.max(0, x)) * 4, (row * width + Math.min(width, x + w)) * 4);
      }
    },
    drawImage(source, ...args) {
      const sourceWidth = source.width, sourceHeight = source.height;
      let sx = 0, sy = 0, sw = sourceWidth, sh = sourceHeight, dx = 0, dy = 0, dw = sourceWidth, dh = sourceHeight;
      if (args.length === 2) [dx, dy] = args;
      else if (args.length === 4) [dx, dy, dw, dh] = args;
      else if (args.length === 8) [sx, sy, sw, sh, dx, dy, dw, dh] = args;
      const data = source.getContext('2d').getImageData(0, 0, sourceWidth, sourceHeight).data;
      for (let y = Math.max(0, Math.floor(dy)); y < Math.min(height, Math.ceil(dy + dh)); y++) {
        for (let x = Math.max(0, Math.floor(dx)); x < Math.min(width, Math.ceil(dx + dw)); x++) {
          const sourceX = Math.max(0, Math.min(sourceWidth - 1, Math.floor(sx + (x - dx) * sw / dw)));
          const sourceY = Math.max(0, Math.min(sourceHeight - 1, Math.floor(sy + (y - dy) * sh / dh)));
          const from = (sourceY * sourceWidth + sourceX) * 4, to = (y * width + x) * 4;
          pixels.set(data.subarray(from, from + 4), to);
        }
      }
    },
    getImageData(x, y, width, height) {
      const image = new ImageData(width, height);
      for (let row = 0; row < height; row++) {
        const sourceY = y + row;
        if (sourceY < 0 || sourceY >= element.height) continue;
        const start = Math.max(0, x), end = Math.min(element.width, x + width);
        if (end > start) image.data.set(pixels.subarray((sourceY * element.width + start) * 4,
          (sourceY * element.width + end) * 4), (row * width + start - x) * 4);
      }
      return image;
    },
    putImageData(image, x = 0, y = 0) {
      for (let row = 0; row < image.height; row++) {
        const targetY = y + row;
        if (targetY < 0 || targetY >= height) continue;
        const start = Math.max(0, x), end = Math.min(width, x + image.width);
        if (end > start) pixels.set(image.data.subarray((row * image.width + start - x) * 4,
          (row * image.width + end - x) * 4), (targetY * width + start) * 4);
      }
    },
  };
  element.context = context;
  return Object.assign(element, {
    getContext: () => context,
    toDataURL: () => 'data:image/png;base64,' + Buffer.from(pixels).toString('base64'),
  });
}

const codec = {
  encode(image) { return {width: image.width, height: image.height, rgba: Array.from(image.data)}; },
  decode(value) { return new ImageData(new Uint8ClampedArray(value.rgba), value.width, value.height); },
  png(image) { return new Blob([image.data]); },
};
const sandbox = vm.createContext({
  window: {TextureCodec: codec}, document: {createElement}, ImageData, Blob,
  TextDecoder, TextEncoder, structuredClone, setTimeout,
  performance: {now: () => 0},
  requestAnimationFrame(callback) { const id = (sandbox.frames ||= []).length + 1; sandbox.frames.push({id, callback}); return id; },
  cancelAnimationFrame(id) { sandbox.frames = (sandbox.frames || []).filter(frame => frame.id !== id); },
  async createImageBitmap(blob) {
    const bitmap = Object.assign(createElement('canvas'), {width: 16, height: 16, close() {}});
    const data = new Uint8ClampedArray(await blob.arrayBuffer());
    bitmap.getContext('2d').putImageData(new ImageData(data, 16, 16), 0, 0);
    return bitmap;
  },
});
for (const file of ['textures-manifest.js', 'minecraft-textures.js', 'texture-animation.js', 'minecraft-preview.js', 'resource-packs.js']) {
  vm.runInContext(fs.readFileSync(new URL('../' + file, import.meta.url), 'utf8'), sandbox, {filename: file});
}
const {MinecraftTextures: textures, MinecraftPreview: Preview} = sandbox.window;

function textureDoc(id, changes) {
  const e = textures.resolve(id);
  assert.ok(e, id);
  const {w, h} = e;
  const data = new ImageData(w, h);
  data.data.set([220, 20, 40, 255, 20, 180, 40, 255], (2 * w + 1) * 4);
  const cv = Object.assign(createElement('canvas'), {width: w, height: h});
  cv.getContext('2d').putImageData(data);
  const layers = (Array.isArray(changes) ? changes : [changes])
    .map(layer => ({data, visible: true, opacity: 1, depth: 0, ...layer}));
  return {id, e, w, h, data, cv, layers};
}

async function build(id, changes) {
  const doc = textureDoc(id, changes);
  const preview = Object.assign(Object.create(Preview.prototype), {
    world: createElement('div'), title: {},
    getDoc: textureDoc, stop() {}, syncAuto() {}, transform() {}, start() {},
  });
  await preview.build(doc, false, true);
  assert.equal(preview.title.textContent, doc.e.n);
  return preview.world.children;
}

const animationEntry = {...textures.resolve('item/wooden_hoe'), w: 16, h: 32,
  animation: {width: 16, height: 16, frametime: 1, frames: [0, 1]}};
const animationPixels = new ImageData(16, 32);
animationPixels.data.set([240, 40, 40, 255], (1 * 16 + 1) * 4);
animationPixels.data.set([40, 240, 40, 255], (16 * 16 + 14 * 16 + 14) * 4);
const animationCanvas = Object.assign(createElement('canvas'), {width: 16, height: 32});
animationCanvas.getContext('2d').putImageData(animationPixels, 0, 0);
const animatedDoc = {id: animationEntry.id, source: animationEntry, e: animationEntry,
  w: 16, h: 32, data: animationPixels, cv: animationCanvas, viewTint: false, version: 0,
  layers: [{id: 'base', data: animationPixels, visible: true, opacity: 1, depth: 0}]};
const animatedPreview = Object.assign(Object.create(Preview.prototype), {
  world: createElement('div'), title: {}, host: {classList: {contains: () => true}},
  getDoc: textureDoc, stop() {}, syncAuto() {}, transform() {}, token: 0, auto: false,
  start() { Preview.prototype.start.call(this); },
});
const animatedDepth = new Float32Array(256);
animatedDepth[14*16+14] = 1.375;
animatedDoc.layers[0].depthFrames = [null, animatedDepth];
await animatedPreview.build(animatedDoc, false, true);
assert.equal(animatedPreview.materials[0].depths, null);
const initialEdges = animatedPreview.world.children.filter(face => face.className === 'pv-face pv-face-left pv-item-edge');
assert.equal(initialEdges.length, 1, 'the first frame creates its left silhouette wall');
assert.ok(initialEdges[0].style.cssText.includes('translate3d(-74.375px,'));
const firstTick = sandbox.frames.shift();
firstTick.callback(0);
const secondTick = sandbox.frames.shift();
secondTick.callback(50);
assert.equal(animatedPreview.materials[0].depths[14*16+14], 1.375);
assert.ok(animatedPreview.world.children.some(face=>face.dataset.reliefPixel));
const nextEdges = animatedPreview.world.children.filter(face => face.className === 'pv-face pv-face-left pv-item-edge');
assert.equal(nextEdges.length, 1, 'the next frame replaces the prior silhouette wall');
assert.ok(nextEdges[0].style.cssText.includes('translate3d(63.75px,'), 'animated 3D edges follow the current frame');
assert.deepEqual([...animatedPreview.materials[0].canvas.getContext('2d').getImageData(14, 14, 1, 1).data], [40, 240, 40, 255]);

const crossEntry = {...textures.resolve('block/rose_bush_top'), w: 16, h: 32,
  animation: {width: 16, height: 16, frametime: 1, frames: [0, 1]}};
const crossPixels = new ImageData(16, 32);
crossPixels.data.set([240, 40, 40, 255], (1 * 16 + 1) * 4);
crossPixels.data.set([40, 240, 40, 255], (16 * 16 + 14 * 16 + 14) * 4);
const crossCanvas = Object.assign(createElement('canvas'), {width: 16, height: 32});
crossCanvas.getContext('2d').putImageData(crossPixels, 0, 0);
const crossDoc = {id: crossEntry.id, source: crossEntry, e: crossEntry, w: 16, h: 32,
  data: crossPixels, cv: crossCanvas, viewTint: false, version: 0,
  layers: [{id: 'base', data: crossPixels, visible: true, opacity: 1, depth: 0}]};
const crossPreview = Object.assign(Object.create(Preview.prototype), {
  world: createElement('div'), title: {}, host: {classList: {contains: () => true, remove() {}}},
  getDoc: textureDoc, token: 0, auto: false, syncAuto() {}, transform() {},
  start() { Preview.prototype.start.call(this); }, stop() { Preview.prototype.stop.call(this); },
});
sandbox.frames = [];
await crossPreview.build(crossDoc, false, true);
crossPreview.sheetEdges(crossPreview.materials[0], 170, 170, 2, {angle: 45});
crossPreview.sheetEdges(crossPreview.materials[0], 170, 170, 2, {angle: -45});
assert.equal(crossPreview.materials[0].edgeBuilds.length, 2, 'crossed planes retain both silhouette builders');
assert.equal(crossPreview.world.children.filter(face => face.className === 'pv-face pv-face-left pv-item-edge').length, 2);
const crossFirstTick = sandbox.frames.shift();
crossFirstTick.callback(0);
const crossSecondTick = sandbox.frames.shift();
crossSecondTick.callback(50);
assert.equal(crossPreview.world.children.filter(face => face.className === 'pv-face pv-face-left pv-item-edge').length, 2,
  'all crossed-plane silhouette walls follow the active animation frame');

const animationFixture = {...animationEntry, h: 64,
  animation: {width: 16, height: 16, frametime: 2, frames: [0, {index: 2, time: 5}, 1, {index: 0, time: 3}]}};
assert.equal(textures.frame(animationFixture, 100, 16, 64).index, 2,
  '3D playback uses the same variable-duration frame sequence as the animation editor');
const invalidAnimation = {...animationFixture, animation: {width: 16, height: 16, frames: [{index: 8}]}};
const safeFrame = textures.frame(invalidAnimation, 50, 16, 64);
assert.deepEqual([safeFrame.x, safeFrame.y, safeFrame.w, safeFrame.h, safeFrame.index], [0, 0, 16, 64, 0],
  'invalid frame metadata falls back to the intact sheet instead of indexing outside the image');

for (const id of ['rose_bush_top', 'rose_bush_bottom', 'lilac_top', 'peony_bottom', 'large_fern_top', 'oxeye_daisy']) {
  const entry = textures.resolve('block/' + id);
  assert.equal(textures.blockPreviewKind(entry), 'cross', id);
  assert.equal(textures.reliefModel(entry), null, id);
}
const rose = await build('block/rose_bush_top');
assert.equal(rose.length, 4);
assert.deepEqual(rose.map(face => face.style.transform.match(/^rotateY\((-?\d+)deg\)/)[1]), ['45', '45', '-45', '-45']);
assert.ok(rose.every(face => face.dataset.textureId === 'block/rose_bush_top' && face.style.height === '170px'));
assert.ok(rose[1].style.transform.endsWith('scaleX(-1)'));

const raised = await build('block/rose_bush_top', {depth: 1});
assert.equal(raised.filter(face => !face.dataset.reliefPixel).length, 4);
const relief = raised.filter(face => face.dataset.reliefPixel);
for (const angle of [45, -45]) {
  assert.ok(relief.some(face => face.style.transform.startsWith(`rotateY(${angle}deg)`)));
}

const wheat = await build('block/wheat_stage7');
assert.equal(wheat.length, 8);
assert.ok(wheat.every(face => face.style.transform.includes('translate3d(0px,10.625px,42.5px)')));
assert.equal(textures.reliefModel(textures.resolve('block/wheat_stage7')), null);
const seagrass = await build('block/tall_seagrass_top');
assert.equal(seagrass.length, 8);
assert.ok(seagrass.every(face => face.style.transform.includes('translate3d(0px,0px,42.5px)')));

const recessMap = new Uint8Array(256);
recessMap[33] = 4;
const recessed = await build('block/wheat_stage7', {recessMap});
assert.ok(recessed.some(face => face.dataset.reliefPixel));
assert.ok(recessed.some(face => face.style.cssText?.includes(',-47.8125px,42.5px)')));

assert.equal((await build('block/oak_leaves')).length, 6);
assert.equal(textures.blockPreviewKind(textures.resolve('block/mangrove_roots_side')), 'box');
assert.ok(textures.reliefModel(textures.resolve('block/stone')));
const item = await build('item/wooden_hoe', {depth: 1});
assert.ok(item.some(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-front')));

async function exportFiles(fixtures) {
  let files;
  // Capture the pack just before ZIP compression to inspect the emitted model and texture files.
  sandbox.window.fflate = {zip(input, options, done) { files = input; done(null, new Uint8Array()); }};
  const project = {type: 'pack', name: 'Test pack', size: 16, minecraftVersion: '1.21.1', edits: {}, textureLayers: {}};
  for (const [id, changes] of fixtures) {
    const doc = textureDoc(id, changes);
    const pixels = codec.encode(doc.data);
    project.edits[id] = pixels;
    project.textureLayers[id] = {layers: doc.layers.map(({data, ...layer}, index) =>
      ({...layer, pixels: codec.encode(data), id: index ? 'layer-' + index : 'base'}))};
  }
  await sandbox.window.ResourcePacks.buildZip(project);
  return files;
}
function model(files, path) {
  return JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/' + path + '.json'][0]));
}
function itemFaceZ(face) {
  const css = face.style.transform;
  const center = Number(css.match(/translate3d\([^,]+,[^,]+,([\d.-]+)px/)[1]);
  const offset = Number(css.match(/translateZ\(([\d.-]+)px/)[1]);
  return 8 + (center + (face.className.endsWith('pv-face-back') ? -offset : offset)) * 16 / 170;
}

const mixedMap = new Uint8Array(256);
mixedMap[33] = 8;
const mixedLayer = {depth: 1, recessMap: mixedMap, mirrorDepth: true};
const mixedSheet = await build('item/wooden_hoe', mixedLayer);
const itemFiles = await exportFiles([['item/wooden_hoe', mixedLayer]]);
const hoe = model(itemFiles, 'item/wooden_hoe');
assert.equal(hoe.parent, undefined);
assert.equal(hoe.gui_light, 'front');
assert.deepEqual(hoe.display.thirdperson_righthand.rotation, [0, -90, 55]);
assert.ok(hoe.elements.some(element => element.faces.south?.texture === '#cubeon_relief_0' && element.to[2] === 9.5));
const mirroredItem = hoe.elements.find(element => element.faces.north?.texture === '#cubeon_relief_mirror_0');
assert.deepEqual([mirroredItem.from[2], mirroredItem.to[2]], [6.25, 7.25]);
assert.ok(mixedSheet.some(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-back')
  && itemFaceZ(face) === mirroredItem.from[2]));
assert.ok(hoe.elements.some(element => element.faces.north && element.faces.south && element.to[2] === 7.5));
const withoutMirror = model(await exportFiles([['item/wooden_hoe', {...mixedLayer, mirrorDepth: false}]]), 'item/wooden_hoe');
assert.ok(withoutMirror.elements.every(element => element.from[2] >= 7.25));

const blockWithMirror = await build('block/grass_block_top', mixedLayer);
assert.ok(blockWithMirror.some(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-bottom')
  && !face.dataset.cavity && face.style.transform.includes('translate3d(')));
const blockFiles = await exportFiles([
  ['block/grass_block_top', mixedLayer],
  ['block/grass_block_side', {depth: 1}],
]);
const grass = model(blockFiles, 'block/grass_block');
assert.equal(grass.parent, 'minecraft:block/block');
const grassOverlay = grass.elements.find(element => element.faces.north?.texture === '#cubeon_overlay_north');
assert.deepEqual(grassOverlay.from, grass.elements[0].from, 'grass side overlays line up with the block');
assert.deepEqual(grassOverlay.to, grass.elements[0].to);
for (const [direction, face] of Object.entries(grassOverlay.faces)) {
  assert.deepEqual(face.uv, [0, 0, 16, 16]);
  assert.equal(face.tintindex, 0);
  assert.equal(face.cullface, direction);
}
assert.ok(grass.elements.some(element => element.faces.down?.texture === '#cubeon_relief_grass_block_top_mirror_0'
  && element.from[1] === -1));
assert.ok(grass.elements.some(element => element.faces.up?.texture === '#cubeon_relief_grass_block_top_0'
  && element.faces.up.tintindex === undefined && element.from[1] === 15 && element.to[1] === 15));
assert.ok(grass.elements.some(element => element.faces.south?.texture === '#cubeon_relief_grass_block_side_0'));
assert.ok(Object.keys(blockFiles).some(path => path.endsWith('/grass_block_top/mirror/base.png')));
assert.ok(Object.keys(blockFiles).some(path => path.endsWith('/grass_block_side/base.png')));
assert.equal((await build('block/stone', {depth: 1, mirrorDepth: true})).length,
  (await build('block/stone', {depth: 1})).length);

function paint(predicate, color) {
  const image = new ImageData(16, 16);
  for (let y = 0; y < 16; y++) for (let x = 0; x < 16; x++) {
    if (predicate(x, y)) image.data.set(color(x, y), (y * 16 + x) * 4);
  }
  return image;
}
const checker = paint(() => true, (x, y) => {
  const shade = (x + y) % 2 ? 255 : 0;
  return [shade, shade, shade, 255];
});
const frame = paint((x, y) => x === 0 || y === 0 || x === 15 || y === 15, () => [131, 84, 50, 255]);
const checkerLayers = [{depth: .25, data: checker}, {depth: .5, data: frame}];
const grassStrips = paint((x, y) => (y === 1 && x >= 7 && x < 13) || (x === 7 && y >= 2 && y < 14),
  () => [251, 218, 116, 255]);
const seamFiles = await exportFiles([
  ['block/white_concrete', checkerLayers],
  ['block/grass_block_top', {depth: 1, data: grassStrips}],
]);
const concrete = model(seamFiles, 'block/white_concrete');
assert.ok(concrete.elements.some(element => element.faces.up && element.to[1] === 16.25));
assert.ok(concrete.elements.some(element => element.faces.up?.texture === '#cubeon_relief_white_concrete_1'
  && element.from.join() === '-0.75,16.75,16' && element.to.join() === '0,16.75,16.75'));
assert.ok(concrete.elements.some(element => element.faces.south?.texture === '#cubeon_relief_white_concrete_1'
  && element.from.join() === '-0.75,16,16.75' && element.to.join() === '0,16.75,16.75'));
assert.ok(concrete.elements.every(element => element.to[1] !== 16.25 || !element.faces.south
  || element.faces.south.texture !== '#cubeon_relief_white_concrete_0'));
const framed = await build('block/white_concrete', checkerLayers);
assert.ok(framed.some(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-top')
  && face.style.transform.includes('translate3d(-88.984375px,-92.96875px,88.984375px)')));

const strips = model(seamFiles, 'block/grass_block');
assert.equal(strips.ambientocclusion, false);
const upright = strips.elements.find(element => element.faces.up && element.from.join() === '7,16,2');
assert.equal(upright.faces.west.rotation, 270);
assert.equal(upright.faces.west.cullface, 'up');
assert.equal(upright.faces.west.tintindex, undefined);
assert.deepEqual(upright.faces.west.uv, [7.25, 2, 7.75, 14]);
assert.ok(strips.elements.some(element => element.faces.south?.cullface === 'up'
  && element.from.join() === '8,16,2' && element.to.join() === '13,17,2'));
assert.ok(!strips.elements.find(element => element.from.join() === '7,16,1').faces.south);

function capPixels(face) {
  return Buffer.from(face.style.backgroundImage.match(/base64,([^"]+)/)[1], 'base64');
}
const grassId = 'block/grass_block_top';
const previewStrips = await build(grassId, {depth: 4, data: grassStrips});
const caps = previewStrips.filter(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-top'));
assert.equal(caps.length, 1, 'coplanar strips share one textured cap');
assert.deepEqual(capPixels(caps[0]), Buffer.from(grassStrips.data), 'the cap keeps the painted colors and transparent gaps');
assert.equal(caps[0].style.pointerEvents, 'none');
assert.equal(caps[0].children[0].style.pointerEvents, 'auto');
assert.match(caps[0].children[0].style.clipPath, /^path\("M.*Z M.*Z"\)$/, 'the two strips share the clipped hit area');
assert.equal(strips.elements[0].faces.up.tintindex, 0, 'the grass itself still uses biome tint');

const neutral = paint((x, y) => x === 7 && y >= 2 && y < 4, () => [128, 128, 128, 255]);
const gray = await build(grassId, {depth: .001, data: neutral});
const grayCap = gray.find(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-top'));
const grayWall = gray.find(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-left'));
const grayPixel = (2 * 16 + 7) * 4;
assert.deepEqual([...capPixels(grayCap).subarray(grayPixel, grayPixel + 4)], [73, 95, 45, 255]);
assert.ok(parseFloat(grayWall.style.height) < .02, 'raster overlap cannot overwhelm a very thin wall');
const grayBlock = model(await exportFiles([[grassId, {depth: 1, data: neutral}]]), 'block/grass_block');
const grayRelief = grayBlock.elements.find(element => element.to[1] === 17);
assert.equal(grayRelief.faces.up.tintindex, 0);
assert.equal(grayRelief.faces.west.tintindex, 0);

const sharedCut = new Uint8Array(256);
sharedCut[33] = 2;
const overlappingDepth = [{depth: 1}, {recessMap: sharedCut}];
const combined = model(await exportFiles([['block/stone', overlappingDepth]]), 'block/stone');
assert.ok(combined.elements.some(element => element.faces.up?.uv?.[0] === 1 && element.to[1] === 16.5),
  'a recess on an overlapping layer subtracts from a raised surface');
const combinedPreview = await build('block/stone', overlappingDepth);
assert.ok(combinedPreview.some(face => face.dataset.reliefPixel && face.style.transform.includes('translate3d(0px,-90.3125px,0px)')));

for (const depth of [0.001, 0.037, 0.437]) {
  const fine = await build('item/wooden_hoe', {depth});
  const front = fine.find(face => face.dataset.reliefPixel && face.className.endsWith('pv-face-front'));
  const files = await exportFiles([['item/wooden_hoe', {depth}]]);
  const exported = model(files, 'item/wooden_hoe');
  const raised = exported.elements.find(element => element.faces.south?.texture === '#cubeon_relief_0');
  assert.ok(Math.abs(raised.to[2] - (8.5 + depth)) < 1e-6);
  assert.ok(Math.abs(itemFaceZ(front) - raised.to[2]) < 1e-6);
}
console.log('Bench previews and exports passed for animation timing/edges, plant, signed, mirrored, fine, joined, and painted relief.');
