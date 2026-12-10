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
    // Trace faint shapes as well as the usual antialiased edge of opaque artwork.
    var threshold = Math.min(16.5, peak / 2);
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
    var output = rings.map(points => simplify(points, .65));
    if (output.reduce((count, points) => count + points.length - 1, 0) > 384)
      output = rings.map(points => simplify(points, 1.5));
    return output.filter(points => points.length >= 4);
  }

  window.BenchReliefContours = contours;
})();
