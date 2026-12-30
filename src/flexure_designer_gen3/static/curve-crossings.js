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
  const valid = p => Number.isFinite(p?.input_mm) && Number.isFinite(p.force_n);
  const exact = new Set(), inputs = new Set();
  for (const points of [currentPoints, pinnedPoints]) {
    for (let i = 0; i < points.length; i++) {
      const p = points[i];
      if (!valid(p)) continue;
      const v = p.input_mm, prev = points[i - 1], next = points[i + 1];
      inputs.add(v);
      // A tiny shift at a path end, reversal or hold can lose a crossing.
      if (!valid(prev) || !valid(next) ||
          Math.sign(v - prev.input_mm) !== Math.sign(next.input_mm - v) ||
          v === prev.input_mm) exact.add(v);
    }
  }
  if (!inputs.size) return null;
  const sorted = [...inputs].sort((a, b) => a - b);
  const tolerance = (sorted.at(-1) - sorted[0]) * 1e-9;
  // Build the same stops for both navigation directions. Prefer exact
  // boundaries over ordinary samples and retain distinct nearby boundaries.
  const stops = [];
  for (const v of sorted) {
    const last = stops.at(-1);
    if (last !== undefined && v - last <= tolerance) {
      if (!exact.has(v)) continue;
      if (!exact.has(last)) stops.pop();
    }
    stops.push(v);
  }
  if (direction === -1) stops.reverse();
  return stops.find(v => direction * (v - x) > 0) ?? null;
}
