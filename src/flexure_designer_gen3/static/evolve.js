// A run owns its trial IDs. Pins retain the actual trial across branches.
(() => {
  const panel = document.createElement("dialog");
  panel.id = "evolve-workspace";
  panel.setAttribute("aria-labelledby", "ev-title");
  panel.innerHTML = `
    <div class="ev-line ev-heading">
      <h2 id="ev-title">Evolve</h2><strong>Experimental</strong>
      <span>Parallel guide · 1 mm travel · 3 mm 6061-T6 · Laser cut</span>
      <button id="ev-save-run" disabled>Save run</button>
      <button id="ev-replay">Replay run</button>
      <input id="ev-replay-file" type="file" accept=".json" hidden>
      <button id="ev-close" aria-label="Close Evolve">×</button>
    </div>
    <form class="ev-line">
      <label>Strategy <select id="ev-mode">
        <option value="protected">Protect both families</option>
        <option value="structural">Allow family changes</option>
        <option value="dimensions">Widths only</option>
      </select></label>
      <label>Generations <input type="number" id="ev-count" min="1" max="12" value="3" required></label>
      <label>Seed <input type="number" id="ev-seed" min="0" max="2147483647" value="17" required></label>
      <label><input type="checkbox" id="ev-lock"> Lock bA</label>
      <button class="primary" id="ev-run">Run from baseline</button>
      <button type="button" id="ev-stop" hidden>Stop</button>
    </form>
    <div class="ev-line ev-message"><span role="status"></span><button id="ev-back" hidden>Previous run</button></div>
    <div class="ev-main">
      <section>
        <div class="ev-line"><h3>Generations</h3><span>Leader force · survivors by family</span><button id="ev-save" disabled>Save generation</button></div>
        <div id="ev-history"></div>
        <div class="ev-line"><h3 id="ev-grid-title">Survivors</h3><select aria-label="Inspect any trial" id="ev-trials"></select>
          <span>Motion ×4</span><button id="ev-play"></button></div>
        <div id="ev-grid"></div>
      </section>
      <div class="ev-inspect">
        <div class="ev-line"><h3 id="ev-name">Select a guide</h3><button id="ev-pin">Pin</button></div>
        <div id="ev-origin"></div>
        <table></table>
        <div id="ev-result"></div>
        <h3>Lock blade widths <small>mm</small></h3>
        <div id="ev-widths"></div>
        <button id="ev-branch">Evolve from selection</button>
        <button id="ev-verify">Verify in simulation</button>
        <div id="ev-checks" class="ev-verification" role="status"></div>
        <div id="ev-pinned-checks" class="ev-verification" role="status"></div>
        <button id="ev-copy" class="primary">Open copy in Freeform</button>
        <small>Screening estimates only. Check finalists before fabrication. Your original stays in the project.</small>
      </div>
    </div>`;
  document.body.append(panel);
  const get = selector => panel.querySelector(selector);
  const button = (label, action) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.onclick = action;
    return b;
  };
  const title = row => (row.family === "compound" ? "Compound" : "Direct") + " #" + row.id;
  const force = row => row.metrics ? row.metrics.force.toFixed(3) + " N" : "—";
  const status = get(".ev-message span");
  const form = get("form");
  const trials = get("#ev-trials");
  let run, previous, pin, controller, verifying;
  let playing = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  let frame;
  let pictures = [];

  function animate(time = 0) {
    cancelAnimationFrame(frame);
    const t = playing ? 2 * (1 - Math.cos(time / 500)) : 4;
    for (const {path, render} of pictures) path.setAttribute("d", render(t));
    if (playing && panel.open && pictures.length) frame = requestAnimationFrame(animate);
  }

  function preview({rest, end}) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true");
    const render = t => rest.map((ring, i) => "M" + ring.map(([x, y], j) => {
      const [u, v] = end[i][j];
      return [x + t * (u - x), -y - t * (v - y)].join(",");
    }).join("L") + "Z").join("");
    const points = rest.flat();
    const xs = points.map(p => p[0]), ys = points.map(p => -p[1]);
    const x = Math.min(...xs), y = Math.min(...ys);
    svg.setAttribute("viewBox", [x-7, y-7, Math.max(...xs)-x+14, Math.max(...ys)-y+14].join(" "));
    const ghost = document.createElementNS(svg.namespaceURI, "path");
    ghost.setAttribute("d", render(0));
    const path = ghost.cloneNode();
    svg.append(ghost, path);
    pictures.push({path, render});
    return svg;
  }

  function choose(row) {
    run.selected = row;
    trials.value = row.id;
    for (const card of get("#ev-grid").children) {
      card.setAttribute("aria-pressed", card.value === trials.value);
    }
    inspect();
  }

  function showGeneration(index) {
    run.index = index;
    const step = run.steps[index];
    const empty = !step.survivors.length;
    get("#ev-save").disabled = empty;
    get("#ev-play").disabled = empty;
    get("#ev-grid-title").textContent = empty ? "Inconclusive trials" : "Survivors";
    const history = get("#ev-history");
    history.replaceChildren();
    run.steps.forEach(({survivors}, i) => {
      const rows = survivors.map(id => run.rows.get(id));
      const b = button("G" + i + "   " + (rows.length ? force(rows[0]) : "No survivors"), () => { run.browsing = true; showGeneration(i); });
      const mix = document.createElement("small");
      const direct = rows.filter(r => r.family === "direct").length;
      mix.textContent = direct + " direct · " + (rows.length - direct) + " compound";
      b.append(mix);
      b.setAttribute("aria-pressed", i === index);
      history.append(b);
    });
    const grid = get("#ev-grid");
    pictures = [];
    grid.replaceChildren();
    trials.replaceChildren();
    for (const row of run.rows.values()) {
      if (row.generation <= index) trials.add(new Option("G" + row.generation + " · " + title(row) + " · " + row.status, row.id));
    }
    const ids = empty ? step.trials.map(row => row.id) : step.survivors;
    for (const id of ids) {
      const row = run.rows.get(id);
      const card = button(title(row), () => { run.browsing = true; choose(row); });
      card.value = id;
      const badge = document.createElement("small");
      badge.textContent = row.status;
      badge.className = row.status;
      card.append(badge);
      if (row.preview) card.append(preview(row.preview));
      else {
        const reason = document.createElement("p");
        reason.textContent = row.reason || "No result returned.";
        card.append(reason);
      }
      if (row.metrics) card.append(force(row) + "  ·  " + row.metrics.stress.toFixed(1) + " MPa");
      grid.append(card);
    }
    choose(run.rows.get(ids[0]));
    animate();
  }

  function inspect() {
    const row = run?.selected;
    get(".ev-inspect").hidden = !row;
    if (!row) return;
    get("#ev-name").textContent = title(row);
    get("#ev-pin").textContent = pin ? "Unpin " + title(pin) : "Pin";
    get("#ev-pin").title = pin?.runLabel || "Compare this design across runs";
    const origin = get("#ev-origin");
    origin.textContent = "Born in G" + row.generation;
    if (row.parent != null) {
      const parent = run.rows.get(row.parent);
      origin.append(" from ", button(title(parent), () => {
        showGeneration(parent.generation);
        choose(parent);
      }));
    }
    const table = get("table");
    table.replaceChildren();
    const addRow = cells => {
      const tr = table.insertRow();
      for (const cell of cells) tr.insertCell().textContent = cell;
    };
    addRow(pin ? ["Screen", "Selected", "Pinned"] : ["Screen", "Selected"]);
    for (const [label, key, digits] of [["Force (N)", "force", 3], ["Stress (MPa)", "stress", 1],
      ["Travel (mm)", "travel_mm", 5], ["Missed checks", "failed", 0]]) {
      const value = r => key === "failed" ? r.metrics?.failed.length ?? "—" : r.metrics?.[key]?.toFixed(digits) ?? "—";
      addRow([label, value(row), ...(pin ? [value(pin)] : [])]);
    }
    const misses = {z: "out-of-plane stiffness ratio", cross: "cross-axis stiffness ratio"};
    get("#ev-result").textContent = row.reason || (!row.metrics ? "No result returned." : row.metrics.failed.length ?
      "Missed " + row.metrics.failed.map(key => misses[key] || key).join(", ") : "All initial checks passed");
    const widths = get("#ev-widths");
    widths.replaceChildren();
    const branch = get("#ev-branch");
    const update = () => {
      branch.disabled = !!controller || !row.data || row.locks.size === Object.keys(row.widths).length;
    };
    for (const [key, width] of Object.entries(row.widths)) {
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = row.locks.has(key);
      box.onchange = () => {
        if (box.checked) row.locks.add(key);
        else row.locks.delete(key);
        update();
      };
      label.append(box, key + " " + width.toFixed(4));
      widths.append(label);
    }
    update();
    get("#ev-copy").disabled = !row.data;
    const verify = get("#ev-verify");
    verify.disabled = !!verifying || !row.data;
    verify.textContent = verifying ? "Verifying " + title(verifying) + "…" : "Verify in simulation";
    showVerification(get("#ev-checks"), row, "");
    showVerification(get("#ev-pinned-checks"), pin !== row ? pin : null, "Pinned ");
  }

  function showVerification(result, candidate, prefix) {
    result.replaceChildren();
    if (!candidate) return;
    const v = candidate.verification;
    if (candidate.verifyError) result.textContent = prefix + (v ? "Retry failed. Showing previous simulation. " : "") + candidate.verifyError;
    else if (candidate === verifying) result.textContent = prefix + "Simulation in progress";
    else if (!v && prefix) result.textContent = "Pinned design has no simulation result.";

    if (v) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      const load = v.checks.find(c => c.key === "force")?.value;
      summary.textContent = prefix + "Simulation " + v.status + (load == null ? "" : " · " + load.toFixed(3) + " N");
      details.append(summary);
      details.open = v.status !== "verified";
      for (const c of v.checks) {
        const line = document.createElement("div");
        const state = c.ok == null ? "Unknown" : c.ok ? "Pass" : "Miss";
        const value = c.value == null ? "—" : Number(Number(c.value).toPrecision(5)) + " " + (c.unit || "");
        line.textContent = state + " · " + c.label + " " + value + " (" + c.source + ")";
        details.append(line);
      }
      details.append(v.notes.join(" "));
      result.append(details);
    }
  }

  const design = ({family, widths}) => ({family, widths});
  async function post(path, body, signal) {
    const response = await fetch("/api/builder/evolve" + path, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body), signal
    });
    if (!response.ok) throw Error("Request failed (" + response.status + ")");
    return response;
  }

  get("#ev-verify").onclick = async () => {
    const row = verifying = run.selected;
    row.verifyError = null;
    inspect();
    try {
      const result = await (await post("/verify", design(row))).json();
      if (result.error) throw Error(result.error);
      row.verification = result;
    } catch (error) {
      row.verifyError = error.message;
    } finally {
      verifying = null;
      inspect();
    }
  };

  function busy(value) {
    for (const control of form.elements) control.disabled = value;
    get("#ev-stop").hidden = !value;
    get("#ev-stop").disabled = false;
    get("#ev-run").hidden = value;
    get("#ev-replay").disabled = value;
    get("#ev-save-run").disabled = value || !run?.complete;
    get("#ev-back").hidden = value || !previous;
    inspect();
  }

  function progress() {
    status.textContent = run.label + " · " + run.rows.size + " screened · " +
      run.steps.length + " of " + run.params.generations + " generations";
    if (run.replayResult) status.textContent += " · " + run.replayResult;
    if (run.versionNote) status.textContent += " · " + run.versionNote;
    if (!run.steps.at(-1).survivors.length) {
      status.textContent += " · No survivors. Inspect each trial for details.";
    }
  }

  function start(parent) {
    if (controller || !form.reportValidity()) return;
    const params = {
      seed: get("#ev-seed").valueAsNumber, generations: get("#ev-count").valueAsNumber,
      mode: get("#ev-mode").value,
      locked: parent ? [...parent.locks] : get("#ev-lock").checked ? ["bA"] : [],
      start: parent ? design(parent) : null,
    };
    if (parent && params.generations < 2) {
      status.textContent = "Choose at least two generations to produce children.";
      return;
    }
    const label = (parent ? "From " + title(parent) : "Bundled guide") + " · " +
      params.mode + " · seed " + params.seed;
    return screen(params, label);
  }

  function finalists(search) {
    return search.steps.at(-1).survivors.map(id => {
      const row = search.rows.get(id);
      return {id, ...design(row), status: row.status};
    });
  }

  const validSoftwareVersion = value =>
    typeof value === "string" &&
    /^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+|\.dev\d+)?(?:\+[0-9A-Za-z.-]+)?$/.test(value);

  function sameFinalists(actual, saved) {
    return actual.length === saved.length && actual.every((row, i) => {
      const other = saved[i];
      return row.id === other.id && row.family === other.family && row.status === other.status &&
        Object.keys(row.widths).length === Object.keys(other.widths).length &&
        Object.entries(row.widths).every(([key, width]) => width === other.widths[key]);
    });
  }

  async function screen(params, label, expected = null, expectedVersion = null) {
    controller = new AbortController();
    const next = {params, label, rows: new Map(), steps: [], softwareVersion: null};
    busy(true);
    status.textContent = label + " · screening…";
    try {
      const response = await post("", params, controller.signal);
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending = "";
      while (true) {
        const {value, done} = await reader.read();
        if (done) break;
        const lines = (pending + value).split("\n");
        pending = lines.pop();
        for (const line of lines) {
          if (!line.trim()) continue;
          const step = JSON.parse(line);
          if (step.error) throw Error(step.error);
          if (step.software_version != null && !validSoftwareVersion(step.software_version)) {
            throw Error("The Evolve stream has an invalid software version.");
          }
          if (next.softwareVersion == null && step.software_version != null) {
            next.softwareVersion = step.software_version;
          }
          if (!step.trials.length) throw Error("No trials returned.");
          if (!next.steps.length) {
            if (expected) {
              get("#ev-count").value = params.generations;
              get("#ev-mode").value = params.mode;
              get("#ev-seed").value = params.seed;
              get("#ev-lock").checked = params.locked.includes("bA");
            }
            previous = run;
            run = next;
          }
          const follow = !run.steps.length || (run.index === run.steps.length - 1 && !run.browsing);
          for (const row of step.trials) {
            row.runLabel = label;
            row.locks = new Set(params.locked);
            run.rows.set(row.id, row);
          }
          run.steps.push(step);
          const selected = run.selected;
          showGeneration(follow ? step.generation : run.index);
          if (!follow) choose(selected);
          if (follow) get("#ev-history").lastChild.scrollIntoView({block: "nearest", inline: "nearest"});
          progress();
          if (!step.survivors.length) {
            if (expected) {
              next.replayResult = "Finalists or order changed";
              progress();
            }
            return;
          }
        }
      }
      if (next.steps.length !== params.generations) throw Error("The run ended early.");
      next.complete = true;
      if (expected) {
        const matches = sameFinalists(finalists(next), expected);
        next.replayResult = matches ? "Finalists and order match" : "Finalists or order changed";
        if (expectedVersion && next.softwareVersion && (!matches || expectedVersion !== next.softwareVersion)) {
          next.versionNote = `Saved software ${expectedVersion} · current software ${next.softwareVersion}`;
        }
        progress();
      }
    } catch (error) {
      status.textContent = controller.signal.aborted ? "Stopped · completed generations retained" : error.message;
    } finally {
      controller = null;
      busy(false);
    }
  }

  form.onsubmit = event => { event.preventDefault(); start(null); };
  get("#ev-stop").onclick = () => controller?.abort();
  get("#ev-branch").onclick = () => start(run.selected);
  get("#ev-back").onclick = () => {
    [run, previous] = [previous, run];
    get("#ev-save-run").disabled = !run.complete;
    const row = run.selected;
    showGeneration(run.index);
    choose(row);
    progress();
  };
  get("#ev-pin").onclick = () => { pin = pin ? null : run.selected; inspect(); };
  trials.onchange = () => { run.browsing = true; choose(run.rows.get(Number(trials.value))); };
  function editable(row) {
    const data = structuredClone(row.data);
    data.beamBrief = structuredClone(data.source.beamBrief);
    data.settings.tuning.locked = data.source.settings.tuning.locked = data.source.search.locked = [...row.locks];
    return data;
  }

  get("#ev-save").onclick = () => {
    const ids = run.steps[run.index].survivors;
    const designs = ids.map(id => {
      const row = run.rows.get(id);
      return {id, label: title(row) + " · " + row.status, route: "/builder", parentId: null, data: editable(row)};
    });
    const project = {
      format: "flexure-designer-project", version: 1, units: "mm", designs,
      active: ids.includes(run.selected.id) ? run.selected.id : ids[0],
      name: "Evolve · " + run.label + " · G" + run.index
    };
    download("evolve-" + run.params.seed + "-g" + run.index + ".flexure.json", project);
  };

  function download(name, data) {
    const link = document.createElement("a");
    link.download = name;
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data)], {type: "application/json"}));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  const runFormat = "flexure-designer-evolve-guide";
  get("#ev-save-run").onclick = () => {
    const saved = {format: runFormat, version: 1, params: run.params, finalists: finalists(run)};
    if (validSoftwareVersion(run.softwareVersion)) saved.software_version = run.softwareVersion;
    download("guide-" + run.params.seed + ".evolve.json", saved);
  };
  const fileInput = get("#ev-replay-file");
  get("#ev-replay").onclick = () => fileInput.click();
  fileInput.onchange = async () => {
    const file = fileInput.files[0];
    fileInput.value = "";
    if (!file || controller) return;
    try {
      if (file.size > 65536) throw Error();
      const saved = JSON.parse(await file.text());
      if (controller || !panel.open) return;
      const {params, finalists: expected} = saved;
      const hasSoftwareVersion = Object.hasOwn(saved, "software_version");
      const expectedVersion = hasSoftwareVersion ? saved.software_version : null;
      if (saved.format !== runFormat || saved.version !== 1 || !params ||
          (hasSoftwareVersion && !validSoftwareVersion(expectedVersion)) ||
          !Array.isArray(expected) || !expected.length || expected.length > 4 ||
          !expected.every(row => Number.isInteger(row?.id) && row.widths &&
            typeof row.widths === "object" && typeof row.status === "string" &&
            typeof row.family === "string")) throw Error();
      // The server validates the search parameters before yielding the first generation.
      const label = (params.start ? "Replay branch" : "Replay baseline") +
        " · " + params.mode + " · seed " + params.seed;
      await screen(params, label, expected, expectedVersion);
    } catch {
      status.textContent = "Invalid Evolve run. Choose a .evolve.json file from Save run.";
    }
  };
  get("#ev-copy").onclick = () => {
    const row = run.selected;
    const data = editable(row);
    closeWorkspace();
    window.flexureWorkspace.project.openExample("Evolve · " + title(row), data);
  };
  function motion() {
    get("#ev-play").textContent = playing ? "Pause" : "Play";
    animate();
  }
  get("#ev-play").onclick = () => { playing = !playing; motion(); };
  function closeWorkspace() {
    window.flexureWorkspace.clearEvolveLink();
    panel.close();
  }
  get("#ev-close").onclick = closeWorkspace;
  panel.oncancel = () => window.flexureWorkspace.clearEvolveLink();
  panel.onclose = () => {
    if (panel.open) return; // A queued close can arrive after reopening.
    controller?.abort();
    cancelAnimationFrame(frame);
  };
  function open() {
    panel.showModal();
    motion();
    if (!run && !controller) start(null);
  }
  document.getElementById("evolve-open").onclick = open;
  if (location.hash === "#evolve") open();
})();
