(function () {
  'use strict';

  function radius(size) { return (size + 3) / 2; }

  function stroke(target, original, bounds, color, size) {
    var samples = [], covered = new Map(), range = radius(size);
    var base = original.data, output = target.data;
    var limit = Math.ceil(range) - 1;
    for (var y = -limit; y <= limit; y++) {
      for (var x = -limit; x <= limit; x++) {
        var falloff = 1 - Math.hypot(x, y) / range;
        if (falloff <= 0) continue;
        var weight = falloff * falloff, alpha = weight * color[3] / 255;
        if (alpha < 0.5 / 255) continue;
        var rgb = color.slice(0, 3).map(function (channel) {
          return channel + (255 - channel) * weight * .75;
        });
        samples.push({x: x, y: y, alpha: alpha, rgb: rgb});
      }
    }

    return function stamp(centerX, centerY) {
      var changed = false;
      for (var sample of samples) {
        var x = centerX + sample.x, y = centerY + sample.y;
        if (x < bounds.x || y < bounds.y || x >= bounds.x + bounds.w || y >= bounds.y + bounds.h) continue;
        var i = (y * target.width + x) * 4, alpha = sample.alpha;
        // Apply the strongest dab to the original pixels once per stroke.
        if ((covered.get(i) || 0) >= alpha) continue;
        covered.set(i, alpha);
        var baseAlpha = base[i + 3] / 255, retained = baseAlpha * (1 - alpha);
        var total = alpha + retained;
        for (var channel = 0; channel < 3; channel++) {
          var glow = sample.rgb[channel], value = base[i + channel];
          // Screen opaque pixels and paint the selected hue into transparency.
          var lit = glow + baseAlpha * value * (1 - glow / 255);
          output[i + channel] = (alpha * lit + retained * value) / total;
        }
        output[i + 3] = 255 * total;
        changed = true;
      }
      return changed;
    };
  }

  window.GlowBrush = {radius: radius, stroke: stroke};
})();
