(function () {
  'use strict';

  var P = window.BenchVectorPaths;
  var hints = {
    select: ['Vector select', 'Drag to move, drag a handle to resize, or Shift-click to select several shapes.'],
    nodes: ['Direct Select', 'Drag anchors and handles. Double-click a segment to add an anchor.'],
    pen: ['Pen', 'Click for a corner or drag for a curve. Click the first anchor to close, or press Enter to finish open.'],
    rect: ['Rectangle', 'Drag to draw a rectangle. Hold Shift for a square.'],
    ellipse: ['Ellipse', 'Drag to draw an ellipse. Hold Shift for a circle.'],
    line: ['Line', 'Drag between the two endpoints.'],
    polygon: ['Polygon', 'Click to add corners. Click the first corner or press Enter to close.']
  };

  function setSwatch(swatch, color) {
    swatch.style.backgroundColor = color || '';
    swatch.classList.toggle('is-empty', !color);
  }

  function paintChip(button, color) {
    setSwatch(button.firstElementChild, color);
    button.lastElementChild.textContent = color ? color.slice(0, 7).toUpperCase() : 'None';
  }

  function documentRect(doc) { return {x: 0, y: 0, w: doc.w, h: doc.h}; }

  function boxHandles(shape) {
    var box = P.bounds(shape.points);
    return box.w && box.h && (P.boxShape(shape) || P.isPath(shape)) ? P.corners(box) : null;
  }

  function Controls(options) {
    this.options = options;
    this.panel = document.getElementById('edVector');
    this.list = document.getElementById('vectorObjects');
    this.empty = document.getElementById('vectorEmpty');
    this.objectActions = document.getElementById('vectorObjectActions');
    this.joinButton = document.getElementById('vectorJoin');
    this.editActions = document.getElementById('vectorEditActions');
    this.anchorActions = document.getElementById('vectorAnchorActions');
    this.pathActions = document.getElementById('vectorPathActions');
    this.finish = document.getElementById('vectorFinish');
    this.closePath = document.getElementById('vectorClose');
    this.width = document.getElementById('vectorStrokeWidth');
    this.tools = this.panel.querySelectorAll('[data-vector-tool]');
    this.toggles = this.panel.querySelectorAll('[data-vector-paint]');
    this.buttons = this.panel.querySelectorAll('[data-vector-color]');
    this.actions = this.panel.querySelectorAll('[data-vector-selection]');
    this.objectRows = new Map();
    this.tool = 'select';
    this.defaults = {fill: '#7ac24aff', stroke: null, strokeWidth: 1};
    this.colors = {fill: this.defaults.fill, stroke: '#22301cff'};

    this.panel.addEventListener('click', event => {
      var tool = event.target.closest('[data-vector-tool]');
      var color = event.target.closest('[data-vector-color]');
      var object = event.target.closest('[data-vector-object]');
      var action = event.target.closest('[data-vector-action]');
      if (tool) {
        this.useTool(tool.dataset.vectorTool);
        options.focusCanvas();
      } else if (color) this.openColor(color);
      else if (object) {
        this.anchor = null;
        if (this.tool !== 'nodes') this.useTool('select');
        options.select(object.dataset.vectorObject, event.shiftKey);
      } else if (action) this.action(action.dataset.vectorAction);
    });
    this.panel.addEventListener('change', event => {
      var slot = event.target.dataset.vectorPaint;
      if (slot) {
        var existing = this.style()[slot];
        if (existing) this.colors[slot] = existing;
        this.setStyle(slot, event.target.checked ? this.colors[slot] : null);
      } else if (event.target === this.width) {
        var width = this.width.valueAsNumber;
        if (Number.isFinite(width)) this.setStyle('strokeWidth', P.clamp(width, .25, 32));
        else this.refresh();
      }
    });
    this.width.addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); this.width.blur(); }
    });
    options.canvas.addEventListener('dblclick', event => {
      if (!options.isActive() || this.tool !== 'nodes') return;
      var doc = options.read(), layer = this.selected(doc);
      if (!layer || !P.isPath(layer.vector)) return;
      var point = this.position(event, options.view(doc)), slop = 8 / options.zoom();
      if (layer.vector.points.some(anchor => P.distance(anchor, point) < slop)) return;
      var inserted = P.insertAnchor(layer.vector, point, slop + (layer.vector.stroke ? layer.vector.strokeWidth / 2 : 0));
      if (inserted && P.valid(inserted.shape, doc.w, doc.h)) {
        this.anchor = {layerId: layer.id, index: inserted.index};
        options.update(doc, layer, inserted.shape);
      }
    });
  }

  Controls.prototype.objects = function (doc) {
    if (!doc) return [];
    var view = this.options.view(doc);
    return doc.layers.filter(layer => layer.vector && P.visibleIn(layer.vector, view));
  };

  Controls.prototype.selectedObjects = function (doc) {
    var selection = this.options.selection(doc);
    return this.objects(doc).filter(layer => selection.has(layer.id));
  };

  Controls.prototype.selected = function (doc = this.options.read()) {
    if (!['select', 'nodes'].includes(this.tool)) return null;
    var selected = this.selectedObjects(doc);
    return selected.length === 1 ? selected[0] : null;
  };

  Controls.prototype.anchorIndex = function (layer) {
    if (this.tool !== 'nodes' || !layer?.vector || !P.isPath(layer.vector) || this.anchor?.layerId !== layer.id) return -1;
    return this.anchor.index < layer.vector.points.length ? this.anchor.index : -1;
  };

  Controls.prototype.style = function (selected = this.selected()) {
    if (selected || this.path) return selected?.vector || this.path;
    if (this.tool === 'line') return {...this.defaults, fill: null, stroke: this.defaults.stroke || this.colors.stroke};
    return this.defaults;
  };

  Controls.prototype.useTool = function (tool) {
    this.cancel();
    this.tool = tool;
    this.anchor = null;
    this.options.cursor('');
    this.options.toolChanged();
    this.refresh();
    this.options.overlay();
  };

  Controls.prototype.hint = function () { return hints[this.tool]; };

  Controls.prototype.refresh = function () {
    if (this.panel.hidden) return;
    var doc = this.options.read(), selected = this.selected(doc), style = this.style(selected);
    var layers = this.objects(doc), selection = this.options.selection(doc);
    var selectedCount = layers.filter(layer => selection.has(layer.id)).length;
    var multiple = selectedCount > 1 && ['select', 'nodes'].includes(this.tool);
    var noFill = selected ? !P.fillable(selected.vector) : this.tool === 'line';
    this.panel.inert = !doc;
    this.tools.forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.vectorTool === this.tool)));
    this.toggles.forEach(input => {
      var slot = input.dataset.vectorPaint;
      input.disabled = multiple || (slot === 'fill' ? noFill : this.tool === 'line');
      input.checked = (slot !== 'fill' || !noFill) && !!style[slot];
    });
    this.buttons.forEach(button => {
      var slot = button.dataset.vectorColor;
      button.disabled = multiple || (noFill && slot === 'fill');
      paintChip(button, button.disabled ? null : style[slot]);
    });
    this.width.disabled = multiple;
    if (document.activeElement !== this.width) this.width.value = style.strokeWidth;
    this.pathActions.hidden = !this.path;
    this.finish.hidden = this.tool !== 'pen';
    this.finish.disabled = this.closePath.disabled = !this.path || !P.hasGeometry(this.path);
    this.actions.forEach(button => {
      button.disabled = !selected || (button.dataset.vectorAction === 'delete' && doc.layers.length < 2) ||
        (button.dataset.vectorAction === 'duplicate' && doc.layers.length >= 24);
    });
    this.refreshPathActions(selected);
    this.joinButton.disabled = selectedCount < 2;
    this.renderObjects(doc, layers.reverse(), selection);
  };

  Controls.prototype.refreshPathActions = function (layer) {
    var shape = layer?.vector, path = shape && P.isPath(shape), index = this.anchorIndex(layer);
    var edit = this.editActions.querySelector('[data-vector-action="edit-path"]');
    var toggle = this.editActions.querySelector('[data-vector-action="toggle-path"]');
    edit.hidden = path && this.tool === 'nodes';
    toggle.hidden = !path;
    if (path) toggle.textContent = shape.closed ? 'Open path' : 'Close path';
    this.editActions.hidden = !layer;
    this.anchorActions.hidden = !path || this.tool !== 'nodes';
    this.anchorActions.querySelectorAll('button').forEach(button => {
      var action = button.dataset.vectorAction;
      button.disabled = index < 0 || action === 'remove-anchor' && shape.points.length <= 2;
      if (action !== 'remove-anchor') button.setAttribute('aria-pressed',
        String(index >= 0 && shape.tangents[index].smooth === (action === 'smooth')));
    });
  };

  Controls.prototype.renderObjects = function (doc, layers, selection) {
    var live = new Set();
    this.options.rows(doc, layers).forEach((row, index) => {
      var layer = row.layer, key = layer ? layer.id : 'group-' + row.id;
      var button = this.objectRows.get(key);
      if (!layer) {
        if (!button) {
          button = document.createElement('div');
          button.className = 'layer-group';
          this.objectRows.set(key, button);
        }
        var markup = this.options.groupMarkup(row, selection);
        if (button.innerHTML !== markup) button.innerHTML = markup;
        live.add(key);
        if (this.list.children[index] !== button) this.list.insertBefore(button, this.list.children[index] || null);
        return;
      }
      if (!button) {
        button = document.createElement('button');
        var swatch = document.createElement('span');
        swatch.className = 'vector-swatch';
        swatch.setAttribute('aria-hidden', 'true');
        button.className = 'vector-object';
        button.type = 'button';
        button.dataset.vectorObject = layer.id;
        button.title = 'Shift-click to add or remove from the selection';
        button.append(swatch, document.createElement('span'));
        this.objectRows.set(layer.id, button);
      }
      live.add(layer.id);
      button.setAttribute('aria-pressed', String(selection.has(layer.id)));
      button.classList.toggle('vector-hidden', !layer.visible);
      button.classList.toggle('grouped-layer', !!row.grouped);
      setSwatch(button.firstElementChild, (P.fillable(layer.vector) && layer.vector.fill) || layer.vector.stroke);
      if (button.lastElementChild.textContent !== layer.name) button.lastElementChild.textContent = layer.name;
      if (this.list.children[index] !== button) this.list.insertBefore(button, this.list.children[index] || null);
    });
    this.objectRows.forEach((button, id) => {
      if (!live.has(id)) { button.remove(); this.objectRows.delete(id); }
    });
    this.empty.hidden = layers.length > 0;
    this.objectActions.hidden = layers.length === 0;
  };

  Controls.prototype.setStyle = function (key, value) {
    var doc = this.options.read(), layer = this.selected(doc);
    this.defaults[key] = value;
    if (this.path) { this.path = {...this.path, [key]: value}; this.options.overlay(); }
    if (layer && layer.vector[key] !== value) this.options.update(doc, layer, {...layer.vector, [key]: value});
    this.refresh();
  };

  Controls.prototype.openColor = function (button = Array.from(this.buttons).find(button => !button.disabled)) {
    if (!button) return;
    var key = button.dataset.vectorColor, doc = this.options.read(), layer = this.selected(doc);
    var color = this.style()[key] || this.colors[key], saved = layer?.vector, draft, previewed = false, frame = 0;
    var options = this.options;
    options.picker.open({
      button,
      read: () => ({hex: color.slice(0, 7), alpha: Math.round(parseInt(color.slice(7), 16) * 100 / 255)}),
      onChange: (hex, alpha) => {
        var next = hex + Math.round(alpha * 255 / 100).toString(16).padStart(2, '0');
        if (layer && next !== (draft || saved)[key]) {
          draft = {...saved, [key]: next};
          if (!frame) frame = requestAnimationFrame(() => {
            frame = 0;
            previewed = true;
            options.preview(doc, layer, draft);
          });
        } else if (this.path) {
          this.path = {...this.path, [key]: next};
          options.overlay();
        }
        this.colors[key] = this.defaults[key] = next;
        paintChip(button, next);
        this.panel.querySelector('[data-vector-paint="' + key + '"]').checked = true;
      },
      onClose: () => {
        if (frame) cancelAnimationFrame(frame);
        if (draft && draft[key] !== saved[key]) options.update(doc, layer, draft);
        else if (previewed) options.preview(doc);
        this.refresh();
      }
    });
  };

  Controls.prototype.action = function (action) {
    if (action === 'finish' || action === 'close-path') { this.finishPath(action === 'close-path'); return; }
    if (action === 'cancel') { this.cancel(); return; }
    var doc = this.options.read();
    if (action === 'join') { if (doc) this.options.join(doc, this.selectedObjects(doc)); return; }
    var layer = this.selected(doc);
    if (!layer) return;
    var shape = layer.vector, index = this.anchorIndex(layer);
    if (action === 'edit-path') {
      if (!P.isPath(shape)) this.options.update(doc, layer, P.asPath(shape));
      this.useTool('nodes');
      this.options.focusCanvas();
    } else if (action === 'toggle-path') {
      var stroke = shape.closed ? shape.stroke || shape.fill || this.colors.stroke : shape.stroke;
      this.options.update(doc, layer, {...shape, closed: !shape.closed, stroke});
    } else if (action === 'corner' || action === 'smooth') {
      if (index < 0) return;
      var next = P.changeAnchor(shape, index, action === 'smooth');
      if (!P.sameGeometry(next, shape)) this.options.update(doc, layer, next);
    } else if (action === 'remove-anchor') {
      if (index >= 0 && shape.points.length > 2) {
        var points = shape.points.filter((_, i) => i !== index), tangents = shape.tangents.filter((_, i) => i !== index);
        if (!P.hasGeometry({...shape, points})) return;
        this.anchor = null;
        this.options.update(doc, layer, {...shape, points, tangents});
      }
    } else this.options.action(action, layer);
  };

  Controls.prototype.position = function (event, view, free = false) {
    var box = this.options.canvas.getBoundingClientRect();
    var point = [view.x + (event.clientX - box.left) * view.w / box.width,
      view.y + (event.clientY - box.top) * view.h / box.height];
    return free ? P.rounded(point) : P.clampPoint(point, view);
  };

  Controls.prototype.create = function (kind, points, doc, view) {
    var {fill, stroke, strokeWidth} = this.style();
    return {kind, points, fill, stroke, strokeWidth, clip: doc.frameView && doc.layout ? view : null};
  };

  Controls.prototype.handleAt = function (layer, point, slop) {
    if (!layer) return null;
    var shape = layer.vector, direct = this.tool === 'nodes' && P.isPath(shape);
    var handles = direct ? null : boxHandles(shape);
    var targets = (handles || shape.points).map((position, index) => ({
      position, index, mode: handles ? 'resize' : 'anchor'
    }));
    var active = this.anchorIndex(layer);
    if (active >= 0) ['in', 'out'].forEach(slot => {
      var vector = shape.tangents[active][slot];
      if (P.length(vector) > slop / 3) targets.push({
        position: P.add(shape.points[active], vector), index: active, mode: 'tangent', slot
      });
    });
    var closest = null;
    targets.forEach(target => {
      var gap = P.distance(target.position, point);
      if (gap < slop) { slop = gap; closest = target; }
    });
    return closest;
  };

  Controls.prototype.hit = function (doc, point) {
    var slop = 8 / this.options.zoom(), selected = this.selected(doc), handle = this.handleAt(selected, point, slop);
    if (handle) return {layer: selected, handle};
    var layer = doc.layers.slice().reverse().find(candidate => candidate.vector && candidate.visible && candidate.opacity &&
      P.contains(this.options.context, candidate.vector, point, slop / 2));
    return {layer, handle: this.handleAt(layer, point, slop)};
  };

  Controls.prototype.begin = function (event, details) {
    this.gesture = {...details, pointer: event.pointerId};
    try { this.options.canvas.setPointerCapture(event.pointerId); } catch (_) {}
  };

  Controls.prototype.nearStart = function (point) {
    return this.path?.points.length >= (this.tool === 'pen' ? 2 : 3) &&
      P.distance(point, this.path.points[0]) <= 8 / this.options.zoom();
  };

  Controls.prototype.press = function (event) {
    if (this.gesture) return;
    var doc = this.options.read(), view = this.options.view(doc), point = this.position(event, view);
    var drawingPath = this.tool === 'pen' || this.tool === 'polygon';
    if (drawingPath) {
      if (this.nearStart(point)) { this.finishPath(true); return; }
      var previous = this.path, pen = this.tool === 'pen';
      var path = previous || this.create(pen ? 'path' : 'polygon', [], doc, view);
      if (path.points.length >= P.MAX_POINTS || path.points.some(anchor => P.distance(anchor, point) === 0)) return;
      this.path = {...path, points: path.points.concat([point])};
      if (pen) {
        this.path.closed = false;
        this.path.tangents = (path.tangents || []).concat(P.corner());
        this.begin(event, {doc, view, start: point, previous, mode: 'pen'});
      }
      this.cursor = null;
      this.refresh();
      this.options.overlay();
      return;
    }
    var layer, shape, handle;
    if (this.tool === 'select' || this.tool === 'nodes') {
      ({layer, handle} = this.hit(doc, point));
      var selected = this.selected(doc);
      if (!layer) {
        this.anchor = null;
        if (!event.shiftKey && this.selectedObjects(doc).length) this.options.select(null);
        return;
      }
      if (event.shiftKey && !handle) {
        this.anchor = null;
        this.options.select(layer.id, true);
        return;
      }
      shape = layer.vector;
      this.anchor = this.tool === 'nodes' && handle && P.isPath(shape) ? {layerId: layer.id, index: handle.index} : null;
      if (layer !== selected || this.options.selection(doc).size > 1) this.options.select(layer.id);
      else { this.refreshPathActions(layer); this.options.overlay(); }
      this.options.cursor(handle ? 'handle' : 'shape');
    } else shape = this.create(this.tool, [point, point], doc, view);
    this.begin(event, {doc, view, start: point, layer, shape, handle, mode: handle?.mode || 'shape'});
  };

  Controls.prototype.tangent = function (delta, gesture, shift) {
    var limit = 2 * Math.max(gesture.doc.w, gesture.doc.h);
    if (shift) {
      var step = Math.PI / 12, angle = Math.round(Math.atan2(delta[1], delta[0]) / step) * step;
      delta = P.scale([Math.cos(angle), Math.sin(angle)], P.length(delta));
    }
    return P.rounded(delta.map(value => P.clamp(value, -limit, limit)));
  };

  Controls.prototype.move = function (event, preview = true) {
    var gesture = this.gesture;
    if (!gesture) {
      var doc = this.options.read(), point = this.position(event, this.options.view(doc));
      if (this.path) {
        this.cursor = point;
        this.options.cursor(this.nearStart(point) ? 'close' : '');
        this.options.overlay();
      } else if (this.tool === 'select' || this.tool === 'nodes') {
        var hit = this.hit(doc, point);
        this.options.cursor(hit.handle ? 'handle' : hit.layer ? 'shape' : '');
      }
      return;
    }
    if (event.pointerId !== gesture.pointer) return;
    var free = gesture.mode === 'pen' || gesture.mode === 'tangent';
    var view = gesture.view, point = this.position(event, view, free), delta = P.subtract(point, gesture.start);
    var moved = P.length(delta) * this.options.zoom() >= 2;
    var shape = gesture.shape, handle = gesture.handle, next;
    if (gesture.mode === 'pen') {
      var vector = moved ? this.tangent(delta, gesture, event.shiftKey) : [0, 0];
      this.path = P.withTangent(this.path, this.path.points.length - 1,
        {in: P.scale(vector, -1), out: vector, smooth: moved});
    } else if (!moved) next = shape;
    else if (!gesture.layer) {
      if (P.boxShape(shape) && event.shiftKey) {
        var size = Math.min(Math.abs(delta[0]), Math.abs(delta[1]));
        point = P.rounded(P.add(gesture.start, delta.map(value => Math.sign(value) * size)));
      }
      next = {...shape, points: [gesture.start, point]};
    } else if (handle) {
      var area = shape.clip || documentRect(gesture.doc), destination = P.add(handle.position, delta);
      if (handle.mode === 'tangent') {
        var offset = this.tangent(P.subtract(destination, shape.points[handle.index]), gesture, event.shiftKey);
        next = P.moveHandle(shape, handle.index, handle.slot, offset, event.altKey);
      } else {
        destination = P.clampPoint(destination, area);
        if (handle.mode === 'resize') next = P.resize(shape, handle.index, destination, event.shiftKey);
        else {
          var points = shape.points.slice();
          points[handle.index] = destination;
          next = {...shape, points};
        }
      }
    } else next = P.translate(shape, ...delta, shape.clip || documentRect(gesture.doc));
    gesture.draft = next;
    if (preview && !this.frame) this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      var draft = gesture.draft;
      if (gesture.layer && (gesture.previewed || draft !== gesture.shape)) {
        var usable = draft !== gesture.shape && P.valid(draft, gesture.doc.w, gesture.doc.h);
        this.options.preview(gesture.doc, usable ? gesture.layer : null, draft);
        gesture.previewed = usable;
      }
      this.options.overlay();
    });
  };

  Controls.prototype.endGesture = function () {
    var gesture = this.gesture;
    this.gesture = null;
    if (this.frame) { cancelAnimationFrame(this.frame); this.frame = 0; }
    if (gesture && this.options.canvas.hasPointerCapture(gesture.pointer))
      this.options.canvas.releasePointerCapture(gesture.pointer);
    return gesture;
  };

  Controls.prototype.release = function (event) {
    if (!this.gesture || this.gesture.pointer !== event.pointerId) return;
    this.move(event, false);
    var {draft, shape, doc, layer, mode, previewed} = this.endGesture();
    if (mode === 'pen') { this.options.overlay(); return; }
    if (P.valid(draft, doc.w, doc.h) && !P.sameGeometry(draft, shape)) {
      if (layer) this.options.update(doc, layer, draft);
      else this.add(doc, draft);
    } else {
      if (previewed) this.options.preview(doc);
      this.options.overlay();
    }
  };

  Controls.prototype.add = function (doc, shape) {
    if (this.options.add(doc, P.names[shape.kind], shape)) this.useTool(P.isPath(shape) ? 'nodes' : 'select');
    else this.options.overlay();
  };

  Controls.prototype.finishPath = function (closed) {
    var shape = this.path;
    if (!shape || !P.hasGeometry(shape)) return;
    this.cancel();
    if (P.isPath(shape)) {
      var stroke = closed ? shape.stroke : shape.stroke || shape.fill || this.colors.stroke;
      shape = {...shape, closed, stroke};
    }
    this.add(this.options.read(), shape);
  };

  Controls.prototype.cancel = function () {
    var gesture = this.endGesture(), pending = !!(gesture || this.path);
    this.path = this.cursor = null;
    if (pending) {
      if (gesture?.previewed) this.options.preview(gesture.doc);
      this.options.cursor('');
      this.refresh();
      this.options.overlay();
    }
    return pending;
  };

  Controls.prototype.cancelPointer = function (event) {
    if (this.gesture?.pointer !== event.pointerId) return;
    if (this.gesture.mode !== 'pen') { this.cancel(); return; }
    var gesture = this.endGesture();
    this.path = gesture.previous;
    this.refresh();
    this.options.overlay();
  };

  Controls.prototype.leave = function () {
    this.options.cursor('');
    if (this.path) { this.cursor = null; this.options.overlay(); }
  };

  Controls.prototype.keydown = function (event) {
    var doc = this.options.read(), layer = this.selected(doc), key = event.key;
    if (event.altKey) return false;
    if (event.ctrlKey || event.metaKey) {
      if (key.toLowerCase() !== 'd' || !layer) return false;
      if (!event.repeat) this.options.action('duplicate', layer);
    } else if (key === 'Escape') {
      if (!this.cancel()) {
        if (!this.selectedObjects(doc).length) return false;
        this.anchor = null;
        this.options.select(null);
      }
    } else if (key === 'Enter' && this.path && event.target === this.options.canvas) {
      this.finishPath(this.tool === 'polygon' || event.shiftKey);
    } else if ((key === 'Delete' || key === 'Backspace') && (this.path || layer)) {
      if (!event.repeat) {
        if (this.path) {
          this.endGesture();
          var path = this.path, points = path.points.slice(0, -1);
          if (!points.length) this.cancel();
          else {
            this.path = {...path, points, ...(P.isPath(path) && {tangents: path.tangents.slice(0, -1)})};
            this.refresh();
            this.options.overlay();
          }
        } else if (this.anchorIndex(layer) >= 0) this.action('remove-anchor');
        else this.options.action('delete', layer);
      }
    } else if (layer && event.target === this.options.canvas && key.startsWith('Arrow')) {
      var shift = event.shiftKey ? 5 : 1, shape = layer.vector, index = this.anchorIndex(layer);
      var dx = key === 'ArrowRight' ? shift : key === 'ArrowLeft' ? -shift : 0;
      var dy = key === 'ArrowDown' ? shift : key === 'ArrowUp' ? -shift : 0;
      var area = shape.clip || documentRect(doc), next;
      if (index < 0) next = P.translate(shape, dx, dy, area);
      else {
        var points = shape.points.slice();
        points[index] = P.clampPoint(P.add(points[index], [dx, dy]), area);
        next = {...shape, points};
      }
      if (!P.sameGeometry(shape, next)) this.options.update(doc, layer, next);
    } else return false;
    event.preventDefault();
    return true;
  };

  function guideStroke(context, path, zoom) {
    context.lineWidth = 3 / zoom;
    context.strokeStyle = '#182418';
    context.stroke(path);
    context.lineWidth = 1 / zoom;
    context.strokeStyle = '#d7faa0';
    context.stroke(path);
  }

  function drawHandles(context, shape, points, active, zoom) {
    if (active >= 0 && P.isPath(shape)) {
      var anchor = shape.points[active], tangent = shape.tangents[active], guide = new Path2D();
      var handles = [tangent.in, tangent.out].filter(vector => P.length(vector) > 0).map(vector => P.add(anchor, vector));
      handles.forEach(position => { guide.moveTo(...anchor); guide.lineTo(...position); });
      guideStroke(context, guide, zoom);
      handles.forEach(position => {
        var dot = new Path2D();
        dot.arc(...position, 3.5 / zoom, 0, Math.PI * 2);
        context.fillStyle = '#fafcef';
        context.fill(dot);
        context.strokeStyle = '#182418';
        context.stroke(dot);
      });
    }
    var size = 6 / zoom;
    points.forEach(([x, y], index) => {
      context.fillStyle = index === active ? '#fafcef' : '#d7faa0';
      context.fillRect(x - size / 2, y - size / 2, size, size);
      context.strokeStyle = '#182418';
      context.strokeRect(x - size / 2, y - size / 2, size, size);
    });
  }

  Controls.prototype.draftShape = function () {
    var gesture = this.gesture;
    if (gesture?.draft && !gesture.layer && P.hasGeometry(gesture.draft)) return gesture.draft;
    var path = this.path;
    if (!path || !P.hasGeometry(path)) return null;
    if (!P.isPath(path)) return path;
    var closed = !!this.cursor && this.nearStart(this.cursor);
    if (this.draftPath !== path || this.draftClosed !== closed) {
      this.draftPath = path;
      this.draftClosed = closed;
      this.draftPaint = {...path, closed, stroke: path.stroke || (!closed ? path.fill || this.colors.stroke : null)};
    }
    return this.draftPaint;
  };

  Controls.prototype.draw = function (context, view, zoom) {
    var selected = this.selected(), gesture = this.gesture, shape = gesture?.draft || this.path || selected?.vector;
    var multiple = !shape && ['select', 'nodes'].includes(this.tool) ? this.selectedObjects(this.options.read()) : [];
    if (!shape && multiple.length < 2) return;
    context.save();
    context.scale(zoom, zoom);
    context.translate(-view.x, -view.y);
    if (!shape) {
      multiple.filter(layer => layer.visible && layer.opacity).forEach(layer => guideStroke(context, P.pathFor(layer.vector), zoom));
      context.restore();
      return;
    }

    var path = this.path, closing = path && this.cursor && this.nearStart(this.cursor);
    var outline = P.pathFor(closing && P.isPath(shape) ? {...shape, closed: true} : shape, !path || !!closing);
    if (path && this.cursor && !closing) {
      if (P.isPath(shape)) {
        var last = shape.points.length - 1, control = P.add(shape.points[last], shape.tangents[last].out);
        outline.bezierCurveTo(...control, ...this.cursor, ...this.cursor);
      } else outline.lineTo(...this.cursor);
    }
    guideStroke(context, outline, zoom);

    var direct = this.tool === 'nodes' && P.isPath(shape), box = direct ? null : boxHandles(shape);
    if (box && (P.isPath(shape) || shape.kind === 'ellipse')) {
      var frame = P.bounds(shape.points);
      context.setLineDash([3 / zoom, 3 / zoom]);
      context.strokeRect(frame.x, frame.y, frame.w, frame.h);
      context.setLineDash([]);
    }
    var active = this.anchorIndex(selected);
    if (P.isPath(shape) && path) active = shape.points.length - 1;
    drawHandles(context, shape, box || shape.points, active, zoom);
    context.restore();
  };

  window.BenchVectors = {valid: P.valid, paint: P.paint, transform: P.transform, Controls};
})();
