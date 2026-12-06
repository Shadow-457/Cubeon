(function () {
  'use strict';

  var entries = window.MINECRAFT_TEXTURES || [], images = new Map(), localReady;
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
      script.onerror = function () { fail(new Error('Could not load the local Minecraft textures.')); };
      document.head.appendChild(script);
    });
    return localReady;
  }

  function load(e) {
    e = typeof e === 'string' ? resolve(e) : e;
    if (!e) return Promise.reject(new Error('Texture not found.'));
    var key = e.url || e.src;
    if (!images.has(key)) images.set(key, (!e.url && location.protocol === 'file:' ? localSources() : Promise.resolve()).then(function () {
      return new Promise(function (ok, fail) {
        var img = new Image();
        img.onload = function () { ok(img); };
        var sourceId = e.src.replace(/^textures\//, '').replace(/\.png$/, '');
        img.onerror = function () {
          if (e.url || img.src.startsWith('data:')) { fail(new Error('Could not load ' + e.src)); return; }
          localSources().then(function () {
            var source = window.MINECRAFT_TEXTURE_SOURCES[sourceId];
            if (!source) { fail(new Error('Could not load ' + e.src)); return; }
            img.src = source;
          }, fail);
        };
        img.src = e.url || (location.protocol === 'file:' ? window.MINECRAFT_TEXTURE_SOURCES[sourceId] : e.src);
      });
    }));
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
    if(/^block\/(grass_block_(top|side_overlay)|short_grass|tall_grass_(top|bottom)|fern|large_fern_(top|bottom)|vine|sugar_cane)$/.test(name))return '#91bd59';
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
    function paint(img) {
      if (cv.dataset.texture !== e.id || cv.dataset.textureSource !== (e.url || e.src)) return;
      var f = frame(e, 0, img.width, img.height), ctx = cv.getContext('2d');
      var scale = Math.min(96 / f.w, 96 / f.h);
      ctx.clearRect(0, 0, 96, 96); ctx.imageSmoothingEnabled = false;
      ctx.drawImage(img, f.x, f.y, f.w, f.h, (96 - f.w * scale) / 2, (96 - f.h * scale) / 2, f.w * scale, f.h * scale);
      var color=tintColor(e);
      if(color&&e.viewTint!==false&&(!window.CB||window.CB.D.set.naturalColors!==false))ctx.putImageData(tintImage(ctx.getImageData(0,0,96,96),color),0,0);
    }
    if (source) { paint(source); return Promise.resolve(); }
    return load(e).then(paint).catch(function (err) { cv.title = err.message; });
  }

  function matches(e, query) {
    query = query.trim().toLowerCase();
    return !query || (e.n + ' ' + e.id + ' ' + e.src).toLowerCase().replace(/_/g, ' ').includes(query.replace(/_/g, ' '));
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
      cactus: {top: 'cactus_top', side: 'cactus_side', bottom: 'cactus_bottom', width: 14 / 16}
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
    function material(id, tint, overlay) { return {id: id, tint: tint || null, overlay: overlay || null}; }
    var leafTint = /^(oak|jungle|acacia|dark_oak|mangrove)_leaves$/.test(name) ? '#77ab2f' : name === 'spruce_leaves' ? '#619961' : name === 'birch_leaves' ? '#80a755' : null;
    var waterTint = /^water_(still|flow)$/.test(name) ? '#3f76e4' : null;
    var tint = leafTint || waterTint;
    return {
      width: special.width || 1, height: special.height || 1,
      faces: {
        front: material(exists(special.front) || exists(root + '_front') || side, tint, exists(special.overlay)),
        back: material(exists(root + '_back') || side, tint, exists(special.overlay)),
        left: material(side, tint, exists(special.overlay)), right: material(side, tint, exists(special.overlay)),
        top: material(top, special.tint || tint), bottom: material(bottom, tint)
      }
    };
  }
  function reliefModel(e, catalog) {
    if(!e||e.cat!=='block')return null;
    var name=(e.textureId||e.id).split(':').pop().replace(/^block\//,'');
    var root=name.replace(/_(top|side|bottom|front|back|end)$/, '');
    var unsupported=/(?:_door(?:_(top|bottom))?|_trapdoor|_stairs|_slab|_fence(?:_gate)?|_wall|_pane|_bars|_button|_pressure_plate|_sign|_hanging_sign|_bed|_chest|_shulker_box|_head|_skull|_banner|_carpet|_snow|_cake|_torch|_lantern|_flower_pot|_candle|_coral|_rail|_anvil|_bell|_campfire|_composter|_lectern)$/;
    if(/(?:_sapling|_flower|_tulip|_orchid|_mushroom|_fern)$/.test(name)||
      /^(short_grass|tall_grass_(top|bottom)|fern|dead_bush|dandelion|poppy|allium|azure_bluet|cornflower|lily_of_the_valley|wither_rose|sugar_cane|fire_[01]|soul_fire_[01])$/.test(name)||
      unsupported.test(name)||unsupported.test(root)||
      /^(ladder|vine|lily_pad|rail.*|.*_rail.*)$/.test(name))return null;
    var model=blockModel(e,catalog);
    return model.width>0&&model.width<=1&&model.height>0&&model.height<=1&&Object.keys(model.faces).some(function(face){return model.faces[face].id===e.id})?model:null;
  }
  function reliefItem(e) {
    return !!e&&e.cat==='item'&&(e.textureId||e.id).split(':').pop()==='item/ender_pearl';
  }
  function layerDepths(layer) {
    if(layer.reliefDepths)return layer.reliefDepths;
    var depths=new Float32Array(256),cuts=layer.depthMap,recesses=layer.recessMap;
    for(var i=0;i<256;i++)depths[i]=Math.max(0,(layer.depth||0)-((cuts&&cuts[i]||0)/4))-((recesses&&recesses[i]||0)/4);
    return depths;
  }
  function reliefRectangles(image, opacity, heights, depths, sign) {
    var active=new Uint8Array(256),visited=new Uint8Array(256),rectangles=[];
    for(var i=0;i<256;i++)active[i]=image.data[i*4+3]&&opacity>0&&(!depths||(sign==='negative'?depths[i]<0:depths[i]>0))?1:0;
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
      var depths=layerDepths(layer),pixels=layer.data.data;
      for(var i=0;i<256;i++)if(pixels[i*4+3])heights[i]+=depths[i];
    });
    return heights;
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
    frame: frame, draw: draw, matches: matches, within: within, blockModel: blockModel,reliefModel:reliefModel,reliefItem:reliefItem,layerDepths:layerDepths,reliefRectangles:reliefRectangles,reliefHeights:reliefHeights,tintColor:tintColor,tintImage:tintImage});
})();
