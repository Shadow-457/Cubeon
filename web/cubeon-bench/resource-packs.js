(function () {
  'use strict';
  var MT = window.MinecraftTextures, codec = window.TextureCodec;
  var versions = [
    {id: '26.1', label: '26.1 – 26.1.2', format: 84},
    {id: '1.21.11', label: '1.21.11', format: 75},
    {id: '1.21.9', label: '1.21.9 – 1.21.10', format: 69},
    {id: '1.21.7', label: '1.21.7 – 1.21.8', format: 64},
    {id: '1.21.6', label: '1.21.6', format: 63},
    {id: '1.21.5', label: '1.21.5', format: 55},
    {id: '1.21.4', label: '1.21.4', format: 46},
    {id: '1.21.3', label: '1.21.2 – 1.21.3', format: 42},
    {id: '1.21.1', label: '1.21 – 1.21.1', format: 34},
    {id: '1.20.6', label: '1.20.5 – 1.20.6', format: 32}
  ];
  var busy = false, taskTimer = 0;
  function clone(value) { return structuredClone(value); }
  function json(bytes, path) {
    try { return JSON.parse(new TextDecoder().decode(bytes)); }
    catch (_) { throw new Error(path + ' contains invalid JSON.'); }
  }
  function encode(value) { return new TextEncoder().encode(JSON.stringify(value, null, 2) + '\n'); }
  function plainText(value) {
    if (typeof value === 'string') return value;
    if (Array.isArray(value)) return value.map(plainText).join('');
    if (!value || typeof value !== 'object') return '';
    return (value.text || value.translate || '') + (value.extra ? plainText(value.extra) : '');
  }
  function dataURL(bytes, type) {
    var chunks = [];
    for (var i = 0; i < bytes.length; i += 32768) chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + 32768)));
    return 'data:' + type + ';base64,' + btoa(chunks.join(''));
  }
  function fromDataURL(url) {
    var raw = atob(url.split(',')[1]);
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function pngSize(bytes, path) {
    var signature = [137, 80, 78, 71, 13, 10, 26, 10];
    if (bytes.length < 24 || !signature.every(function (v, i) { return bytes[i] === v; })) throw new Error(path + ' is not a PNG image.');
    var view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), w = view.getUint32(16), h = view.getUint32(20);
    if (!w || !h || w * h > 67108864) throw new Error(path + ' exceeds this browser’s texture size limit.');
    return {w: w, h: h};
  }
  function unzip(bytes) {
    return window.BenchArchive.read(bytes);
  }
  function zip(files) {
    var input = Object.create(null);
    Object.keys(files).sort().forEach(function (path) {
      input[path] = [files[path], {level: /\.(png|jpg|jpeg|ogg|mp3|zip)$/i.test(path) ? 0 : 6}];
    });
    return new Promise(function (resolve, reject) {
      window.fflate.zip(input, {level: 6}, function (error, bytes) { error ? reject(error) : resolve(bytes); });
    });
  }
  async function inspectZip(input, report) {
    report = report || function () {};
    report(.05, 'Reading resource pack…');
    if (input.size > 268435456) throw new Error('Choose a ZIP smaller than 256 MB.');
    var bytes = input instanceof Uint8Array ? input : new Uint8Array(await input.arrayBuffer());
    report(.18, 'Opening ZIP…');
    var archive = await unzip(bytes), paths = Object.keys(archive), normalized = Object.create(null);
    paths.forEach(function (original) {
      var path = original.replace(/\\/g, '/');
      if (path.endsWith('/') || path.startsWith('__MACOSX/')) return;
      if (path.startsWith('/') || /^[A-Za-z]:/.test(path) || path.split('/').some(function (p) { return p === '..' || p === '.'; })) {
        throw new Error('The ZIP contains an invalid path: ' + path);
      }
      if (normalized[path]) throw new Error('The ZIP contains duplicate files: ' + path);
      normalized[path] = archive[original];
    });
    var roots = Object.keys(normalized).filter(function (path) { return path === 'pack.mcmeta' || path.endsWith('/pack.mcmeta'); });
    var root = roots.includes('pack.mcmeta') ? 'pack.mcmeta' : roots.length === 1 ? roots[0] : null;
    if (!root) throw new Error(roots.length ? 'This ZIP contains multiple packs. Import one resource pack at a time.' : 'This ZIP needs a pack.mcmeta file. Choose a Minecraft Java resource pack.');
    var prefix = root.slice(0, -'pack.mcmeta'.length), files = Object.create(null);
    Object.keys(normalized).forEach(function (path) { if (path.startsWith(prefix)) files[path.slice(prefix.length)] = normalized[path]; });
    var metadata = json(files['pack.mcmeta'], 'pack.mcmeta'), pack = metadata && metadata.pack;
    if (!pack || typeof pack !== 'object' || pack.description == null || (!Number.isFinite(pack.pack_format) && pack.min_format == null)) {
      throw new Error('pack.mcmeta needs a pack description and Minecraft compatibility information.');
    }
    if (pack.min_format != null && pack.max_format == null) throw new Error('pack.mcmeta needs both min_format and max_format.');
    report(.3, 'Checking textures and pack details…');
    var textures = [], names = Object.keys(files).sort();
    for (var i = 0; i < names.length; i++) {
      var path = names[i], match = /^assets\/([a-z0-9_.-]+)\/textures\/([a-z0-9_./-]+)\.png$/.exec(path);
      if (match) {
        var namespace = match[1], textureId = match[2], split = textureId.lastIndexOf('/');
        var folder = split < 0 ? '' : textureId.slice(0, split), dimensions = pngSize(files[path], path);
        var entry = {id: namespace === 'minecraft' ? textureId : namespace + ':' + textureId, textureId: textureId,
          namespace: namespace, path: path, src: path, n: textureId.slice(split + 1).replace(/_/g, ' ').replace(/\b\w/g, function (c) { return c.toUpperCase(); }),
          cat: textureId.split('/')[0], folder: namespace === 'minecraft' ? folder : 'assets/' + namespace + '/textures/' + folder,
          w: dimensions.w, h: dimensions.h};
        if (files[path + '.mcmeta']) {
          entry.mcmeta = json(files[path + '.mcmeta'], path + '.mcmeta');
          if (entry.mcmeta.animation) entry.animation = entry.mcmeta.animation;
        }
        textures.push(entry);
      }
      if (i % 150 === 0) { report(.3 + .42 * i / Math.max(1, names.length), 'Checking ' + textures.length.toLocaleString() + ' textures…'); await new Promise(function (ok) { setTimeout(ok, 0); }); }
    }
    var details = files['.cubeon/project.json'] ? json(files['.cubeon/project.json'], '.cubeon/project.json') : {};
    var icon = '';
    if (files['pack.png']) { pngSize(files['pack.png'], 'pack.png'); if (files['pack.png'].length <= 2097152) icon = dataURL(files['pack.png'], 'image/png'); }
    return {files: files, textures: textures, metadata: metadata, description: plainText(pack.description), details: details, icon: icon};
  }
  function metadata(project) {
    var result = clone(project.packMeta || {}), pack = result.pack || {}, selected = versions.find(function (v) { return v.id === project.minecraftVersion; });
    if (project.minecraftVersion !== 'imported' || !result.pack) {
      selected = selected || versions[0];
      delete pack.pack_format; delete pack.supported_formats; delete pack.min_format; delete pack.max_format;
      if (selected.format >= 65) { pack.min_format = [selected.format, 0]; pack.max_format = [selected.format, 0]; }
      else pack.pack_format = selected.format;
    }
    if (!project.packMeta || project.description !== project.originalDescription) pack.description = project.description || project.name;
    result.pack = pack;
    return result;
  }
  function rotatedRelief(project) {
    var pack = metadata(project).pack, format = pack.min_format ?? pack.pack_format;
    return (Array.isArray(format) ? format[0] : format) >= 63;
  }
  function pathFor(entry) { return entry.path || 'assets/minecraft/' + entry.src; }
  function textureMetadata(entry, width, height) {
    if (!entry.mcmeta) return null;
    var result = clone(entry.mcmeta), scale = width / entry.w;
    if (result.animation && scale === height / entry.h) {
      ['width', 'height'].forEach(function (key) { if (result.animation[key]) result.animation[key] = Math.round(result.animation[key] * scale); });
    }
    return result;
  }
  function textureReference(id, namespace) {
    return id.indexOf(':') > 0 ? id : namespace + ':' + id;
  }
  function resolveModelTexture(reference, textures, namespace, seen) {
    if (typeof reference !== 'string') return '';
    if (reference[0] === '#') {
      var key = reference.slice(1);
      seen = seen || new Set();
      if (seen.has(key)) return '';
      seen.add(key);
      return resolveModelTexture(textures && textures[key], textures, namespace, seen);
    }
    return reference.indexOf(':') > 0 ? reference : namespace + ':' + reference;
  }
  function maskModelTexture(modelJson, entry, alias, namespace) {
    var target = resolveModelTexture(textureReference(entry.textureId || entry.id.split(':').pop(), entry.namespace || namespace), {}, namespace);
    (modelJson.elements || []).forEach(function (element) {
      Object.keys(element.faces || {}).forEach(function (direction) {
        var face = element.faces[direction];
        if (resolveModelTexture(face.texture, modelJson.textures, namespace) === target) face.texture = '#' + alias;
      });
    });
  }
  async function textureImage(files, entry) {
    var sourcePath = pathFor(entry), bytes = files[sourcePath] || await MT.bytes(entry);
    if (!files[sourcePath]) files[sourcePath] = bytes;
    var bitmap = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
    if (!MT.reliefSize(bitmap)) {
      bitmap.close();
      throw new Error('Relief needs a texture at least 16 pixels wide and tall.');
    }
    var canvas = document.createElement('canvas'); canvas.width = bitmap.width; canvas.height = bitmap.height;
    var context = canvas.getContext('2d'); context.drawImage(bitmap, 0, 0); bitmap.close();
    return context.getImageData(0, 0, canvas.width, canvas.height);
  }
  async function recessTexture(files, entry, heights, namespace) {
    var image = await textureImage(files, entry);
    MT.maskRelief(image, heights);
    var textureId = entry.textureId || entry.id.split(':').pop();
    var folder = textureId.replace(/^(block|item)\//, '$1/cubeon_recess/');
    var outputNamespace = entry.namespace || namespace, outputPath = 'assets/' + outputNamespace + '/textures/' + folder + '.png';
    files[outputPath] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
    return outputNamespace + ':' + folder;
  }
  async function writeVectorBase(files, project, entry, stack, layers) {
    if (!layers.some(MT.uniformVectorDepth)) return;
    var {width, height} = layers[0].data;
    var canvas = document.createElement('canvas'), source = document.createElement('canvas');
    canvas.width = source.width = width; canvas.height = source.height = height;
    var context = canvas.getContext('2d'), pixels = source.getContext('2d');
    for (var layer of stack.layers) {
      if (!layer.visible || !layer.opacity || MT.uniformVectorDepth(layer)) continue;
      pixels.putImageData(codec.decode(layer.pixels, project), 0, 0);
      context.globalAlpha = layer.opacity;
      context.drawImage(source, 0, 0);
    }
    files[pathFor(entry)] = new Uint8Array(await (await codec.png(context.getImageData(0, 0, width, height))).arrayBuffer());
  }

  function layerImage(layer, project) {
    var pixels = layer.data || codec.decode(layer.pixels, project);
    var image = new ImageData(new Uint8ClampedArray(pixels.data), pixels.width, pixels.height);
    if (layer.opacity < 1) {
      for (var alpha = 3; alpha < image.data.length; alpha += 4) image.data[alpha] = Math.round(image.data[alpha] * layer.opacity);
    }
    return image;
  }
  async function raisedGeometry(files, project, model, layers, namespace, folder, prefix) {
    var heights = new Float32Array(256), byPixel = Array.from({length: 256}, function () { return []; });
    var opaque = new Uint8Array(256);
    var rectangles = [];
    for (var index = 0; index < layers.length; index++) {
      var layer = layers[index], image = layerImage(layer, project);
      if (!MT.reliefSize(image)) throw new Error('Layer relief needs a texture at least 16 pixels wide and tall.');
      var alias = prefix + index, texture = folder + '/' + layer.id;
      model.textures[alias] = namespace + ':' + texture;
      files['assets/' + namespace + '/textures/' + texture + '.png'] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
      var depths = MT.layerDepths(layer);
      var biomeTint = MT.reliefUsesBiomeTint(image, depths);
      var grid = MT.reliefGrid(image);
      MT.reliefRectangles(grid, 1, heights, depths).forEach(function (rect) {
        rectangles.push({rect: rect, alias: alias, biomeTint: biomeTint});
      });
      for (var i = 0; i < 256; i++) {
        if (!grid.data[i * 4 + 3] || depths[i] <= 0) continue;
        byPixel[i].push({base: heights[i], top: heights[i] + depths[i]});
        heights[i] += depths[i];
        opaque[i] = grid.data[i * 4 + 3] === 255;
      }
    }
    return {rectangles: rectangles, byPixel: byPixel, heights: heights, opaque: opaque};
  }
  var reliefEdges = ['x-', 'x+', 'y-', 'y+'];
  function faceUV(rect) {
    return [rect.x, rect.y, rect.x + rect.w, rect.y + rect.h];
  }
  function edgeUV(rect, edge) {
    var x = rect.x, y = rect.y, w = rect.w, h = rect.h;
    if (edge === 'x-') return [x, y, x + 1, y + h];
    if (edge === 'x+') return [x + w - 1, y, x + w, y + h];
    if (edge === 'y-') return [x, y, x + w, y + 1];
    return [x, y + h - 1, x + w, y + h];
  }
  function raisedWallUV(rect, edge, depth) {
    var uv = edgeUV(rect, edge), axis = edge[0] === 'x' ? 0 : 1;
    var center = uv[axis] + .5, half = Math.min(depth, 1) / 4;
    // Thin walls sample the middle of an edge texel without forcing a coarse mip level.
    uv[axis] = center - half;
    uv[axis + 2] = center + half;
    return uv;
  }
  function everyNeighbor(rect, edge, predicate) {
    var length = edge === 'x-' || edge === 'x+' ? rect.h : rect.w;
    for (var i = 0; i < length; i++) {
      var x = edge === 'x-' ? rect.x - 1 : edge === 'x+' ? rect.x + rect.w : rect.x + i;
      var y = edge === 'y-' ? rect.y - 1 : edge === 'y+' ? rect.y + rect.h : rect.y + i;
      if (x < 0 || x > 15 || y < 0 || y > 15 || !predicate(y * 16 + x)) return false;
    }
    return true;
  }
  function edgeCovered(geometry, rect, edge) {
    return everyNeighbor(rect, edge, function (index) {
      var height = rect.base;
      for (var interval of geometry.byPixel[index]) {
        if (interval.base > height + .0001) continue;
        height = Math.max(height, interval.top);
        if (height >= rect.base + rect.depth - .0001) return true;
      }
      return false;
    });
  }
  function checkGeometry(size) {
    if (size > 380) throw new Error('This model has too many raised or recessed areas. Reduce or merge the affected areas.');
  }
  function wallPalette(walls) {
    var colors = new Map();
    walls.forEach(({color}) => { if (!colors.has(color.join())) colors.set(color.join(), colors.size); });
    var side = 2 ** Math.ceil(Math.log2(Math.sqrt(colors.size))), image = new ImageData(16 * side, 16 * side);
    var uv = new Map();
    colors.forEach(function (index, color) {
      var x = index % side, y = Math.floor(index / side), rgba = color.split(',').map(Number);
      for (var row = 0; row < 16; row++) for (var col = 0; col < 16; col++)
        image.data.set(rgba, ((y * 16 + row) * image.width + x * 16 + col) * 4);
      // Sample inside a padded swatch so mipmaps cannot soften a wall into a transparent fringe.
      uv.set(color, [(x * 16 + 4) / side, (y * 16 + 4) / side, (x * 16 + 12) / side, (y * 16 + 12) / side]);
    });
    return {image, uv};
  }

  function vectorWall(point, a, b, height, face, axis) {
    var start = point(a, 0), end = point(b, 0), midpoint = start.map((value, i) => (value + end[i]) / 2);
    var outward = point([a[0] + b[1] - a[1], a[1] - b[0] + a[0]], 0);
    var axes = [0, 1, 2].filter(index => index !== axis);
    var delta = end.map((value, i) => value - start[i]);
    var [along, across] = axes.sort((left, right) => Math.abs(delta[right]) - Math.abs(delta[left]));
    var length = Math.hypot(delta[along], delta[across]);
    if (length < .00001) return null;
    var origin = midpoint.slice(), from = midpoint.slice(), to = midpoint.slice();
    from[along] -= length / 2; to[along] += length / 2;
    var raised = point(a, height)[axis];
    from[axis] = Math.min(start[axis], raised); to[axis] = Math.max(start[axis], raised);
    var direction = outward[across] > start[across] ? ['east', 'up', 'south'][across] : ['west', 'down', 'north'][across];
    var turn = (axis + 1) % 3 === along ? 1 : -1;
    var angle = Math.atan2(turn * Math.sign(delta[along]) * delta[across], Math.abs(delta[along])) * 180 / Math.PI;
    var element = {from, to, faces: {[direction]: face}};
    if (angle) element.rotation = {origin, axis: 'xyz'[axis], angle, rescale: false};
    return element;
  }

  async function writeVectorRelief(files, model, layer, height, namespace, name, alias, surfaces) {
    var Contours = window.BenchReliefContours;
    var views = new Map(), additions = [];
    for (var surface of surfaces) {
      var bounds = surface.bounds, view = MT.reliefPixelRect(layer.data, bounds), key = Object.values(view).join('_');
      var material = views.get(key);
      if (!material) {
        var trace = Contours.trace(layer.data, view, layer.opacity);
        material = {trace, palette: trace.walls.length ? wallPalette(trace.walls) : null, alias: alias + '_wall_' + views.size};
        views.set(key, material);
      }
      var {trace, palette} = material;
      var position = ([x, y], depth) => surface.point(bounds.x + x / trace.width * bounds.w,
        bounds.y + y / trace.height * bounds.h, depth);
      var cap = {texture: '#' + alias, uv: surface.uv};
      if (surface.tint) cap.tintindex = 0;
      additions.push(surface.cap(cap));
      if (surface.back) additions.push(surface.back(cap));
      for (var wall of trace.walls) {
        var face = {texture: '#' + material.alias, uv: palette.uv.get(wall.color.join())};
        if (surface.tint) face.tintindex = 0;
        if (surface.cullface) face.cullface = surface.cullface;
        var element = vectorWall(position, wall.a, wall.b, height, face, surface.axis);
        if (element) additions.push(element);
      }
    }
    checkGeometry(model.elements.length + additions.length);
    if (!additions.length) return;
    model.textures[alias] = namespace + ':' + name;
    files['assets/' + namespace + '/textures/' + name + '.png'] = new Uint8Array(await (await codec.png(layerImage(layer))).arrayBuffer());
    for (var material of views.values()) {
      if (!material.palette) continue;
      var path = name + '_' + material.alias;
      model.textures[material.alias] = namespace + ':' + path;
      files['assets/' + namespace + '/textures/' + path + '.png'] = new Uint8Array(await (await codec.png(material.palette.image)).arrayBuffer());
    }
    model.elements.push(...additions);
  }
  function itemDisplay(type) {
    function transform(rotation, translation, scale) {
      return {rotation: rotation, translation: translation, scale: [scale, scale, scale]};
    }
    var display = {
      ground: transform([0, 0, 0], [0, 2, 0], .5),
      head: transform([0, 180, 0], [0, 13, 7], 1),
      fixed: transform([0, 180, 0], [0, 0, 0], 1),
      thirdperson_righthand: transform([0, 0, 0], [0, 3, 1], .55),
      firstperson_righthand: transform([0, -90, 25], [1.13, 3.2, 1.13], .68)
    };
    if (type === 'generated') return display;
    var rod = type === 'handheld_rod', mace = type === 'handheld_mace';
    var turn = rod ? 90 : -90, reach = rod ? 2.5 : mace ? 1 : .5;
    var held = rod ? [0, 1.6, .8] : mace ? [0, 3, .8] : [1.13, 3.2, 1.13];
    display.thirdperson_righthand = transform([0, turn, 55], [0, 4, reach], mace ? 1 : .85);
    display.thirdperson_lefthand = transform([0, -turn, -55], [0, 4, reach], mace ? 1 : .85);
    display.firstperson_righthand = transform([0, turn, 25], held, mace ? .9 : .68);
    display.firstperson_lefthand = transform([0, -turn, -25], held, mace ? .9 : .68);
    return display;
  }
  async function addItemLayerRelief(files, project, entry, id, stack, layers, signedHeights, elevations, signed) {
    if (!MT.reliefItem(entry) || window.TextureAnimation.hasOverride(project, id) || entry.animation) {
      throw new Error('Raised or recessed item layers need a static square item texture at 16×16 or higher.');
    }
    var namespace = entry.namespace || 'minecraft', textureId = entry.textureId || id.split(':').pop();
    var root = textureId.replace(/^item\//, '');
    if (!/^[a-z0-9_]+(?:\/[a-z0-9_]+)*$/.test(root)) throw new Error('This item texture cannot be mapped to a Minecraft item model.');
    var itemType = /^(?:fishing_rod(?:_cast)?|carrot_on_a_stick|warped_fungus_on_a_stick)$/.test(root) ? 'handheld_rod' :
      root === 'mace' ? 'handheld_mace' :
      /(?:_sword|_pickaxe|_axe|_shovel|_hoe|^(?:stick|blaze_rod|breeze_rod|bone))$/.test(root) ? 'handheld' : 'generated';
    var modelPath = 'assets/' + namespace + '/models/item/' + root + '.json';
    var modelJson = files[modelPath] ? json(files[modelPath], modelPath) : {
      parent: 'minecraft:item/' + itemType,
      textures: {layer0: textureReference(textureId, namespace)}
    };
    var parent = (modelJson.parent || '').replace(/^minecraft:/, '');
    if (/^(?:builtin\/generated|item\/(?:generated|handheld(?:_rod|_mace)?))$/.test(parent)) {
      // Legacy clients regenerate builtin/generated meshes and discard explicit elements.
      var placement = parent === 'builtin/generated' ? 'generated' : parent.split('/')[1];
      modelJson.display = Object.assign(itemDisplay(placement), modelJson.display);
      modelJson.gui_light = modelJson.gui_light || 'front';
      delete modelJson.parent;
    }
    modelJson.textures = modelJson.textures || {};
    modelJson.textures.particle = modelJson.textures.particle || '#layer0';
    modelJson.elements = modelJson.elements || [];
    if (!signed) await writeVectorBase(files, project, entry, stack, layers);
    var baseImage = await textureImage(files, entry), lowest = Math.min(0, ...signedHeights);
    var bounds = MT.itemReliefBounds(signedHeights), back = bounds[0], front = bounds[1];
    var mirrored = MT.mirroredReliefLayers(layers);
    if (lowest < 0) {
      modelJson.textures.layer0 = await recessTexture(files, entry, signedHeights, namespace);
    }
    if (signed) {
      layers = [{id: 'signed', pixels: codec.encode(baseImage), visible: true, opacity: 1, reliefDepths: signedHeights}];
    }
    var edgeNames = {'x-': 'west', 'x+': 'east', 'y-': 'up', 'y+': 'down'};
    function itemElement(rect, minZ, maxZ, faces) {
      var x = rect.x, y = rect.y;
      modelJson.elements.push({
        from: [x, 16 - y - rect.h, minZ],
        to: [x + rect.w, 16 - y, maxZ],
        faces: faces
      });
    }
    function itemFaces(rect, alias) {
      var uv = faceUV(rect), faces = {
        south: {texture: '#' + alias, uv: uv},
        north: {texture: '#' + alias, uv: [uv[2], uv[1], uv[0], uv[3]]}
      };
      reliefEdges.forEach(function (edge) {
        faces[edgeNames[edge]] = {texture: '#' + alias, uv: edgeUV(rect, edge)};
      });
      return faces;
    }
    if (!modelJson.elements.length) {
      var baseMask = new ImageData(new Uint8ClampedArray(MT.reliefGrid(baseImage).data), 16, 16);
      for (var i = 0; i < 256; i++) if (signedHeights[i] < 0) baseMask.data[i * 4 + 3] = 0;
      MT.reliefRectangles(baseMask, 1, new Float32Array(256), null).forEach(function (rect) {
        itemElement(rect, back, front, itemFaces(rect, 'layer0'));
      });
    }
    for (var side of [{layers: layers, mirrored: false}, {layers: mirrored, mirrored: true}]) {
      if (!side.layers.length) continue;
      var suffix = side.mirrored ? '/mirror' : '';
      var prefix = side.mirrored ? 'cubeon_relief_mirror_' : 'cubeon_relief_';
      var vectors = side.mirrored ? MT.vectorReliefElevations(side.layers, elevations) : elevations;
      var folder = 'item/cubeon_relief/' + root + suffix;
      var geometry = await raisedGeometry(files, project, modelJson, side.layers.filter(layer => !vectors.has(layer.id)), namespace,
        folder, prefix);
      checkGeometry(modelJson.elements.length + geometry.rectangles.length);
      geometry.rectangles.forEach(function (item) {
        var rect = item.rect, faces = itemFaces(rect, item.alias);
        reliefEdges.forEach(function (edge) {
          if (edgeCovered(geometry, rect, edge)) delete faces[edgeNames[edge]];
        });
        if (side.mirrored) {
          itemElement(rect, back - rect.base - rect.depth, back - rect.base, faces);
        } else {
          itemElement(rect, front + rect.base, front + rect.base + rect.depth, faces);
        }
      });
      var direction = side.mirrored ? 'north' : 'south', origin = side.mirrored ? back : front;
      for (var layer of side.layers) {
        if (!vectors.has(layer.id)) continue;
        var height = vectors.get(layer.id), z = origin + height * (side.mirrored ? -1 : 1);
        await writeVectorRelief(files, modelJson, layer, height, namespace, folder + '/' + layer.id,
          prefix + 'vector_' + layer.id, [{
            bounds: {x: 0, y: 0, w: 16, h: 16}, axis: 2,
            uv: side.mirrored ? [16, 0, 0, 16] : [0, 0, 16, 16],
            point: (x, y, depth) => [x, 16 - y, origin + depth * (side.mirrored ? -1 : 1)],
            cap: face => ({from: [0, 0, z], to: [16, 16, z], faces: {[direction]: face}}),
            // A painted shape can extend beyond the transparent edge of the item.
            back: face => ({from: [0, 0, origin], to: [16, 16, origin], faces: {
              [side.mirrored ? 'south' : 'north']: {...face, uv: side.mirrored ? [0, 0, 16, 16] : [16, 0, 0, 16]},
            }}),
          }]);
      }
    }
    if (lowest < 0) {
      MT.reliefRectangles(baseImage, 1, new Float32Array(256), signedHeights, 'negative').forEach(function (rect) {
        var faces = itemFaces(rect, 'cubeon_relief_0');
        reliefEdges.forEach(function (edge) {
          if (everyNeighbor(rect, edge, function (index) { return signedHeights[index] <= rect.depth + .0001; })) {
            delete faces[edgeNames[edge]];
          }
        });
        itemElement(rect, back, front + rect.depth, faces);
      });
    }
    checkGeometry(modelJson.elements.length);
    files[modelPath] = encode(modelJson);
  }
  async function addLayerRelief(files, project, entries, catalog, id, stack) {
    var layers = stack.layers.filter(function (layer) { return layer.visible && layer.opacity > 0 && (layer.depth > 0 || layer.recessMap && layer.recessMap.some(function (value) { return value > 0; })); });
    if (!layers.length) return;
    layers = layers.map(layer => ({...layer, data: codec.decode(layer.pixels, project)}));
    var signedHeights = MT.reliefHeights(layers), signed = MT.hasNegativeRelief(layers);
    var hasRecess = signedHeights.some(depth => depth < 0);
    var elevations = !signed && rotatedRelief(project) ? MT.vectorReliefElevations(layers) : new Map();
    var entry = entries.get(id) || MT.resolve(id);
    if (entry && MT.reliefItem(entry)) return addItemLayerRelief(files, project, entry, id, stack, layers, signedHeights, elevations, signed);
    if (!entry || entry.cat !== 'block') throw new Error('Raised or recessed layers can only be exported for block textures.');
    var model = MT.reliefModel(entry, catalog);
    if (!model) throw new Error('Raised or recessed layers need a supported static block face texture.');
    var surfaces = MT.blockReliefFaces(model, id, false);
    if (window.TextureAnimation.hasOverride(project, id) || entry.animation) throw new Error('Raised or recessed block textures cannot be animated.');
    var namespace = entry.namespace || 'minecraft', textureId = entry.textureId || id.split(':').pop();
    var root = textureId.replace(/^block\//, '').replace(/_(top|side|bottom|front|back|end)$/, '');
    if (!/^[a-z0-9_]+$/.test(root)) throw new Error('This block texture cannot be mapped to a Minecraft block model.');
    var modelPath = 'assets/' + namespace + '/models/block/' + root + '.json';
    if (namespace !== 'minecraft' && !files['assets/' + namespace + '/blockstates/' + root + '.json']) {
      throw new Error('The imported pack has no blockstate for ' + namespace + ':' + root + '.');
    }
    var modelJson;
    if (files[modelPath]) {
      modelJson = json(files[modelPath], modelPath);
      if (!Array.isArray(modelJson.elements)) throw new Error(modelPath + ' inherits geometry that cannot be safely extended.');
    } else {
      var faceMap = {up: 'top', down: 'bottom', north: 'back', south: 'front', west: 'left', east: 'right'};
      var textures = {}, faces = {};
      Object.keys(faceMap).forEach(function (direction) {
        var source = model.faces[faceMap[direction]], key = 'cubeon_base_' + direction;
        textures[key] = textureReference(source.id, namespace);
        faces[direction] = {texture: '#' + key, cullface: direction};
        if (source.uv) {
          var uv = source.uv;
          faces[direction].uv = [uv[0], uv[1], uv[0] + uv[2], uv[1] + uv[3]];
        }
        if (source.tint) faces[direction].tintindex = 0;
      });
      var inset = (16 - 16 * model.width) / 2, top = 16 * model.height;
      var elements = [{from: [inset, 0, inset], to: [16 - inset, top, 16 - inset], faces: faces}];
      if (model.faceSpan) {
        Object.values(faces).forEach(function (face) { face.uv = [0, 0, 16, 16]; });
        ['north', 'south', 'west', 'east'].forEach(function (direction) { delete faces[direction].cullface; });
        elements = [
          {from: [0, 0, 0], to: [16, top, 16], faces: {up: faces.up, down: faces.down}},
          {from: [0, 0, inset], to: [16, top, 16 - inset], faces: {north: faces.north, south: faces.south}},
          {from: [inset, 0, 0], to: [16 - inset, top, 16], faces: {west: faces.west, east: faces.east}}
        ];
      }
      textures.particle = textures.cubeon_base_down;
      modelJson = {parent: 'minecraft:block/block', textures: textures, elements: elements};
      var overlays = ['north', 'south', 'west', 'east'].map(function (direction) {
        var source = model.faces[{north: 'back', south: 'front', west: 'left', east: 'right'}[direction]];
        return {direction: direction, source: source && source.overlay};
      }).filter(function (item) { return item.source; });
      if (overlays.length) {
        var overlayFaces = {};
        overlays.forEach(function (item) {
          var key = 'cubeon_overlay_' + item.direction;
          modelJson.textures[key] = textureReference(item.source, namespace);
          overlayFaces[item.direction] = {texture: '#' + key, uv: [0, 0, 16, 16], tintindex: 0, cullface: item.direction};
        });
        modelJson.elements.push({from: [inset, 0, inset], to: [16 - inset, top, 16 - inset], faces: overlayFaces});
      }
    }
    modelJson.textures = modelJson.textures || {};
    var faceSlug = textureId.replace(/^block\//, '').replace(/[^a-z0-9_]+/g, '_');
    if (!signed) await writeVectorBase(files, project, entry, stack, layers);
    var signedImage = signed ? await textureImage(files, entry) : null;
    var mirrored = MT.mirroredReliefLayers(layers);
    if (hasRecess) {
      var baseAlias = 'cubeon_recess_base_' + faceSlug;
      modelJson.textures[baseAlias] = await recessTexture(files, entry, signedHeights, namespace);
      maskModelTexture(modelJson, entry, baseAlias, namespace);
      var overlayIds = Array.from(new Set(surfaces.map(function (surface) { return model.faces[surface].overlay; }).filter(Boolean)));
      for (var overlayIndex = 0; overlayIndex < overlayIds.length; overlayIndex++) {
        var overlayId = overlayIds[overlayIndex];
        var overlayEntry = entries.get(overlayId) || catalog.resolve(overlayId) || MT.resolve(overlayId);
        if (!overlayEntry) continue;
        var alias = 'cubeon_recess_overlay_' + faceSlug + '_' + overlayIndex;
        modelJson.textures[alias] = await recessTexture(files, overlayEntry, signedHeights, namespace);
        maskModelTexture(modelJson, overlayEntry, alias, namespace);
      }
    }
    if (signed) layers = [{id: 'signed', pixels: codec.encode(signedImage), visible: true, opacity: 1, reliefDepths: signedHeights}];
    var directions = {top: 'up', bottom: 'down', front: 'south', back: 'north', left: 'west', right: 'east'};
    var opposite = {up: 'down', down: 'up', south: 'north', north: 'south', east: 'west', west: 'east'};
    function blockElement(surface, rect, near, far, faces) {
      var bounds = MT.blockFaceBounds(model, surface, rect, near, far);
      modelJson.elements.push({from: bounds[0], to: bounds[1], faces: faces});
    }
    function blockFace(surface, alias, coordinates, biomeTint) {
      var face = {texture: '#' + alias, uv: coordinates};
      if (biomeTint && model.faces[surface].tint) face.tintindex = 0;
      return face;
    }
    var prefix = 'cubeon_relief_' + faceSlug + '_';
    var folder = 'block/cubeon_relief/' + root + '/' + faceSlug;
    var lightFromAbove = model.height === 1 && modelJson.ambientocclusion !== true;
    for (var side of [{layers: layers, faces: surfaces, mirror: false},
                       {layers: mirrored, faces: MT.blockReliefFaces(model, id, true), mirror: true}]) {
      if (!side.layers.length || !side.faces.length) continue;
      var vectors = side.mirror ? MT.vectorReliefElevations(side.layers, elevations) : elevations;
      var directory = folder + (side.mirror ? '/mirror' : ''), aliases = prefix + (side.mirror ? 'mirror_' : '');
      var geometry = await raisedGeometry(files, project, modelJson, side.layers.filter(layer => !vectors.has(layer.id)), namespace,
        directory, aliases);
      var rim = hasRecess ? 0 : MT.blockReliefRim(model, side.faces, geometry.heights, geometry.opaque);
      checkGeometry(modelJson.elements.length + geometry.rectangles.length * side.faces.length);
      geometry.rectangles.forEach(function (item) {
        side.faces.forEach(function (surface) {
          var rect = MT.clipFaceRect(model.faces[surface], item.rect);
          if (!rect) return;
          var far = rect.base + rect.depth, direction = directions[surface], faces = {}, splitWalls = [];
          faces[direction] = blockFace(surface, item.alias, faceUV(rect), item.biomeTint);
          reliefEdges.forEach(function (edge) {
            var spec = MT.blockReliefEdges[surface][edge], wallDirection = directions[spec[0]];
            MT.blockReliefWalls(model.faces[surface], rect, edge, geometry.heights, rim).forEach(function (wall) {
              var face = blockFace(surface, item.alias, raisedWallUV(wall.rect, edge, far - wall.near), item.biomeTint);
              if (spec[1]) face.rotation = spec[1];
              if (surface === 'top' && lightFromAbove) {
                // Ground-level neighbors are opaque. An exposed top rim needs the sky-side light sample.
                modelJson.ambientocclusion = false;
                face.cullface = direction;
              }
              if (wall.rect === rect && wall.near === rect.base) faces[wallDirection] = face;
              else splitWalls.push({plane: MT.reliefWallPlane(wall.rect, edge), near: wall.near,
                faces: {[wallDirection]: face}});
            });
          });
          blockElement(surface, rect, rect.base, far, faces);
          splitWalls.forEach(function (wall) {
            blockElement(surface, wall.plane, wall.near, far, wall.faces);
          });
          MT.blockReliefRimPieces(rect, rim).forEach(function (piece) {
            blockElement(surface, piece.bounds, rim, rim, {[direction]: blockFace(
              surface, item.alias, faceUV(piece.pixels), item.biomeTint)});
          });
        });
      });
      for (var layer of side.layers) {
        if (!vectors.has(layer.id)) continue;
        var height = vectors.get(layer.id), biomeTint = MT.reliefUsesBiomeTint(layer.data, MT.layerDepths(layer), layer.opacity);
        var projections = side.faces.map(function (surface) {
          var spec = model.faces[surface], uv = spec.uv || [0, 0, 16, 16];
          var bounds = {x: uv[0], y: uv[1], w: uv[2], h: uv[3]}, direction = directions[surface];
          var cullface = surface === 'top' && lightFromAbove ? direction : null;
          if (cullface) modelJson.ambientocclusion = false;
          return {bounds, uv: faceUV(bounds), cullface, tint: biomeTint && spec.tint,
            axis: ['left', 'right'].includes(surface) ? 0 : ['top', 'bottom'].includes(surface) ? 1 : 2,
            point: (x, y, depth) => MT.blockFaceBounds(model, surface, {x, y, w: 0, h: 0}, depth, depth)[0],
            cap: face => {
              var [from, to] = MT.blockFaceBounds(model, surface, bounds, height, height);
              return {from, to, faces: {[direction]: face}};
            }};
        });
        await writeVectorRelief(files, modelJson, layer, height, namespace, directory + '/' + layer.id,
          aliases + 'vector_' + layer.id, projections);
      }
    }
    if (hasRecess) {
      var recessed = MT.reliefRectangles(signedImage, 1, new Float32Array(256), signedHeights, 'negative');
      var firstReliefAlias = prefix + '0';
      var biomeTint = MT.reliefUsesBiomeTint(signedImage, signedHeights);
      recessed.forEach(function (source) {
        surfaces.forEach(function (surface) {
          var rect = MT.clipFaceRect(model.faces[surface], source);
          if (!rect) return;
          var floor = {};
          floor[directions[surface]] = blockFace(surface, firstReliefAlias, faceUV(rect), biomeTint);
          blockElement(surface, rect, rect.depth, rect.depth, floor);
          reliefEdges.forEach(function (edge) {
            if (everyNeighbor(rect, edge, function (index) { return signedHeights[index] <= rect.depth + .0001; })) return;
            var wall = {}, direction = directions[MT.blockReliefEdges[surface][edge][0]];
            wall[opposite[direction]] = blockFace(surface, firstReliefAlias, edgeUV(rect, edge), biomeTint);
            blockElement(surface, MT.reliefWallPlane(rect, edge), rect.depth, 0, wall);
          });
        });
      });
    }
    checkGeometry(modelJson.elements.length);
    files[modelPath] = encode(modelJson);
  }
  async function openCatalog(project) {
    if (!project.assetId) return {catalog: MT, release: function () {}};
    var files = await window.LocalStore.getFiles(project.assetId), imported = [];
    try {
      (project.textures || []).forEach(function (entry) {
        if (!files[entry.path]) throw new Error('The imported texture is missing: ' + entry.path);
        imported.push(Object.assign({}, entry, {url: URL.createObjectURL(new Blob([files[entry.path]], {type: 'image/png'}))}));
      });
      var merged = new Map(MT.entries.map(function (entry) { return [entry.id, entry]; }));
      imported.forEach(function (entry) { merged.set(entry.id, entry); });
      return {catalog: MT.catalog(Array.from(merged.values())), release: function () { MT.release(imported); }};
    } catch (error) { MT.release(imported); throw error; }
  }
  async function buildZip(project, report) {
    report = report || function () {};
    var p = clone(project), originals = p.assetId ? await window.LocalStore.getFiles(p.assetId) : {};
    var files = Object.assign(Object.create(null), originals), entries = new Map(MT.entries.map(function (e) { return [e.id, e]; }));
    (p.textures || []).forEach(function (e) { entries.set(e.id, e); });
    var edits = p.edits || {}, ids = Array.from(new Set(Object.keys(edits).concat(Object.keys(p.animations || {}))));
    if (!p.assetId && !p.sky && !ids.length) {
      var first = MT.resolve(p.texture || p.block || 'block/grass_block_top');
      if (first) ids.push(first.id);
    }
    var projectCatalog = MT.catalog(Array.from(entries.values()));
    for (var i = 0; i < ids.length; i++) {
      var id = ids[i], entry = entries.get(id) || MT.resolve(id);
      if (!entry) throw new Error('Cannot export an unknown texture: ' + id);
      var path = pathFor(entry), image;
      if (edits[id]) {
        image = codec.decode(edits[id], p);
        files[path] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
      } else if ((p.size || 16) !== 16) {
        var source = await MT.load(entry), scale = p.size / 16, cv = document.createElement('canvas');
        cv.width = Math.round(source.width * scale); cv.height = Math.round(source.height * scale);
        var ctx = cv.getContext('2d'); ctx.imageSmoothingEnabled = false; ctx.drawImage(source, 0, 0, cv.width, cv.height);
        image = ctx.getImageData(0, 0, cv.width, cv.height);
        files[path] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
      } else files[path] = await MT.bytes(entry);
      var override = window.TextureAnimation.hasOverride(p, id);
      var mcmeta = override ? window.TextureAnimation.effectiveEntry(entry, p.animations[id], image ? image.width : entry.w, image ? image.height : entry.h).mcmeta : textureMetadata(entry, image ? image.width : entry.w, image ? image.height : entry.h);
      if (override) {
        if (mcmeta && Object.keys(mcmeta).length) files[path + '.mcmeta'] = encode(mcmeta);
        else delete files[path + '.mcmeta'];
      } else if (mcmeta && (!files[path + '.mcmeta'] || image && (image.width !== entry.w || image.height !== entry.h))) files[path + '.mcmeta'] = encode(mcmeta);
      report(.1 + .63 * (i + 1) / Math.max(1, ids.length), 'Preparing textures ' + (i + 1) + ' / ' + ids.length + '…');
      if (i % 12 === 0) await new Promise(function (ok) { setTimeout(ok, 0); });
    }
    var layerStacks = p.textureLayers || {}, layerIds = Object.keys(layerStacks);
    for (var layerIndex = 0; layerIndex < layerIds.length; layerIndex++) {
      var layerId = layerIds[layerIndex];
      await addLayerRelief(files, p, entries, projectCatalog, layerId, layerStacks[layerId]);
    }
    if (p.sky) {
      var sky = window.BenchSky, skyFiles = await window.LocalStore.getFiles(p.sky.assetId);
      var atlas = skyFiles[sky.assetPath];
      if (!atlas?.byteLength) throw new Error('This pack is missing its sky image. Import the panorama again.');
      sky.writeToPack(files, atlas);
    }
    files['pack.mcmeta'] = encode(metadata(p));
    if (p.icon) files['pack.png'] = fromDataURL(p.icon);
    else if (p.iconRemoved) delete files['pack.png'];
    files['.cubeon/project.json'] = encode({schema: 1, name: p.name, author: p.author || '', packVersion: p.packVersion || '1.0.0',
      minecraftVersion: p.minecraftVersion || '26.1', palette: p.pal, texture: p.texture || '', edited: p.edited});
    report(.82, 'Building resource pack ZIP…');
    return new Blob([await zip(files)], {type: 'application/zip'});
  }
  function task(progress, message, state) {
    var host = document.getElementById('packTask'); if (!host) return;
    clearTimeout(taskTimer); host.hidden = false; host.dataset.state = state || 'working';
    document.getElementById('packTaskLabel').textContent = message;
    document.getElementById('packTaskProgress').value = progress;
    document.getElementById('packTaskClose').hidden = !state;
    if (state === 'done') taskTimer = setTimeout(function () { host.hidden = true; }, 2200);
  }
  function download(blob, filename) {
    var url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url; link.download = filename; document.body.appendChild(link); link.click(); link.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 30000);
  }
  function filename(name, extension) { return (name.replace(/[\\/:*?"<>|\x00-\x1f]/g, '').trim() || 'Minecraft pack') + extension; }
  async function importFile(file) {
    if (!file || busy) return null;
    busy = true;
    try {
      await window.CB.ready;
      if (window.LocalStore.mode() !== 'indexedDB') throw new Error('This browser cannot save imported packs here. Open the app through a local server to enable project storage.');
      var pack = await inspectZip(file, task), now = Date.now(), id = 'p' + now.toString(36) + Math.random().toString(36).slice(2, 8);
      var extra = pack.details || {}, pal = window.CB.PL[extra.palette] ? extra.palette : window.CB.D.set.pal;
      var p = {id: id, assetId: id, name: String(extra.name || file.name.replace(/\.zip$/i, '') || 'Imported pack').slice(0, 40),
        type: 'pack', size: 16, pal: pal, description: pack.description, originalDescription: pack.description,
        author: String(extra.author || '').slice(0, 80), packVersion: String(extra.packVersion || '1.0.0').slice(0, 30),
        minecraftVersion: 'imported', packMeta: pack.metadata, icon: pack.icon, hasIcon: !!pack.files['pack.png'], textures: pack.textures,
        texture: pack.textures.some(function (e) { return e.id === extra.texture; }) ? extra.texture : (pack.textures[0] || {}).id || 'block/grass_block_top',
        edits: {}, created: now, edited: now};
      task(.78, 'Saving imported files locally…');
      await window.LocalStore.putFiles(id, pack.files);
      window.CB.D.projects.unshift(p); window.CB.bump();
      var saved = window.CB.save(); await window.LocalStore.flush();
      if (!await saved) throw new Error('The pack could not be saved locally. Free some browser storage and export a ZIP backup.');
      window.CB.renderAll(); await window.Ed.open(p);
      task(1, 'Imported ' + pack.textures.length.toLocaleString() + ' textures · saved locally', 'done');
      window.CB.toast('Imported “' + p.name + '”.'); return p;
    } catch (error) {
      task(0, error.message, 'error'); window.CB.toast(error.message); throw error;
    } finally { busy = false; }
  }
  async function exportProject(project) {
    if (!project || busy) return;
    busy = true;
    var button = document.getElementById('edExport');
    if (button) { button.disabled = true; button.setAttribute('aria-busy', 'true'); }
    try {
      if (window.Ed) window.Ed.prepareExport();
      var snapshot = clone(project);
      task(.03, 'Preparing your download…'); await window.LocalStore.flush();
      if (snapshot.type === 'skin') {
        var image = snapshot.edits && snapshot.edits.skin ? codec.decode(snapshot.edits.skin, snapshot) : null;
        if (!image) {
          var original = await MT.load('entity/player/wide/steve'), cv = document.createElement('canvas');
          cv.width = original.width; cv.height = original.height; cv.getContext('2d').drawImage(original, 0, 0);
          image = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height);
        }
        download(await codec.png(image), filename(snapshot.name, '.png'));
        task(1, 'Skin PNG ready', 'done');
      } else {
        download(await buildZip(snapshot, task), filename(snapshot.name, '.zip'));
        task(1, 'Minecraft resource pack ZIP ready', 'done');
      }
      window.CB.toast('Downloaded “' + snapshot.name + '”.');
    } catch (error) { task(0, error.message, 'error'); window.CB.toast(error.message); }
    finally { busy = false; if (button) { button.disabled = false; button.removeAttribute('aria-busy'); } }
  }
  window.ResourcePacks = {versions: versions, defaultVersion: '26.1', metadata: metadata, rotatedRelief: rotatedRelief, inspectZip: inspectZip,
    openCatalog: openCatalog, buildZip: buildZip, importFile: importFile, exportProject: exportProject};
})();
