"use strict";

const indexerMeasure = (() => {
  const header = "travel_mm,force_n";
  const maxBytes = 2_000_000;
  const decimal = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
  const sizeError = "Choose a CSV of 2 MB or smaller.";

  function parse(csv) {
    if (csv.length > maxBytes || new TextEncoder().encode(csv).length > maxBytes) {
      throw new Error(sizeError);
    }
    const lines = csv.split(/\r\n|\n|\r/);
    if (lines[0].replace(/^\uFEFF/, "") !== header) {
      throw new Error("The header must be " + header + ".");
    }
    while (lines.length > 1 && lines.at(-1) === "") lines.pop();
    const points = [];
    for (let i = 1; i < lines.length; i++) {
      const fields = lines[i].split(",").map(field => field.trim());
      const values = fields.map(Number);
      if (fields.length !== 2 || !fields.every(field => decimal.test(field)) ||
          !values.every(Number.isFinite)) {
        throw new Error(`Line ${i + 1} needs a finite travel and force.`);
      }
      if (points.length && values[0] <= points.at(-1)[0]) {
        throw new Error(`Travel must increase at every sample. Check line ${i + 1} for a repeat or reversal.`);
      }
      points.push(values);
    }
    if (points.length < 2 || points[0][0] >= 0 || points.at(-1)[0] <= 0) {
      throw new Error("Record one sweep from negative to positive travel across zero.");
    }
    return points;
  }

  const validPoint = point => Array.isArray(point) && Number.isFinite(point[0]) &&
    Number.isFinite(point[1]);
  function increasing(curve) {
    return Array.isArray(curve) && curve.length >= 2 &&
      curve.every((point, index) => validPoint(point) && (!index || point[0] > curve[index - 1][0]));
  }

  function modelTrace(report) {
    const plate = report?.plate;
    if (plate?.resolved === true && Array.isArray(plate.levels) && plate.levels.length >= 2) {
      const curve = plate.levels.at(-1)?.curve;
      if (Array.isArray(curve) && curve.every(validPoint) && curve[0]?.[0] === 0) {
        // The solver restarts from zero for the negative branch. Keep each
        // branch's zero sample so each half interpolates its own observations.
        const restart = curve.findIndex(([travel], index) => index > 0 && travel === 0);
        if (restart > 0) {
          const right = curve.slice(0, restart);
          const left = curve.slice(restart).reverse();
          if (increasing(left) && increasing(right)) return {source: "plate", left, right};
        }
      }
    }
    if (report?.resolved !== false && increasing(report?.curve)) {
      return {source: "beam", left: report.curve, right: report.curve};
    }
    return null;
  }

  function interpolate(curve, travel) {
    if (travel < curve[0][0] || travel > curve.at(-1)[0]) return null;
    let low = 0, high = curve.length - 1;
    while (high - low > 1) {
      const mid = Math.floor((low + high) / 2);
      if (curve[mid][0] <= travel) low = mid;
      else high = mid;
    }
    const [x0, force0] = curve[low];
    const [x1, force1] = curve[high];
    const fraction = (travel - x0) / (x1 - x0);
    return force0 * (1 - fraction) + force1 * fraction;
  }

  function compare(points, report) {
    const trace = modelTrace(report);
    const result = {
      source: trace?.source ?? null,
      total: points.length,
      matched: 0,
      excluded: points.length,
      modelRangeMm: trace ? [trace.left[0][0], trace.right.at(-1)[0]] : null,
      measuredRangeMm: points.length ? [points[0][0], points.at(-1)[0]] : null,
      matchedRangeMm: null,
      maxErrorN: null,
      rmsErrorN: null,
      worstTravelMm: null,
    };
    if (!trace) return result;
    let scaledSquares = 0;
    for (const [travel, force] of points) {
      const predicted = interpolate(travel < 0 ? trace.left : trace.right, travel);
      if (predicted === null) continue;
      const error = Math.abs(force - predicted);
      if (!result.matchedRangeMm) result.matchedRangeMm = [travel, travel];
      result.matchedRangeMm[1] = travel;
      result.matched++;
      if (result.maxErrorN === null || error > result.maxErrorN) {
        // Accumulate squares relative to the largest error to keep very
        // large finite readings from overflowing the RMS calculation.
        scaledSquares = error > 0 ? scaledSquares * ((result.maxErrorN ?? 0) / error) ** 2 + 1 : 0;
        result.maxErrorN = error;
        result.worstTravelMm = travel;
      } else if (error > 0) {
        scaledSquares += error === result.maxErrorN ? 1 : (error / result.maxErrorN) ** 2;
      }
    }
    result.excluded -= result.matched;
    if (result.matched) result.rmsErrorN = result.maxErrorN * Math.sqrt(scaledSquares / result.matched);
    return result;
  }

  const format = value => Number.isFinite(value)
    ? Number(value.toPrecision(4)).toString().replace("-", "−") : "out of range";
  const span = range => range.map(format).join(" to ") + " mm";

  function describe(result) {
    if (!result.source) return "The overlay is visible. This design has no complete model trace to compare.";
    const source = result.source === "plate" ? "refined plate" : "beam";
    const ranges = `Measured span ${span(result.measuredRangeMm)}. ${source === "beam" ? "Beam" : "Plate"} span ${span(result.modelRangeMm)}.`;
    if (!result.matched) return `All ${result.total} samples are outside the ${source} model. ${ranges}`;
    const coverage = `Compared ${result.matched} of ${result.total} samples with the ${source} model.`;
    const removed = result.excluded ? ` ${result.excluded} outside the model span excluded.` : "";
    const error = `Maximum absolute force error ${format(result.maxErrorN)} N at ${format(result.worstTravelMm)} mm. RMS force error ${format(result.rmsErrorN)} N.`;
    return `${coverage}${removed} ${ranges} ${error}`;
  }

  function mount(container, report, onPoints) {
    const details = document.createElement("details");
    details.className = "fd-card";
    details.innerHTML = `
      <summary>Compare a measured sweep</summary>
      <p class="fd-quiet">Mount the blank as modelled and zero the travel at its unloaded centre. Tare the force sensor before applying load. Drive the output slowly from negative to positive travel under position control, taking one reading per travel value. Downward travel and downward force applied to the output are positive.</p>
      <p class="fd-quiet">Use <code>travel_mm,force_n</code> as the header. The CSV stays in this tab. The comparison interpolates at measured travel values inside the model span. A snap may take a different path in the test.</p>
      <input type="file" accept=".csv,text/csv" hidden>
      <div class="fd-actions">
        <button type="button" class="fi-measure-choose">Choose CSV</button>
        <button type="button" class="fi-measure-template">Download CSV template</button>
        <button type="button" class="fi-measure-clear" disabled>Clear overlay</button>
      </div>
      <p class="fd-quiet" role="status"></p>`;
    const input = details.querySelector("input");
    const clear = details.querySelector(".fi-measure-clear");
    const status = details.querySelector("[role=status]");
    let selection = 0;
    container.replaceChildren(details);
    details.querySelector(".fi-measure-choose").addEventListener("click", () => input.click());
    details.querySelector(".fi-measure-template").addEventListener("click", () => {
      const link = document.createElement("a");
      link.href = "data:text/csv;charset=utf-8," + encodeURIComponent(header + "\n");
      link.download = "indexer-measurement.csv";
      link.click();
    });
    clear.addEventListener("click", () => {
      selection++;
      input.value = "";
      clear.disabled = true;
      status.textContent = "";
      onPoints([]);
    });
    input.addEventListener("change", async () => {
      const file = input.files[0];
      if (!file) return;
      input.value = "";
      const current = ++selection;
      const latest = () => selection === current && details.isConnected;
      onPoints([]);
      clear.disabled = false;
      status.textContent = "Reading the sweep…";
      try {
        if (file.size > maxBytes) throw new Error(sizeError);
        const csv = await file.text();
        if (!latest()) return;
        const points = parse(csv);
        const comparison = compare(points, report);
        status.textContent = describe(comparison);
        onPoints(points);
      } catch (error) {
        if (!latest()) return;
        clear.disabled = true;
        status.textContent = error.message || "Could not read the CSV.";
      }
    });
  }

  return {mount, parse, compare};
})();
