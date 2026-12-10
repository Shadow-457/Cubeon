import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {createRequire} from 'node:module';

const fflate = createRequire(import.meta.url)('../vendor/fflate.js');
class Element extends EventTarget {
  constructor() { super(); this.dataset = {}; this.files = []; this.classList = {contains: () => false}; }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatchEvent(new Event('close')); }
  click() { this.dispatchEvent(new Event('click')); }
  removeAttribute(attr) { delete this[attr]; }
  querySelector() { return controls.get('skyClose'); }
}
const controls = new Map();
const document = {
  getElementById(id) {
    if (id === 'trashList') return null;
    if (!controls.has(id)) controls.set(id, new Element());
    return controls.get(id);
  },
  addEventListener() {},
};
document.getElementById('skyClose');
class ImageData {
  constructor(width, height) {
    this.width = width;
    this.height = height;
    this.data = new Uint8ClampedArray(width * height * 4);
  }
}

const project = {id: 'ppack', name: 'Sky test', size: 16, type: 'pack', created: 1, edited: 1};
const state = {projects: [project], trash: []};
const assets = new Map();
let rejectSave = false;
const LocalStore = {
  status: () => ({state: 'saved'}),
  assetIds: project => [project.assetId, project.sky?.assetId].filter(Boolean),
  async getFiles(id) { assert.ok(assets.has(id), id); return assets.get(id); },
  async deleteFiles(id) { assets.delete(id); },
  async commitWorkspace(next, files) {
    if (rejectSave) throw new Error('Out of space');
    for (const [id, bytes] of Object.entries(files)) assets.set(id, bytes);
    assert.ok(next.projects.filter(project => project.sky).every(project => assets.has(project.sky.assetId)));
  },
};
const window = {
  LocalStore,
  CB: {
    D: state, ready: Promise.resolve(), find: id => state.projects.find(project => project.id === id),
    renderAll() {}, toast() {}, applyWorkspace: next => Object.assign(state, next),
  },
  MinecraftTextures: {entries: [], catalog: () => ({}), resolve: () => assert.fail('Sky-only export requested a vanilla texture')},
  TextureCodec: {png: image => new Blob([image.data], {type: 'image/png'})},
  fflate: {
    zip(input, options, done) {
      if (!done) { done = options; options = {}; }
      done(null, fflate.zipSync(input, options));
    },
    unzip(input, options, done) {
      if (!done) { done = options; options = {}; }
      done(null, fflate.unzipSync(input, options));
    },
  },
};
const frames = new Map();
let frameId = 0;
const sandbox = vm.createContext({
  window, document, LocalStore, ImageData, TextEncoder, TextDecoder, Uint8Array,
  structuredClone, Blob, URL, AbortController, crypto, setTimeout, fflate: window.fflate,
  requestAnimationFrame(fn) { frames.set(++frameId, fn); return frameId; },
  cancelAnimationFrame(id) { frames.delete(id); },
});
for (const name of ['archive', 'sky', 'minecraft-preview', 'resource-packs', 'workspace']) {
  vm.runInContext(fs.readFileSync(new URL('../' + name + '.js', import.meta.url), 'utf8'), sandbox, {filename: name + '.js'});
}
const sky = window.BenchSky;
const encoder = new TextEncoder();
const decode = bytes => new TextDecoder().decode(bytes);

function hdr(layout, pixels, format = 'rgbe') {
  const header = encoder.encode('#?RADIANCE\r\nFORMAT=32-bit_rle_' + format + '\r\n\r\n' + layout + '\r\n');
  return Uint8Array.from([...header, ...pixels]);
}
const modern = hdr('-Y 1 +X 8', [
  2, 2, 0, 8, 132, 80, 4, 91, 92, 93, 94, 136, 50, 136, 10, 136, 129,
]);
assert.deepEqual(Array.from(sky.decodeHDR(modern).pixels), [80, 80, 80, 80, 91, 92, 93, 94].flatMap(r => [r, 50, 10, 129]));
assert.throws(() => sky.decodeHDR(modern.subarray(0, modern.length - 1)), /truncated/);
assert.throws(() => sky.decodeHDR(hdr('-Y 99999 +X 99999', [])), /oversized/);
const legacy = hdr('+Y 1 -X 4', [90, 80, 70, 129, 1, 1, 1, 2, 4, 5, 6, 133]);
assert.deepEqual(Array.from(sky.decodeHDR(legacy).pixels), [[4, 5, 6, 133], ...Array(3).fill([90, 80, 70, 129])].flat());
const rotated = sky.decodeHDR(hdr('+X 1 +Y 2', [90, 80, 70, 129, 4, 5, 6, 133], 'xyze'));
assert.equal(rotated.xyze, true);
assert.deepEqual(Array.from(rotated.pixels), [4, 5, 6, 133, 90, 80, 70, 129]);
const tone = await sky.atlas(sky.decodeHDR(hdr('-Y 1 +X 1', [32, 64, 96, 140])), 2);
assert.ok(tone.data[0] > 0 && tone.data[0] < tone.data[1] && tone.data[1] < tone.data[2] && tone.data[3] === 255);

// Encode direction as RGB. The six tile centers identify the axes independently of the exporter.
const direction = new ImageData(360, 180);
for (let y = 0; y < direction.height; y++) {
  const latitude = Math.PI * (.5 - (y + .5) / direction.height);
  for (let x = 0; x < direction.width; x++) {
    const longitude = 2 * Math.PI * ((x + .5) / direction.width - .5);
    const xyz = [Math.cos(latitude) * Math.cos(longitude), Math.sin(latitude), Math.cos(latitude) * Math.sin(longitude)];
    direction.data.set([...xyz.map(value => (value + 1) * 127.5), 255], (y * direction.width + x) * 4);
  }
}
const size = 33;
const atlas = await sky.atlas({width: direction.width, height: direction.height, pixels: direction.data}, size);
function pixel(face, x, y) {
  const index = (((face / 3 | 0) * size + y) * atlas.width + (face % 3) * size + x) * 4;
  return [...atlas.data.subarray(index, index + 3)];
}
assert.deepEqual([atlas.width, atlas.height], [99, 66]);
const axes = [[128, 0, 128], [128, 255, 128], [255, 128, 128], [128, 128, 255], [0, 128, 128], [128, 128, 0]];
for (const [face, expected] of axes.entries()) {
  assert.ok(pixel(face, 16, 16).every((value, i) => Math.abs(value - expected[i]) <= 1));
}
assert.ok(pixel(3, 32, 16).every((value, i) => Math.abs(value - pixel(4, 0, 16)[i]) < 4));

function center(image) {
  const offset = ((image.height >> 1) * image.width + (image.width >> 1)) * 4;
  return [...image.data.subarray(offset, offset + 3)];
}
for (const [pitch, yaw, face] of [[-90, 0, 0], [90, 0, 1], [0, 90, 2], [0, 180, 3], [0, -90, 4], [0, 0, 5]]) {
  const view = new ImageData(3, 3);
  sky.projectView(atlas, view, pitch, yaw);
  assert.deepEqual(center(view), pixel(face, 16, 16));
}
const classes = new Set(['on']);
const originalLoader = sky.loadAtlas;
let draw, resolveLoad;
sky.loadAtlas = () => new Promise(resolve => { resolveLoad = resolve; });
const preview = Object.assign(Object.create(window.MinecraftPreview.prototype), {
  stage: {clientWidth: 33, clientHeight: 33}, rx: 0, ry: 0,
  host: {classList: {contains: name => classes.has(name), add: name => classes.add(name), remove: name => classes.delete(name)}},
  sky: {canvas: {hidden: true, getContext: () => ({putImageData: frame => { draw = center(frame); }})}, assetId: null, generation: 0, raf: 0},
});
function paintFrame() {
  for (const [id, fn] of frames) { frames.delete(id); fn(); }
}
const stale = preview.setSky('cancelled-import');
await preview.setSky(null);
resolveLoad(atlas);
await stale;
paintFrame();
assert.equal(preview.sky.canvas.hidden, true);
sky.loadAtlas = async () => atlas;
await preview.setSky('saved-import');
paintFrame();
assert.equal(preview.sky.canvas.hidden, false);
assert.deepEqual(draw, pixel(5, 16, 16));
preview.ry = 90;
preview.queueSky();
paintFrame();
assert.deepEqual(draw, pixel(2, 16, 16));
await preview.setSky(null);
assert.equal(preview.sky.canvas.hidden, true);
assert.ok(!classes.has('sky-on'));
sky.loadAtlas = originalLoader;

const ui = id => document.getElementById(id);
async function until(predicate) {
  for (let tries = 0; tries < 200; tries++) {
    if (predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  assert.fail(ui('skyStatus').textContent);
}
sky.open(project);
ui('skyFile').files = [new File([modern], 'light.hdr')];
ui('skyFile').dispatchEvent(new Event('change'));
await until(() => !ui('skyApply').disabled);
assert.equal(ui('skyPreview').hidden, false);
rejectSave = true;
ui('skyApply').click();
await until(() => ui('skyStatus').textContent === 'Out of space');
assert.equal(project.sky, undefined);
rejectSave = false;
ui('skyApply').click();
await until(() => !ui('skyDrawer').open);
assert.equal(project.sky.name, 'light.hdr');
assert.ok(assets.has(project.sky.assetId));

const folder = 'assets/minecraft/optifine/sky/world0/';
project.skyPreview = false;
const pack = await window.ResourcePacks.buildZip(project);
const files = fflate.unzipSync(new Uint8Array(await pack.arrayBuffer()));
assert.ok(files['pack.mcmeta']);
assert.ok(files[folder + 'sky1.png']?.byteLength);
assert.ok(!Object.keys(files).some(path => path.startsWith('assets/minecraft/textures/block/')));
assert.deepEqual(Object.fromEntries(decode(files[folder + 'sky1.properties']).trim().split('\n').map(line => line.split('='))), {
  source: './sky1.png', blend: 'replace', rotate: 'false', weather: 'clear rain thunder',
});
const oldSky = files[folder + 'sky1.png'];
files[folder + 'sky2.png'] = Uint8Array.of(40);
sky.writeToPack(files, Uint8Array.of(42));
assert.equal(files[folder + 'sky1.png'], oldSky);
assert.equal(files[folder + 'sky2.png'][0], 40);
assert.match(decode(files[folder + 'sky2.properties']), /^source=\.\/cubeon_sky2\.png/);

const backup = await window.Workspace.inspectBackup(await window.Workspace.buildBackup());
assert.equal(backup.state.projects[0].sky.name, 'light.hdr');
await window.Workspace.restoreBackup(backup, false);
const restored = state.projects[0];
assert.notEqual(restored.sky.assetId, project.sky.assetId);
assert.equal(restored.skyPreview, false);
assert.ok(assets.has(restored.sky.assetId));
const original = window.CB.find(project.id);
const duplicate = {...original, id: 'pcopy'};
state.trash.push(duplicate);
sky.open(original);
ui('skyRemove').click();
await until(() => !ui('skyDrawer').open);
assert.equal(original.sky, undefined);
assert.ok(assets.has(duplicate.sky.assetId));

const workspace = fs.readFileSync(new URL('../workspace.html', import.meta.url), 'utf8');
assert.match(workspace, /id="canvasSky"[^>]+aria-controls="skyDrawer"/);
assert.match(workspace, /id="pvSkyToggle"[^>]+aria-pressed="false"/);
assert.ok(workspace.indexOf('src="sky.js"') < workspace.indexOf('src="editor.js"'));
assert.match(fs.readFileSync(new URL('../sw.js', import.meta.url), 'utf8'), /'sky\.js'/);
console.log('Sky HDR decoding, face projection, 3D preview and toggle, import/save, ZIP assets, and backup retention passed.');
