(function () {
  'use strict';

  var Paths = window.BenchVectorPaths;
  var MAX_PIXELS = 12582912;
  var OVERSCAN = 24;

  function screenRect(texture, viewport) {
    var x = Math.max(0, Math.floor(viewport.left - texture.left - OVERSCAN));
    var y = Math.max(0, Math.floor(viewport.top - texture.top - OVERSCAN));
    var right = Math.min(texture.width, Math.ceil(viewport.right - texture.left + OVERSCAN));
    var bottom = Math.min(texture.height, Math.ceil(viewport.bottom - texture.top + OVERSCAN));
    return {x, y, w: right - x, h: bottom - y};
  }

  function fitSurface(surface, width, height) {
    if (surface.width !== width) surface.width = width;
    if (surface.height !== height) surface.height = height;
  }

  function layerSurface(layer) {
    var {width, height} = layer.data;
    if (!layer.canvas || layer.canvas.width !== width || layer.canvas.height !== height) {
      layer.canvas = document.createElement('canvas');
      fitSurface(layer.canvas, width, height);
      layer.dirty = true;
    }
    if (layer.dirty) {
      layer.canvas.getContext('2d').putImageData(layer.data, 0, 0);
      layer.dirty = false;
    }
    return layer.canvas;
  }

  function hasShapes(doc, view) {
    return !!doc?.layers?.some(layer => layer.visible && layer.opacity && layer.vector &&
      (!view || Paths.visibleIn(layer.vector, view)));
  }

  function Painter() {}

  Painter.prototype.draw = function (context, doc, view, x, y, w, h, draft) {
    context.save();
    var clip = new Path2D();
    clip.rect(x, y, w, h);
    context.clip(clip);
    context.translate(x, y);
    context.scale(w / view.w, h / view.h);
    context.translate(-view.x, -view.y);
    context.imageSmoothingEnabled = false;

    var grouped = false;
    doc.layers.forEach(layer => {
      if (!layer.visible || !layer.opacity) return;
      context.globalAlpha = layer.opacity;
      var shape = draft?.layer === layer ? draft.shape : layer.vector;
      if (!shape) context.drawImage(layerSurface(layer), 0, 0);
      else if (Paths.visibleIn(shape, view)) {
        if (layer.opacity < 1 && shape.fill && Paths.fillable(shape) && shape.stroke) {
          grouped = true;
          this.group = this.group || document.createElement('canvas');
          fitSurface(this.group, context.canvas.width, context.canvas.height);
          var group = this.group.getContext('2d');
          group.resetTransform();
          group.clearRect(0, 0, this.group.width, this.group.height);
          group.setTransform(context.getTransform());
          Paths.paint(group, shape);
          context.save();
          context.resetTransform();
          context.drawImage(this.group, 0, 0);
          context.restore();
        } else Paths.paint(context, shape);
      }
    });
    if (!grouped) this.group = null;
    context.globalAlpha = 1;
    if (draft?.shape && !draft.layer) Paths.paint(context, draft.shape);
    context.restore();
  };

  Painter.prototype.frame = function (context, doc, frame, x, y, width, height) {
    var next = frame.mix && frame.next;
    if (!hasShapes(doc, frame) && !(next && hasShapes(doc, next))) {
      window.TextureAnimation.paintFrame(context, doc.cv, frame, x, y, width, height);
      return false;
    }
    if (!next) this.draw(context, doc, frame, x, y, width, height);
    else {
      // Blend complete frames so their layers do not interfere with each other's opacity.
      var canvas = this.mix = this.mix || document.createElement('canvas');
      var w = Math.max(1, Math.round(width)), h = Math.max(1, Math.round(height));
      fitSurface(canvas, w, h);
      var ctx = canvas.getContext('2d');
      context.save();
      ctx.clearRect(0, 0, w, h);
      this.draw(ctx, doc, frame, 0, 0, w, h);
      context.globalAlpha = 1 - frame.mix;
      context.drawImage(canvas, x, y, width, height);
      ctx.clearRect(0, 0, w, h);
      this.draw(ctx, doc, next, 0, 0, w, h);
      context.globalCompositeOperation = 'lighter';
      context.globalAlpha = frame.mix;
      context.drawImage(canvas, x, y, width, height);
      context.restore();
    }
    return true;
  };

  function View(options) {
    this.options = options;
    this.canvas = options.canvas;
    this.matrix = document.getElementById('vectorTintMatrix');
    this.context = this.canvas.getContext('2d');
    this.painter = new Painter();
    options.viewport.addEventListener('scroll', () => this.queue(), {passive: true});
  }

  View.prototype.queue = function () {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => { this.frame = 0; this.draw(); });
  };

  View.prototype.hide = function () {
    if (this.canvas.hidden) return;
    this.canvas.hidden = true;
    this.options.root.classList.remove('has-vector-view');
    this.last = this.doc = this.draft = this.draftLayer = null;
    fitSurface(this.canvas, 1, 1);
    this.painter.group = null;
  };

  View.prototype.setTint = function (color) {
    if (this.tint === color) return;
    this.tint = color;
    if (!color) { this.canvas.style.filter = ''; return; }
    var [r, g, b] = [1, 3, 5].map(index => parseInt(color.slice(index, index + 2), 16) / 255);
    this.matrix.setAttribute('values', r + ' 0 0 0 0  0 ' + g + ' 0 0 0  0 0 ' + b + ' 0 0  0 0 0 1 0');
    this.canvas.style.filter = 'url(#vectorTint)';
  };

  View.prototype.draw = function () {
    var state = this.options.read();
    if (!state) { this.hide(); return; }
    var {doc, view, tint, draft} = state;
    var standalone = draft?.shape && !draft.layer;
    var shapes = hasShapes(doc, view);
    if (!shapes && !standalone) { this.hide(); return; }

    var texture = this.options.texture.getBoundingClientRect();
    var clip = screenRect(texture, this.options.viewport.getBoundingClientRect());
    if (clip.w <= 0 || clip.h <= 0) { this.hide(); return; }
    var ratio = Math.min(window.devicePixelRatio || 1, 8192 / clip.w, 8192 / clip.h, Math.sqrt(MAX_PIXELS / (clip.w * clip.h)));
    var width = Math.ceil(clip.w * ratio), height = Math.ceil(clip.h * ratio);
    var key = [doc.version, view.x, view.y, view.w, view.h, texture.width, texture.height,
      clip.x, clip.y, clip.w, clip.h, width, height].join(',');
    this.setTint(tint);
    if (this.doc === doc && this.last === key && this.draft === draft?.shape && this.draftLayer === draft?.layer) return;
    this.doc = doc;
    this.last = key;
    this.draft = draft?.shape;
    this.draftLayer = draft?.layer;

    var surface = this.canvas, context = this.context;
    fitSurface(surface, width, height);
    surface.style.left = clip.x + 'px';
    surface.style.top = clip.y + 'px';
    surface.style.width = clip.w + 'px';
    surface.style.height = clip.h + 'px';
    surface.style.setProperty('--vector-view-left', clip.x + 'px');
    var sx = width / clip.w, sy = height / clip.h;
    context.clearRect(0, 0, width, height);
    this.painter.draw(context, doc, view, -clip.x * sx, -clip.y * sy, texture.width * sx, texture.height * sy, draft);
    surface.hidden = false;
    this.options.root.classList.add('has-vector-view');
  };

  View.Painter = Painter;
  View.hasShapes = hasShapes;
  View.layerSurface = layerSurface;
  window.BenchVectorView = View;
})();
