(function () {
  'use strict';
  var assetPath = 'sky.png', skyFolder = 'assets/minecraft/optifine/sky/world0/';
  var exponent = Float64Array.from({length: 256}, function (_, e) { return e ? Math.pow(2, e - 136) : 0; });

  function decodeHDR(bytes) {
    var offset = 0, decoder = new TextDecoder(), format;
    function headerLine() {
      var end = bytes.indexOf(10, offset);
      if (end < 0 || end >= 65536) throw new Error('The HDR header is incomplete.');
      var line = decoder.decode(bytes.subarray(offset, end)).trim();
      offset = end + 1;
      return line;
    }
    if (!/^#\?(?:RADIANCE|RGBE)$/.test(headerLine())) throw new Error('Choose a Radiance .hdr or .rgbe image.');
    for (var line = headerLine(); line; line = headerLine()) {
      if (line.startsWith('FORMAT=')) format = line.slice(7).trim();
    }
    if (!/^32-bit_rle_(?:rgbe|xyze)$/.test(format || '')) throw new Error('The HDR image uses an unsupported pixel format.');
    var layout = /^([+-])([XY])\s+(\d+)\s+([+-])([XY])\s+(\d+)$/.exec(headerLine());
    if (!layout || layout[2] === layout[5]) throw new Error('The HDR image has invalid dimensions.');
    var rows = Number(layout[3]), columns = Number(layout[6]), rowsAreY = layout[2] === 'Y';
    if (rows < 1 || columns < 1 || rows * columns > 134217728) throw new Error('The HDR image has invalid or oversized dimensions.');
    var width = rowsAreY ? columns : rows, height = rowsAreY ? rows : columns;
    var step = Math.max(1, Math.ceil(Math.max(width, height) / 4096));
    var retainedWidth = Math.ceil(width / step), retainedHeight = Math.ceil(height / step);
    var pixels = new Uint8Array(retainedWidth * retainedHeight * 4), scanline = new Uint8Array(columns * 4);
    var rowForward = layout[1] === (rowsAreY ? '-' : '+');
    var columnForward = layout[4] === (rowsAreY ? '+' : '-');

    function malformed() { throw new Error('The HDR pixel data is truncated or malformed.'); }
    function readScanline() {
      if (offset + 4 > bytes.length) malformed();
      if (columns >= 8 && columns <= 32767 && bytes[offset] === 2 && bytes[offset + 1] === 2 && bytes[offset + 2] < 128) {
        if ((bytes[offset + 2] * 256 + bytes[offset + 3]) !== columns) malformed();
        offset += 4;
        for (var channel = 0; channel < 4; channel++) {
          for (var x = 0; x < columns;) {
            var code = bytes[offset++], repeated = code > 128, length = repeated ? code - 128 : code;
            if (!length || x + length > columns || offset + (repeated ? 1 : length) > bytes.length) malformed();
            if (repeated) {
              var value = bytes[offset++];
              for (var j = 0; j < length; j++, x++) scanline[x * 4 + channel] = value;
            } else {
              for (var j = 0; j < length; j++, x++) scanline[x * 4 + channel] = bytes[offset++];
            }
          }
        }
        return;
      }
      var shift = 0;
      for (var x = 0; x < columns;) {
        if (offset + 4 > bytes.length) malformed();
        var red = bytes[offset++], green = bytes[offset++], blue = bytes[offset++], e = bytes[offset++];
        if (red === 1 && green === 1 && blue === 1) {
          var run = e * Math.pow(2, shift);
          if (!x || shift > 24 || x + run > columns) malformed();
          for (var j = 0; j < run; j++, x++) scanline.copyWithin(x * 4, (x - 1) * 4, x * 4);
          shift += 8;
        } else {
          var i = x++ * 4;
          scanline[i] = red; scanline[i + 1] = green; scanline[i + 2] = blue; scanline[i + 3] = e;
          shift = 0;
        }
      }
    }
    for (var row = 0; row < rows; row++) {
      readScanline();
      var major = rowForward ? row : rows - row - 1;
      if (major % step) continue;
      for (var minor = 0; minor < columns; minor += step) {
        var src = (columnForward ? minor : columns - minor - 1) * 4;
        var x = (rowsAreY ? minor : major) / step, y = (rowsAreY ? major : minor) / step;
        var dst = (y * retainedWidth + x) * 4;
        pixels[dst] = scanline[src]; pixels[dst + 1] = scanline[src + 1];
        pixels[dst + 2] = scanline[src + 2]; pixels[dst + 3] = scanline[src + 3];
      }
    }
    return {width: retainedWidth, height: retainedHeight, pixels: pixels, hdr: true, xyze: format.endsWith('xyze')};
  }

  async function readPanorama(file) {
    if (!file.size || file.size > 268435456) throw new Error('Choose an image smaller than 256 MB.');
    var signature = new TextDecoder().decode(await file.slice(0, 10).arrayBuffer());
    if (/\.(?:hdr|rgbe)$/i.test(file.name) || /^#\?(?:RADIANCE|RGBE)/.test(signature)) {
      return decodeHDR(new Uint8Array(await file.arrayBuffer()));
    }
    var bitmap;
    try { bitmap = await createImageBitmap(file); }
    catch (_) { throw new Error('Choose a Radiance .hdr or .rgbe file, or a PNG, JPEG, WebP, or AVIF image.'); }
    try {
      var canvas = document.createElement('canvas'), scale = Math.min(1, 4096 / Math.max(bitmap.width, bitmap.height));
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      var context = canvas.getContext('2d');
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return {width: canvas.width, height: canvas.height, pixels: context.getImageData(0, 0, canvas.width, canvas.height).data};
    } finally { bitmap.close(); }
  }

  // OptiFine sky atlas order, with the horizontal and vertical axes as seen from inside each face.
  var faces = [
    [[0, -1, 0], [0, 0, -1], [1, 0, 0]],   // bottom
    [[0, 1, 0], [0, 0, -1], [-1, 0, 0]],    // top
    [[1, 0, 0], [0, 0, 1], [0, -1, 0]],     // east
    [[0, 0, 1], [-1, 0, 0], [0, -1, 0]],    // south
    [[-1, 0, 0], [0, 0, -1], [0, -1, 0]],   // west
    [[0, 0, -1], [1, 0, 0], [0, -1, 0]],    // north
  ];
  function luminance(r, g, b) { return .2126 * r + .7152 * g + .0722 * b; }
  function exposureFor(panorama) {
    var data = panorama.pixels, stride = Math.max(1, Math.floor(data.length / 4 / 16384)) * 4;
    var logSum = 0, count = 0;
    for (var i = 0; i < data.length; i += stride) {
      var brightness = (panorama.xyze ? data[i + 1] : luminance(data[i], data[i + 1], data[i + 2])) * exponent[data[i + 3]];
      if (brightness > 0) { logSum += Math.log(brightness); count++; }
    }
    return count ? .30 / Math.exp(logSum / count) : 1;
  }
  function displayByte(linear) {
    var bounded = Math.min(1, Math.max(0, linear));
    return 255 * (bounded <= .0031308 ? 12.92 * bounded : 1.055 * Math.pow(bounded, 1 / 2.4) - .055);
  }
  async function atlas(panorama, size, progress) {
    var sourceWidth = panorama.width, sourceHeight = panorama.height, pixels = panorama.pixels;
    var result = new ImageData(size * 3, size * 2), output = result.data;
    var exposure = panorama.hdr ? exposureFor(panorama) : 1, scaleByValue = panorama.hdr ? exponent : null;
    var fullTurn = 2 * Math.PI;
    for (var face = 0; face < faces.length; face++) {
      if (progress) {
        progress('Converting sky face ' + (face + 1) + ' of 6…');
        await new Promise(function (resolve) { setTimeout(resolve, 0); });
      }
      var [normal, across, down] = faces[face], tileX = (face % 3) * size, tileY = Math.floor(face / 3) * size;
      for (var row = 0; row < size; row++) {
        var v = 2 * (row + .5) / size - 1;
        var rowX = normal[0] + v * down[0], rowY = normal[1] + v * down[1], rowZ = normal[2] + v * down[2];
        for (var col = 0; col < size; col++) {
          var u = 2 * (col + .5) / size - 1;
          var x = rowX + u * across[0], y = rowY + u * across[1], z = rowZ + u * across[2];
          var sx = (.5 + Math.atan2(z, x) / fullTurn) * sourceWidth - .5;
          var sy = (.5 - Math.atan2(y, Math.hypot(x, z)) / Math.PI) * sourceHeight - .5;
          sy = Math.min(sourceHeight - 1, Math.max(0, sy));
          var x0 = Math.floor(sx), y0 = Math.floor(sy), dx = sx - x0, dy = sy - y0;
          var left = (x0 + sourceWidth) % sourceWidth, right = (left + 1) % sourceWidth;
          var top = y0 * sourceWidth, bottom = Math.min(sourceHeight - 1, y0 + 1) * sourceWidth;
          var a = (top + left) * 4, b = (top + right) * 4, c = (bottom + left) * 4, d = (bottom + right) * 4;
          var wa = (1 - dx) * (1 - dy), wb = dx * (1 - dy), wc = (1 - dx) * dy, wd = dx * dy;
          if (scaleByValue) {
            wa *= scaleByValue[pixels[a + 3]]; wb *= scaleByValue[pixels[b + 3]];
            wc *= scaleByValue[pixels[c + 3]]; wd *= scaleByValue[pixels[d + 3]];
          } else {
            wa *= pixels[a + 3] / 255; wb *= pixels[b + 3] / 255;
            wc *= pixels[c + 3] / 255; wd *= pixels[d + 3] / 255;
          }
          var r = wa * pixels[a] + wb * pixels[b] + wc * pixels[c] + wd * pixels[d];
          var g = wa * pixels[a + 1] + wb * pixels[b + 1] + wc * pixels[c + 1] + wd * pixels[d + 1];
          var blue = wa * pixels[a + 2] + wb * pixels[b + 2] + wc * pixels[c + 2] + wd * pixels[d + 2];
          if (panorama.hdr) {
            if (panorama.xyze) {
              var X = r, Y = g, Z = blue;
              r = 3.2406 * X - 1.5372 * Y - .4986 * Z;
              g = -.9689 * X + 1.8758 * Y + .0415 * Z;
              blue = .0557 * X - .2040 * Y + 1.057 * Z;
            }
            var light = luminance(r, g, blue), q = light * exposure;
            var gain = light > 0 ? Math.min(1, q * (2.51 * q + .03) / (q * (2.43 * q + .59) + .14)) / light : 0;
            r = displayByte(r * gain); g = displayByte(g * gain); blue = displayByte(blue * gain);
          }
          var index = ((tileY + row) * result.width + tileX + col) * 4;
          output[index] = r; output[index + 1] = g; output[index + 2] = blue; output[index + 3] = 255;
        }
      }
    }
    return result;
  }

  async function convert(file, progress) {
    var panorama = await readPanorama(file);
    var size = Math.max(16, Math.min(1024, Math.round(panorama.width / 4)));
    return {blob: await window.TextureCodec.png(await atlas(panorama, size, progress)), size: size};
  }
  async function skyBlob(assetId) {
    var files = await window.LocalStore.getFiles(assetId), bytes = files[assetPath];
    if (!bytes?.byteLength) throw new Error('This pack is missing its sky image. Import the panorama again.');
    return new Blob([bytes], {type: 'image/png'});
  }
  async function loadAtlas(assetId) {
    var bitmap = await createImageBitmap(await skyBlob(assetId));
    try {
      var size = bitmap.width / 3;
      if (!Number.isInteger(size) || size < 1 || bitmap.height !== size * 2) {
        throw new Error('The saved sky has an invalid layout. Import the panorama again.');
      }
      size = Math.min(size, 512);
      var canvas = document.createElement('canvas');
      canvas.width = size * 3; canvas.height = size * 2;
      var context = canvas.getContext('2d');
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return context.getImageData(0, 0, canvas.width, canvas.height);
    } finally { bitmap.close(); }
  }
  function projectView(atlas, frame, pitch, yaw) {
    var source = new Uint32Array(atlas.data.buffer, atlas.data.byteOffset, atlas.data.length / 4);
    var output = new Uint32Array(frame.data.buffer, frame.data.byteOffset, frame.data.length / 4);
    var size = atlas.width / 3, half = size / 2;
    var rx = pitch * Math.PI / 180, ry = yaw * Math.PI / 180;
    var sinX = Math.sin(rx), cosX = Math.cos(rx), sinY = Math.sin(ry), cosY = Math.cos(ry);
    var rayStep = 2 * Math.tan(35 * Math.PI / 180) / frame.height;
    for (var row = 0, index = 0; row < frame.height; row++) {
      var down = (row + .5 - frame.height / 2) * rayStep;
      var y = sinX - down * cosX, rotatedZ = -cosX - down * sinX, ay = Math.abs(y);
      var leftX = -sinY * rotatedZ, leftZ = cosY * rotatedZ;
      for (var col = 0; col < frame.width; col++, index++) {
        var across = (col + .5 - frame.width / 2) * rayStep;
        var x = leftX + across * cosY, z = leftZ + across * sinY, ax = Math.abs(x), az = Math.abs(z);
        var distance = Math.max(ax, ay, az);
        var face = distance === ay ? (y > 0 ? 1 : 0) : distance === ax ? (x > 0 ? 2 : 4) : (z > 0 ? 3 : 5);
        var u = faces[face][1], v = faces[face][2];
        var tx = Math.min(size - 1, Math.max(0, ((1 + (x * u[0] + y * u[1] + z * u[2]) / distance) * half) | 0));
        var ty = Math.min(size - 1, Math.max(0, ((1 + (x * v[0] + y * v[1] + z * v[2]) / distance) * half) | 0));
        output[index] = source[(Math.floor(face / 3) * size + ty) * atlas.width + (face % 3) * size + tx];
      }
    }
  }
  function writeToPack(files, bytes) {
    var layer = 1;
    while (Object.hasOwn(files, skyFolder + 'sky' + layer + '.properties')) layer++;
    var texture = 'sky' + layer + '.png';
    while (Object.hasOwn(files, skyFolder + texture)) texture = 'cubeon_' + texture;
    files[skyFolder + texture] = bytes;
    files[skyFolder + 'sky' + layer + '.properties'] = new TextEncoder().encode(
      'source=./' + texture + '\nblend=replace\nrotate=false\nweather=clear rain thunder\n');
  }

  async function saveSky(project, candidate) {
    var store = window.LocalStore, CB = window.CB, assets = {}, sky = null;
    if (candidate) {
      sky = {assetId: 'p' + crypto.randomUUID().replace(/-/g, ''), name: candidate.name, size: candidate.size};
      assets[sky.assetId] = {[assetPath]: new Uint8Array(await candidate.blob.arrayBuffer())};
    }
    if (store.status().state === 'error' && !await CB.save()) throw new Error('Free up local storage and try saving the sky again.');
    if (CB.find(project.id) !== project) throw new Error('The pack changed. Reopen it before changing the sky.');
    var state = structuredClone(CB.D), next = state.projects.find(function (item) { return item.id === project.id; });
    var previous = project.sky && project.sky.assetId;
    next.edited = Date.now();
    if (sky) next.sky = sky;
    else delete next.sky;
    await store.commitWorkspace(state, assets);
    if (sky) project.sky = sky;
    else delete project.sky;
    project.edited = next.edited;
    CB.renderAll();
    var projects = CB.D.projects.concat(CB.D.trash || []);
    if (previous && !projects.flatMap(store.assetIds).includes(previous)) {
      store.deleteFiles(previous).catch(function () {});
    }
  }

  function open(project) {
    var drawer = document.getElementById('skyDrawer');
    if (drawer.open || project.type !== 'pack') return;
    var pick = document.getElementById('skyPick'), file = document.getElementById('skyFile');
    var preview = document.getElementById('skyPreview'), status = document.getElementById('skyStatus');
    var apply = document.getElementById('skyApply'), remove = document.getElementById('skyRemove');
    var close = drawer.querySelector('[data-close-drawer]'), events = new AbortController();
    var listener = {signal: events.signal}, candidate = null, previewURL = '', busy = false, selection = 0;
    function showPreview(blob) {
      if (previewURL) URL.revokeObjectURL(previewURL);
      previewURL = URL.createObjectURL(blob);
      preview.src = previewURL; preview.hidden = false;
    }
    function setBusy(value) {
      busy = value;
      apply.disabled = value || !candidate;
      remove.disabled = pick.disabled = close.disabled = value;
    }
    drawer.addEventListener('close', function () {
      events.abort();
      if (previewURL) URL.revokeObjectURL(previewURL);
      preview.removeAttribute('src'); preview.hidden = true;
    }, {once: true});
    drawer.addEventListener('cancel', function (event) { if (busy) event.preventDefault(); }, listener);
    drawer.addEventListener('click', function (event) {
      if (busy && event.target === drawer) event.stopPropagation();
    }, listener);
    pick.addEventListener('click', function () { file.value = ''; file.click(); }, listener);
    file.addEventListener('change', async function () {
      var image = file.files[0];
      if (busy || !image) return;
      selection++;
      candidate = null;
      setBusy(true); status.textContent = 'Reading panorama…';
      try {
        var result = await convert(image, function (message) { status.textContent = message; });
        candidate = {name: image.name.slice(0, 120), blob: result.blob, size: result.size};
        showPreview(result.blob);
        status.textContent = 'Ready to apply. ' + result.size + ' × ' + result.size + ' pixels per face.';
      } catch (error) { status.textContent = error.message; }
      finally { setBusy(false); }
    }, listener);
    async function update(sky) {
      if (busy) return;
      setBusy(true); status.textContent = sky ? 'Saving sky…' : 'Removing sky…';
      try {
        await saveSky(project, sky);
        drawer.close();
        window.CB.toast(sky ? 'Sky added. Export the pack to use it in Minecraft.' : 'Sky removed from the pack.');
      } catch (error) { status.textContent = error.message; }
      finally { setBusy(false); }
    }
    apply.addEventListener('click', function () { if (candidate) update(candidate); }, listener);
    remove.addEventListener('click', function () { update(null); }, listener);
    remove.hidden = !project.sky;
    setBusy(false);
    status.textContent = project.sky ? 'Saved sky · ' + project.sky.name : '';
    drawer.showModal();
    if (project.sky) {
      skyBlob(project.sky.assetId).then(function (blob) {
        if (drawer.open && !events.signal.aborted && !selection) showPreview(blob);
      }).catch(function (error) {
        if (drawer.open && !events.signal.aborted && !selection) status.textContent = error.message;
      });
    }
  }
  window.BenchSky = {assetPath: assetPath, decodeHDR: decodeHDR, atlas: atlas, convert: convert,
    loadAtlas: loadAtlas, projectView: projectView, writeToPack: writeToPack, open: open};
})();
