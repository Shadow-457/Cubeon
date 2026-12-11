(function () {
  'use strict';

  function simplify(points, tolerance) {
    var keep = new Set([0, points.length - 1]), work = [[0, points.length - 1]];
    while (work.length) {
      var [start, end] = work.pop(), a = points[start], b = points[end];
      var dx = b[0] - a[0], dy = b[1] - a[1], length = dx * dx + dy * dy;
      var farthest = tolerance * tolerance, index = -1;
      for (var i = start + 1; i < end; i++) {
        var x = points[i][0] - a[0], y = points[i][1] - a[1];
        var along = length ? Math.max(0, Math.min(1, (x * dx + y * dy) / length)) : 0;
        var distance = (x - along * dx) ** 2 + (y - along * dy) ** 2;
        if (distance > farthest) { index = i; farthest = distance; }
      }
      if (index >= 0) { keep.add(index); work.push([start, index], [index, end]); }
    }
    return points.filter((_, i) => keep.has(i));
  }

  // Marching squares gives the extruded walls subpixel positions along curved art.
  function contours(image) {
    var {data, width, height} = image, nodes = new Map(), peak = 0;
    for (var i = 3; i < data.length; i += 4) peak = Math.max(peak, data[i]);
    if (!peak) return [];
    // Follow the body of the art instead of extruding its antialiased fringe.
    var threshold = peak / 2;
    function alpha(x, y) {
      return x >= 0 && y >= 0 && x < width && y < height ? data[(y * width + x) * 4 + 3] : 0;
    }
    function crossing(x, y, dx, dy, before, after) {
      if ((before > threshold) === (after > threshold)) return null;
      var ratio = (threshold - before) / (after - before);
      return [Math.max(0, Math.min(width, x + .5 + dx * ratio)),
        Math.max(0, Math.min(height, y + .5 + dy * ratio))];
    }
    function node(point) {
      var key = point.join(',');
      if (!nodes.has(key)) nodes.set(key, {point, links: []});
      return nodes.get(key);
    }
    function connect(a, b) {
      var left = node(a), right = node(b);
      if (left === right) return;
      left.links.push(right);
      right.links.push(left);
    }

    for (var y = -1; y < height; y++) for (var x = -1; x < width; x++) {
      var a = alpha(x, y), b = alpha(x + 1, y), c = alpha(x + 1, y + 1), d = alpha(x, y + 1);
      if ((a > threshold) === (b > threshold) && (a > threshold) === (c > threshold) &&
          (a > threshold) === (d > threshold)) continue;
      var edges = [crossing(x, y, 1, 0, a, b), crossing(x + 1, y, 0, 1, b, c),
        crossing(x, y + 1, 1, 0, d, c), crossing(x, y, 0, 1, a, d)].filter(Boolean);
      if (edges.length === 2) connect(edges[0], edges[1]);
      else if (a > threshold) { connect(edges[0], edges[3]); connect(edges[1], edges[2]); }
      else { connect(edges[0], edges[1]); connect(edges[2], edges[3]); }
    }

    var seen = new Set(), rings = [];
    nodes.forEach(start => {
      if (seen.has(start)) return;
      var points = [start.point], previous = start, current = start.links[0];
      seen.add(start);
      while (current && !seen.has(current)) {
        points.push(current.point); seen.add(current);
        var next = current.links.find(link => link !== previous);
        previous = current; current = next;
      }
      if (current === start && points.length >= 4) rings.push(points.concat([start.point]));
    });
    function reduceRing(points, tolerance) {
      var simplified = simplify(points, tolerance);
      return simplified.length >= 4 ? simplified : points;
    }
    var output = rings.map(points => reduceRing(points, .65));
    if (output.reduce((count, points) => count + points.length - 1, 0) > 384)
      output = rings.map(points => reduceRing(points, 1.5));
    return output;
  }

  function contains(points, x, y) {
    var inside = false;
    for (var i = 1; i < points.length; i++) {
      var [ax, ay] = points[i - 1], [bx, by] = points[i];
      if ((ay > y) !== (by > y) && x < ax + (bx - ax) * (y - ay) / (by - ay)) inside = !inside;
    }
    return inside;
  }

  function edgeColor(image, a, b, opacity) {
    var x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2;
    var length = Math.hypot(b[0] - a[0], b[1] - a[1]);
    // The interior is to the left of the oriented edge.
    x -= (b[1] - a[1]) / length;
    y += (b[0] - a[0]) / length;
    var strongest = 0, best = -1;
    for (var dy = -1; dy <= 1; dy++) for (var dx = -1; dx <= 1; dx++) {
      var px = Math.floor(x) + dx, py = Math.floor(y) + dy;
      if (px < 0 || py < 0 || px >= image.width || py >= image.height) continue;
      var p = (py * image.width + px) * 4;
      if (image.data[p + 3] > strongest) { strongest = image.data[p + 3]; best = p; }
    }
    return best < 0 ? null : [image.data[best], image.data[best + 1], image.data[best + 2], Math.round(opacity * 255)];
  }

  function trace(image, view, opacity) {
    var scale = Math.min(1, 128 / Math.max(view.w, view.h));
    var sample = new ImageData(Math.max(1, Math.round(view.w * scale)), Math.max(1, Math.round(view.h * scale)));
    for (var y = 0; y < sample.height; y++) for (var x = 0; x < sample.width; x++) {
      var u = view.x + Math.floor((x + .5) * view.w / sample.width);
      var v = view.y + Math.floor((y + .5) * view.h / sample.height);
      var index = (v * image.width + u) * 4;
      sample.data.set(image.data.subarray(index, index + 4), (y * sample.width + x) * 4);
    }
    var rings = contours(sample), walls = [];
    rings.forEach(function (ring) {
      var nested = rings.reduce((count, other) => count + (other !== ring && contains(other, ...ring[0])), 0);
      var area = 0;
      for (var i = 1; i < ring.length; i++) area += ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1];
      var reverse = (area > 0) === (nested % 2 === 1);
      for (var i = 1; i < ring.length; i++) {
        var a = ring[reverse ? i : i - 1], b = ring[reverse ? i - 1 : i];
        var color = edgeColor(sample, a, b, opacity);
        if (color?.[3]) walls.push({a, b, color});
      }
    });
    return {rings, walls, width: sample.width, height: sample.height};
  }

  window.BenchReliefContours = {trace: trace};
})();
