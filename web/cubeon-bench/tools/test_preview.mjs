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
  const element = {style: {}, dataset: {}, children: [], setAttribute() {}, appendChild(child) { this.children.push(child); }};
  if (tag !== 'canvas') return element;
  let pixels;
  const context = {
    save() {}, restore() {},
    clearRect() { pixels = undefined; },
    drawImage(source) { pixels = source.getContext('2d').getImageData(0, 0, source.width, source.height).data; },
    getImageData(x, y, width, height) {
      const image = new ImageData(width, height);
      if (pixels) image.data.set(pixels.subarray(0, image.data.length));
      return image;
    },
    putImageData(image) { pixels = image.data; },
  };
  return Object.assign(element, {getContext: () => context, toDataURL: () => 'data:image/png,fixture'});
}

const codec = {
  encode(image) { return {width: image.width, height: image.height, rgba: Array.from(image.data)}; },
  decode(value) { return new ImageData(new Uint8ClampedArray(value.rgba), value.width, value.height); },
  png(image) { return new Blob([image.data]); },
};
const sandbox = vm.createContext({
  window: {TextureCodec: codec}, document: {createElement}, ImageData, Blob,
  TextDecoder, TextEncoder, structuredClone, setTimeout,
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
  const layer = {data, visible: true, opacity: 1, depth: 0, ...changes};
  return {id, e, w, h, data, cv, layers: [layer]};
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
    const {data, ...layer} = doc.layers[0];
    project.textureLayers[id] = {layers: [{...layer, pixels, id: 'base'}]};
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
  return 8 + (center - offset) * 16 / 170;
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
assert.ok(grass.elements.some(element => element.faces.down?.texture === '#cubeon_relief_grass_block_top_mirror_0'
  && element.from[1] === -1));
assert.ok(grass.elements.some(element => element.faces.up?.texture === '#cubeon_relief_grass_block_top_0'
  && element.faces.up.tintindex === 0 && element.from[1] === 15 && element.to[1] === 15));
assert.ok(grass.elements.some(element => element.faces.south?.texture === '#cubeon_relief_grass_block_side_0'));
assert.ok(Object.keys(blockFiles).some(path => path.endsWith('/grass_block_top/mirror/base.png')));
assert.ok(Object.keys(blockFiles).some(path => path.endsWith('/grass_block_side/base.png')));
assert.equal((await build('block/stone', {depth: 1, mirrorDepth: true})).length,
  (await build('block/stone', {depth: 1})).length);
console.log('Bench plant and cuboid previews, signed and mirrored relief, and block and item export passed.');
