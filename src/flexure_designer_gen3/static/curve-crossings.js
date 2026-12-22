function curveCrossings(points, x) {
  const result = [];
  if (!Array.isArray(points) || !Number.isFinite(x)) return result;
  const valid = p => p && Number.isFinite(p.input_mm) && Number.isFinite(p.force_n);
  const add = p => result.push({ force_n: p.force_n, output_mm: Number.isFinite(p.output_mm) ? p.output_mm : null });
  for (let i = 0; i < points.length; i++) {
    const p = points[i];
    if (!valid(p)) continue;
    if (p.input_mm === x) add(p);
    if (i + 1 >= points.length) continue;
    const q = points[i + 1];
    if (!valid(q) || p.input_mm === q.input_mm) continue;
    const t = (x - p.input_mm) / (q.input_mm - p.input_mm);
    if (!(t > 0 && t < 1)) continue;
    const output = Number.isFinite(p.output_mm) && Number.isFinite(q.output_mm)
      ? p.output_mm + t * (q.output_mm - p.output_mm) : null;
    result.push({ force_n: p.force_n + t * (q.force_n - p.force_n), output_mm: output });
  }
  return result;
}
