const forceDetent = (() => {
  const targets = {
    pitch_mm: ["Step from centre · mm", 1.25, .55, 4],
    pitch_tol_mm: ["Step tolerance · ± mm", .05, 0, 4],
    peak_n: ["Peak effort · N", 20, .1, 500],
    force_tol_n: ["Effort tolerance · ± N", 2, 0, 500],
    capacity_n: ["Push & brake limit · N", 25, .01, 5000],
    travel_mm: ["Travel per side · mm", 1.5, .01, 50],
  };
  const dimensions = {
    span_mm: ["Mount span · mm", null, 25, 200],
    rise_mm: ["Toggle rise · mm", null, .25, 12],
    blade_t_mm: ["Blade width · mm", null, .15, 3],
    depth_mm: ["Sheet depth · mm", null, .5, 30],
    spring_n_mm: ["Spring rate · N/mm", null, .001, 5000],
    preload_n: ["Initial spring force · N", null, 0, 5000],
  };
  const plateFields = {
    stress_mpa: ["Beam stress limit · MPa", 600, .01, 5000],
    clearance_mm: ["Required gap · mm", .4, .001, 10],
    max_width_mm: ["Max plate width · mm", 140, 1, 400],
    max_depth_mm: ["Max sheet depth · mm", 15, .5, 30],
    stock_mm: ["Use stock · mm (optional)", null, .5, 30],
    spacing_mm: ["Row spacing · mm", 7, .25, 50],
    shuttle_mm: ["Shuttle width · mm", 6, 1, 50],
    opening_mm: ["Centre opening · mm", 12, .1, 100],
    margin_mm: ["End margin · mm", 6, .1, 50],
    frame_mm: ["Frame width · mm", 4, 1, 30],
    factor: ["Span multiplier", 1, 1, 3],
  };
  const initialPlate = () => Object.fromEntries(Object.entries(plateFields).map(([k, spec]) => [k, spec[1]]));
  let plateMode = false, settings = initialPlate(), plate = null, asCut = false;
  const defaults = () => Object.fromEntries(Object.entries(targets).map(([k, spec]) => [k, spec[1]]));
  const fmt = n => Number(n.toFixed(4)).toString().replace("-", "−");
  const names = ["Up", "Centre", "Down"];
  let ui, request, result, goal = defaults(), geometry = null, touched = false;

  function mount(panel) {
    panel.innerHTML = `
      <div class="fd-actions det-mode">
        <button id="det-guided" type="button">Guided pair</button>
        <button id="det-plate" type="button">Self-guiding plate</button>
      </div>
      <aside class="fd-scope" id="det-scope"></aside>
      <div class="fd-layout">
        <div class="fd-settings">
          <form id="det-goal" class="fd-card">
            <h3>Size for a step</h3>
            <p class="fd-quiet">Choose the spacing between adjacent positions and the peak drive effort in each direction.</p>
            <div class="det-fields"></div>
            <div class="fd-actions">
              <button type="submit" class="fd-primary" id="det-size">Size pair</button>
              <button type="button" id="det-reset">Reset example</button>
            </div>
          </form>
          <form id="det-layout" class="fd-card" hidden>
            <h3>Plate constraints</h3>
            <p class="fd-quiet">The 600 MPa example limit is adjustable. Supply a working limit for your material and application.</p>
            <div class="det-fields"></div>
            <button type="submit" id="det-check-plate">Check this multiplier</button>
            <p class="fd-quiet">Leave stock blank to size the sheet. Enter an available thickness and choose Find plate to fit the span, or check a specific multiplier at that thickness.</p>
          </form>
          <form id="det-geometry" class="fd-card" hidden>
            <h3>Pair dimensions</h3>
            <p class="fd-quiet">Both toggles use these dimensions. Initial spring force is measured before either tip moves.</p>
            <div class="det-fields"></div>
            <div class="fd-actions"><button type="submit" id="det-recheck">Check these dimensions</button></div>
          </form>
        </div>
        <section class="fd-card det-evidence">
          <h3>Position &amp; effort</h3>
          <p id="det-status" role="status"></p>
          <div id="det-comparison" hidden></div>
          <div id="det-views" class="fd-actions" hidden>
            <button id="det-working" type="button">Working motion</button>
            <button id="det-blank" type="button">As cut</button>
            <button id="det-dxf" type="button">Nominal DXF</button>
          </div>
          <figure id="det-outline" class="fd-figure" hidden>
            <svg role="img" aria-label="Unloaded cut outline"></svg>
            <figcaption class="fd-quiet">Unloaded plate before spring installation. The spring and linkage are separate parts. Check corner radii, kerf and threading access before cutting.</figcaption>
          </figure>
          <div id="det-results" hidden>
            <div class="det-stops fd-actions"></div>
            <figure class="fd-figure"><svg id="det-pair" role="img" aria-label="Opposing toggles, spring and midpoint output" viewBox="0 0 480 162"></svg>
              <figcaption class="fd-quiet">Beam shapes to scale. Spring and mount separation schematic. Dashed line marks the output midpoint.</figcaption>
            </figure>
            <label id="det-command" for="det-stroke"></label>
            <input id="det-stroke" type="range" min="0" step="1" aria-label="Move the midpoint through the stroke">
            <div class="fd-actions">
              <button type="button" id="det-force">Drive force</button>
              <button type="button" id="det-energy">Stored energy</button>
            </div>
            <figure class="fd-figure"><svg id="det-curve" role="img" aria-label="Drive force against downward output travel" viewBox="0 0 480 195"></svg>
              <figcaption class="fd-quiet" id="det-caption"></figcaption>
            </figure>
            <div id="det-moves"></div>
            <ul class="fd-notes" id="det-notes"></ul>
          </div>
        </section>
      </div>`;
    const get = selector => panel.querySelector(selector);
    ui = {goal: get("#det-goal"), geometry: get("#det-geometry"), status: get("#det-status"),
      results: get("#det-results"), stops: get(".det-stops"), stroke: get("#det-stroke"),
      pair: get("#det-pair"), curve: get("#det-curve"), moves: get("#det-moves"),
      command: get("#det-command"), notes: get("#det-notes"), size: get("#det-size"), check: get("#det-recheck")};
    Object.assign(ui, {layout:get("#det-layout"), guided:get("#det-guided"), plate:get("#det-plate"),
      compare:get("#det-comparison"), outline:get("#det-outline"), views:get("#det-views"),
      working:get("#det-working"), blank:get("#det-blank"), download:get("#det-dxf"),
      checkPlate:get("#det-check-plate"), scope:get("#det-scope"), hint:get("#det-goal p"),
      shapeCaption:get("#det-pair + figcaption")});
    ui.guided.onclick = () => setPlate(false);
    ui.plate.onclick = () => setPlate(true);
    ui.working.onclick = () => {asCut = false; updateViews();};
    ui.blank.onclick = () => {asCut = true; updateViews();};
    ui.download.onclick = download;
    for (const [section, specs] of [["goal", targets], ["geometry", dimensions], ["layout", plateFields]]) {
      for (const [key, [title, , min, max]] of Object.entries(specs)) {
        const label = document.createElement("label");
        label.textContent = title;
        const field = document.createElement("input");
        Object.assign(field, {id: "det-" + key, name: key, type: "number", step: "any", required: key !== "stock_mm", min, max});
        if (key === "stock_mm") field.placeholder = "Auto";
        field.oninput = () => {
          stop();
          (section === "goal" ? goal : section === "layout" ? settings : geometry)[key] = Number.isFinite(field.valueAsNumber) ? field.valueAsNumber : null;
          touched = true;
          result = plate = null;
          show();
        };
        label.append(field);
        ui[section].querySelector(".det-fields").append(label);
      }
    }
    get("#det-reset").onclick = () => {const mode = plateMode; restore(); plateMode = mode; show();};
    ui.goal.onsubmit = e => {e.preventDefault(); if (!plateMode || ui.layout.reportValidity()) solve(false);};
    ui.geometry.onsubmit = e => {e.preventDefault(); if (ui.goal.reportValidity() && (!plateMode || ui.layout.reportValidity())) solve(true);};
    ui.layout.onsubmit = e => {e.preventDefault(); if (ui.goal.reportValidity() && (!geometry || ui.geometry.reportValidity())) solve(Boolean(geometry), true);};
    ui.stroke.oninput = draw;
    ui.force = get("#det-force");
    ui.energy = get("#det-energy");
    ui.caption = get("#det-caption");
    ui.force.onclick = () => {plot(false); draw();};
    ui.energy.onclick = () => {plot(true); draw();};
  }

  function setPlate(enabled) {
    if (plateMode === enabled) return;
    stop();
    plateMode = enabled;
    touched = true;
    result = plate = null;
    if (ui) show();
  }

  function stop() {
    request?.abort();
    request = null;
    if (ui) ui.size.disabled = ui.check.disabled = ui.checkPlate.disabled = false;
  }
  function capture() {
    return touched ? structuredClone({goal, geometry, plateMode, settings}) : null;
  }
  function restore(saved) {
    stop();
    result = plate = null;
    plateMode = saved?.plateMode === true;
    settings = initialPlate();
    for (const key of Object.keys(settings)) {
      const n = saved?.settings?.[key];
      if (Number.isFinite(n) || n === null) settings[key] = n;
    }
    touched = Boolean(saved);
    goal = defaults();
    geometry = saved?.geometry ? {} : null;
    for (const [key, specs, data] of [["goal", targets, goal], ["geometry", dimensions, geometry]]) {
      if (!data) continue;
      for (const id of Object.keys(specs)) {
        const n = saved?.[key]?.[id];
        if (Number.isFinite(n) || n === null) data[id] = n;
        else if (key === "geometry") geometry = null;
      }
    }
  }

  function status(msg, state = "") {
    ui.status.textContent = msg;
    ui.status.dataset.state = state;
  }
  function show() {
    ui.guided.setAttribute("aria-pressed", String(!plateMode));
    ui.plate.setAttribute("aria-pressed", String(plateMode));
    ui.scope.textContent = plateMode
      ? "Two rows of leaves guide each shuttle. The spring and midpoint linkage remain external. The experimental model assumes rigid shuttles, a spring pinned to their facing edges and a position-controlled drive with braking."
      : "Two opposing toggles share a compression spring. An ideal linkage takes the midpoint between their guided tips as the output. The drive must control position and brake through negative stiffness.";
    ui.hint.textContent = plateMode && settings.stock_mm != null
      ? "Size a new pair from these targets and fit the span to your stock. The solver checks the resulting dimensions on both beam meshes."
      : plateMode ? "Size a new reference pair from these targets, then try spans of 1×, 1.3×, 1.6× and 2× until a plate meets the checks."
      : "Choose the spacing between adjacent positions and the peak drive effort in each direction.";
    ui.size.textContent = plateMode ? "Find plate" : "Size pair";
    ui.check.textContent = plateMode ? "Search from this pair" : "Check these dimensions";
    ui.geometry.elements.depth_mm.min = plateMode ? .000001 : .5;
    ui.geometry.elements.depth_mm.max = plateMode ? 1000 : 30;
    ui.geometry.querySelector("h3").textContent = plateMode ? "Reference pair" : "Pair dimensions";
    for (const [form, data] of [[ui.goal,goal], [ui.geometry,geometry], [ui.layout,plateMode && settings]]) {
      form.hidden = !data;
      if (data) for (const [key,n] of Object.entries(data)) {
        const input = form.elements.namedItem(key);
        if (input !== document.activeElement || result || plate) input.value = n ?? "";
      }
    }
    updateViews();
    ui.compare.hidden = !plate;
    if (plate) comparison();
    if (plateMode && !plate) {
      status(geometry ? "Check the multiplier or search again from the reference pair." : "Choose Find plate to compare beam stress, required stock and movement.");
      return;
    }
    if (!result) {
      if (plate) return;
      status(geometry ? "Recheck these dimensions or resize the pair for the current targets." :
        "Size a pair to inspect its resting positions and the four moves between them.");
      return;
    }
    if (!plate) status(result.reason, result.passed ? "pass" : "miss");
    if (!result.resolved) return;
    const {states, transitions, metrics: m, coarse} = result;
    ui.stops.replaceChildren(...states.map(({position_mm}, i) => {
      const button = document.createElement("button");
      button.textContent = names[i] + " · " + fmt(position_mm) + " mm";
      button.onclick = () => {ui.stroke.value = i * (result.curve.length - 1) / 2; draw();};
      return button;
    }));
    ui.stroke.max = result.curve.length - 1;
    ui.stroke.value = (result.curve.length - 1) / 2;
    const table = document.createElement("table");
    table.className = "fd-comparison";
    const header = table.createTHead().insertRow();
    for (const text of ["Move", "Drive", "Brake", plate ? "Drive fits" : "Reachable"]) {
      const th = document.createElement("th");
      th.textContent = text;
      header.append(th);
    }
    const body = table.createTBody();
    for (const t of transitions) {
      const row = body.insertRow();
      for (const v of [names[t.start] + " → " + names[t.end], fmt(t.drive_n) + " N", fmt(t.brake_n) + " N", t.reachable ? "Yes" : "No"]) {
        row.insertCell().textContent = v;
      }
    }
    ui.moves.replaceChildren(table);
    const rankingChanges = Math.sign(m.centre_barrier_mj - m.outer_barrier_mj) !==
      Math.sign(coarse.centre_barrier_mj - coarse.outer_barrier_mj);
    ui.notes.replaceChildren(...[
      rankingChanges ? "The meshes disagree on which position stores less energy. Treat the relative well depths as unresolved." : "",
      "Released stiffness at centre " + fmt(m.centre_n_mm) + " N/mm and at either end " + fmt(m.outer_n_mm) + " N/mm. Unstable at ±" + fmt(m.barrier_mm) + " mm.",
      "Energy to reach the unstable point from centre " + fmt(m.centre_barrier_mj) + " mJ, or from either end " + fmt(m.outer_barrier_mj) + " mJ.",
      "Minimum sampled spring force " + fmt(m.min_spring_n) + " N. Total outer travel " + fmt(2*m.pitch_mm) + " mm.",
      "Shown with 32 elements per blade. With 16, step " + fmt(coarse.pitch_mm) + " mm and peak efforts " + fmt(coarse.out_n) + " / " + fmt(coarse.return_n) + " N. Both meshes must pass.",
      plate ? "200 GPa elastic beams. Sampled checks omit local stress concentrations, flexible frame motion, fatigue, out-of-plane buckling, linkage clearance and dynamic capture."
        : "In-plane elastic beams, 200 GPa. Identical toggles, ideal guides and rigid midpoint linkage. Free snap capture, linkage design, stress, clearance and fabrication remain unverified.",
    ].filter(Boolean).map(text => {const li = document.createElement("li"); li.textContent = text; return li;}));
    plot();
    draw();
  }

  async function solve(recheck, single = false) {
    stop();
    result = plate = null;
    asCut = false;
    ui.compare.hidden = true;
    updateViews();
    touched = true;
    const current = request = new AbortController();
    ui.results.hidden = true;
    status(plateMode ? "Checking each span on two meshes, including shuttle rotation, beam stress and moving gaps…" :
      "Checking the coupled equilibria and both beam meshes…");
    ui.size.disabled = ui.check.disabled = ui.checkPlate.disabled = true;
    const body = {goal, geometry: recheck ? geometry : null};
    if (plateMode) {
      const {factor, ...layout} = settings;
      Object.assign(body, {layout, factor:single ? factor : null});
    }
    try {
      const response = await fetch("/api/builder/detent" + (plateMode ? "/plate" : ""), {method:"POST", headers:{"Content-Type":"application/json"},
        signal:current.signal, body:JSON.stringify(body)});
      const data = await response.json();
      if (current !== request) return;
      if (!response.ok) throw new Error(data.detail || "The pair could not be checked.");
      if (plateMode) {
        plate = data;
        geometry = {...data.reference};
        result = data.study;
        if (data.selected != null) settings.factor = data.attempts[data.selected].factor;
        asCut = !result;
      } else {
        result = data;
        geometry = {...data.geometry};
      }
      show();
    } catch (e) {
      if (current === request) status(e.message, "miss");
    } finally {
      if (current === request) stop();
    }
  }

  function svg(parent, tag, attributes, text = "") {
    const node = document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [key,value] of Object.entries(attributes)) node.setAttribute(key,value);
    if (text) node.textContent = text;
    parent.append(node);
    return node;
  }
  function plot(energy = false) {
    ui.force.setAttribute("aria-pressed", String(!energy));
    ui.energy.setAttribute("aria-pressed", String(energy));
    const chart = ui.curve;
    chart.replaceChildren();
    const m = result.metrics;
    const peak = Math.max(m.return_n, m.out_n);
    const extent = Math.max(peak * 1.15, Math.min(peak * 2, goal.capacity_n * 1.08));
    const low = energy ? Math.min(...result.energy_mj) : -extent;
    const high = energy ? Math.max(...result.energy_mj) : extent;
    const X = y => 257 + 195 * y / m.pitch_mm;
    const Y = v => 155 - 130 * (v-low)/(high-low);
    const title = energy ? "Stored energy relative to centre (mJ)" : "Drive force (N)";
    chart.setAttribute("aria-label", title + " against downward output travel");
    for (let i=0; i<=4; i++) {
      const travel = (i-2)*m.pitch_mm/2, level = low + i*(high-low)/4;
      const x = X(travel), y = Y(level);
      svg(chart,"line",{x1:62,x2:452,y1:y,y2:y,class:level===0?"fd-axis":"fd-grid"});
      svg(chart,"text",{x:55,y:y+4,"text-anchor":"end"},fmt(level));
      svg(chart,"text",{x,y:172,"text-anchor":"middle"},fmt(travel));
    }
    const limits = !energy && goal.capacity_n<=extent;
    ui.caption.textContent = "Filled dots are stable when released. Hollow dots are unstable." +
      (energy ? " The peaks mark elastic barriers to switching." : limits ? " Orange lines show drive capacity." : " Drive limits lie outside the plot.");
    if (limits) for(const sign of [-1,1]) {
      svg(chart,"line",{x1:62,x2:452,y1:Y(sign*goal.capacity_n),y2:Y(sign*goal.capacity_n),stroke:"var(--warn)","stroke-dasharray":"4 3"});
    }
    svg(chart,"text",{x:62,y:15},title);
    svg(chart,"text",{x:257,y:190,"text-anchor":"middle"},"Downward output travel (mm)");
    svg(chart,"polyline",{points:result.curve.map(([y,f],i) => [X(y),Y(energy ? result.energy_mj[i] : f)].join(",")).join(" "),class:"fd-trace"});
    for (const y of [-m.pitch_mm,-m.barrier_mm,0,m.barrier_mm,m.pitch_mm]) {
      const i = result.curve.findIndex(row => row[0]===y);
      svg(chart,"circle",{cx:X(y),cy:Y(energy ? result.energy_mj[i] : 0),r:4,stroke:"var(--accent)","stroke-width":2,
        fill:Math.abs(y)===m.barrier_mm?"var(--surface-2)":"var(--accent)"});
    }
    ui.cursor=svg(chart,"line",{y1:24,y2:155,stroke:"var(--text-primary)","stroke-dasharray":"2 3"});
    ui.marker=svg(chart,"circle",{r:7,stroke:"var(--text-primary)",fill:"none"});
    ui.track=(y,f)=>{
      ui.cursor.setAttribute("x1",X(y)); ui.cursor.setAttribute("x2",X(y));
      ui.marker.setAttribute("cx",X(y)); ui.marker.setAttribute("cy",Y(energy ? result.energy_mj[Number(ui.stroke.value)] : f));
    };
  }

  function updateViews() {
    ui.views.hidden = !plate?.rings;
    ui.working.disabled = !result;
    ui.working.setAttribute("aria-pressed", String(!asCut));
    ui.blank.setAttribute("aria-pressed", String(asCut));
    ui.download.disabled = !plate?.nominal_dxf;
    ui.outline.hidden = !plate?.rings || !asCut;
    ui.results.hidden = !result?.resolved || Boolean(plate && asCut);
    ui.pair.classList.toggle("det-full", Boolean(plate));
    if (!plate) {
      ui.pair.setAttribute("viewBox","0 0 480 162");
      ui.shapeCaption.textContent = "Beam shapes to scale. Spring and mount separation schematic. Dashed line marks the output midpoint.";
    } else {
      ui.shapeCaption.textContent = (plate.passed ? "" : "Diagnostic motion only. The drive table excludes plate failures. ") +
        "Two rows per shuttle · spring shown schematically · dashed output midpoint. The slider follows the symmetric beam solution.";
    }
  }

  function comparison() {
    const current = plate.attempts[plate.selected];
    status(plate.passed ? "Three resting positions and four controlled moves meet the sampled beam, guide and clearance checks." :
      "No plate passed. " + (current ? "Showing a diagnostic only. " : "") + "DXF unavailable.", plate.passed ? "pass" : "miss");
    const table = document.createElement("table");
    table.className = "fd-comparison";
    const header = table.createTHead().insertRow();
    for (const text of ["Span", "Width × depth (mm)", "Stress (MPa)", "Screen"]) {
      const th = document.createElement("th");
      th.textContent = text;
      header.append(th);
    }
    const body = table.createTBody();
    for (const attempt of plate.attempts) {
      const row = body.insertRow();
      const stress = attempt.refined ? Math.max(attempt.refined.stress_mpa, attempt.coarse.stress_mpa) : null;
      const cells = [fmt(attempt.factor)+"×", attempt.width_mm.toFixed(2)+" × "+attempt.depth_mm.toFixed(3),
        stress == null ? "—" : stress.toFixed(1), attempt.passed ? "Passed" : attempt.reason];
      for (const text of cells) row.insertCell().textContent = text;
      if (attempt === current) row.className = "det-selected";
    }
    ui.compare.replaceChildren(table);
    if (!current) return;
    const {width_mm:w, height_mm:h, depth_mm:depth, refined, coarse} = current;
    const gap = refined.gap.min_gap_mm <= coarse.gap.min_gap_mm ? refined.gap : coarse.gap;
    const info = document.createElement("p");
    info.textContent = "Shown · " + [w,h,depth].map(fmt).join(" × ") + " mm · eight " +
      fmt(geometry.blade_t_mm) + " mm leaves · " + fmt(current.span_mm) + " mm span plus shuttle";
    const detail = document.createElement("details");
    const title = document.createElement("summary");
    title.textContent = "Guide stiffness, stress and gaps" + (gap.min_gap_mm == null ? "" : " · minimum gap " + fmt(gap.min_gap_mm) + " mm");
    detail.append(title);
    for (const [label, screen] of [["16 elements",coarse],["32 elements",refined]]) {
      const m = screen.modes;
      const text = document.createElement("p");
      text.textContent = label + " per leaf · " + fmt(screen.stress_mpa) + " MPa peak at " + fmt(screen.stress_q_mm) + " mm shuttle travel. " +
        (m.min_rotation_nmm_rad == null ? m.reason : "Conservative stiffness estimates with spring preload · lateral " + fmt(m.min_lateral_n_mm) +
          " N/mm and rotation stiffness " + fmt(m.min_rotation_nmm_rad/1000) + " N·m/rad across " + m.samples + " samples. ") +
        " Peak compression " + fmt(screen.compression_mpa) + " MPa against a fixed-end Euler estimate of " +
        fmt(screen.euler_mpa) + " MPa. " + screen.gap.reason + " " + screen.gap.samples + " poses checked.";
      detail.append(text);
    }
    ui.compare.append(info,detail);
    const outline = ui.outline.querySelector("svg");
    outline.setAttribute("viewBox",[-w/2-2,-h/2-2,w+4,h+4].join(" "));
    outline.replaceChildren();
    const d = plate.rings.map(ring=>"M"+ring.map(([x,y])=>[x,-y].join(",")).join(" L")+" Z").join(" ");
    svg(outline,"path",{d,fill:"var(--accent)","fill-rule":"evenodd"});
  }

  function download() {
    if (!plate?.passed || !plate.nominal_dxf) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([plate.nominal_dxf], {type:"application/dxf"}));
    a.download = "detent-nominal-" + fmt(plate.attempts[plate.selected].depth_mm) + "mm.dxf";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  }

  function bladeAt(q) {
    const table = result.shapes;
    const j = Math.max(1, table.findIndex(a=>a[0]>=q));
    const [x0,a]=table[j-1], [x1,b]=table[j];
    const ratio = (q-x0)/(x1-x0);
    return a.map(([x,h],i)=>[x+ratio*(b[i][0]-x),h+ratio*(b[i][1]-h)]);
  }

  function drawPlate(y, m) {
    const panel = ui.pair;
    const {width_mm:w, height_mm:h} = plate.attempts[plate.selected];
    const {shuttle_mm:b, spacing_mm:s, opening_mm:opening, frame_mm:f} = plate.layout;
    const {rise_mm:r, blade_t_mm:t, span_mm:span} = result.geometry;
    const pad = Math.max(1,t);
    panel.setAttribute("viewBox",[-w/2-2,-h/2-2,w+4,h+4].join(" "));
    const bounds = (x,z) => "M"+[-x,-z]+"h"+(2*x)+"v"+(2*z)+"h"+(-2*x)+"Z";
    svg(panel,"path",{d:bounds(w/2,h/2)+bounds(w/2-f,h/2-f),fill:"var(--text-secondary)","fill-rule":"evenodd"});
    const tips = [];
    for (const sign of [-1,1]) {
      const q = m + sign*y;
      const tip = sign*(opening/2+q);
      tips.push(tip);
      const points = bladeAt(q);
      for (const side of [-1,1]) for (const row of [0,s]) {
        const path = points.map(([u,v])=>[side*((span+b)/2-u),sign*(opening/2+pad+row+r-v)]);
        svg(panel,"path",{d:"M"+path.join(" L"),stroke:"var(--accent)","stroke-width":t,
          "stroke-linecap":"round","stroke-linejoin":"round",fill:"none"});
      }
      const height = s+2*pad;
      svg(panel,"rect",{x:-b/2,y:tip+(sign<0?-height:0),width:b,height,fill:"var(--accent)"});
    }
    const coils = Array.from({length:15},(_,i)=>[i===0||i===14?0:(i%2?1:-1)*b*.28,tips[0]+(tips[1]-tips[0])*i/14]);
    svg(panel,"path",{d:"M"+coils.join(" L"),stroke:"var(--text-secondary)","stroke-width":.3,fill:"none"});
    svg(panel,"line",{x1:f-w/2,x2:w/2-f,y1:y,y2:y,"stroke-dasharray":"1 .7",stroke:"var(--warn)","stroke-width":.25});
    svg(panel,"circle",{cx:0,cy:y,r:.72,fill:"var(--warn)"});
  }

  function draw() {
    const index = Number(ui.stroke.value);
    const [y,force,m] = result.curve[index];
    ui.command.textContent = fmt(y)+" mm travel · "+fmt(force)+" N drive";
    ui.stroke.setAttribute("aria-valuetext",ui.command.textContent);
    ui.track(y,force);
    Array.from(ui.stops.children).forEach((b,i)=>b.setAttribute("aria-pressed", String(index===i*Number(ui.stroke.max)/2)));
    const panel = ui.pair;
    panel.replaceChildren();
    if (plate) {
      drawPlate(y, m);
      return;
    }
    const {span_mm:span, rise_mm:r, blade_t_mm:t} = geometry;
    const scale = Math.min(406/span,62/(4*r));
    const gap = 4*r;
    const tips = [];
    for (const sign of [-1,1]) {
      const q = m+sign*y;
      const points = bladeAt(q);
      for (const side of [-1,1]) {
        const x = 240+side*scale*span/2, z=81+sign*scale*gap;
        svg(panel,"rect",{x:x-5,y:z-9,width:10,height:18,rx:2,fill:"var(--text-secondary)"});
        svg(panel,"path",{d:"M"+points.map(([u,v])=>[x-side*scale*u,z-sign*scale*v].join(",")).join(" L"),
          stroke:"var(--accent)","stroke-width":Math.max(1.2,t*scale),fill:"none"});
      }
      tips.push(81+sign*scale*(gap-r+q));
    }
    const coils = Array.from({length:15},(_,i)=>[240+(i===0||i===14?0:i%2?7:-7),tips[0]+(tips[1]-tips[0])*i/14]);
    svg(panel,"path",{d:"M"+coils.map(p=>p.join(",")).join(" L"),stroke:"var(--text-secondary)",fill:"none","stroke-width":1.8});
    const mid=81+y*scale;
    svg(panel,"line",{x1:50,x2:433,y1:mid,y2:mid,"stroke-dasharray":"4 3",stroke:"var(--warn)"});
    svg(panel,"circle",{cx:240,cy:mid,r:4,fill:"var(--warn)"});
    svg(panel,"text",{x:431,y:mid-5,"text-anchor":"end"},"Midpoint");
  }
  return {mount, show, stop, capture, restore, setPlate};
})();
