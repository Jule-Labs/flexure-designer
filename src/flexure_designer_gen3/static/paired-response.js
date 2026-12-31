// The internal load case is independent of the editor's grounded drive and sliders.
(() => {
  const panel = document.createElement("dialog");
  panel.id = "paired-response";
  panel.setAttribute("aria-labelledby", "paired-title");
  panel.innerHTML = `
    <div class="pair-heading">
      <h2 id="paired-title">Paired actuator</h2>
      <button type="button" aria-label="Close paired actuator">×</button>
    </div>
    <p id="pair-ports"></p>
    <p>Positive opens the gap. Negative closes it. Force is the load at each end.</p>
    <form>
      <label>Drive
        <select name="mode">
          <option value="stroke_mm">Loaded stroke (mm)</option>
          <option value="force_n">Force (N)</option>
        </select>
      </label>
      <label>Signed value<input name="command" type="number" step="any" value="0.1" required></label>
      <button>Calculate</button>
    </form>
    <div role="status"></div>
    <div class="pair-results" hidden>
      <table><thead><tr><th>Input</th><th>Force (N)</th><th>Travel (mm)</th></tr></thead>
        <tbody></tbody></table>
      <dl></dl>
    </div>
    <p>Linear in-plane estimate only. The canvas and validation still use the single-input model.</p>`;
  document.body.append(panel);
  const form = panel.querySelector("form");
  const results = panel.querySelector(".pair-results");
  const status = panel.querySelector("[role=status]");
  const format = value => String(Number(value.toPrecision(6)));
  let pending;
  function reset() {
    pending?.abort();
    pending = null;
    status.textContent = "";
    results.hidden = true;
    form.querySelector("button").disabled = false;
  }
  function display(report) {
    const body = panel.querySelector("tbody");
    body.replaceChildren();
    for (const port of report.inputs) {
      const row = body.insertRow();
      for (const value of [port.id, format(port.force_n), format(port.travel_mm)]) {
        row.insertCell().textContent = value;
      }
    }
    const list = panel.querySelector("dl");
    list.replaceChildren();
    const axis = report.drive_axis.toUpperCase();
    for (const [label, value] of [
      ["Initial gap · " + axis, format(report.initial_gap_mm) + " mm"],
      ["Gap change · " + axis, format(report.relative_stroke_mm) + " mm"],
      ["Output " + report.output_id + " · " + report.output_axis.toUpperCase(), format(report.output_mm) + " mm"],
      ["Output / gap change", format(report.signed_displacement_gain) + "×"],
    ]) {
      const term = document.createElement("dt");
      const data = document.createElement("dd");
      term.textContent = label;
      data.textContent = value;
      list.append(term, data);
    }
    results.hidden = false;
  }
  form.oninput = reset;
  form.elements.mode.onchange = () => {
    form.elements.command.value = "";
    form.elements.command.focus();
  };
  form.onsubmit = async event => {
    event.preventDefault();
    reset();
    const request = pending = new AbortController();
    const command = form.elements.command.valueAsNumber;
    form.querySelector("button").disabled = true;
    status.textContent = "Solving…";
    try {
      const response = await fetch("/api/builder/paired-response", {
        method: "POST", headers: {"Content-Type": "application/json"},
        signal: request.signal,
        body: JSON.stringify({composition: state.composition, [form.elements.mode.value]: command})
      });
      const report = await response.json();
      if (request !== pending) return;
      if (!response.ok) throw Error(report.detail || "Unable to calculate paired motion.");
      display(report);
      status.textContent = "Calculated with equal and opposite loads.";
    } catch (error) {
      if (request === pending) status.textContent = error.message;
    } finally {
      if (request === pending) form.querySelector("button").disabled = false;
    }
  };
  panel.querySelector(".pair-heading button").onclick = () => panel.close();
  panel.onclose = reset;
  document.getElementById("paired-open").onclick = () => {
    reset();
    const inputs = state.composition.anchors.filter(a => a.role === "input");
    panel.querySelector("#pair-ports").textContent = "Between " + inputs.map(a => a.id).join(" and ");
    panel.showModal();
    form.elements.command.select();
  };
})();
