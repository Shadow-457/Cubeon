(function () {
  'use strict';

  var names = {rect: 'Rectangle', ellipse: 'Ellipse', line: 'Line', polygon: 'Polygon', path: 'Path'};
  var MAX_POINTS = 256;
  var clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  var round = value => Math.round(value * 1000) / 1000;
  var add = (a, b) => [a[0] + b[0], a[1] + b[1]];
  var subtract = (a, b) => [a[0] - b[0], a[1] - b[1]];
  var scale = (point, x, y = x) => [point[0] * x, point[1] * y];
  var length = point => Math.hypot(...point);
  var distance = (a, b) => length(subtract(a, b));
  var lerp = (a, b, t) => add(a, scale(subtract(b, a), t));
  var rounded = point => point.map(round);
  var corner = () => ({in: [0, 0], out: [0, 0], smooth: false});
  var isPath = shape => shape.kind === 'path';
  var boxShape = shape => shape.kind === 'rect' || shape.kind === 'ellipse';
  var fillable = shape => shape.kind !== 'line' && (!isPath(shape) || shape.closed);

  function bounds(points) {
    var xs = points.map(point => point[0]), ys = points.map(point => point[1]);
    var x = Math.min(...xs), y = Math.min(...ys);
    return {x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y};
  }

  function corners(box) {
    return [[box.x, box.y], [box.x + box.w, box.y], [box.x + box.w, box.y + box.h], [box.x, box.y + box.h]];
  }

  function within(point, area) {
    return point[0] >= area.x && point[0] <= area.x + area.w &&
      point[1] >= area.y && point[1] <= area.y + area.h;
  }

  function clampPoint(point, area) {
    return rounded([clamp(point[0], area.x, area.x + area.w), clamp(point[1], area.y, area.y + area.h)]);
  }

  function hasGeometry(shape) {
    if (boxShape(shape)) { var box = bounds(shape.points); return box.w > 0 && box.h > 0; }
    return new Set(shape.points.map(point => point.join(','))).size >= (shape.kind === 'polygon' ? 3 : 2);
  }

  function sameGeometry(a, b) {
    if (boxShape(a)) return JSON.stringify(bounds(a.points)) === JSON.stringify(bounds(b.points));
    return JSON.stringify(a.points) === JSON.stringify(b.points) &&
      (!isPath(a) || JSON.stringify(a.tangents) === JSON.stringify(b.tangents));
  }

  function pair(point) {
    return Array.isArray(point) && point.length === 2 && Number.isFinite(point[0]) && Number.isFinite(point[1]);
  }

  function valid(shape, width, height) {
    if (!shape || typeof shape.kind !== 'string' || !Object.hasOwn(names, shape.kind) || !Array.isArray(shape.points) ||
        !Number.isFinite(shape.strokeWidth) || shape.strokeWidth < .25 || shape.strokeWidth > 32) return false;
    var clip = shape.clip;
    if (clip !== null && (!clip || ![clip.x, clip.y, clip.w, clip.h].every(Number.isInteger) ||
        clip.x < 0 || clip.y < 0 || clip.w < 1 || clip.h < 1 ||
        clip.x + clip.w > width || clip.y + clip.h > height)) return false;
    var count = shape.points.length, area = clip || {x: 0, y: 0, w: width, h: height};
    if (count < 2 || count > MAX_POINTS || shape.kind === 'polygon' && count < 3 ||
        boxShape(shape) && count !== 2 || shape.kind === 'line' && count !== 2 ||
        !Array.from(shape.points).every(point => pair(point) && within(point, area)) || !hasGeometry(shape) ||
        ![shape.fill, shape.stroke].every(paint => paint === null || typeof paint === 'string' && /^#[0-9a-f]{8}$/i.test(paint))) return false;
    if (!isPath(shape)) return true;
    var limit = 2 * Math.max(width, height);
    return typeof shape.closed === 'boolean' && Array.isArray(shape.tangents) && shape.tangents.length === count &&
      Array.from(shape.tangents).every(tangent => tangent && typeof tangent.smooth === 'boolean' &&
        [tangent.in, tangent.out].every(point => pair(point) && point.every(value => Math.abs(value) <= limit)));
  }

  function segment(shape, index) {
    var next = (index + 1) % shape.points.length, a = shape.points[index], d = shape.points[next];
    var out = shape.tangents[index].out, incoming = shape.tangents[next].in;
    return {a, b: add(a, out), c: add(d, incoming), d, next, curved: length(out) > 0 || length(incoming) > 0};
  }

  function pathFor(shape, close = true) {
    var path = new Path2D();
    if (boxShape(shape)) {
      var box = bounds(shape.points);
      if (shape.kind === 'rect') path.rect(box.x, box.y, box.w, box.h);
      else path.ellipse(box.x + box.w / 2, box.y + box.h / 2, box.w / 2, box.h / 2, 0, 0, 2 * Math.PI);
    } else {
      path.moveTo(...shape.points[0]);
      if (isPath(shape)) {
        var closed = close && shape.closed, count = shape.points.length;
        for (var i = 0; i < (closed ? count : count - 1); i++) {
          var edge = segment(shape, i);
          if (edge.curved) path.bezierCurveTo(...edge.b, ...edge.c, ...edge.d);
          else path.lineTo(...edge.d);
        }
        if (closed) path.closePath();
      } else {
        shape.points.slice(1).forEach(point => path.lineTo(...point));
        if (close && shape.kind === 'polygon' && shape.points.length >= 3) path.closePath();
      }
    }
    return path;
  }

  function paint(context, shape) {
    var path = pathFor(shape);
    context.save();
    if (shape.clip) {
      var clip = new Path2D(), area = shape.clip;
      clip.rect(area.x, area.y, area.w, area.h);
      context.clip(clip);
    }
    if (shape.fill && fillable(shape)) {
      context.fillStyle = shape.fill;
      context.fill(path);
    }
    if (shape.stroke) {
      context.strokeStyle = shape.stroke;
      context.lineWidth = shape.strokeWidth;
      context.lineJoin = context.lineCap = 'round';
      context.stroke(path);
    }
    context.restore();
  }

  function contains(context, shape, point, slop) {
    if (shape.clip && !within(point, shape.clip)) return false;
    var path = pathFor(shape);
    if (shape.fill && fillable(shape) && context.isPointInPath(path, ...point)) return true;
    context.save();
    context.lineWidth = (shape.stroke ? shape.strokeWidth : 0) + 2 * slop;
    context.lineJoin = context.lineCap = 'round';
    var hit = context.isPointInStroke(path, ...point);
    context.restore();
    return hit;
  }

  function visibleIn(shape, area) {
    var clip = shape.clip;
    if (clip && (clip.x + clip.w <= area.x || clip.x >= area.x + area.w ||
        clip.y + clip.h <= area.y || clip.y >= area.y + area.h)) return false;
    if (!clip && area.x === 0 && area.y === 0 && shape.points.every(point => within(point, area))) return true;
    var points = isPath(shape) ? shape.points.flatMap((point, index) =>
      [point, add(point, shape.tangents[index].in), add(point, shape.tangents[index].out)]) : shape.points;
    var box = bounds(points), pad = shape.stroke ? shape.strokeWidth / 2 : 0;
    return box.x + box.w + pad >= area.x && box.x - pad <= area.x + area.w &&
      box.y + box.h + pad >= area.y && box.y - pad <= area.y + area.h;
  }

  function translate(shape, dx, dy, area) {
    var box = bounds(shape.points);
    dx = clamp(dx, area.x - box.x, area.x + area.w - box.x - box.w);
    dy = clamp(dy, area.y - box.y, area.y + area.h - box.y - box.h);
    return {...shape, points: shape.points.map(point => rounded(add(point, [dx, dy])))};
  }

  function mapped(shape, mapPoint, mapVector) {
    var result = {...shape, points: shape.points.map(point => rounded(mapPoint(point)))};
    if (isPath(shape)) result.tangents = shape.tangents.map(tangent => ({
      in: rounded(mapVector(tangent.in)), out: rounded(mapVector(tangent.out)), smooth: tangent.smooth
    }));
    return result;
  }

  function transform(shape, kind, width, height) {
    if (kind === 'clear') return undefined;
    var move = ([x, y]) => kind === 'fh' ? [width - x, y] : kind === 'fv' ? [x, height - y] : [height - y, x];
    var direction = ([dx, dy]) => kind === 'fh' ? [-dx, dy] : kind === 'fv' ? [dx, -dy] : [-dy, dx];
    var clip = shape.clip;
    return {...mapped(shape, move, direction), clip: clip && bounds(corners(clip).map(move))};
  }

  function resize(shape, index, point, proportional) {
    var box = corners(bounds(shape.points)), fixed = box[(index + 2) % 4], start = box[index];
    var change = subtract(point, fixed), size = subtract(start, fixed);
    var sx = change[0] / size[0], sy = change[1] / size[1];
    if (proportional) {
      var factor = Math.min(Math.abs(sx), Math.abs(sy));
      sx = Math.sign(sx) * factor; sy = Math.sign(sy) * factor;
    }
    var stretch = vector => scale(vector, sx, sy);
    return mapped(shape, from => add(fixed, stretch(subtract(from, fixed))), stretch);
  }

  function asPath(shape) {
    if (isPath(shape)) return shape;
    var points, tangents;
    if (shape.kind === 'ellipse') {
      var box = bounds(shape.points), rx = box.w / 2, ry = box.h / 2, x = box.x + rx, y = box.y + ry;
      var kappa = 4 / 3 * Math.tan(Math.PI / 8);
      points = [[x + rx, y], [x, y + ry], [x - rx, y], [x, y - ry]];
      tangents = [[0, kappa * ry], [-kappa * rx, 0], [0, -kappa * ry], [kappa * rx, 0]].map(out =>
        ({in: scale(out, -1), out, smooth: true}));
    } else {
      points = shape.kind === 'rect' ? corners(bounds(shape.points)) : shape.points;
      tangents = points.map(corner);
    }
    return {...shape, kind: 'path', points, tangents, closed: shape.kind !== 'line'};
  }

  function withTangent(shape, index, tangent) {
    var tangents = shape.tangents.slice();
    tangents[index] = tangent;
    return {...shape, tangents};
  }

  function moveHandle(shape, index, slot, vector, breakLink) {
    var tangent = {...shape.tangents[index]}, other = slot === 'in' ? 'out' : 'in';
    tangent[slot] = rounded(vector);
    if (breakLink) tangent.smooth = false;
    if (tangent.smooth && length(vector)) tangent[other] = rounded(scale(vector, -length(tangent[other]) / length(vector)));
    return withTangent(shape, index, tangent);
  }

  function changeAnchor(shape, index, smooth) {
    if (!smooth) return withTangent(shape, index, corner());
    var count = shape.points.length, point = shape.points[index], tangent = shape.tangents[index];
    var prev = shape.closed || index > 0 ? shape.points[(index + count - 1) % count] : point;
    var next = shape.closed || index < count - 1 ? shape.points[(index + 1) % count] : point;
    var axis = length(tangent.out) ? tangent.out : length(tangent.in) ? scale(tangent.in, -1) : subtract(next, prev);
    if (!length(axis)) axis = subtract(next, point);
    if (!length(axis)) return shape;
    var unit = scale(axis, 1 / length(axis));
    var incoming = length(tangent.in) || (distance(prev, point) || distance(point, next)) / 3;
    var outgoing = length(tangent.out) || (distance(point, next) || distance(prev, point)) / 3;
    return withTangent(shape, index, {in: rounded(scale(unit, -incoming)), out: rounded(scale(unit, outgoing)), smooth: true});
  }

  function split(edge, t) {
    var ab = lerp(edge.a, edge.b, t), bc = lerp(edge.b, edge.c, t), cd = lerp(edge.c, edge.d, t);
    var abc = lerp(ab, bc, t), bcd = lerp(bc, cd, t), point = lerp(abc, bcd, t);
    return {ab, cd, abc, bcd, point};
  }

  function nearestSegment(shape, point, slop) {
    var best, bestDistance = slop, count = shape.points.length - (shape.closed ? 0 : 1);
    for (var index = 0; index < count; index++) {
      var edge = segment(shape, index);
      var measure = t => distance(point, edge.curved ? split(edge, t).point : lerp(edge.a, edge.d, t));
      var t, gap;
      if (edge.curved) {
        var size = 1 / 16, start = 0, closest = Infinity;
        for (var sample = 0; sample <= 16; sample++) {
          var value = measure(sample * size);
          if (value < closest) { closest = value; start = sample * size; }
        }
        var low = Math.max(0, start - size), high = Math.min(1, start + size);
        for (var step = 0; step < 10; step++) {
          var first = (2 * low + high) / 3, last = (low + 2 * high) / 3;
          if (measure(first) < measure(last)) high = last;
          else low = first;
        }
        t = (low + high) / 2;
      } else {
        var direction = subtract(edge.d, edge.a), offset = subtract(point, edge.a);
        var square = direction[0] ** 2 + direction[1] ** 2;
        if (!square) continue;
        t = clamp((direction[0] * offset[0] + direction[1] * offset[1]) / square, 0, 1);
      }
      gap = measure(t);
      if (t > .01 && t < .99 && gap < bestDistance) { best = {edge, index, t}; bestDistance = gap; }
    }
    return best;
  }

  function insertAnchor(shape, point, slop) {
    if (shape.points.length >= MAX_POINTS) return null;
    var match = nearestSegment(shape, point, slop);
    if (!match) return null;
    var {edge, index, t} = match, points = shape.points.slice(), tangents = shape.tangents.slice();
    if (edge.curved) {
      var parts = split(edge, t);
      points.splice(index + 1, 0, rounded(parts.point));
      tangents[index] = {...tangents[index], out: rounded(subtract(parts.ab, edge.a))};
      tangents[edge.next] = {...tangents[edge.next], in: rounded(subtract(parts.cd, edge.d))};
      tangents.splice(index + 1, 0, {in: rounded(subtract(parts.abc, parts.point)),
        out: rounded(subtract(parts.bcd, parts.point)), smooth: true});
    } else {
      points.splice(index + 1, 0, rounded(lerp(edge.a, edge.d, t)));
      tangents.splice(index + 1, 0, corner());
    }
    return {shape: {...shape, points, tangents}, index: index + 1};
  }

  window.BenchVectorPaths = {names, MAX_POINTS, clamp, rounded, add, subtract, scale, length, distance, corner,
    isPath, boxShape, fillable, bounds, corners, within, clampPoint, hasGeometry, sameGeometry, valid, pathFor,
    paint, contains, visibleIn, translate, transform, resize, asPath, withTangent, moveHandle, changeAnchor, insertAnchor};
})();
