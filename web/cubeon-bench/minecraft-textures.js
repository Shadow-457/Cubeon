(function () {
  'use strict';

  var entries = window.MINECRAFT_TEXTURES || [], images = new Map(), drawRequests = new WeakMap(), localReady;
  var aliases = {
    grass_block: 'grass_block_top', dirt_path: 'dirt_path_top', podzol: 'podzol_top',
    mycelium: 'mycelium_top', magma_block: 'magma', melon: 'melon_side',
    pumpkin: 'pumpkin_side', crafting_table: 'crafting_table_top', furnace: 'furnace_front',
    hay_bale: 'hay_block_side', cactus: 'cactus_side', honey_block: 'honey_block_side'
  };

  function resolve(id, lookup) {
    var byId = lookup || vanilla.byId;
    if (!id) return null;
    id = String(id).replace(/^textures\//, '').replace(/\.png$/, '');
    if (byId[id]) return byId[id];
    var name = id.toLowerCase().replace(/[^a-z0-9]+/g, '_');
    return byId['block/' + (aliases[name] || name)] || byId['item/' + name] || null;
  }

  function localSources() {
    if (!localReady) localReady = new Promise(function (ok, fail) {
      var script = document.createElement('script');
      script.src = 'textures-local.js';
      script.onload = ok;
      script.onerror = function () { script.remove(); fail(new Error('Could not load the local Minecraft textures.')); };
      document.head.appendChild(script);
    }).catch(function (error) { localReady = null; throw error; });
    return localReady;
  }

  function readImage(src) {
    return new Promise(function (resolve, reject) {
      var image = new Image();
      image.onload = function () { resolve(image); };
      image.onerror = reject;
      image.src = src;
    });
  }

  async function readTexture(entry) {
    if (entry.url || location.protocol !== 'file:') {
      try { return await readImage(entry.url || entry.src); }
      catch (_) {
        if (entry.url) throw new Error('Could not load ' + entry.src);
      }
    }
    await localSources();
    var id = entry.src.replace(/^textures\//, '').replace(/\.png$/, '');
    var src = window.MINECRAFT_TEXTURE_SOURCES && window.MINECRAFT_TEXTURE_SOURCES[id];
    if (src) {
      try { return await readImage(src); } catch (_) {}
    }
    throw new Error('Could not load ' + entry.src);
  }

  function load(e) {
    e = typeof e === 'string' ? resolve(e) : e;
    if (!e) return Promise.reject(new Error('Texture not found.'));
    var key = e.url || e.src;
    if (!images.has(key)) {
      var pending = readTexture(e).catch(function (error) {
        if (images.get(key) === pending) images.delete(key);
        throw error;
      });
      images.set(key, pending);
    }
    return images.get(key);
  }

  async function bytes(e) {
    e = typeof e === 'string' ? resolve(e) : e;
    if (!e) throw new Error('Texture not found.');
    if (e.url || location.protocol !== 'file:') {
      try {
        var response = await fetch(e.url || e.src);
        if (!response.ok) throw new Error('Could not read ' + e.src);
        return new Uint8Array(await response.arrayBuffer());
      } catch (error) { if (e.url) throw error; }
    }
    await localSources();
    var encoded = window.MINECRAFT_TEXTURE_SOURCES[e.id], raw = atob(encoded.split(',')[1]);
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }

  function release(imported) {
    imported.forEach(function (e) { if (e.url) { images.delete(e.url); URL.revokeObjectURL(e.url); } });
  }
  function tintColor(e) {
    e=typeof e==='string'?resolve(e):e;if(!e||e.namespace&&e.namespace!=='minecraft')return null;
    var name=e.id.replace(/^minecraft:/,'');
    if(/^block\/(grass_block_(top|side_overlay)|short_grass|tall_grass_(top|bottom)|fern|large_fern_(top|bottom)|bush|bamboo_stage0|vine|sugar_cane)$/.test(name))return '#91bd59';
    if(/^block\/(oak|jungle|acacia|dark_oak|mangrove)_leaves$/.test(name))return '#77ab2f';
    if(name==='block/spruce_leaves')return '#619961';if(name==='block/birch_leaves')return '#80a755';
    if(/^block\/water_(still|flow)$/.test(name))return '#3f76e4';return null;
  }
  function tintImage(image,color) {
    var result=new ImageData(new Uint8ClampedArray(image.data),image.width,image.height);if(!color)return result;
    var rgb=[1,3,5].map(function(index){return parseInt(color.slice(index,index+2),16)/255});
    for(var i=0;i<result.data.length;i+=4)for(var channel=0;channel<3;channel++)result.data[i+channel]=Math.round(result.data[i+channel]*rgb[channel]);return result;
  }

  function frame(e, time, width, height) {
    width = width || e.w; height = height || e.h;
    var a = e.animation;
    if (!a || width / height !== e.w / e.h) return {x: 0, y: 0, w: width, h: height, index: 0};
    var animation = window.TextureAnimation;
    if (animation) {
      var layout;
      try { layout = animation.layout(e); }
      catch (_) { return {x: 0, y: 0, w: width, h: height, index: 0, step: 0, mix: 0}; }
      if (!layout) return {x: 0, y: 0, w: width, h: height, index: 0};
      var tick = (Number.isFinite(time) ? Math.max(0, time) : 0) / 50 % layout.duration, step = 0;
      while (step < layout.steps.length - 1 && tick >= layout.steps[step].time) {
        tick -= layout.steps[step].time;
        step++;
      }
      var current = layout.steps[step], next = layout.steps[(step + 1) % layout.steps.length];
      var sx = width / e.w, sy = height / e.h;
      function rect(index) {
        var source = animation.physicalRect(layout, index);
        return {x: source.x * sx, y: source.y * sy, w: source.w * sx, h: source.h * sy};
      }
      var selected = rect(current.index), result = Object.assign(selected, {index: current.index, step: step,
        mix: a.interpolate ? tick / current.time : 0});
      if (a.interpolate) result.next = rect(next.index);
      return result;
    }
    var fw = a.width || (a.height ? e.w : Math.min(e.w, e.h));
    var fh = a.height || (a.width ? e.h : Math.min(e.w, e.h));
    var columns = Math.max(1, Math.floor(e.w / fw)), count = columns * Math.floor(e.h / fh);
    var sequence = a.frames && a.frames.length ? a.frames : Array.from({length: count}, function (_, i) { return i; });
    var total = sequence.reduce(function (sum, f) { return sum + ((typeof f === 'object' ? f.time : a.frametime) || a.frametime || 1); }, 0);
    var tick = Math.max(0, time || 0) / 50 % Math.max(1, total), index = 0;
    for (var i = 0; i < sequence.length; i++) {
      var f = sequence[i], duration = (typeof f === 'object' ? f.time : a.frametime) || a.frametime || 1;
      index = typeof f === 'object' ? f.index : f;
      if (tick < duration) break;
      tick -= duration;
    }
    index = Math.max(0, Math.min(count - 1, index));
    var result = {x: (index % columns) * fw * width / e.w, y: Math.floor(index / columns) * fh * height / e.h,
      w: fw * width / e.w, h: fh * height / e.h, index: index, step: i, mix: a.interpolate ? tick / duration : 0};
    if (a.interpolate) {
      var next = sequence[(i + 1) % sequence.length], nextIndex = typeof next === 'object' ? next.index : next;
      nextIndex = Math.max(0, Math.min(count - 1, nextIndex));
      result.next = {x: (nextIndex % columns) * fw * width / e.w, y: Math.floor(nextIndex / columns) * fh * height / e.h, w: result.w, h: result.h};
    }
    return result;
  }

  function draw(cv, e, source) {
    e = typeof e === 'string' ? resolve(e) : e;
    if (!e) return Promise.resolve();
    cv.width = cv.height = 96;
    cv.dataset.texture = e.id;
    cv.dataset.textureSource = e.url || e.src;
    cv.dataset.textureState = 'loading';
    cv.removeAttribute('title');
    var request = {};
    drawRequests.set(cv, request);
    function paint(img) {
      if (drawRequests.get(cv) !== request) return;
      var f = frame(e, 0, img.width, img.height), ctx = cv.getContext('2d');
      var scale = Math.min(96 / f.w, 96 / f.h);
      ctx.clearRect(0, 0, 96, 96); ctx.imageSmoothingEnabled = false;
      ctx.drawImage(img, f.x, f.y, f.w, f.h, (96 - f.w * scale) / 2, (96 - f.h * scale) / 2, f.w * scale, f.h * scale);
      var color=tintColor(e);
      if(color&&e.viewTint!==false&&(!window.CB||window.CB.D.set.naturalColors!==false))ctx.putImageData(tintImage(ctx.getImageData(0,0,96,96),color),0,0);
      cv.dataset.textureState = 'ready';
    }
    if (source) { paint(source); return Promise.resolve(); }
    return load(e).then(paint).catch(function (err) {
      if (drawRequests.get(cv) !== request) return;
      cv.dataset.textureState = 'error';
      cv.title = err.message;
    });
  }

  function matches(e, query) {
    query = query.trim().toLowerCase();
    return !query || (e.n + ' ' + e.id + ' ' + e.src).toLowerCase().replace(/_/g, ' ').includes(query.replace(/_/g, ' '));
  }

  var searchIndexes = new WeakMap();

  function searchText(value) {
    return value.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  }

  function editDistance(query, word, limit) {
    if (Math.abs(query.length - word.length) > limit) return limit + 1;
    var previous = Array.from({length: word.length + 1}, function (_, i) { return i; });
    var earlier;
    for (var i = 1; i <= query.length; i++) {
      var current = [i], rowMinimum = i;
      for (var j = 1; j <= word.length; j++) {
        var cost = query[i - 1] === word[j - 1] ? 0 : 1;
        var distance = Math.min(current[j - 1] + 1, previous[j] + 1, previous[j - 1] + cost);
        if (i > 1 && j > 1 && query[i - 1] === word[j - 2] && query[i - 2] === word[j - 1]) {
          distance = Math.min(distance, earlier[j - 2] + 1);
        }
        current[j] = distance;
        rowMinimum = Math.min(rowMinimum, distance);
      }
      if (rowMinimum > limit) return limit + 1;
      earlier = previous;
      previous = current;
    }
    return previous[word.length];
  }

  function textureScore(row, literal, phrase, compact, terms) {
    if (row.paths.includes(literal)) return 100;
    if (row.name === phrase || row.compact === compact) return 90;
    if (row.name.startsWith(phrase) || row.compact.startsWith(compact)) return 80;
    if (row.name.includes(phrase) || row.compact.includes(compact)) return 70;
    if (row.pathText.includes(phrase)) return 60;

    var total = 0;
    for (var term of terms) {
      var best = 0;
      for (var word of row.words) {
        if (word === term) { best = 5; break; }
        if (word.startsWith(term)) best = Math.max(best, 4);
        else if (word.includes(term)) best = Math.max(best, 3);
      }
      if (!best && term.length >= 3) {
        var limit = term.length >= 8 ? 2 : 1;
        for (var nameWord of row.nameWords) {
          if (nameWord.length < 3) continue;
          var distance = editDistance(term, nameWord, limit);
          if (distance <= limit) best = Math.max(best, 3 - distance);
          if (best === 2) break;
        }
      }
      if (!best) return 0;
      total += best;
    }
    return 10 * total / terms.length;
  }

  function search(source, query) {
    var literal = query.trim().toLowerCase();
    if (!literal) return source;
    var phrase = searchText(literal);
    if (!phrase) return [];

    var index = searchIndexes.get(source);
    if (!index) {
      var rows = source.map(function (entry) {
        var name = searchText(entry.n), nameWords = name.split(' ');
        var paths = [entry.id.toLowerCase(), entry.src.toLowerCase()];
        var pathText = paths.map(searchText).join(' ');
        return {entry: entry, name: name, nameWords: nameWords, compact: nameWords.join(''),
          paths: paths, pathText: pathText, words: Array.from(new Set(nameWords.concat(pathText.split(' '))))};
      });
      index = {rows: rows, query: null, results: []};
      searchIndexes.set(source, index);
    }
    if (index.query === literal) return index.results;

    var compact = phrase.replace(/ /g, ''), terms = Array.from(new Set(phrase.split(' '))), matches = [];
    index.rows.forEach(function (row) {
      var score = textureScore(row, literal, phrase, compact, terms);
      if (score) matches.push({entry: row.entry, score: score, nameLength: row.name.length});
    });
    matches.sort(function (a, b) { return b.score - a.score || a.nameLength - b.nameLength; });
    index.results = matches.map(function (match) { return match.entry; });
    index.query = literal;
    return index.results;
  }

  function within(e, folder) {
    return !folder || e.folder === folder || e.folder.indexOf(folder + '/') === 0;
  }

  function escape(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; });
  }

  function options(catalog) {
    var entries = catalog.entries, roots = catalog.roots, folders = catalog.folders;
    return '<option value="">All textures (' + entries.length.toLocaleString() + ')</option>' + roots.map(function (f) {
      return '<option value="' + escape(f) + '">' + escape(f) + '/ (' + folders[f].toLocaleString() + ')</option>';
    }).join('');
  }

  function navigation(folder, catalog) {
    var folders = catalog.folders;
    var parts = folder ? folder.split('/') : [];
    var crumbs = '<div class="folder-crumbs"><button type="button" data-folder="">textures</button>';
    parts.forEach(function (part, i) {
      crumbs += '<span>/</span><button type="button" data-folder="' + escape(parts.slice(0, i + 1).join('/')) + '">' + escape(part) + '</button>';
    });
    crumbs += '<span>/</span></div>';
    var children = Object.keys(folders).filter(function (f) {
      return f !== folder && (f.lastIndexOf('/') < 0 ? '' : f.slice(0, f.lastIndexOf('/'))) === folder;
    }).sort();
    return crumbs + '<div class="folder-children">' + children.map(function (f) {
      return '<button type="button" class="folder-button" data-folder="' + escape(f) + '"><span>' + escape(f.split('/').pop()) + '/</span><small>' + folders[f].toLocaleString() + '</small></button>';
    }).join('') + '</div>';
  }

  // Vanilla cross, tinted_cross, and cross_emissive textures.
  var crossedTextures = new Set([
    'acacia_sapling', 'allium', 'amethyst_cluster', 'azure_bluet', 'bamboo_stage0', 'birch_sapling',
    'blue_orchid', 'brain_coral', 'brown_mushroom', 'bubble_coral', 'bush', 'cactus_flower',
    'cave_vines', 'cave_vines_lit', 'cave_vines_plant', 'cave_vines_plant_lit', 'cherry_sapling',
    'closed_eyeblossom', 'cobweb', 'cornflower', 'crimson_fungus', 'crimson_roots', 'dandelion',
    'dark_oak_sapling', 'dead_brain_coral', 'dead_bubble_coral', 'dead_bush', 'dead_fire_coral',
    'dead_horn_coral', 'dead_tube_coral', 'fern', 'fire_coral', 'firefly_bush', 'firefly_bush_emissive',
    'golden_dandelion', 'hanging_roots', 'horn_coral', 'jungle_sapling', 'kelp', 'kelp_plant',
    'large_amethyst_bud', 'large_fern_bottom', 'large_fern_top', 'lilac_bottom', 'lilac_top',
    'lily_of_the_valley', 'medium_amethyst_bud', 'nether_sprouts', 'oak_sapling',
    'open_eyeblossom', 'open_eyeblossom_emissive', 'orange_tulip', 'oxeye_daisy',
    'pale_hanging_moss', 'pale_hanging_moss_tip', 'pale_oak_sapling', 'peony_bottom', 'peony_top',
    'pink_tulip', 'poplar_sapling', 'poppy', 'red_mushroom', 'red_shrub', 'red_tulip',
    'rose_bush_bottom', 'rose_bush_top', 'short_dry_grass', 'short_grass', 'small_amethyst_bud',
    'spruce_sapling', 'sugar_cane', 'sunflower_bottom', 'sweet_berry_bush_stage0',
    'sweet_berry_bush_stage1', 'sweet_berry_bush_stage2', 'sweet_berry_bush_stage3',
    'tall_dry_grass', 'tall_grass_bottom', 'tall_grass_top', 'torchflower',
    'torchflower_crop_stage0', 'torchflower_crop_stage1', 'tube_coral', 'twisting_vines',
    'twisting_vines_plant', 'warped_fungus', 'warped_roots', 'weeping_vines', 'weeping_vines_plant',
    'white_tulip', 'wither_rose'
  ]);

  function blockPreviewKind(entry) {
    var name = (entry.textureId || entry.id).split(':').pop().replace(/^block\//, '');
    // Fire also uses a crossed approximation for the individual texture.
    if (crossedTextures.has(name) || /^(?:soul_)?fire_[01]$/.test(name)) return 'cross';
    if (entry.namespace && !vanilla.byId['block/' + name] &&
        /(?:_sapling|_flower|_tulip|_orchid|_mushroom|_fern)$/.test(name)) return 'cross';
    if (/^(?:beetroots_stage[0-3]|carrots_stage[0-3]|nether_wart_stage[0-2]|potatoes_stage[0-3]|wheat_stage[0-7])$/.test(name)) return 'crop';
    if (/^(?:seagrass|tall_seagrass_(?:top|bottom))$/.test(name)) return 'seagrass';
    if (/^(lily_pad|rail.*|.*_rail.*)$/.test(name)) return 'floor';
    if (/(?:_door_(top|bottom)|_trapdoor)$/.test(name) || /^(ladder|vine)$/.test(name)) return 'plane';
    return 'box';
  }

  // Texture-space bounds of faces with unused border pixels.
  var faceUV = {
    'block/dirt_path_side': [0, 1, 16, 15],
    'block/enchanting_table_side': [0, 4, 16, 12]
  };

  function blockModel(e, catalog) {
    var byId = (catalog || vanilla).byId, prefix = e.namespace && e.namespace !== 'minecraft' ? e.namespace + ':block/' : 'block/';
    var name = (e.textureId || e.id).slice(6), root = name, special;
    var known = {
      grass_block: {top: 'grass_block_top', side: 'grass_block_side', bottom: 'dirt', overlay: 'grass_block_side_overlay', tint: '#91bd59'},
      dirt_path: {top: 'dirt_path_top', side: 'dirt_path_side', bottom: 'dirt', height: 15 / 16},
      podzol: {top: 'podzol_top', side: 'podzol_side', bottom: 'dirt'},
      mycelium: {top: 'mycelium_top', side: 'mycelium_side', bottom: 'dirt'},
      crafting_table: {top: 'crafting_table_top', side: 'crafting_table_side', front: 'crafting_table_front', bottom: 'oak_planks'},
      bookshelf: {top: 'oak_planks', side: 'bookshelf', bottom: 'oak_planks'},
      furnace: {top: 'furnace_top', side: 'furnace_side', front: name.endsWith('_on') ? 'furnace_front_on' : 'furnace_front'},
      blast_furnace: {top: 'blast_furnace_top', side: 'blast_furnace_side', front: name.endsWith('_on') ? 'blast_furnace_front_on' : 'blast_furnace_front'},
      smoker: {top: 'smoker_top', side: 'smoker_side', front: name.endsWith('_on') ? 'smoker_front_on' : 'smoker_front', bottom: 'smoker_bottom'},
      pumpkin: {top: 'pumpkin_top', side: 'pumpkin_side'},
      carved_pumpkin: {top: 'pumpkin_top', side: 'pumpkin_side', front: 'carved_pumpkin'},
      jack_o_lantern: {top: 'pumpkin_top', side: 'pumpkin_side', front: 'jack_o_lantern'},
      beehive: {top: 'beehive_end', side: 'beehive_side', front: name.includes('honey') ? 'beehive_front_honey' : 'beehive_front'},
      bee_nest: {top: 'bee_nest_top', side: 'bee_nest_side', front: name.includes('honey') ? 'bee_nest_front_honey' : 'bee_nest_front', bottom: 'bee_nest_bottom'},
      barrel: {top: name.endsWith('_open') ? 'barrel_top_open' : 'barrel_top', side: 'barrel_side', bottom: 'barrel_bottom'},
      enchanting_table: {top: 'enchanting_table_top', side: 'enchanting_table_side', bottom: 'enchanting_table_bottom', height: 12 / 16},
      cactus: {top: 'cactus_top', side: 'cactus_side', bottom: 'cactus_bottom', width: 14 / 16, faceSpan: 1}
    };
    Object.keys(known).sort(function (a, b) { return b.length - a.length; }).some(function (k) {
      if (name === k || name.indexOf(k + '_') === 0) { root = k; special = known[k]; return true; }
      return false;
    });
    if (!special) {
      var stripped = name.replace(/_(top|bottom|side|front|back|end)$/, '');
      if (byId[prefix + stripped] || byId[prefix + stripped + '_side']) root = stripped;
      special = {};
    }
    function exists(n) { return n && byId[prefix + n] ? prefix + n : null; }
    var side = exists(special.side) || exists(root + '_side') || exists(root) || e.id;
    var top = exists(special.top) || exists(root + '_top') || exists(root + '_end') || side;
    var bottom = exists(special.bottom) || exists(root + '_bottom') || top;
    function material(id, tint, overlay) {
      return {id: id, tint: tint || null, overlay: overlay || null, uv: faceUV[id] || null};
    }
    var leafTint = /^(oak|jungle|acacia|dark_oak|mangrove)_leaves$/.test(name) ? '#77ab2f' : name === 'spruce_leaves' ? '#619961' : name === 'birch_leaves' ? '#80a755' : null;
    var waterTint = /^water_(still|flow)$/.test(name) ? '#3f76e4' : null;
    var tint = leafTint || waterTint;
    return {
      width: special.width || 1, height: special.height || 1, faceSpan: prefix === 'block/' ? special.faceSpan : undefined,
      faces: {
        front: material(exists(special.front) || exists(root + '_front') || side, tint, exists(special.overlay)),
        back: material(exists(root + '_back') || side, tint, exists(special.overlay)),
        left: material(side, tint, exists(special.overlay)), right: material(side, tint, exists(special.overlay)),
        top: material(top, special.tint || tint), bottom: material(bottom, tint)
      }
    };
  }
  function clipFaceRect(face, rect) {
    var uv = face.uv;
    if (!uv) return rect;
    var x = Math.max(uv[0], rect.x), y = Math.max(uv[1], rect.y);
    var w = Math.min(uv[0] + uv[2], rect.x + rect.w) - x;
    var h = Math.min(uv[1] + uv[3], rect.y + rect.h) - y;
    return w > 0 && h > 0 ? Object.assign({}, rect, {x: x, y: y, w: w, h: h}) : null;
  }

  // Project image-space pixels onto the same block face in preview and export.
  function blockFaceBounds(model, face, rect, near, far) {
    var uv = model.faces[face].uv || [0, 0, 16, 16];
    var span = 16 * (model.faceSpan || model.width), inset = 8 * (1 - model.width);
    var left = (16 - span) / 2, height = 16 * model.height;
    var u = (rect.x - uv[0]) / uv[2], v = (rect.y - uv[1]) / uv[3];
    var u0 = left + u * span, u1 = u0 + rect.w / uv[2] * span;
    var v0 = left + v * span, v1 = v0 + rect.h / uv[3] * span;
    var hi = height * (1 - v), lo = hi - rect.h / uv[3] * height;
    switch (face) {
      case 'top': return [[u0, height + near, v0], [u1, height + far, v1]];
      case 'bottom': return [[u0, -far, 16 - v1], [u1, -near, 16 - v0]];
      case 'front': return [[u0, lo, 16 - inset + near], [u1, hi, 16 - inset + far]];
      case 'back': return [[16 - u1, lo, inset - far], [16 - u0, hi, inset - near]];
      case 'left': return [[inset - far, lo, u0], [inset - near, hi, u1]];
      case 'right': return [[16 - inset + near, lo, 16 - u1], [16 - inset + far, hi, 16 - u0]];
    }
  }

  // Minecraft face UVs follow the direction being drawn, even on a wall
  // extruded from a different face. Keep the source texels along the wall.
  var blockReliefEdges = {
    top: {'x-': ['left', 270], 'x+': ['right', 90], 'y-': ['back', 180], 'y+': ['front', 0]},
    bottom: {'x-': ['left', 90], 'x+': ['right', 270], 'y-': ['front', 0], 'y+': ['back', 180]},
    front: {'x-': ['left', 0], 'x+': ['right', 0], 'y-': ['top', 0], 'y+': ['bottom', 0]},
    back: {'x-': ['right', 0], 'x+': ['left', 0], 'y-': ['top', 180], 'y+': ['bottom', 180]},
    left: {'x-': ['back', 0], 'x+': ['front', 0], 'y-': ['top', 90], 'y+': ['bottom', 270]},
    right: {'x-': ['front', 0], 'x+': ['back', 0], 'y-': ['top', 270], 'y+': ['bottom', 90]}
  };

  function reliefEdgeCoordinate(rect, edge) {
    if (edge === 'x-') return rect.x;
    if (edge === 'x+') return rect.x + rect.w;
    if (edge === 'y-') return rect.y;
    return rect.y + rect.h;
  }

  function reliefWallPlane(rect, edge) {
    var boundary = reliefEdgeCoordinate(rect, edge);
    return edge[0] === 'x' ? {x: boundary, y: rect.y, w: 0, h: rect.h} :
      {x: rect.x, y: boundary, w: rect.w, h: 0};
  }

  function blockReliefWalls(face, rect, edge, heights, rim) {
    var xEdge = edge[0] === 'x', lower = edge[1] === '-';
    var boundary = reliefEdgeCoordinate(rect, edge);
    if (rim && boundary === (lower ? 0 : 16)) return [];
    var uv = face.uv || [0, 0, 16, 16];
    var axis = xEdge ? 0 : 1, neighbor = boundary - (lower ? 1 : 0);
    if (neighbor < uv[axis] || neighbor >= uv[axis] + uv[axis + 2]) {
      return [{rect: rect, near: rect.base}];
    }
    var start = xEdge ? rect.y : rect.x, length = xEdge ? rect.h : rect.w;
    var far = rect.base + rect.depth, walls = [];
    for (var i = 0; i < length; i++) {
      var index = xEdge ? (start + i) * 16 + neighbor : neighbor * 16 + start + i;
      var near = Math.max(rect.base, heights[index]), previous = walls[walls.length - 1];
      if (near >= far - .00001) continue;
      if (previous && previous.near === near && previous.end === i) {
        previous.end++;
      } else walls.push({start: i, end: i + 1, near: near});
    }
    return walls.map(function (wall) {
      var portion = wall.start === 0 && wall.end === length ? rect :
        xEdge ? {x: rect.x, y: rect.y + wall.start, w: rect.w, h: wall.end - wall.start} :
          {x: rect.x + wall.start, y: rect.y, w: wall.end - wall.start, h: rect.h};
      return {rect: portion, near: wall.near};
    });
  }

  function blockReliefRim(model, faces, heights, opaque) {
    if (faces.length !== 6 || model.width !== 1 || model.height !== 1 || model.faceSpan) return 0;
    var depth = heights[0];
    if (!depth) return 0;
    for (var i = 0; i < 256; i++) {
      if (i >= 16 && i < 240 && i % 16 !== 0 && i % 16 !== 15) continue;
      if (!opaque[i] || Math.abs(heights[i] - depth) > .00001) return 0;
    }
    return depth;
  }

  // Extend an opaque raised rim across the outside corners. The extra strips
  // and corner pixels keep the main face UVs at their original scale.
  function blockReliefRimPieces(rect, depth) {
    if (!depth || Math.abs(rect.base + rect.depth - depth) > .00001) return [];
    function extents(start, length) {
      var spans = [{start: start, length: length, pixel: start, pixels: length}];
      if (start === 0) spans.push({start: -depth, length: depth, pixel: 0, pixels: 1});
      if (start + length === 16) spans.push({start: 16, length: depth, pixel: 15, pixels: 1});
      return spans;
    }
    var pieces = [];
    extents(rect.x, rect.w).forEach(function (x, i) {
      extents(rect.y, rect.h).forEach(function (y, j) {
        if (i || j) pieces.push({
          bounds: {x: x.start, y: y.start, w: x.length, h: y.length},
          pixels: {x: x.pixel, y: y.pixel, w: x.pixels, h: y.pixels}
        });
      });
    });
    return pieces;
  }

  function reliefModel(e, catalog) {
    if(!e||e.cat!=='block')return null;
    var name=(e.textureId||e.id).split(':').pop().replace(/^block\//,'');
    var root=name.replace(/_(top|side|bottom|front|back|end)$/, '');
    var unsupported=/(?:_door(?:_(top|bottom))?|_trapdoor|_stairs|_slab|_fence(?:_gate)?|_wall|_pane|_bars|_button|_pressure_plate|_sign|_hanging_sign|_bed|_chest|_shulker_box|_head|_skull|_banner|_carpet|_snow|_cake|_torch|_lantern|_flower_pot|_candle|_coral|_rail|_anvil|_bell|_campfire|_composter|_lectern)$/;
    if(blockPreviewKind(e)!=='box'||/^chorus_flower(?:_dead)?$/.test(name)||
      unsupported.test(name)||unsupported.test(root))return null;
    var model=blockModel(e,catalog);
    return model.width>0&&model.width<=1&&model.height>0&&model.height<=1&&Object.keys(model.faces).some(function(face){return model.faces[face].id===e.id})?model:null;
  }
  function reliefItem(e) {
    return !!e&&e.cat==='item'&&e.w===e.h&&e.w>=16;
  }
  function reliefSize(image) {
    return image.width >= 16 && image.height >= 16;
  }
  function reliefPixelRect(image, rect) {
    var sx = image.width / 16, sy = image.height / 16;
    var x = Math.round(rect.x * sx), y = Math.round(rect.y * sy);
    return {x: x, y: y, w: Math.round((rect.x + rect.w) * sx) - x,
      h: Math.round((rect.y + rect.h) * sy) - y};
  }
  function reliefGrid(image, opacity = 1) {
    if (image.width === 16 && image.height === 16 && opacity === 1) return image;
    var result = new ImageData(16, 16), pixels = image.data;
    // Geometry uses Minecraft's model coordinates. Retain the original image for the material.
    for (var i = 0; i < 256; i++) {
      var r = reliefPixelRect(image, {x: i % 16, y: Math.floor(i / 16), w: 1, h: 1});
      var alpha = 0, strongest = -1, best = 0;
      for (var y = r.y; y < r.y + r.h; y++) for (var x = r.x; x < r.x + r.w; x++) {
        var p = (y * image.width + x) * 4, value = Math.round(pixels[p + 3] * opacity);
        alpha += value;
        if (value > strongest) { strongest = value; best = p; }
      }
      if (!alpha) continue;
      var area = r.w * r.h, offset = i * 4;
      result.data.set(pixels.subarray(best, best + 3), offset);
      result.data[offset + 3] = alpha === 255 * area ? 255 : Math.max(1, Math.min(254, Math.round(alpha / area)));
    }
    return result;
  }
  function maskRelief(image, depths) {
    depths.forEach(function (depth, index) {
      if (depth >= 0) return;
      var r = reliefPixelRect(image, {x: index % 16, y: Math.floor(index / 16), w: 1, h: 1});
      for (var y = r.y; y < r.y + r.h; y++) for (var x = r.x; x < r.x + r.w; x++)
        image.data[(y * image.width + x) * 4 + 3] = 0;
    });
  }
  function itemReliefBounds(depths) {
    var lowest = depths ? Math.min(0, ...depths) : 0;
    return [Math.min(7.5, 8.25 + lowest), 8.5];
  }
  function layerDepths(layer) {
    if(layer.reliefDepths)return layer.reliefDepths;
    var depths=new Float32Array(256),cuts=layer.depthMap,recesses=layer.recessMap;
    for(var i=0;i<256;i++)depths[i]=Math.max(0,(layer.depth||0)-((cuts&&cuts[i]||0)/4))-((recesses&&recesses[i]||0)/4);
    return depths;
  }
  function reliefUsesBiomeTint(image, depths, opacity = 1) {
    var pixels = image.data;
    for (var index = 0; index < depths.length; index++) {
      if (!depths[index]) continue;
      // Vanilla grayscale material follows its biome. A colored relief layer
      // already carries the artist's palette, including its neutral accents.
      var r = reliefPixelRect(image, {x: index % 16, y: Math.floor(index / 16), w: 1, h: 1});
      for (var y = r.y; y < r.y + r.h; y++) for (var x = r.x; x < r.x + r.w; x++) {
        var p = (y * image.width + x) * 4;
        if (Math.round(pixels[p + 3] * opacity) && (pixels[p] !== pixels[p + 1] || pixels[p] !== pixels[p + 2])) return false;
      }
    }
    return true;
  }
  function mirroredReliefLayers(layers) {
    return layers.filter(function (layer) {
      return layer.visible && layer.opacity > 0 && layer.mirrorDepth && layer.depth > 0;
    }).map(function (layer) {
      var raised = layerDepths(layer).map(function (depth) { return Math.max(0, depth); });
      return Object.assign({}, layer, {reliefDepths: raised});
    });
  }
  function blockReliefFaces(model, id, mirrored) {
    var opposite = {top: 'bottom', bottom: 'top', front: 'back', back: 'front', left: 'right', right: 'left'};
    return Object.keys(opposite).filter(function (face) {
      var own = model.faces[face].id === id;
      return mirrored ? !own && model.faces[opposite[face]].id === id : own;
    });
  }
  function reliefRectangles(image, opacity, heights, depths, sign) {
    var active=new Uint8Array(256),visited=new Uint8Array(256),rectangles=[];
    var pixels=reliefGrid(image,opacity).data;
    for(var i=0;i<256;i++)active[i]=pixels[i*4+3]&&(!depths||(sign==='negative'?depths[i]<0:depths[i]>0))?1:0;
    for(var y=0;y<16;y++)for(var x=0;x<16;x++){
      var index=y*16+x,base=heights[index],depth=depths&&depths[index];
      if(!active[index]||visited[index])continue;
      var width=1;
      while(x+width<16){
        var next=y*16+x+width;
        if(!active[next]||visited[next]||heights[next]!==base||depths&&depths[next]!==depth)break;
        width++;
      }
      var height=1;
      while(y+height<16){
        var valid=true;
        for(var column=0;column<width;column++){
          var next=(y+height)*16+x+column;
          if(!active[next]||visited[next]||heights[next]!==base||depths&&depths[next]!==depth){valid=false;break}
        }
        if(!valid)break;
        height++;
      }
      for(var row=0;row<height;row++)for(var col=0;col<width;col++)visited[(y+row)*16+x+col]=1;
      rectangles.push({x:x,y:y,w:width,h:height,base:base,depth:depth});
    }
    return rectangles;
  }
  function reliefHeights(layers) {
    var heights=new Float32Array(256);
    (layers||[]).forEach(function(layer){
      if(!layer.visible||layer.opacity<=0)return;
      var depths=layerDepths(layer);
      if(!depths.some(Boolean))return;
      var pixels=reliefGrid(layer.data,layer.opacity).data;
      for(var i=0;i<256;i++)if(pixels[i*4+3])heights[i]+=depths[i];
    });
    return heights;
  }

  function uniformVectorDepth(layer) {
    return layer.vector && layer.visible && layer.opacity > 0 && layer.depth > 0 &&
      !layer.depthMap?.some(Boolean) && !layer.recessMap?.some(Boolean);
  }

  function hasNegativeRelief(layers) {
    return layers?.some(layer => {
      if (!layer.visible || !layer.opacity || !(layer.recessMap?.some(Boolean) || layer.reliefDepths)) return false;
      var depths = layerDepths(layer);
      if (!depths.some(depth => depth < 0)) return false;
      var pixels = reliefGrid(layer.data, layer.opacity).data;
      return depths.some((depth, index) => depth < 0 && pixels[index * 4 + 3]);
    });
  }

  function vectorReliefElevations(layers, allowed) {
    var elevations = new Map(), support = new Float32Array(256);
    if (!layers?.some(uniformVectorDepth)) return elevations;
    // Keep depth-brush edits on the pixel mesh. A vector stays at one height over its supports.
    var profiles = (layers || []).filter(layer => layer.visible && layer.opacity > 0 && layer.depth > 0)
      .map(layer => ({layer, depths: layerDepths(layer), pixels: reliefGrid(layer.data, layer.opacity).data}));
    var rasterAbove = new Uint8Array(256);
    for (var i = profiles.length - 1; i >= 0; i--) {
      var profile = profiles[i], layer = profile.layer;
      profile.contour = uniformVectorDepth(layer) && (!allowed || allowed.has(layer.id)) &&
        !rasterAbove.some((used, index) => used && profile.pixels[index * 4 + 3]);
      if (!profile.contour) {
        profile.depths.forEach((depth, index) => {
          if (depth > 0 && profile.pixels[index * 4 + 3]) rasterAbove[index] = 1;
        });
      }
    }
    profiles.forEach(({layer, pixels, depths, contour}) => {
      var base = 0;
      if (contour) {
        for (var i = 0; i < 256; i++) if (pixels[i * 4 + 3]) base = Math.max(base, support[i]);
        elevations.set(layer.id, base + layer.depth);
      }
      depths.forEach((depth, index) => {
        if (depth > 0 && pixels[index * 4 + 3]) support[index] = contour ? base + layer.depth : support[index] + depth;
      });
    });
    return elevations;
  }

  function catalog(source) {
    var byId = Object.create(null), folders = Object.create(null);
    source.forEach(function (e) {
      byId[e.id] = e; e.cat = e.cat || e.folder.split('/')[0];
      var parts = e.folder.split('/');
      for (var i = 1; i <= parts.length; i++) {
        var path = parts.slice(0, i).join('/'); folders[path] = (folders[path] || 0) + 1;
      }
    });
    var result = {entries: source, byId: byId, folders: folders,
      roots: Object.keys(folders).filter(function (f) { return f.indexOf('/') < 0; }).sort()};
    result.resolve = function (id) { return resolve(id, byId); };
    result.options = function () { return options(result); };
    result.navigation = function (folder) { return navigation(folder, result); };
    return result;
  }
  var vanilla = catalog(entries);
  window.MinecraftTextures = Object.assign(vanilla, {catalog: catalog, load: load, bytes: bytes, release: release,
    blockReliefEdges: blockReliefEdges, blockReliefWalls: blockReliefWalls, reliefWallPlane: reliefWallPlane,
    reliefUsesBiomeTint: reliefUsesBiomeTint, reliefPixelRect: reliefPixelRect, reliefGrid: reliefGrid,
    reliefSize: reliefSize, maskRelief: maskRelief, hasNegativeRelief: hasNegativeRelief,
    uniformVectorDepth: uniformVectorDepth, vectorReliefElevations: vectorReliefElevations,
    blockReliefRim: blockReliefRim, blockReliefRimPieces: blockReliefRimPieces,
    frame: frame, draw: draw, matches: matches, search: search, within: within, blockModel: blockModel, blockPreviewKind: blockPreviewKind, clipFaceRect: clipFaceRect, blockFaceBounds: blockFaceBounds,reliefModel:reliefModel,reliefItem:reliefItem,itemReliefBounds:itemReliefBounds,layerDepths:layerDepths,reliefRectangles:reliefRectangles,reliefHeights:reliefHeights,mirroredReliefLayers:mirroredReliefLayers,blockReliefFaces:blockReliefFaces,tintColor:tintColor,tintImage:tintImage});
})();
