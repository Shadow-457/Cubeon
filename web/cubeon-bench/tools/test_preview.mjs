import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

class ImageData {
  constructor(width, height) {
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

const sandbox = vm.createContext({window: {}, document: {createElement}, ImageData});
for (const file of ['textures-manifest.js', 'minecraft-textures.js', 'texture-animation.js', 'minecraft-preview.js']) {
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
console.log('Bench crossed plants, crop and seagrass planes, raised and recessed layers, and cube and item previews passed.');
