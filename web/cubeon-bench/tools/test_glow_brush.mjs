import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const window = {};
vm.runInNewContext(fs.readFileSync(new URL('../glow-brush.js', import.meta.url), 'utf8'), {window});
const {stroke} = window.GlowBrush;

function image(rgba = [0, 0, 0, 0]) {
  const data = new Uint8ClampedArray(8 * 8 * 4);
  for (let i = 0; i < data.length; i += 4) data.set(rgba, i);
  return {width: 8, data};
}

function pixel(image, x, y) {
  const i = (y * image.width + x) * 4;
  return [...image.data.subarray(i, i + 4)];
}

const bounds = {x: 0, y: 0, w: 8, h: 8};
const cyan = [0, 190, 255, 255];
const clear = image(), artwork = image();
const paint = stroke(artwork, clear, bounds, cyan, 1);
assert.ok(paint(3, 3));
const center = pixel(artwork, 3, 3), edge = pixel(artwork, 3, 4);
assert.equal(center[3], 255);
assert.ok(center[0] > edge[0] && edge[2] > edge[1] && edge[1] > edge[0]);
assert.ok(edge[3] > pixel(artwork, 4, 4)[3]);
assert.deepEqual(pixel(artwork, 3, 5), [0, 0, 0, 0]);
assert.deepEqual(pixel(clear, 3, 3), [0, 0, 0, 0], 'the undo snapshot is read-only');
assert.equal(paint(3, 3), false);
paint(4, 3);
const backwards = image(), reverse = stroke(backwards, clear, bounds, cyan, 1);
reverse(4, 3);
reverse(3, 3);
assert.deepEqual(backwards.data, artwork.data, 'overlapping dabs should not accumulate in one stroke');

const opaque = image([24, 30, 36, 255]), lit = image([24, 30, 36, 255]);
stroke(lit, opaque, {x: 4, y: 2, w: 3, h: 3}, [255, 120, 0, 128], 4)(4, 2);
assert.ok(pixel(lit, 4, 2)[0] > 24);
assert.equal(pixel(lit, 4, 2)[3], 255);
assert.deepEqual(pixel(lit, 3, 2), pixel(opaque, 3, 2), 'clipped at the left of the selection or frame');
assert.deepEqual(pixel(lit, 4, 1), pixel(opaque, 4, 1), 'clipped at the top of the selection or frame');
assert.equal(stroke(lit, opaque, bounds, [255, 255, 255, 0], 32)(4, 2), false);
console.log('Glow brush center, fading halo, opacity, clipping and overlap passed.');
