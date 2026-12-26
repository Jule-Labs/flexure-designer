function curveCrossings(points, x) {
  const result = [];
  if (!Array.isArray(points) || !Number.isFinite(x)) return result;
  const valid = p => p && Number.isFinite(p.input_mm) && Number.isFinite(p.force_n);
  const direction = delta => delta > 0 ? "input increasing" : "input decreasing";
  function atSample(i) {
    // Use only adjacent valid steps. A missing neighbor ends this part of the trace.
    const before = valid(points[i - 1]) ? x - points[i - 1].input_mm : null;
    const after = valid(points[i + 1]) ? points[i + 1].input_mm - x : null;
    if (before === null && after === null) return "isolated sample";
    if (before === 0 || after === 0) return "repeated input";
    if (before !== null && after !== null && Math.sign(before) !== Math.sign(after)) {
      return before > 0 ? "input maximum" : "input minimum";
    }
    return direction(before ?? after);
  }
  for (let i = 0; i < points.length; i++) {
    const p = points[i];
    if (!valid(p)) continue;
    if (p.input_mm === x) {
      result.push({ force_n: p.force_n, output_mm: Number.isFinite(p.output_mm) ? p.output_mm : null,
        input_motion: atSample(i) });
    }
    if (i + 1 >= points.length) continue;
    const q = points[i + 1];
    if (!valid(q) || p.input_mm === q.input_mm) continue;
    const t = (x - p.input_mm) / (q.input_mm - p.input_mm);
    if (!(t > 0 && t < 1)) continue;
    const output = Number.isFinite(p.output_mm) && Number.isFinite(q.output_mm)
      ? p.output_mm + t * (q.output_mm - p.output_mm) : null;
    result.push({ force_n: p.force_n + t * (q.force_n - p.force_n), output_mm: output,
      input_motion: direction(q.input_mm - p.input_mm) });
  }
  return result;
}

// Navigate in displacement order without reordering either acquisition path.
function curveStep(currentPoints, pinnedPoints, x, direction) {
  if (!Number.isFinite(x) || (direction !== 1 && direction !== -1)) return null;
  let next = null;
  for (const points of [currentPoints, pinnedPoints]) {
    for (const p of points) {
      if (!Number.isFinite(p?.input_mm) || !Number.isFinite(p.force_n)) continue;
      const v = p.input_mm;
      if (direction * (v - x) > 0 && (next === null || direction * (v - next) < 0)) next = v;
    }
  }
  return next;
}
