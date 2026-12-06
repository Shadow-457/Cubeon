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
    if (bitmap.width !== 16 || bitmap.height !== 16) {
      bitmap.close();
      throw new Error('Recessed relief needs 16×16 source textures.');
    }
    var canvas = document.createElement('canvas'); canvas.width = canvas.height = 16;
    var context = canvas.getContext('2d'); context.drawImage(bitmap, 0, 0); bitmap.close();
    return context.getImageData(0, 0, 16, 16);
  }
  async function recessTexture(files, entry, heights, namespace) {
    var image = await textureImage(files, entry);
    var canvas = document.createElement('canvas'); canvas.width = canvas.height = 16;
    var context = canvas.getContext('2d');
    for (var i = 0; i < 256; i++) if (heights[i] < 0) image.data[i * 4 + 3] = 0;
    context.putImageData(image, 0, 0);
    var textureId = entry.textureId || entry.id.split(':').pop();
    var folder = textureId.replace(/^(block|item)\//, '$1/cubeon_recess/');
    var outputNamespace = entry.namespace || namespace, outputPath = 'assets/' + outputNamespace + '/textures/' + folder + '.png';
    files[outputPath] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
    return outputNamespace + ':' + folder;
  }
  function layerStackHeights(project, layers) {
    var heights=new Float32Array(256);
    layers.forEach(function(layer){
      if(!layer.visible||layer.opacity<=0)return;
      var pixels=layer.pixels?codec.decode(layer.pixels,project).data:layer.data.data,depths=MT.layerDepths(layer);
      for(var i=0;i<256;i++)if(pixels[i*4+3])heights[i]+=depths[i];
    });
    return heights;
  }
  async function addItemLayerRelief(files, project, entry, id, stack) {
    var layers = stack.layers.filter(function (layer) { return layer.visible && layer.opacity > 0 && (layer.depth > 0 || layer.recessMap && layer.recessMap.some(function (value) { return value > 0; })); });
    if (!layers.length) return;
    if (!MT.reliefItem(entry) || window.TextureAnimation.hasOverride(project, id) || entry.animation) {
      throw new Error('Raised or recessed item layers need a static 16×16 item texture.');
    }
    var namespace = entry.namespace || 'minecraft', textureId = entry.textureId || id.split(':').pop();
    var root = textureId.replace(/^item\//, '');
    if (!/^[a-z0-9_]+(?:\/[a-z0-9_]+)*$/.test(root)) throw new Error('This item texture cannot be mapped to a Minecraft item model.');
    var modelPath = 'assets/' + namespace + '/models/item/' + root + '.json';
    var modelJson = files[modelPath] ? json(files[modelPath], modelPath) : {
      parent: namespace + ':item/generated',
      textures: {layer0: textureReference(textureId, namespace)}
    };
    modelJson.textures = modelJson.textures || {};
    modelJson.elements = modelJson.elements || [];
    var signedHeights=layerStackHeights(project,stack.layers),hasRecess=signedHeights.some(function(depth){return depth<0}),signedImage=null;
    if(hasRecess){
      signedImage=await textureImage(files,entry);
      modelJson.textures.layer0=await recessTexture(files,entry,signedHeights,namespace);
      layers=[{id:'signed',pixels:codec.encode(signedImage),visible:true,opacity:1,depth:4,reliefDepths:signedHeights}];
    }
    var heights = new Float32Array(256), byPixel = Array.from({length: 256}, function () { return []; }), rectangles = [], count = 0;
    for (var layerIndex = 0; layerIndex < layers.length; layerIndex++) {
      var layer = layers[layerIndex], pixels = codec.decode(layer.pixels, project);
      if (pixels.width !== 16 || pixels.height !== 16) throw new Error('Raised item layers need 16×16 pixels.');
      var image = new ImageData(new Uint8ClampedArray(pixels.data), 16, 16);
      for (var alphaIndex = 3; alphaIndex < image.data.length; alphaIndex += 4) image.data[alphaIndex] = Math.round(image.data[alphaIndex] * layer.opacity);
      var alias = 'cubeon_relief_' + layerIndex, textureName = 'item/cubeon_relief/' + root + '/' + layer.id;
      modelJson.textures[alias] = namespace + ':' + textureName;
      files['assets/' + namespace + '/textures/' + textureName + '.png'] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
      var depths = MT.layerDepths(layer), layerRects = MT.reliefRectangles(image, 1, heights, depths);
      count += layerRects.length;
      if (count > 380) throw new Error('This item has too many raised areas for a Minecraft model. Reduce or merge the raised areas.');
      layerRects.forEach(function (rect) { rectangles.push({rect: rect, alias: alias, depth: rect.depth}); });
      for (var y = 0; y < 16; y++) for (var x = 0; x < 16; x++) {
        var index = y * 16 + x, pixel = index * 4;
        if (!image.data[pixel + 3] || depths[index] <= 0) continue;
        byPixel[index].push({base: heights[index], top: heights[index] + depths[index]});
        heights[index] += depths[index];
      }
    }
    var recessed=hasRecess?MT.reliefRectangles(signedImage,1,new Float32Array(256),signedHeights,'negative'):[];
    count+=recessed.length;
    if(count>380)throw new Error('This item has too many raised or recessed areas for a Minecraft model. Reduce or merge the affected areas.');
    function covered(index, from, to) {
      if (index < 0 || index >= 256) return false;
      var intervals = byPixel[index], height = from;
      for (var i = 0; i < intervals.length; i++) {
        if (intervals[i].base > height + .0001) continue;
        if (intervals[i].top > height) height = intervals[i].top;
        if (height >= to - .0001) return true;
      }
      return false;
    }
    function edgeCovered(rect, edge, depth) {
      var length = edge === 'x-' || edge === 'x+' ? rect.h : rect.w;
      for (var i = 0; i < length; i++) {
        var x = edge === 'x-' ? rect.x - 1 : edge === 'x+' ? rect.x + rect.w : rect.x + i;
        var y = edge === 'y-' ? rect.y - 1 : edge === 'y+' ? rect.y + rect.h : rect.y + i;
        if (x < 0 || x > 15 || y < 0 || y > 15 || !covered(y * 16 + x, rect.base, rect.base + depth)) return false;
      }
      return true;
    }
    rectangles.forEach(function (item) {
      var r = item.rect, x = r.x, y = r.y, uv = [x, y, x + r.w, y + r.h];
      var faces = {south: {texture: '#' + item.alias, uv: uv}, north: {texture: '#' + item.alias, uv: uv}};
      var edgeNames = {'x-': 'west', 'x+': 'east', 'y-': 'up', 'y+': 'down'};
      ['x-', 'x+', 'y-', 'y+'].forEach(function (edge) {
        if (edgeCovered(r, edge, item.depth)) return;
        var edgeUv = edge === 'x-' ? [x, y, x + 1, y + r.h] : edge === 'x+' ? [x + r.w - 1, y, x + r.w, y + r.h] :
          edge === 'y-' ? [x, y, x + r.w, y + 1] : [x, y + r.h - 1, x + r.w, y + r.h];
        faces[edgeNames[edge]] = {texture: '#' + item.alias, uv: edgeUv};
      });
      modelJson.elements.push({
        from: [x, 16 - y - r.h, 8.5 + r.base],
        to: [x + r.w, 16 - y, 8.5 + r.base + item.depth],
        faces: faces
      });
    });
    recessed.forEach(function(rect){
      var x=rect.x,y=rect.y,depth=-rect.depth,uv=[x,y,x+rect.w,y+rect.h],alias='cubeon_relief_0';
      var faces={south:{texture:'#'+alias,uv:uv},north:{texture:'#'+alias,uv:uv}};
      var edgeNames={'x-':'west','x+':'east','y-':'up','y+':'down'};
      ['x-','x+','y-','y+'].forEach(function(edge){
        var length=edge==='x-'||edge==='x+'?rect.h:rect.w;
        for(var i=0;i<length;i++){
          var px=edge==='x-'?x-1:edge==='x+'?x+rect.w:x+i;
          var py=edge==='y-'?y-1:edge==='y+'?y+rect.h:y+i;
          if(px<0||px>15||py<0||py>15||signedHeights[py*16+px]>-depth+.0001){
            var edgeUv=edge==='x-'?[x,y,x+1,y+rect.h]:edge==='x+'?[x+rect.w-1,y,x+rect.w,y+rect.h]:
              edge==='y-'?[x,y,x+rect.w,y+1]:[x,y+rect.h-1,x+rect.w,y+rect.h];
            faces[edgeNames[edge]]={texture:'#'+alias,uv:edgeUv};break;
          }
        }
      });
      modelJson.elements.push({from:[x,16-y-rect.h,0],to:[x+rect.w,16-y,8-depth],faces:faces});
    });
    files[modelPath] = encode(modelJson);
  }
  async function addLayerRelief(files, project, entries, catalog, id, stack) {
    var layers = stack.layers.filter(function (layer) { return layer.visible && layer.opacity > 0 && (layer.depth > 0 || layer.recessMap && layer.recessMap.some(function (value) { return value > 0; })); });
    if (!layers.length) return;
    var entry = entries.get(id) || MT.resolve(id);
    if (entry && MT.reliefItem(entry)) return addItemLayerRelief(files, project, entry, id, stack);
    if (!entry || entry.cat !== 'block') throw new Error('Raised or recessed layers can only be exported for block textures.');
    var model = MT.reliefModel(entry, catalog);
    if (!model) throw new Error('Raised or recessed layers need a supported static block face texture.');
    var surfaces = ['top', 'bottom', 'front', 'back', 'left', 'right'].filter(function (face) { return model.faces[face].id === id; });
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
        if (source.tint) faces[direction].tintindex = 0;
      });
      var inset = (16 - 16 * model.width) / 2, top = 16 * model.height;
      modelJson = {textures: textures, elements: [{from: [inset, 0, inset], to: [16 - inset, top, 16 - inset], faces: faces}]};
      var overlays = ['north', 'south', 'west', 'east'].map(function (direction) {
        var source = model.faces[{north: 'back', south: 'front', west: 'left', east: 'right'}[direction]];
        return {direction: direction, source: source && source.overlay};
      }).filter(function (item) { return item.source; });
      if (overlays.length) {
        var overlayFaces = {};
        overlays.forEach(function (item) {
          var key = 'cubeon_overlay_' + item.direction;
          modelJson.textures[key] = textureReference(item.source, namespace);
          overlayFaces[item.direction] = {texture: '#' + key, tintindex: 0};
        });
        modelJson.elements.push({from: [inset - 0.01, 0, inset - 0.01], to: [16 - inset + 0.01, top, 16 - inset + 0.01], faces: overlayFaces});
      }
    }
    modelJson.textures = modelJson.textures || {};
    var signedHeights=layerStackHeights(project,stack.layers),hasRecess=signedHeights.some(function(depth){return depth<0}),signedImage=null;
    if(hasRecess){
      signedImage=await textureImage(files,entry);
      var baseAlias='cubeon_recess_base';
      modelJson.textures[baseAlias]=await recessTexture(files,entry,signedHeights,namespace);
      maskModelTexture(modelJson,entry,baseAlias,namespace);
      var overlayIds=Array.from(new Set(surfaces.map(function(surface){return model.faces[surface].overlay}).filter(Boolean)));
      for(var overlayIndex=0;overlayIndex<overlayIds.length;overlayIndex++){
        var overlayId=overlayIds[overlayIndex];
        var overlayEntry=entries.get(overlayId)||catalog.resolve(overlayId)||MT.resolve(overlayId);
        if(!overlayEntry)continue;
        var alias='cubeon_recess_overlay_'+overlayIndex;
        modelJson.textures[alias]=await recessTexture(files,overlayEntry,signedHeights,namespace);
        maskModelTexture(modelJson,overlayEntry,alias,namespace);
      }
      layers=[{id:'signed',pixels:codec.encode(signedImage),visible:true,opacity:1,depth:4,reliefDepths:signedHeights}];
    }
    var heights = new Float32Array(256), byPixel = Array.from({length: 256}, function () { return []; }), rectangles = [], count = 0;
    for (var layerIndex = 0; layerIndex < layers.length; layerIndex++) {
      var layer = layers[layerIndex], pixels = codec.decode(layer.pixels, project);
      if (pixels.width !== 16 || pixels.height !== 16) throw new Error('Raised block layers need 16×16 pixels.');
      var image = new ImageData(new Uint8ClampedArray(pixels.data), 16, 16);
      for (var alphaIndex = 3; alphaIndex < image.data.length; alphaIndex += 4) image.data[alphaIndex] = Math.round(image.data[alphaIndex] * layer.opacity);
      var alias = 'cubeon_relief_' + layerIndex, textureName = 'block/cubeon_relief/' + root + '/' + layer.id;
      modelJson.textures[alias] = namespace + ':' + textureName;
      files['assets/' + namespace + '/textures/' + textureName + '.png'] = new Uint8Array(await (await codec.png(image)).arrayBuffer());
      var depths = MT.layerDepths(layer), layerRects = MT.reliefRectangles(image, 1, heights, depths);
      count += layerRects.length * surfaces.length;
      if (count > 380) throw new Error('This block has too many raised areas for a Minecraft model. Reduce or merge the raised areas.');
      layerRects.forEach(function (rect) {
        surfaces.forEach(function (surface) { rectangles.push({rect: rect, alias: alias, surface: surface, depth: rect.depth}); });
      });
      for (var y = 0; y < 16; y++) for (var x = 0; x < 16; x++) {
        var index = y * 16 + x, pixel = index * 4, depth = depths[index];
        if (!image.data[pixel + 3] || depth <= 0) continue;
        var voxel = {index: index, base: heights[index], top: heights[index] + depth};
        byPixel[index].push(voxel);
        heights[index] += depth;
      }
    }
    var recessed=hasRecess?MT.reliefRectangles(signedImage,1,new Float32Array(256),signedHeights,'negative'):[];
    count+=recessed.length*surfaces.length;
    if(count>380)throw new Error('This block has too many raised or recessed areas for a Minecraft model. Reduce or merge the affected areas.');
    function covered(index, from, to) {
      if (index < 0 || index >= 256) return false;
      var intervals = byPixel[index], height = from;
      for (var i = 0; i < intervals.length; i++) {
        if (intervals[i].base > height + .0001) continue;
        if (intervals[i].top > height) height = intervals[i].top;
        if (height >= to - .0001) return true;
      }
      return false;
    }
    var edgeNames = {
      top: {'x-': 'west', 'x+': 'east', 'y-': 'south', 'y+': 'north'},
      bottom: {'x-': 'west', 'x+': 'east', 'y-': 'south', 'y+': 'north'},
      front: {'x-': 'west', 'x+': 'east', 'y-': 'up', 'y+': 'down'},
      back: {'x-': 'east', 'x+': 'west', 'y-': 'up', 'y+': 'down'},
      left: {'x-': 'north', 'x+': 'south', 'y-': 'up', 'y+': 'down'},
      right: {'x-': 'south', 'x+': 'north', 'y-': 'up', 'y+': 'down'}
    };
    function edgeCovered(rect, edge) {
      var length = edge === 'x-' || edge === 'x+' ? rect.h : rect.w;
      for (var i = 0; i < length; i++) {
        var x = edge === 'x-' ? rect.x - 1 : edge === 'x+' ? rect.x + rect.w : rect.x + i;
        var y = edge === 'y-' ? rect.y - 1 : edge === 'y+' ? rect.y + rect.h : rect.y + i;
        if (x < 0 || x > 15 || y < 0 || y > 15 || !covered(y * 16 + x, rect.base, rect.base + rect.depth)) return false;
      }
      return true;
    }
    rectangles.forEach(function (item) {
      var r = item.rect, x = r.x, y = r.y, direction = {top: 'up', bottom: 'down', front: 'south', back: 'north', left: 'west', right: 'east'}[item.surface];
      var uv = [x, y, x + r.w, y + r.h], makeFace = function (coordinates) { return {texture: '#' + item.alias, uv: coordinates}; };
      var faces = {}; faces[direction] = makeFace(uv);
      ['x-', 'x+', 'y-', 'y+'].forEach(function (edge) {
        if (edgeCovered(r, edge)) return;
        var edgeUv = edge === 'x-' ? [x, y, x + 1, y + r.h] : edge === 'x+' ? [x + r.w - 1, y, x + r.w, y + r.h] :
          edge === 'y-' ? [x, y, x + r.w, y + 1] : [x, y + r.h - 1, x + r.w, y + r.h];
        faces[edgeNames[item.surface][edge]] = makeFace(edgeUv);
      });
      var inset = (16 - 16 * model.width) / 2, top = 16 * model.height;
      var x0 = inset + x * model.width, x1 = inset + (x + r.w) * model.width;
      var z0 = inset + 16 - (y + r.h) * model.width, z1 = inset + 16 - y * model.width;
      var sideZ0 = inset + x * model.width, sideZ1 = inset + (x + r.w) * model.width;
      var topY = top - y * model.height, bottomY = top - (y + r.h) * model.height, base = r.base, depth = item.depth, from, to;
      if (item.surface === 'top') {
        from = [x0, top + base, z0]; to = [x1, top + base + depth, z1];
      } else if (item.surface === 'bottom') {
        from = [x0, -base - depth, z0]; to = [x1, -base, z1];
      } else if (item.surface === 'front') {
        from = [x0, bottomY, 16 - inset + base]; to = [x1, topY, 16 - inset + base + depth];
      } else if (item.surface === 'back') {
        from = [16 - x1, bottomY, inset - base - depth]; to = [16 - x0, topY, inset - base];
      } else if (item.surface === 'left') {
        from = [inset - base - depth, bottomY, sideZ0]; to = [inset - base, topY, sideZ1];
      } else {
        from = [16 - inset + base, bottomY, 16 - sideZ1]; to = [16 - inset + base + depth, topY, 16 - sideZ0];
      }
      modelJson.elements.push({from: from, to: to, faces: faces});
    });
    recessed.forEach(function(rect){
      var x=rect.x,y=rect.y,depth=-rect.depth,uv=[x,y,x+rect.w,y+rect.h];
      surfaces.forEach(function(surface){
        var direction={top:'up',bottom:'down',front:'south',back:'north',left:'west',right:'east'}[surface];
        var floor={top:'down',bottom:'up',front:'north',back:'south',left:'east',right:'west'}[surface];
        var faces={};faces[floor]={texture:'#cubeon_relief_0',uv:uv};
        var wallUv={'x-':[x,y,x+1,y+rect.h],'x+':[x+rect.w-1,y,x+rect.w,y+rect.h],
          'y-':[x,y,x+rect.w,y+1],'y+':[x,y+rect.h-1,x+rect.w,y+rect.h]};
        ['x-','x+','y-','y+'].forEach(function(edge){
          var length=edge==='x-'||edge==='x+'?rect.h:rect.w,visible=false;
          for(var i=0;i<length;i++){
            var px=edge==='x-'?x-1:edge==='x+'?x+rect.w:x+i;
            var py=edge==='y-'?y-1:edge==='y+'?y+rect.h:y+i;
            if(px<0||px>15||py<0||py>15||signedHeights[py*16+px]>-depth+.0001){visible=true;break}
          }
          if(visible)faces[edgeNames[surface][edge]]={texture:'#cubeon_relief_0',uv:wallUv[edge]};
        });
        var inset=(16-16*model.width)/2,top=16*model.height;
        var x0=inset+x*model.width,x1=inset+(x+rect.w)*model.width;
        var z0=inset+16-(y+rect.h)*model.width,z1=inset+16-y*model.width;
        var sideZ0=inset+x*model.width,sideZ1=inset+(x+rect.w)*model.width;
        var topY=top-y*model.height,bottomY=top-(y+rect.h)*model.height,from,to;
        if(surface==='top'){from=[x0,top-depth,z0];to=[x1,top,z1]}
        else if(surface==='bottom'){from=[x0,0,z0];to=[x1,depth,z1]}
        else if(surface==='front'){from=[x0,bottomY,16-inset-depth];to=[x1,topY,16-inset]}
        else if(surface==='back'){from=[16-x1,bottomY,inset];to=[16-x0,topY,inset+depth]}
        else if(surface==='left'){from=[inset,bottomY,sideZ0];to=[inset+depth,topY,sideZ1]}
        else{from=[16-inset-depth,bottomY,16-sideZ1];to=[16-inset,topY,16-sideZ0]}
        modelJson.elements.push({from:from,to:to,faces:faces});
      });
    });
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
    if (!p.assetId && !ids.length) {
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
  window.ResourcePacks = {versions: versions, defaultVersion: '26.1', metadata: metadata, inspectZip: inspectZip,
    openCatalog: openCatalog, buildZip: buildZip, importFile: importFile, exportProject: exportProject};
})();
