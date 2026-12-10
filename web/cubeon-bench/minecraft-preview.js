(function () {
  'use strict';
  var MT = window.MinecraftTextures;
  var SHEET_BACK = {back: ' scaleX(-1)'};

  function Preview(getDoc, onFaceSelect) {
    this.getDoc = getDoc;
    this.onFaceSelect = onFaceSelect || function () {};
    this.world = document.getElementById('pvW');
    this.stage = document.getElementById('pvS');
    this.host = document.getElementById('edPv');
    this.title = document.getElementById('pvT');
    this.materials = [];
    this.sky = {canvas: document.getElementById('pvSky'), assetId: null, generation: 0, raf: 0};
    this.rx = -22; this.ry = -35; this.zoom = 1; this.auto = true;
    this.width = 240; this.height = 240; this.token = 0; this.raf = 0; this.pointer = null;
    var self = this;
    this.stage.addEventListener('pointerdown', function (e) {
      if (e.button > 0) return;
      var face = e.target.closest('.pv-face[data-texture-id]');
      self.pointer = {x: e.clientX, y: e.clientY, startX: e.clientX, startY: e.clientY,
        faceId: face && face.dataset.textureId};
      try { self.stage.setPointerCapture(e.pointerId); } catch (_) {}
      self.host.classList.add('grab');
    });
    this.stage.addEventListener('pointermove', function (e) {
      if (!self.pointer) return;
      if (Math.hypot(e.clientX - self.pointer.startX, e.clientY - self.pointer.startY) > 5) self.pointer.faceId = null;
      self.ry += (e.clientX - self.pointer.x) * .6;
      self.rx = Math.max(-89, Math.min(89, self.rx - (e.clientY - self.pointer.y) * .6));
      self.pointer.x = e.clientX; self.pointer.y = e.clientY; self.transform();
    });
    function end(e) {
      var faceId = e.type === 'pointerup' && self.pointer && self.pointer.faceId;
      self.pointer = null; self.host.classList.remove('grab');
      if (faceId) self.onFaceSelect(faceId);
      if(self.auto)self.start();
    }
    ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function (name) { self.stage.addEventListener(name, end); });
    this.stage.addEventListener('wheel', function (e) {
      e.preventDefault();
      self.zoom = Math.max(.35, Math.min(3, self.zoom * (e.deltaY < 0 ? 1.08 : .92))); self.transform();
    }, {passive: false});
    document.getElementById('pvAuto').addEventListener('click', function () {
      self.auto = !self.auto; self.syncAuto();
    });
    document.getElementById('pvReset').addEventListener('click', function () { self.reset(); });
    if (window.ResizeObserver) new ResizeObserver(function () { self.transform(); }).observe(this.stage);
  }

  Preview.prototype.syncAuto = function () {
    document.getElementById('pvAuto').textContent = 'Auto-rotate: ' + (this.auto ? 'on' : 'off');
    if(this.auto)this.start();
  };
  Preview.prototype.start = function () {
    if(this.raf||!this.host.classList.contains('on'))return;
    var started=performance.now(),previous=started,self=this,token=this.token;
    function tick(now){
      if(token!==self.token||!self.host.classList.contains('on')){self.raf=0;return}
      var moving=self.auto&&!self.pointer;
      if(moving){self.ry+=Math.min(50,now-previous)*.027;self.transform()}
      previous=now;
      self.materials.forEach(function(material){updateMaterial(material,now-started)});
      if(moving||self.materials.some(function(material){return material.animated}))self.raf=requestAnimationFrame(tick);
      else self.raf=0;
    }
    this.raf=requestAnimationFrame(tick);
  };
  Preview.prototype.reset = function () { this.rx = -22; this.ry = -35; this.zoom = 1; this.transform(); };
  Preview.prototype.stop = function () {
    this.token++; cancelAnimationFrame(this.raf); this.raf = 0;
    this.pointer = null; this.host.classList.remove('grab');
  };
  Preview.prototype.transform = function () {
    var fit = Math.max(.1, Math.min(1, (this.stage.clientWidth - 56) / this.width, (this.stage.clientHeight - 164) / this.height));
    this.world.style.transform = 'scale(' + (fit * this.zoom) + ') rotateX(' + this.rx + 'deg) rotateY(' + this.ry + 'deg)';
    document.getElementById('pvShadow').style.top = 'calc(50% + ' + (this.height * fit * this.zoom * .42) + 'px)';
    this.queueSky();
  };
  Preview.prototype.setSky = async function (assetId) {
    var sky = this.sky;
    if (sky.assetId === assetId) { this.queueSky(); return; }
    sky.assetId = assetId;
    var generation = ++sky.generation;
    cancelAnimationFrame(sky.raf); sky.raf = 0;
    sky.image = null; sky.pose = null; sky.canvas.hidden = true;
    this.host.classList.remove('sky-on');
    if (!assetId) return;
    try {
      var image = await window.BenchSky.loadAtlas(assetId);
      if (generation !== sky.generation) return;
      sky.image = image;
      this.queueSky();
    } catch (error) {
      if (generation === sky.generation) { sky.assetId = null; throw error; }
    }
  };
  Preview.prototype.queueSky = function () {
    var sky = this.sky, self = this;
    if (!sky.image || sky.raf || !this.host.classList.contains('on')) return;
    sky.raf = requestAnimationFrame(function () {
      sky.raf = 0;
      var w = self.stage.clientWidth, h = self.stage.clientHeight;
      if (!w || !h) return;
      var scale = Math.min(1, 400 / w, 260 / h);
      var width = Math.max(1, Math.round(w * scale)), height = Math.max(1, Math.round(h * scale));
      var pose = [width, height, self.rx, self.ry].join('/');
      if (pose === sky.pose) return;
      if (!sky.frame || sky.frame.width !== width || sky.frame.height !== height) {
        sky.canvas.width = width; sky.canvas.height = height;
        sky.frame = new ImageData(width, height);
      }
      sky.context = sky.context || sky.canvas.getContext('2d', {alpha: false});
      window.BenchSky.projectView(sky.image, sky.frame, self.rx, self.ry);
      sky.context.putImageData(sky.frame, 0, 0);
      sky.pose = pose; sky.canvas.hidden = false;
      self.host.classList.add('sky-on');
    });
  };

  function tint(canvas, color) {
    if (!color) return;
    var ctx = canvas.getContext('2d'), data = ctx.getImageData(0, 0, canvas.width, canvas.height);
    var rgb = [1, 3, 5].map(function (i) { return parseInt(color.slice(i, i + 2), 16) / 255; });
    for (var i = 0; i < data.data.length; i += 4) {
      data.data[i] *= rgb[0]; data.data[i + 1] *= rgb[1]; data.data[i + 2] *= rgb[2];
    }
    ctx.putImageData(data, 0, 0);
  }

  function crop(doc, frame, canvas, scale = 1, painter, layersOnly = false) {
    var cv = canvas || document.createElement('canvas');
    var width = Math.max(1, Math.round(frame.w * scale)), height = Math.max(1, Math.round(frame.h * scale));
    if (cv.width !== width || cv.height !== height) {cv.width = width; cv.height = height;}
    var ctx = cv.getContext('2d'); ctx.clearRect(0, 0, cv.width, cv.height); ctx.imageSmoothingEnabled = false;
    if (layersOnly) painter.draw(ctx, doc, frame, 0, 0, width, height);
    else if (painter) painter.frame(ctx, doc, frame, 0, 0, width, height);
    else window.TextureAnimation.paintFrame(ctx, doc.cv, frame, 0, 0, width, height);
    return cv;
  }

  function maskRecesses(canvas, depths) {
    if (!depths || !depths.some(function (depth) { return depth < 0; })) return;
    var context = canvas.getContext('2d');
    var pixels = context.getImageData(0, 0, canvas.width, canvas.height);
    MT.maskRelief(pixels, depths);
    context.putImageData(pixels, 0, 0);
  }

  function paintMaterial(m, frame, overlayFrame, canvas, overlayCanvas, scale, painter) {
    var layersOnly = !!(painter && m.flatDoc);
    var face = crop(layersOnly ? m.flatDoc : m.doc, frame, canvas, scale, painter, layersOnly);
    if (m.doc.viewTint !== false) tint(face, m.tint);
    var overlay;
    if (m.overlay) {
      overlay = crop(m.overlay, overlayFrame, overlayCanvas, scale, painter);
      if (m.overlay.viewTint !== false) tint(overlay, '#91bd59');
      var ctx = face.getContext('2d'); ctx.imageSmoothingEnabled = false;
      ctx.drawImage(overlay, 0, 0, face.width, face.height);
    }
    maskRecesses(face, m.depths);
    return {face, overlay};
  }

  function updateMaterial(m, time) {
    var frame = m.full ? {x: 0, y: 0, w: m.doc.w, h: m.doc.h, index: 0} : MT.frame(m.doc.e, time, m.doc.w, m.doc.h);
    var overlayFrame = m.overlay ? MT.frame(m.overlay.e, time, m.overlay.w, m.overlay.h) : {index: 0};
    var key = [m.doc.version, frame.index, frame.step, Math.round((frame.mix || 0) * 20), m.overlay && m.overlay.version, overlayFrame.index, overlayFrame.step, Math.round((overlayFrame.mix || 0) * 20)].join(':');
    if (key === m.key) return;
    m.key = key;
    var native = paintMaterial(m, frame, overlayFrame, m.canvas, m.overlayCanvas, 1);
    m.canvas = native.face; m.overlayCanvas = native.overlay;
    if (m.painter) {
      var largest = Math.max(frame.w, frame.h, overlayFrame.w || 0, overlayFrame.h || 0);
      var limit = m.animated ? 256 : 512;
      var scale = Math.max(1, Math.floor(limit / largest));
      if (scale > 1 || m.flatDoc) {
        if (m.flatDoc && largest > limit) scale = limit / largest;
        var detail = paintMaterial(m, frame, overlayFrame, m.detail, m.overlayDetail, scale, m.painter);
        m.detail = detail.face; m.overlayDetail = detail.overlay;
      }
    }
    m.w = m.canvas.width; m.h = m.canvas.height;
    if (m.animated) m.surfaces.forEach(function (surface) {paintSurface(m, surface);});
    else {
      m.url = (m.detail || m.canvas).toDataURL();
      m.elements.forEach(function (el) { el.style.backgroundImage = 'url("' + m.url + '")'; });
    }
  }
  function paintSurface(material, surface) {
    var cv = surface.canvas, ctx = cv.getContext('2d'), u = surface.uv, source = material.detail || material.canvas;
    ctx.clearRect(0, 0, cv.width, cv.height); ctx.imageSmoothingEnabled = false;
    if (u) ctx.drawImage(source, u[0]*source.width, u[1]*source.height, u[2]*source.width, u[3]*source.height, 0, 0, cv.width, cv.height);
    else ctx.drawImage(source, 0, 0, cv.width, cv.height);
  }

  function staticRelief(doc) {
    return MT.reliefSize(doc.data) && !doc.layout && !doc.e.animation;
  }

  function staticDepths(doc) {
    if (!staticRelief(doc) || !doc.layers) return null;
    var depths = MT.reliefHeights(doc.layers);
    return depths.some(function (depth) { return depth !== 0; }) ? depths : null;
  }

  Preview.prototype.material = async function (spec, current, full, relief) {
    var doc = spec.id === current.id ? current : await this.getDoc(spec.id);
    var overlay = spec.overlay ? await this.getDoc(spec.overlay) : null;
    var m = {doc: doc, overlay: overlay, tint: spec.tint, full: full, uv: spec.uv, depths: relief ? staticDepths(doc) : null, elements: [], surfaces: [], key: null,
      animated: !full && !!(doc.e.animation || overlay && overlay.e.animation)};
    var vectors = window.BenchVectorView;
    if (vectors && (vectors.hasShapes(doc) || vectors.hasShapes(overlay))) m.painter = new vectors.Painter();
    if (m.painter && window.BenchReliefContours && relief && staticRelief(doc) && !m.depths?.some(depth => depth < 0) &&
        (doc.e.cat === 'block' || MT.reliefItem(doc.e))) {
      var raised = doc.layers.filter(layer => layer.vector && layer.visible && layer.opacity > 0 && layer.depth > 0 &&
        !layer.depthMap?.some(Boolean) && !layer.recessMap?.some(Boolean));
      if (raised.length) {
        var ids = new Set(raised.map(layer => layer.id));
        var flatDoc = {...doc, layers: doc.layers.filter(layer => !ids.has(layer.id))};
        var flatDepths = staticDepths(flatDoc);
        // Keep the raster geometry and base mask together when a recess is exposed.
        if (!flatDepths?.some(depth => depth < 0)) Object.assign(m, {raisedVectors: ids, flatDoc, flatDepths});
      }
    }
    updateMaterial(m, 0); return m;
  };

  Preview.prototype.box = function (cx, cy, cz, w, h, depth, materials, {uv, only, angle, innerFloor, reflect} = {}) {
    var specs = {
      front: [w, h, '', depth],
      back: [w, h, 'rotateY(180deg) ', depth],
      right: [depth, h, 'rotateY(90deg) ', w],
      left: [depth, h, 'rotateY(-90deg) ', w],
      top: [w, depth, 'rotateX(90deg) ', h],
      bottom: [w, depth, 'rotateX(-90deg) ', h]
    }, self = this;
    Object.keys(specs).forEach(function (name) {
      if (only && !only.includes(name)) return;
      var s = specs[name], m = materials[name], u = uv && uv[name];
      var units = u ? 64 : 16;
      u = u || m.uv;
      if (u) u = u.map(function (value) { return value / units; });
      var el = document.createElement('div'); el.className = 'pv-face pv-face-' + name;
      el.dataset.texture = m.doc.e.src;
      if (m.doc.id) {
        el.dataset.textureId = m.doc.id;
        el.title = 'Click to edit ' + m.doc.e.n;
      }
      if(m.relief)el.dataset.reliefPixel='true';
      if (m.vectorRelief) {
        el.dataset.vectorRelief = m.vectorRelief;
        el.style.pointerEvents = 'none';
      }
      // Keep the raster tolerance smaller than the thinnest raised wall.
      var overlap = m.vectorRelief ? 0 : m.relief ? Math.min(1, s[0] / 10, s[1] / 10) : (w > 0 && h > 0 && depth > 0 ? 1 : 0);
      var faceWidth = s[0] + overlap, faceHeight = s[1] + overlap;
      el.style.width = faceWidth + 'px'; el.style.height = faceHeight + 'px';
      el.style.left = -faceWidth / 2 + 'px'; el.style.top = -faceHeight / 2 + 'px';
      var contour = m.vectorContour;
      if (m.clipRects || contour?.pick && contour.rings.length) {
        // Transparent areas in the combined cap must let other faces receive clicks.
        var path = m.clipRects ? m.clipRects.map(function (rect) {
          var x = rect[0] * faceWidth, y = rect[1] * faceHeight;
          return 'M' + x + ' ' + y + 'H' + rect[2] * faceWidth + 'V' + rect[3] * faceHeight + 'H' + x + 'Z';
        }).join(' ') : contour.rings.map(ring => 'M' + ring.map(([x, y]) =>
          x * faceWidth / contour.image.width + ' ' + y * faceHeight / contour.image.height).join('L') + 'Z').join(' ');
        // Clipping the painted 3D plane itself can cut away visible texels
        // where the browser sorts it against a side wall.
        var target = document.createElement('div');
        el.style.pointerEvents = 'none';
        target.style.position = 'absolute';
        target.style.inset = '0';
        target.style.pointerEvents = 'auto';
        target.style.clipPath = 'path(' + (m.clipRects ? '' : 'evenodd, ') + '"' + path + '")';
        el.appendChild(target);
      }
      if (m.animated) {
        var canvas = document.createElement('canvas'), source = m.detail || m.canvas;
        canvas.className = m.detail ? 'pv-texture vector-texture' : 'pv-texture'; canvas.setAttribute('aria-hidden', 'true');
        canvas.width = u ? Math.max(1, Math.round(u[2] * source.width)) : source.width;
        canvas.height = u ? Math.max(1, Math.round(u[3] * source.height)) : source.height;
        var surface = {canvas:canvas, uv:u};m.surfaces.push(surface);paintSurface(m, surface);el.appendChild(canvas);
      } else {
        if (m.detail || m.sharpCap) el.classList.add('vector-texture');
        el.style.backgroundImage = 'url("' + m.url + '")';
        if (u) {
          var atlasWidth = faceWidth / u[2], atlasHeight = faceHeight / u[3];
          el.style.backgroundSize = atlasWidth + 'px ' + atlasHeight + 'px';
          el.style.backgroundPosition = -u[0] * atlasWidth + 'px ' + -u[1] * atlasHeight + 'px';
        } else el.style.backgroundSize = '100% 100%';
      }
      var innerTurn = '';
      if (innerFloor) {
        innerTurn = name !== innerFloor ? ' rotateY(180deg) scaleX(-1)' :
          name === 'top' || name === 'bottom' ? ' rotateX(180deg)' : ' rotateY(180deg)';
        el.dataset.cavity = 'true';
      }
      // Both sides of a sheet share one image and silhouette in model space.
      var reflection = reflect && reflect[name] || '';
      el.style.transform = (angle ? 'rotateY(' + angle + 'deg) ' : '') + 'translate3d(' + cx + 'px,' + cy + 'px,' + cz + 'px) ' + s[2] +
        'translateZ(' + s[3] / 2 + 'px)' + innerTurn + reflection;
      m.elements.push(el); self.world.appendChild(el);
      if (contour?.face === name) drawVectorWalls(self.world, contour, s[0], s[1], s[3], m.vectorRelief, el.style.transform);
    });
  };

  function sameMaterial(m) { return {front: m, back: m, left: m, right: m, top: m, bottom: m}; }
  function layerSurfaceImages(layers, wanted){
    var canvas=document.createElement('canvas'),source=document.createElement('canvas');
    var {width,height}=layers[0].data,scale=Math.min(1,512/Math.max(width,height));
    canvas.width=Math.max(16,Math.round(width*scale));canvas.height=Math.max(16,Math.round(height*scale));
    var ctx=canvas.getContext('2d'),sourceCtx=source.getContext('2d');
    var vectors=window.BenchVectorView;
    return layers.map(function(layer){
      if(layer.visible&&layer.opacity>0){
        var image;
        if(vectors)image=vectors.layerSurface(layer);
        else{
          if(source.width!==width||source.height!==height){source.width=width;source.height=height}
          sourceCtx.putImageData(layer.data,0,0);image=source;
        }
        ctx.globalAlpha=layer.opacity;ctx.imageSmoothingEnabled=false;
        if(canvas.width===width&&canvas.height===height)ctx.drawImage(image,0,0);
        else ctx.drawImage(image,0,0,canvas.width,canvas.height);
        ctx.globalAlpha=1;
      }
      return wanted.has(layer)?ctx.getImageData(0,0,canvas.width,canvas.height):null;
    });
  }
  function reliefMaterial(doc,layer,rect,edge,surface,composite,alignWall,color){
    var blended=!edge&&composite,art=blended?composite:layer.data,source=art.data,opacity=blended?1:layer.opacity;
    var pixels=MT.reliefPixelRect(art,rect);
    if(edge){
      var xEdge=edge==='x-'||edge==='x+';
      var rotation=MT.blockReliefEdges[surface][edge][1], quarterTurn=rotation%180!==0;
      var horizontal=xEdge?quarterTurn:!quarterTurn;
      var reversed=alignWall&&(xEdge?rotation===90:rotation>=180);
      var length=xEdge?pixels.h:pixels.w;
      var width=horizontal?length:1,height=horizontal?1:length;
      var canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;
      var image=new ImageData(width,height);
      for(var y=0;y<height;y++)for(var x=0;x<width;x++){
        var index=horizontal?x:y;
        if(reversed)index=length-1-index;
        var px=xEdge?(edge==='x-'?pixels.x:pixels.x+pixels.w-1):pixels.x+index;
        var py=xEdge?pixels.y+index:(edge==='y-'?pixels.y:pixels.y+pixels.h-1);
        var from=(py*art.width+px)*4,to=(y*width+x)*4;
        image.data[to]=source[from];image.data[to+1]=source[from+1];image.data[to+2]=source[from+2];
        image.data[to+3]=Math.round(source[from+3]*opacity);
      }
      canvas.getContext('2d').putImageData(image,0,0);
      tint(canvas, color);
      return {doc:{id:doc.id,e:{src:doc.e.src,n:doc.e.n}},url:canvas.toDataURL(),elements:[],surfaces:[],relief:true};
    }
    var image=new ImageData(pixels.w,pixels.h);
    for(var y=0;y<pixels.h;y++)for(var x=0;x<pixels.w;x++){
      var from=((pixels.y+y)*art.width+pixels.x+x)*4,to=(y*pixels.w+x)*4;
      image.data[to]=source[from];image.data[to+1]=source[from+1];image.data[to+2]=source[from+2];
      image.data[to+3]=Math.round(source[from+3]*opacity);
    }
    var canvas=document.createElement('canvas');canvas.width=pixels.w;canvas.height=pixels.h;
    canvas.getContext('2d').putImageData(image,0,0);
    tint(canvas, color);
    return {doc:{id:doc.id,e:{src:doc.e.src,n:doc.e.n}},url:canvas.toDataURL(),elements:[],surfaces:[],relief:true};
  }
  function drawBlockRelief(preview, model, face, rect, near, far, materials, only, innerFloor) {
    var bounds = MT.blockFaceBounds(model, face, rect, near, far), from = bounds[0], to = bounds[1];
    var unit = 170 / 16;
    preview.box((from[0] + to[0] - 16) * unit / 2,
      (16 * model.height - from[1] - to[1]) * unit / 2,
      (from[2] + to[2] - 16) * unit / 2,
      (to[0] - from[0]) * unit, (to[1] - from[1]) * unit, (to[2] - from[2]) * unit,
      materials, {only: only, innerFloor: innerFloor});
  }

  function drawRaisedBlockLayer(preview, doc, model, face, item, heights, rim) {
    var spec = model.faces[face], caps = new Map();
    var color = item.biomeTint && doc.viewTint !== false ? spec.tint : null;
    var art = item.composite || item.layer.data, pixels = art.data;
    item.rects.forEach(function (source) {
      var rect = MT.clipFaceRect(spec, source);
      if (!rect) return;
      var far = rect.base + rect.depth;
      var cap = caps.get(far);
      if (!cap) {
        cap = {image: new ImageData(art.width, art.height), rects: []};
        caps.set(far, cap);
      }
      cap.rects.push(rect);
      var area = MT.reliefPixelRect(art, rect);
      for (var y = area.y; y < area.y + area.h; y++) {
        var offset = (y * art.width + area.x) * 4;
        cap.image.data.set(pixels.subarray(offset, offset + area.w * 4), offset);
      }
      Object.entries(MT.blockReliefEdges[face]).forEach(function ([edge, wallSpec]) {
        MT.blockReliefWalls(spec, rect, edge, heights, rim).forEach(function (wall) {
          var texture = reliefMaterial(doc, item.layer, wall.rect, edge, face, null, true, color);
          drawBlockRelief(preview, model, face, MT.reliefWallPlane(wall.rect, edge), wall.near, far,
            sameMaterial(texture), [wallSpec[0]]);
        });
      });
      MT.blockReliefRimPieces(rect, rim).forEach(function (piece) {
        var texture = reliefMaterial(doc, item.layer, piece.pixels, null, face, item.composite, false, color);
        drawBlockRelief(preview, model, face, piece.bounds, rim, rim, sameMaterial(texture), [face]);
      });
    });
    // Paint contiguous texels at one elevation together. A separately
    // transformed rectangle for each run leaves hairlines through the art.
    var uv = spec.uv || [0, 0, 16, 16], bounds = {x: uv[0], y: uv[1], w: uv[2], h: uv[3]};
    caps.forEach(function (cap, far) {
      var texture = reliefMaterial(doc, item.layer, bounds, null, face, cap.image, false, color);
      texture.clipRects = cap.rects.map(function (rect) {
        var x = rect.x - bounds.x, y = rect.y - bounds.y;
        return [x / bounds.w, y / bounds.h, (x + rect.w) / bounds.w, (y + rect.h) / bounds.h];
      });
      drawBlockRelief(preview, model, face, bounds, far, far, sameMaterial(texture), [face]);
    });
  }

  function addSignedReliefPixels(preview,doc,model,depths){
    var faces=MT.blockReliefFaces(model,doc.id,false);
    if(!staticRelief(doc)||!faces.length)throw new Error('Depth relief needs a supported static block face texture.');
    var layer={data:doc.data,opacity:1,visible:true,canvas:doc.cv},grid=MT.reliefGrid(doc.data),flat=new Float32Array(256),positive=MT.reliefRectangles(grid,1,flat,depths),negative=MT.reliefRectangles(grid,1,flat,depths,'negative');
    var count=(positive.length+negative.length)*faces.length;
    if(count>380)throw new Error('This relief has too many raised or recessed areas for a Minecraft block model. Reduce or merge the affected areas.');
    var heights=depths.map(function(depth,index){return grid.data[index*4+3]?Math.max(0,depth):0});
    var floorNames={top:'bottom',bottom:'top',front:'back',back:'front',left:'right',right:'left'};
    function edgeVisible(rect,edge,depth){
      var length=edge==='x-'||edge==='x+'?rect.h:rect.w;
      for(var i=0;i<length;i++){
        var x=edge==='x-'?rect.x-1:edge==='x+'?rect.x+rect.w:rect.x+i;
        var y=edge==='y-'?rect.y-1:edge==='y+'?rect.y+rect.h:rect.y+i;
        if(x<0||x>15||y<0||y>15||depths[y*16+x]>-depth+.0001)return true;
      }
      return false;
    }
    var biomeTint = MT.reliefUsesBiomeTint(doc.data, depths);
    var composite = Math.max(doc.w, doc.h) > 512 ? layerSurfaceImages([layer], new Set([layer]))[0] : null;
    var item = {rects: positive, layer: layer, composite: composite, biomeTint: biomeTint};
    faces.forEach(function(face){
      drawRaisedBlockLayer(preview,doc,model,face,item,heights,0);
    });
    negative.forEach(function(source){
      var depth=-source.depth;
      faces.forEach(function(face){
        var rect=MT.clipFaceRect(model.faces[face],source);
        if(!rect)return;
        var color=biomeTint&&doc.viewTint!==false?model.faces[face].tint:null;
        var materials=sameMaterial(reliefMaterial(doc,layer,rect,null,face,null,false,color));
        var only=[floorNames[face]];
        ['x-','x+','y-','y+'].forEach(function(edge){
          if(edgeVisible(rect,edge,depth)){var side=MT.blockReliefEdges[face][edge][0];only.push(side);materials[side]=reliefMaterial(doc,layer,rect,edge,face,null,false,color)}
        });
        drawBlockRelief(preview,model,face,rect,-depth,0,materials,only,floorNames[face]);
      });
    });
  }
  function addReliefPixels(preview,doc,model,depthField,mirrored,material){
    if(depthField?.some(function(depth){return depth<0}))return addSignedReliefPixels(preview,doc,model,depthField);
    var layers=(doc.layers||[]).filter(function(layer){return layer.visible&&layer.depth>0&&layer.opacity>0});
    if(!layers.length)return;
    var faces=MT.blockReliefFaces(model,doc.id,mirrored);
    if(!faces.length)return;
    if(!staticRelief(doc))throw new Error('Raised pixels need a supported static block face texture.');
    var vectors=material.raisedVectors;
    var flatLayers=doc.layers.filter(layer=>!vectors?.has(layer.id));
    var wanted=new Set(layers.filter(layer=>!vectors?.has(layer.id)));
    var surfaces=wanted.size?layerSurfaceImages(flatLayers,wanted):[];
    var heights=new Float32Array(256),opaque=new Uint8Array(256),groups=[],count=0;
    var support=vectors?new Float32Array(256):null;
    layers.forEach(function(layer){
      var grid=MT.reliefGrid(layer.data,layer.opacity);
      var depths=MT.layerDepths(layer).map(function(depth,index){
        return grid.data[index*4+3]?depth:0;
      });
      var biomeTint=MT.reliefUsesBiomeTint(layer.data,depths,layer.opacity);
      if(vectors?.has(layer.id)){
        var elevation=vectorBase(grid,support)+layer.depth;
        for(var i=0;i<256;i++)if(depths[i]>0)support[i]=elevation;
        groups.push({layer, elevation, biomeTint});
        return;
      }
      var rects=MT.reliefRectangles(grid,1,heights,depths);
      count+=rects.length*faces.length;
      if(count>380)throw new Error('This relief has too many raised areas for a Minecraft block model. Reduce or merge the raised areas.');
      var composite=surfaces[flatLayers.indexOf(layer)];
      groups.push({layer, rects, composite, biomeTint});
      for(var i=0;i<256;i++)if(depths[i]>0){
        heights[i]+=depths[i];
        opaque[i]=grid.data[i*4+3]===255;
        if(support)support[i]=Math.max(support[i],heights[i]);
      }
    });
    var rim=MT.blockReliefRim(model,faces,heights,opaque);
    groups.forEach(function(item){
      if(item.elevation!==undefined){
        drawBlockVectorLayer(preview,doc,model,faces,item,material.painter);
        return;
      }
      faces.forEach(function(face){
        drawRaisedBlockLayer(preview,doc,model,face,item,heights,rim);
      });
    });
  }

  function drawBlockVectorLayer(preview, doc, model, faces, item, painter) {
    var surfaces = new Map();
    faces.forEach(face => {
      var spec = model.faces[face], uv = spec.uv || [0, 0, 16, 16];
      var bounds = {x: uv[0], y: uv[1], w: uv[2], h: uv[3]};
      var color = item.biomeTint && doc.viewTint !== false ? spec.tint : null;
      var key = uv.join(',') + (color || '');
      var surface = surfaces.get(key);
      if (!surface) {
        surface = vectorReliefSurface(painter, doc, item.layer, MT.reliefPixelRect(doc.data, bounds), color);
        surfaces.set(key, surface);
      }
      var cap = {...surface, vectorContour: {...surface.vectorContour, face, pick: true}};
      drawBlockRelief(preview, model, face, bounds, 0, item.elevation, sameMaterial(cap), [face]);
    });
  }
  function addSignedSheetReliefPixels(box,doc,w,h,baseDepth,depths){
    var layer={data:doc.data,opacity:1},grid=MT.reliefGrid(doc.data),flat=new Float32Array(256),positive=MT.reliefRectangles(grid,1,flat,depths),negative=MT.reliefRectangles(grid,1,flat,depths,'negative');
    if(positive.length+negative.length>380)throw new Error('This preview has too many raised or recessed areas. Reduce or merge the affected areas.');
    var byPixel=Array.from({length:256},function(){return []});
    for(var i=0;i<256;i++)if(depths[i]>0)byPixel[i].push({base:0,top:depths[i]});
    function covered(index,from,to){
      if(index<0||index>=256)return false;
      var height=from,intervals=byPixel[index];
      for(var i=0;i<intervals.length;i++){if(intervals[i].base>height+.0001)continue;if(intervals[i].top>height)height=intervals[i].top;if(height>=to-.0001)return true}
      return false;
    }
    function edgeVisible(rect,edge,depth){
      var length=edge==='x-'||edge==='x+'?rect.h:rect.w;
      for(var i=0;i<length;i++){
        var x=edge==='x-'?rect.x-1:edge==='x+'?rect.x+rect.w:rect.x+i;
        var y=edge==='y-'?rect.y-1:edge==='y+'?rect.y+rect.h:rect.y+i;
        if(x<0||x>15||y<0||y>15||depths[y*16+x]>-depth+.0001)return true;
      }
      return false;
    }
    var scaleX=w/16,scaleY=h/16,sideNames={'x-':'left','x+':'right','y-':'top','y+':'bottom'};
    positive.forEach(function(rect){
      var materials=sameMaterial(reliefMaterial(doc,layer,rect,null,'front')),only=['front','back'];
      ['x-','x+','y-','y+'].forEach(function(edge){
        var length=edge==='x-'||edge==='x+'?rect.h:rect.w,visible=false;
        for(var i=0;i<length;i++){
          var x=edge==='x-'?rect.x-1:edge==='x+'?rect.x+rect.w:rect.x+i;
          var y=edge==='y-'?rect.y-1:edge==='y+'?rect.y+rect.h:rect.y+i;
          if(x<0||x>15||y<0||y>15||!covered(y*16+x,0,rect.depth)){visible=true;break}
        }
        if(visible){var side=sideNames[edge];only.push(side);materials[side]=reliefMaterial(doc,layer,rect,edge,'front')}
      });
      var depth=rect.depth*scaleX;
      box(-w/2+(rect.x+rect.w/2)*scaleX,-h/2+(rect.y+rect.h/2)*scaleY,
        baseDepth/2+(rect.base+rect.depth/2)*scaleX,rect.w*scaleX,rect.h*scaleY,depth,materials,{only:only,reflect:SHEET_BACK});
    });
    negative.forEach(function(rect){
      var depth=-rect.depth,materials=sameMaterial(reliefMaterial(doc,layer,rect,null,'front')),only=['front','back'];
      ['x-','x+','y-','y+'].forEach(function(edge){
        if(edgeVisible(rect,edge,depth)){var side=sideNames[edge];only.push(side);materials[side]=reliefMaterial(doc,layer,rect,edge,'front')}
      });
      box(-w/2+(rect.x+rect.w/2)*scaleX,-h/2+(rect.y+rect.h/2)*scaleY,
        -depth*scaleX/2,rect.w*scaleX,rect.h*scaleY,baseDepth-depth*scaleX,materials,{only:only,reflect:SHEET_BACK});
    });
  }
  function sharpSheetCap(doc, layer, rect, painter) {
    if (!painter) return null;
    var index = doc.layers.indexOf(layer);
    // Flat vector paint lies over the top of existing relief too.
    var cap = {layers: doc.layers.filter((item, i) => i <= index || item.vector && !item.depth)};
    var area = MT.reliefPixelRect(layer.data, rect);
    if (!window.BenchVectorView.hasShapes(cap, area)) return null;
    var canvas = document.createElement('canvas');
    var density = Math.max(16, Math.min(32, Math.ceil(Math.max(doc.w, doc.h) / 16)));
    canvas.width = rect.w * density; canvas.height = rect.h * density;
    painter.draw(canvas.getContext('2d'), cap, area, 0, 0, canvas.width, canvas.height);
    return {doc, url: canvas.toDataURL(), elements: [], surfaces: [], relief: true, sharpCap: true};
  }

  function addSheetReliefPixels(box,doc,w,h,baseDepth,depthField,mirrored){
    if((doc.e.cat!=='block'&&!MT.reliefItem(doc.e))||!staticRelief(doc))throw new Error('Depth relief needs a static texture at least 16 pixels wide and tall.');
    if(depthField.some(function(depth){return depth<0}))return addSignedSheetReliefPixels(box,doc,w,h,baseDepth,depthField);
    var layers=(doc.layers||[]).filter(function(layer){return layer.visible&&layer.depth>0&&layer.opacity>0});
    if(!layers.length)return;
    var surfaces=layerSurfaceImages(doc.layers,new Set(layers));
    var painter = MT.reliefItem(doc.e) && window.BenchVectorView?.hasShapes(doc) ? new window.BenchVectorView.Painter() : null;
    var heights=new Float32Array(256),byPixel=Array.from({length:256},function(){return []}),rectangles=[],count=0;
    layers.forEach(function(layer){
      var grid=MT.reliefGrid(layer.data,layer.opacity);
      var depths=MT.layerDepths(layer),rects=MT.reliefRectangles(grid,1,heights,depths);
      count+=rects.length;
      if(count>380)throw new Error('This preview has too many raised areas. Reduce or merge the raised areas.');
      var composite=surfaces[doc.layers.indexOf(layer)];
      rects.forEach(function(rect){
        var material = sharpSheetCap(doc, layer, rect, painter) || reliefMaterial(doc,layer,rect,null,'front',composite);
        rectangles.push({layer:layer,rect:rect,depth:rect.depth,material:material});
      });
      for(var i=0;i<256;i++)if(grid.data[i*4+3]&&depths[i]>0){
        byPixel[i].push({base:heights[i],top:heights[i]+depths[i]});
        heights[i]+=depths[i];
      }
    });
    function covered(index,from,to){
      if(index<0||index>=256)return false;
      var intervals=byPixel[index],height=from;
      for(var i=0;i<intervals.length;i++){
        if(intervals[i].base>height+.0001)continue;
        if(intervals[i].top>height)height=intervals[i].top;
        if(height>=to-.0001)return true;
      }
      return false;
    }
    function edgeCovered(rect,edge,base,top){
      var length=edge==='x-'||edge==='x+'?rect.h:rect.w;
      for(var i=0;i<length;i++){
        var x=edge==='x-'?rect.x-1:edge==='x+'?rect.x+rect.w:rect.x+i;
        var y=edge==='y-'?rect.y-1:edge==='y+'?rect.y+rect.h:rect.y+i;
        if(x<0||x>15||y<0||y>15||!covered(y*16+x,base,top))return false;
      }
      return true;
    }
    var scaleX=w/16,scaleY=h/16,sideNames={'x-':'left','x+':'right','y-':'top','y+':'bottom'};
    rectangles.forEach(function(item){
      var r=item.rect,layer=item.layer,materials=sameMaterial(item.material),only=mirrored?['back']:['front','back'];
      ['x-','x+','y-','y+'].forEach(function(edge){
        if(edgeCovered(r,edge,r.base,r.base+item.depth))return;
        var side=sideNames[edge];only.push(side);materials[side]=reliefMaterial(doc,layer,r,edge,'front');
      });
      var depth=item.depth*scaleX;
      var z=baseDepth/2+(r.base+item.depth/2)*scaleX;
      box(-w/2+(r.x+r.w/2)*scaleX,-h/2+(r.y+r.h/2)*scaleY,
        mirrored?-z:z,r.w*scaleX,r.h*scaleY,depth,materials,{only:only,reflect:SHEET_BACK});
    });
  }
  function drawSheetRelief(box,material,w,h,depth){
    var doc=material.doc;
    if(material.depths)addSheetReliefPixels(box,doc,w,h,depth,material.depths,false);
    var mirrored=MT.mirroredReliefLayers(doc.layers||[]);
    if(mirrored.length&&staticRelief(doc)){
      addSheetReliefPixels(box,Object.assign({},doc,{layers:mirrored}),w,h,depth,MT.reliefHeights(mirrored),true);
    }
  }

  function wallColor(image, x, y) {
    var best = -1, alpha = 0;
    for (var dy = -1; dy <= 1; dy++) for (var dx = -1; dx <= 1; dx++) {
      var px = Math.floor(x) + dx, py = Math.floor(y) + dy;
      if (px < 0 || px >= image.width || py < 0 || py >= image.height) continue;
      var i = (py * image.width + px) * 4;
      if (image.data[i + 3] > alpha) { alpha = image.data[i + 3]; best = i; }
    }
    if (best < 0) return 'transparent';
    return 'rgba(' + image.data[best] + ',' + image.data[best + 1] + ',' + image.data[best + 2] + ',' + alpha / 255 + ')';
  }

  function drawVectorWalls(world, {rings, image}, w, h, depth, layerId, capTransform) {
    var sx = w / image.width, sy = h / image.height, walls = document.createDocumentFragment();
    rings.forEach(points => {
      for (var i = 1; i < points.length; i++) {
        var a = points[i - 1], b = points[i], dx = (b[0] - a[0]) * sx, dy = (b[1] - a[1]) * sy;
        var x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2, length = Math.hypot(dx, dy);
        var el = document.createElement('div');
        el.className = 'pv-face pv-vector-wall'; el.dataset.vectorRelief = layerId;
        var width = length + .35, height = depth + Math.min(.25, depth / 5);
        el.style.cssText = 'width:' + width + 'px;height:' + height + 'px;left:' + -width / 2 + 'px;top:' + -height / 2 +
          'px;background:' + wallColor(image, x, y) + ';transform:' + capTransform + ' translate3d(' + (x * sx - w / 2) + 'px,' +
          (y * sy - h / 2) + 'px,' + -depth / 2 + 'px) rotateZ(' + Math.atan2(dy, dx) + 'rad) rotateX(90deg)';
        walls.appendChild(el);
      }
    });
    world.appendChild(walls);
  }

  function vectorReliefSurface(painter, doc, layer, view, color) {
    var cap = document.createElement('canvas'), scale = 384 / Math.max(view.w, view.h);
    cap.width = Math.max(1, Math.round(view.w * scale));
    cap.height = Math.max(1, Math.round(view.h * scale));
    var ctx = cap.getContext('2d');
    painter.draw(ctx, {layers: [layer]}, view, 0, 0, cap.width, cap.height);
    tint(cap, color);

    var sampled = document.createElement('canvas');
    sampled.width = Math.max(1, Math.round(cap.width / 3));
    sampled.height = Math.max(1, Math.round(cap.height / 3));
    var sample = sampled.getContext('2d'); sample.drawImage(cap, 0, 0, sampled.width, sampled.height);
    var image = sample.getImageData(0, 0, sampled.width, sampled.height);
    var rings = window.BenchReliefContours(image);

    var decals = doc.layers.slice(doc.layers.indexOf(layer) + 1).filter(item => item.vector && !item.depth);
    if (decals.length) {
      ctx.globalCompositeOperation = 'source-atop';
      painter.draw(ctx, {layers: decals}, view, 0, 0, cap.width, cap.height);
    }
    return {doc, url: cap.toDataURL(), elements: [], surfaces: [], relief: true, sharpCap: true,
      vectorRelief: layer.id, vectorContour: {rings, image, face: 'front'}};
  }

  function vectorBase(grid, support) {
    var base = 0;
    for (var i = 0; i < 256; i++) if (grid.data[i * 4 + 3]) base = Math.max(base, support[i]);
    return base;
  }

  function drawSheetLayers(box, material, w, h, depth) {
    if (!material.raisedVectors) { drawSheetRelief(box, material, w, h, depth); return; }
    drawSheetRelief(box, {doc: material.flatDoc, depths: material.flatDepths}, w, h, depth);
    var doc = material.doc, view = {x: 0, y: 0, w: doc.w, h: doc.h}, painter = material.painter;
    var front = new Float32Array(256), back = new Float32Array(256);
    doc.layers.forEach(layer => {
      if (!layer.visible || !layer.opacity || !layer.depth) return;
      var grid = MT.reliefGrid(layer.data, layer.opacity), heights = MT.layerDepths(layer);
      var frontHeight, backHeight;
      if (material.raisedVectors.has(layer.id)) {
        var color = material.tint && doc.viewTint !== false && MT.reliefUsesBiomeTint(layer.data, heights, layer.opacity) ? material.tint : null;
        var surface = vectorReliefSurface(painter, doc, layer, view, color);
        function extrude(side, support) {
          var height = vectorBase(grid, support) + layer.depth;
          var thickness = height * w / 16, z = side * (depth + thickness) / 2;
          box(0, 0, z, w, h, thickness, sameMaterial(surface), {only: ['front', 'back'], reflect: SHEET_BACK});
          return height;
        }
        frontHeight = extrude(1, front);
        if (layer.mirrorDepth) backHeight = extrude(-1, back);
      }
      for (var i = 0; i < 256; i++) if (grid.data[i * 4 + 3]) {
        front[i] = frontHeight ?? front[i] + heights[i];
        if (layer.mirrorDepth) back[i] = backHeight ?? back[i] + heights[i];
      }
    });
  }
  function skinUV(x, y, w, h, depth) {
    return {top: [x + depth, y, w, depth], bottom: [x + depth + w, y, w, depth],
      left: [x, y + depth, depth, h], front: [x + depth, y + depth, w, h],
      right: [x + depth + w, y + depth, depth, h], back: [x + 2 * depth + w, y + depth, w, h]};
  }

  Preview.prototype.skin = function (m, slim) {
    var k = 8, arm = slim ? 3 : 4, armX = 4 + arm / 2, self = this;
    var parts = [
      [0, -12, 8, 8, 8, 0, 0, 32, 0, 1],
      [0, -2, 8, 12, 4, 16, 16, 16, 32, .5],
      [-armX, -2, arm, 12, 4, 40, 16, 40, 32, .5],
      [armX, -2, arm, 12, 4, 32, 48, 48, 48, .5],
      [-2, 10, 4, 12, 4, 0, 16, 0, 32, .5],
      [2, 10, 4, 12, 4, 16, 48, 0, 48, .5]
    ];
    parts.forEach(function (p) {
      self.box(p[0] * k, p[1] * k, 0, p[2] * k, p[3] * k, p[4] * k, sameMaterial(m), {uv: skinUV(p[5], p[6], p[2], p[3], p[4])});
      self.box(p[0] * k, p[1] * k, 0, (p[2] + p[9]) * k, (p[3] + p[9]) * k, (p[4] + p[9]) * k,
        sameMaterial(m), {uv: skinUV(p[7], p[8], p[2], p[3], p[4])});
    });
    this.width = 220; this.height = 300;
  };

  Preview.prototype.sheetEdges = function (m, w, h, depth, {angle = 0, y: offsetY = 0, z: offsetZ = 0} = {}) {
    var cv = m.canvas;
    var vectors = m.detail && window.BenchVectorView?.hasShapes(m.flatDoc || m.doc);
    var sampleScale = 64 / Math.max(cv.width, cv.height);
    var scale = sampleScale < 1 ? sampleScale : vectors ? Math.min(4, Math.floor(sampleScale)) : 1;
    if (m.flatDoc || scale !== 1) {
      if (!m.edgeCanvas) {
        var edges = m.edgeCanvas = document.createElement('canvas');
        edges.width = Math.max(1, Math.round(cv.width * scale));
        edges.height = Math.max(1, Math.round(cv.height * scale));
        var ctx = edges.getContext('2d'); ctx.imageSmoothingEnabled = scale < 1;
        ctx.drawImage(m.detail || cv, 0, 0, edges.width, edges.height);
      }
      cv = m.edgeCanvas;
    }
    var data = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
    var pw = w / cv.width, ph = h / cv.height, self = this;
    var rotation = angle ? 'rotateY(' + angle + 'deg) ' : '';
    function opaque(x, y) { return x >= 0 && y >= 0 && x < cv.width && y < cv.height && data[(y * cv.width + x) * 4 + 3] > 0; }
    var sides = [[-1, 0, 'left', 'rotateY(-90deg)'], [1, 0, 'right', 'rotateY(90deg)'],
      [0, -1, 'top', 'rotateX(90deg)'], [0, 1, 'bottom', 'rotateX(-90deg)']];
    sides.forEach(([dx, dy, name, turn]) => {
      var vertical = dx !== 0, lines = vertical ? cv.width : cv.height, length = vertical ? cv.height : cv.width;
      // A single plane for each run avoids cracks between coplanar pixel walls.
      for (var line = 0; line < lines; line++) {
        var colors = [];
        for (var at = 0; at <= length; at++) {
          var x = vertical ? line : at, y = vertical ? at : line;
          if (at < length && opaque(x, y) && !opaque(x + dx, y + dy)) {
            var i = (y * cv.width + x) * 4;
            colors.push('rgba(' + data[i] + ',' + data[i + 1] + ',' + data[i + 2] + ',' + data[i + 3] / 255 + ')');
            continue;
          }
          if (!colors.length) continue;
          var middle = at - colors.length / 2, edge = line + (dx > 0 || dy > 0 ? 1 : 0);
          var cx = (vertical ? edge : middle) * pw - w / 2, cy = (vertical ? middle : edge) * ph - h / 2;
          var width = vertical ? depth : pw * colors.length, height = vertical ? ph * colors.length : depth;
          var paint = colors[0];
          if (colors.some(color => color !== paint)) {
            var stops = colors.map((color, index) => color + ' ' + (index / colors.length * 100) + '% ' + ((index + 1) / colors.length * 100) + '%');
            paint = 'linear-gradient(to ' + (vertical ? 'bottom' : 'right') + ',' + stops.join(',') + ')';
          }
          var el = document.createElement('div'); el.className = 'pv-face pv-face-' + name + ' pv-item-edge';
          el.style.cssText = 'width:' + width + 'px;height:' + height + 'px;left:' + -width / 2 + 'px;top:' + -height / 2 + 'px;background:' + paint +
            ';transform:' + rotation + 'translate3d(' + cx + 'px,' + (cy + offsetY) + 'px,' + offsetZ + 'px) ' + turn;
          self.world.appendChild(el);
          colors = [];
        }
      }
    });
  };

  Preview.prototype.blockSheets = function (material, shape) {
    var crossed = shape === 'cross', size = 170, self = this;
    // Minecraft rescales the diagonal planes after rotating the cross by 45°.
    var width = crossed ? size * .9 * Math.SQRT2 : size;
    var y = shape === 'crop' ? size / 16 : 0, z = crossed ? 0 : size / 4;
    var lowest = material.depths ? Math.min(0, ...material.depths) : 0;
    var thickness = lowest < 0 ? 2 - lowest * width / 16 : 0;
    var angles = crossed ? [45, -45] : [0, 90, 180, -90];
    function placeOnSheets(cx, cy, cz, w, h, depth, faces, options) {
      angles.forEach(function (angle) {
        self.box(cx, cy + y, cz + z, w, h, depth, faces, Object.assign({}, options, {angle: angle}));
      });
    }
    placeOnSheets(0, 0, 0, width, size, thickness, sameMaterial(material), {only: ['front', 'back'], reflect: SHEET_BACK});
    if (thickness) angles.forEach(function (angle) {
      self.sheetEdges(material, width, size, thickness, {angle: angle, y: y, z: z});
    });
    drawSheetLayers(placeOnSheets,material,width,size,thickness);
  };

  Preview.prototype.build = async function (doc, skinProject, calm, faceModel) {
    this.stop(); var token = this.token, self = this;
    this.world.innerHTML = ''; this.materials = []; this.title.textContent = 'Loading preview…';
    if (!doc) { this.title.textContent = 'Open a texture to preview it'; return; }
    if (calm) this.auto = false;
    this.syncAuto();
    var player = skinProject || /^entity\/player\/(wide|slim)\//.test(doc.e.textureId || doc.e.id);
    try {
      if (player) {
        var skinMat = await this.material({id: doc.id}, doc, true);
        if (token !== this.token) return;
        this.materials = [skinMat]; this.skin(skinMat, doc.e.id.includes('/slim/'));
      } else if (doc.e.cat === 'block') {
        var shape = MT.blockPreviewKind(doc.e);
        var blockSheets = shape === 'cross' || shape === 'crop' || shape === 'seagrass';
        if (blockSheets || (shape !== 'box' && !staticDepths(doc))) {
          var flat = await this.material({id: doc.id, tint: blockSheets ? MT.tintColor(doc.e) : null}, doc, false, blockSheets);
          if (token !== this.token) return;
          this.materials = [flat];
          if (blockSheets) this.blockSheets(flat, shape);
          else if (shape === 'floor') this.box(0, 60, 0, 170, 0, 170, sameMaterial(flat), {only: ['top', 'bottom'], reflect: {bottom: ' scaleY(-1)'}});
          else this.box(0, 0, 0, 170, 170, 0, sameMaterial(flat), {only: ['front', 'back'], reflect: SHEET_BACK});
        } else {
          var model = faceModel || MT.blockModel(doc.e), names = Object.keys(model.faces), materials = {}, cache = {};
          var loaded = await Promise.all(names.map(function (n) {
            var spec = model.faces[n], key = JSON.stringify(spec);
            if (!cache[key]) cache[key] = self.material(spec, doc, false, true);
            return cache[key];
          }));
          if (token !== this.token) return;
          names.forEach(function (n, i) { materials[n] = loaded[i]; });
          this.materials = Array.from(new Set(loaded));
          var width = 170 * model.width, height = 170 * model.height;
          if (model.faceSpan) {
            var span = 170 * model.faceSpan;
            this.box(0, 0, 0, span, height, span, materials, {only: ['top', 'bottom']});
            this.box(0, 0, 0, span, height, width, materials, {only: ['front', 'back']});
            this.box(0, 0, 0, width, height, span, materials, {only: ['left', 'right']});
          } else this.box(0, 0, 0, width, height, width, materials);
          var rendered = new Set();
          this.materials.forEach(function (material) {
            var source=material.doc;
            if (rendered.has(source.id)) return;
            rendered.add(source.id);
            if(material.depths||material.raisedVectors)addReliefPixels(self,source,model,material.depths,false,material);
            var mirrored=MT.mirroredReliefLayers(source.layers||[]);
            if(mirrored.length&&staticRelief(source)){
              addReliefPixels(self,Object.assign({},source,{layers:mirrored}),model,MT.reliefHeights(mirrored),true,material);
            }
          });
        }
        this.width = 270; this.height = 270;
      } else {
        var item = doc.e.cat === 'item', m = await this.material({id: doc.id}, doc, false, item);
        if (token !== this.token) return;
        this.materials = [m];
        var ratio = Math.min(170 / m.w, 170 / m.h), w = m.w * ratio, h = m.h * ratio;
        var bounds = MT.reliefItem(doc.e) ? MT.itemReliefBounds(m.depths) : null;
        var depth = bounds ? (bounds[1] - bounds[0]) * w / 16 : item ? 6 : 1;
        var center = bounds ? (bounds[0] + bounds[1] - 16) * w / 32 : 0;
        this.box(0, 0, center, w, h, depth, sameMaterial(m), {only: ['front', 'back'], reflect: SHEET_BACK});
        if (item) {
          this.sheetEdges(m, w, h, depth, {z:center});
          drawSheetLayers(function (x,y,z,w,h,d,faces,options) {
            self.box(x,y,z+center,w,h,d,faces,options);
          },m,w,h,depth);
        }
        this.width = 230; this.height = 230;
      }
      this.title.textContent = doc.e.n;
      this.title.title = doc.e.src;
      this.transform();
      this.start();
    } catch (err) {
      if (token === this.token) this.title.textContent = err.message;
    }
  };

  window.MinecraftPreview = Preview;
})();
