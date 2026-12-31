"use strict";

// Keep the editors' independent DOM, solvers and undo stacks alive. Only the
// original document owns browser history and creates views, never a child.
window.flexureWorkspace = (() => {
  const routes = {"/studio": "Point design", "/stage": "Moving stage", "/builder": "Freeform builder"};
  const route = location.pathname === "/" ? "/builder" : location.pathname;
  const host = window.frameElement?.hasAttribute("data-flexure-view") ? parent.flexureWorkspace : null;
  const ownId = host ? Number(window.frameElement.dataset.flexureView) : 0;
  const views = new Map();
  // Projects share the tab's history, but each has its own recent editor for
  // each route. Opening a file never overwrites the design currently on screen.
  const projects = new Map();
  let nextProject = 1;
  function newProject(name) {
    const group = {key: nextProject++, name, recent: new Map()};
    projects.set(group.key, group);
    return group;
  }
  const members = group => [...views.values()].filter(view => view.group === group);
  const current = () => views.get(active);
  const projectFormat = "flexure-designer-project";
  const loaded = view => view.adapter && !view.restoring && !view.problem;
  const labelOf = view => view.label || routes[view.route];
  let active = 0;
  let nextId = 1;

  function show(id, push = true) {
    const view = views.get(id);
    if (!view || active === id) return;
    const previous = views.get(active);
    const previousDoc = previous.frame ? previous.frame.contentDocument : document;
    previousDoc?.querySelector("#project-dialog[open]")?.close();
    previousDoc?.querySelector("#start-guide[open]")?.close();
    previousDoc?.querySelector("#evolve-workspace[open]")?.close();
    if (previous.frame) {
      previous.frame.removeAttribute("data-workspace-active");
      previous.frame.parentElement.close();
    } else if (push) {
      // On popstate, location already belongs to the destination.
      previous.url = location.pathname + location.search + location.hash;
    }
    if (view.lazy) mount(view, new URL(view.route, location.origin));
    active = id;
    view.group.active = id;
    view.group.recent.set(view.route, id);
    if (push) history.pushState({flexureView: id}, "", view.url);
    document.title = view.title;
    if (view.frame) {
      view.frame.dataset.workspaceActive = "";
      view.frame.parentElement.showModal();
      view.frame.focus();
    }
    refreshPicker();
  }

  function refreshPicker() {
    const view = views.get(active);
    const doc = view.frame ? view.frame.contentDocument : document;
    const bar = doc?.querySelector(".workspace-bar-inner");
    if (!bar) return;
    const siblings = members(view.group).filter(item => item.route === view.route);
    const button = bar.querySelector(".project-open");
    if (button) button.title = "Manage " + view.group.name;
    let picker = bar.querySelector(".workspace-copies");
    if (siblings.length < 2) {
      picker?.remove();
      return;
    }
    if (!picker) {
      picker = doc.createElement("div");
      picker.className = "workspace-copies";
      const select = doc.createElement("select");
      select.setAttribute("aria-label", "Open designs in this workspace");
      select.addEventListener("change", () => show(Number(select.value)));
      const close = doc.createElement("button");
      close.type = "button";
      close.title = "Close this copy";
      close.setAttribute("aria-label", close.title);
      close.textContent = "×";
      close.addEventListener("click", () => {
        const copy = views.get(active);
        if (!copy.frame || !confirm("Close this copy? Unsaved changes in this copy will be lost.")) return;
        const other = members(copy.group).reverse().find(item => item !== copy && item.route === copy.route);
        show(other.id);
        views.delete(copy.id);
        copy.frame.parentElement.remove();
        refreshPicker();
      });
      picker.append(select, close);
      bar.append(picker);
    }
    picker.querySelector("button").hidden = !view.frame;
    const select = picker.querySelector("select");
    select.replaceChildren(...siblings.map(item => new Option(item.label, String(item.id))));
    select.value = String(active);
  }

  function open(path, payload, label) {
    if (host) return host.open(path, payload, label);
    const target = new URL(path, location.origin);
    if (target.origin !== location.origin || !Object.hasOwn(routes, target.pathname)) {
      throw new Error("Unknown workspace.");
    }
    const route = target.pathname;
    const group = current().group;
    if (!payload && !target.hash && group.recent.has(route)) return show(group.recent.get(route));
    const id = nextId++;
    const url = route + target.search + (payload ? "" : target.hash);
    const view = {id, group, route, url, title: routes[route] + " · Flexure Designer",
      label: (label || routes[route]) + " · " + id, payload: structuredClone(payload),
      parentId: payload ? active : null};
    views.set(id, view);
    mount(view, target);
    show(id);
  }

  function mount(view, target) {
    const {id, route} = view;
    view.lazy = false;
    const dialog = document.createElement("dialog");
    dialog.className = "workspace-view";
    dialog.setAttribute("aria-label", routes[route]);
    dialog.addEventListener("cancel", event => event.preventDefault());
    const frame = document.createElement("iframe");
    frame.name = "flexure-view-" + id;
    frame.dataset.flexureView = String(id);
    frame.title = routes[route];
    view.frame = frame;
    frame.addEventListener("load", () => {
      if (active === id) refreshPicker();
    });
    frame.src = target.href;
    dialog.append(frame);
    document.body.append(dialog);
  }

  function take(id = ownId) {
    if (host) return host.take(ownId);
    const view = views.get(id);
    const payload = view?.payload;
    if (view) delete view.payload;
    return payload;
  }

  if (!host) {
    const group = newProject("Untitled project");
    views.set(0, {id: 0, group, route, label: "Original design", title: document.title});
    group.active = 0;
    group.recent.set(route, 0);
    // A hard reload begins a fresh session even if this history entry was a copy.
    history.replaceState({flexureView: 0}, "");
    window.addEventListener("hashchange", event => {
      const doc = current().frame?.contentDocument || document;
      if (location.hash === "#evolve" && current().route === "/builder") {
        doc.getElementById("evolve-open")?.click();
      } else if (new URL(event.oldURL).hash === "#evolve") {
        doc.querySelector("#evolve-workspace[open]")?.close();
      }
    });
    window.addEventListener("popstate", event => {
      if (!event.state && location.hash === "#evolve" && location.pathname === "/builder" &&
          current().route === "/builder") {
        history.replaceState({flexureView: active}, "");
        return;
      }
      const id = event.state?.flexureView ?? 0;
      const destination = location.pathname === "/" ? "/builder" : location.pathname;
      if (views.get(id)?.route === destination) show(id, false);
      else if (current().group.recent.has(destination)) show(current().group.recent.get(destination), false);
      else location.reload();
    });
  }

  document.addEventListener("click", event => {
    const link = event.target.closest(".workspace-nav a[href], a[data-workspace-example]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey) return;
    event.preventDefault();
    open(link.getAttribute("href"), undefined, link.dataset.workspaceExample);
  });
  function registerProject(adapter) {
    if (host) return host.registerView(ownId, adapter);
    return registerView(ownId, adapter);
  }

  async function registerView(id, adapter) {
    const view = views.get(id);
    if (!view) return;
    view.adapter = adapter;
    if (view.saved) {
      view.restoring = true;
      const doc = view.frame.contentDocument;
      const wait = doc.createElement("dialog");
      wait.className = "project-wait";
      wait.addEventListener("cancel", e => e.preventDefault());
      wait.textContent = "Reopening " + labelOf(view) + "…";
      doc.body.append(wait);
      wait.showModal();
      try {
        await adapter.restore(structuredClone(view.saved));
        delete view.saved;
      } catch (error) {
        view.problem = error.message || "Could not restore this design.";
      } finally {
        view.restoring = false;
        wait.close();
        wait.remove();
      }
    }
    if (active === id) {
      refreshPicker();
      const doc = view.frame ? view.frame.contentDocument : document;
      if (view.problem || doc.querySelector("#project-dialog[open]")) {
        const w = doc.defaultView;
        w.flexureWorkspace.projectDialog();
      }
    }
  }

  function snapshot(view) {
    if (view.saved) return structuredClone(view.saved);
    if (!loaded(view)) throw new Error(labelOf(view) + " is still loading. Try again shortly.");
    return view.adapter.capture();
  }

  function inspect() {
    const view = current(), group = view.group;
    const designs = members(group).map(item => {
      const details = loaded(item) ? item.adapter.describe() : {};
      return {
        id: item.id, route: item.route, editor: routes[item.route], label: labelOf(item),
        parentId: item.parentId, ready: !!loaded(item), problem: item.problem,
        status: item.problem || (item.lazy ? "Saved · open to restore" : "Loading…"),
        ...details,
      };
    });
    return {active, designs, group: group.key, name: group.name,
      projects: [...projects.values()].map(item => ({id: item.active, name: item.name, key: item.key}))};
  }

  function save() {
    const group = current().group;
    const designs = members(group).map(view => ({
      id: view.id, route: view.route, label: labelOf(view),
      parentId: views.has(view.parentId) ? view.parentId : null,
      data: snapshot(view), comparison: view.comparison?.report || view.history || null,
      checkStroke: view.checkStroke,
    }));
    return {format: projectFormat, version: 1, units: "mm", name: group.name,
      savedAt: new Date().toISOString(), active, designs};
  }

  function addCopy(group, route, label, saved, parentId, history) {
    const id = nextId++;
    views.set(id, {id, group, route, label, saved, parentId, history, lazy: true,
      url: route, title: routes[route] + " · Flexure Designer"});
    group.recent.set(route, id);
    return id;
  }

  function importProject(file) {
    if (file?.format !== projectFormat || file.version !== 1 || file.units !== "mm" ||
        typeof file.name !== "string" || !Array.isArray(file.designs) || !file.designs.length) {
      throw new Error("Open a Flexure Designer project in millimetres. For a single-editor file use that editor’s Load or Open control.");
    }
    const ids = new Map();
    for (const item of file.designs) {
      if (!Number.isSafeInteger(item?.id) || ids.has(item.id) ||
          typeof item.route !== "string" || !Object.hasOwn(routes, item.route) ||
          typeof item.label !== "string" || !item.data || typeof item.data !== "object" || Array.isArray(item.data)) {
        throw new Error("Invalid or duplicate design in this project.");
      }
      ids.set(item.id, null);
    }
    if (!ids.has(file.active) || file.designs.some(d => d.parentId != null && !ids.has(d.parentId))) {
      throw new Error("This project has a missing design reference.");
    }
    const group = newProject(file.name.trim() || "Untitled project");
    for (const item of file.designs) {
      ids.set(item.id, addCopy(group, item.route, item.label, item.data, null, item.comparison));
    }
    for (const item of file.designs) {
      const view = views.get(ids.get(item.id));
      view.parentId = ids.get(item.parentId) ?? null;
      if (Number.isFinite(item.checkStroke)) view.checkStroke = item.checkStroke;
    }
    return ids.get(file.active);
  }

  function duplicate(asSource) {
    const original = current();
    const data = asSource ? original.adapter.forkSource() : snapshot(original);
    if (!data) throw new Error("This design has no saved source.");
    const label = (asSource ? "Source" : "Copy") + " · " + nextId;
    return addCopy(original.group, original.route, label, structuredClone(data), original.id);
  }

  function projectDialog() {
    document.dispatchEvent(new Event("flexure-open-project"));
  }

  const project = host ? host.project : {
    inspect, save, importProject, show, duplicate,
    revise(label, data) {
      show(addCopy(current().group, "/builder", label, structuredClone(data), active));
    },
    openExample(label, data) {
      show(addCopy(current().group, "/builder", label, structuredClone(data)));
    },
    openFile: file => {
      if (file?.format !== projectFormat) return false;
      show(importProject(file));
      return true;
    },
    rename: name => { current().group.name = name.trim() || "Untitled project"; refreshPicker(); },
    start: () => addCopy(newProject("Untitled project"), current().route, "Original design"),
    current: () => current(),
    capture: () => snapshot(current()),
    // Saved data for every design of one editor in this project, opened or not.
    designs: route => members(current().group).filter(view => view.route === route).map(view => {
      const parent = views.get(view.parentId);
      const item = {id: view.id, label: labelOf(view), parent: parent ? labelOf(parent) : null};
      try { return {...item, data: snapshot(view)}; } catch (error) { return {...item, problem: error.message}; }
    }),
    renameView: (id, name) => {
      const view = views.get(id);
      view.label = name.trim() || routes[view.route];
      refreshPicker();
    },
  };

  function installStartGuide() {
    const bar = document.querySelector(".workspace-bar-inner");
    if (!bar) return;
    const start = document.createElement("button");
    start.type = "button";
    start.className = "workspace-start";
    start.setAttribute("aria-haspopup", "dialog");
    start.setAttribute("aria-controls", "start-guide");
    start.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6.5C9.5 4.5 6.3 4.5 3 6v13c3.3-1.5 6.5-1.5 9 .5 2.5-2 5.7-2 9-.5V6c-3.3-1.5-6.5-1.5-9 .5V19m-6-9h2m-2 4h3m7-4h2m-3 4h3"/></svg><span>Start here</span>`;
    bar.append(start);

    let guide;
    const studioStart = () => route === "/studio" && location.hash === "#start" &&
      project.current().id === ownId;
    function openGuide() {
      if (!guide) {
        guide = makeStartGuide();
        guide.addEventListener("close", () => {
          if (studioStart()) history.replaceState(history.state, "", location.pathname + location.search);
        });
        guide.addEventListener("click", event => {
          const link = event.target.closest("a[data-start-route]");
          if (!link || event.defaultPrevented || event.button || event.metaKey ||
              event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          if (studioStart()) history.replaceState(history.state, "", location.pathname + location.search);
          guide.close();
          open(link.getAttribute("href"), undefined, link.dataset.startRoute);
        });
        document.body.append(guide);
      }
      if (guide.open) return;
      guide.showModal();
      guide.querySelector(".start-guide-body").scrollTop = 0;
    }

    start.addEventListener("click", openGuide);
    if (studioStart()) openGuide();
    window.addEventListener("hashchange", () => {
      if (studioStart()) openGuide();
    });
    installFirstPartLink(bar);
  }

  // Until a visitor follows or dismisses it, offer the "Your first part" quick start.
  const firstPartKey = "flexure-first-part-seen";
  const firstPartUrl = "https://github.com/Jule-Labs/flexure-designer/blob/main/docs/quickstart/first-part.md";
  function installFirstPartLink(bar) {
    try {
      if (localStorage.getItem(firstPartKey)) return;
    } catch (error) {
      return;
    }
    const note = document.createElement("span");
    note.className = "workspace-first";
    note.innerHTML = `New here? <a href="${firstPartUrl}" target="_blank" rel="noopener"
      title="Quick start: design, check and export a part in Point design">Your first part</a>
      <button type="button" aria-label="Dismiss the quick start link" title="Dismiss">×</button>`;
    const dismiss = () => {
      try { localStorage.setItem(firstPartKey, "1"); } catch (error) { /* private mode */ }
      note.remove();
    };
    note.querySelector("a").addEventListener("click", dismiss);
    note.querySelector("button").addEventListener("click", dismiss);
    // Other open workspaces share the storage and drop their copy too.
    window.addEventListener("storage", event => {
      if (event.key === firstPartKey && event.newValue) note.remove();
    });
    bar.querySelector(".workspace-start").before(note);
  }

  document.addEventListener("DOMContentLoaded", () => {
    installStartGuide();
    const library = document.createElement("script");
    library.src = "/static/library.js";
    document.head.append(library);
  });
  const script = document.createElement("script");
  script.src = "/static/project.js";
  document.head.append(script);
  function clearEvolveLink(id = ownId) {
    if (host) return host.clearEvolveLink(ownId);
    if (id !== active || location.hash !== "#evolve") return;
    const url = location.pathname + location.search;
    history.replaceState(history.state, "", url);
    current().url = url;
  }

  return {open, take, registerProject, registerView, project, projectDialog, clearEvolveLink};
})();

function makeStartGuide() {
  // Schematic line art, with the driven part or response highlighted.
  const diagrams = {
    point: `<path class="sg-faded" d="M41 16v43m63-43v43M23 39h96"/>
      <path d="M25 25h23m-23 23h23m0-23 50 0m-50 23 50 0m0-28v34m-67-35v36"/>
      <circle cx="98" cy="36" r="4" class="sg-active sg-fill"/>
      <path class="sg-active" d="M111 36h18m-5-5 5 5-5 5M34 36h20m-5-5 5 5-5 5"/>`,
    stage: `<rect x="29" y="12" width="86" height="48" rx="3" class="sg-faded"/>
      <path d="M29 56h86M35 55V26h14M109 55V26H95"/>
      <path class="sg-active" d="M41 22h62m-31-4V5m-4 4 4-4 4 4"/>
      <path d="m51 49 12-17m30 17L81 32"/>
      <path class="sg-active sg-block" d="m43 46 12-17 9 6-12 17zm58 0L89 29l-9 6 12 17z"/>`,
    draw: `<path d="M20 50h20l16-25h42l16 16h10"/>
      <rect x="57" y="20" width="40" height="10" rx="2" class="sg-block"/>
      <circle cx="20" cy="50" r="4" class="sg-fill"/><circle cx="56" cy="25" r="4" class="sg-fill"/>
      <circle cx="124" cy="41" r="4" class="sg-fill sg-active"/>
      <path class="sg-faded" d="M20 9v32M124 9v24M20 13h104m-100-4-4 4 4 4m96-8 4 4-4 4"/>`,
    latch: `<path d="M29 21v28m86-28v28M21 25l8-4m-8 12 8-4m-8 12 8-4m94-12-8-4m8 12-8-4m8 12-8-4"/>
      <path d="M29 34q24-2 43-16 19 14 43 16m-86 0q24 2 43 16 19-14 43-16" class="sg-active"/>
      <circle cx="72" cy="18" r="3" class="sg-active sg-fill"/><circle cx="72" cy="50" r="3" class="sg-active sg-fill"/>
      <path class="sg-faded" d="M72 23v22m-4-17 4-5 4 5m-8 12 4 5 4-5"/>`,
    indexer: `<path d="M28 7h88v56H28zM32 7v56m80-56v56"/>
      <path d="M32 16c20 0 20-3 40-3s20 3 40 3M32 23c20 0 20-3 40-3s20 3 40 3M72 13v15"/>
      <path class="sg-block" d="M39 28h66v30H39zM43 32v22h58V32z" fill-rule="evenodd"/>
      <path d="M43 36q16 0 29 3 13-3 29-3M43 43q16 0 29 3 13-3 29-3"/>
      <path class="sg-active" d="M72 38v13m-3-3h6v3h-6zM124 23v26m-4-22 4-4 4 4m-8 18 4 4 4-4"/>`,
    detent: `<path d="M23 21v29m98-29v29M24 23l25 12L24 48m96-25L95 35l25 13"/>
      <path d="M49 35h8l4-7 6 14 6-14 6 14 4-7h12" class="sg-active"/>
      <path d="M47 54h50m-49-4v8m24-8v8m24-8v8" class="sg-faded"/>
      <circle cx="49" cy="35" r="3" class="sg-fill"/><circle cx="95" cy="35" r="3" class="sg-fill"/>`,
    cycles: `<path class="sg-faded" d="M31 13v43h87"/>
      <path d="M32 52q34-9 49-31l9 15 24-18" class="sg-active"/>
      <path d="M114 18Q86 46 62 47l-7-11-23 16"/>
      <path d="m92 32 6-1-2 6" class="sg-active"/><path d="m80 41-4 4 6 2"/>`,
    clamp: `<path d="M23 15h79m-79 7h79M40 46h80v8H40zM17 12v14m7 19h8m-4-4v8"/>
      <rect x="47" y="34" width="64" height="12" rx="2" class="sg-block"/>
      <path d="M54 26v14m-4-5 4 5 4-5m19-9v14m-4-5 4 5 4-5m19-9v14m-4-5 4 5 4-5" class="sg-active"/>`,
    gravity: `<path class="sg-faded" d="M50 28v30m44-30v30M25 59h94"/>
      <rect x="57" y="26" width="30" height="22" rx="2" class="sg-block"/>
      <path d="M61 49v9m22-9v9m12-21h17m-4-4 4 4-4 4"/>
      <path class="sg-active" d="M72 23V8m-5 5 5-5 5 5M43 32v15m-4-5 4 5 4-5"/>`,
    pivot: `<path d="M32 19h42m-42 32h42m-27-30 30 14m-30 14 30-14m-47-21v42"/>
      <path d="m74 15 9 1-3 39-9-1z" class="sg-block"/>
      <path class="sg-faded" d="m80 35 33 0m4-8v16m-8-8h16"/>
      <circle cx="117" cy="35" r="3" class="sg-active sg-fill"/>
      <path class="sg-active" d="M94 21q7 13-1 26m-3-6 3 6 6-3"/>`,
  };
  const sections = [
    {key: "motion", title: "Design a motion", cards: [
      {key: "point", title: "Move a point", summary: "Guide a point along one axis or reduce its travel.",
        first: "Use New sketch to place the input, output and mounting holes. Set stroke in mm, then choose Design for me.",
        check: "Start with a guide or lever reducer. Run verification to compare travel, unwanted sideways motion and drive force.",
        links: [["/studio", "Open Point design"]]},
      {key: "stage", title: "Guide a face with piezos", summary: "Move a rail while the opposite edge stays fixed.",
        first: "Choose New design, pick a fixed face and choose one stack or two inclined stacks. Enter free stroke in µm.",
        check: "Free stroke is the unloaded stack extension. Compare loaded travel, preload and seat skew, then run the plate cross-check.",
        links: [["/stage", "Open Moving stage"]]},
      {key: "draw", title: "Draw my own layout", summary: "Build a mechanism from flexures and rigid parts.",
        first: "Start in Primitives. Add a blade and snap Mount, Input and Output to ports. Set the input stroke in mm.",
        check: "The preview is a beam estimate. Use Validate to check the connections, achieved input stroke and stress before refining.",
        links: [["/builder", "Open Freeform builder"]]},
    ]},
    {key: "switch", title: "Hold and switch positions", cards: [
      {key: "latch", title: "Make a two-position latch", summary: "Flip a toggle between two unloaded resting positions.",
        first: "Set the spacing in mm and the first switching peak in N. Try the reference toggles before searching dimensions.",
        check: "The model assumes an ideal guide. Check both unloaded states and available actuator effort. Use a cycle to study release.",
        links: [["/builder#force-design", "Open latch study"]]},
      {key: "indexer", title: "Index with one piece", summary: "Hold three positions with two sets of curved leaves.",
        first: "Choose Play motion. Watch the orange pad move inside the blue frame. Try the ±15 µm example to include cutting error.",
        check: "Compare resting positions (mm), push and brake effort (N), plate stress and moving gaps. Two internal configurations can share the centre position.",
        links: [["/builder#indexer", "Open indexer study"]]},
      {key: "detent", title: "Size a spring-coupled detent", summary: "Join two toggles with a spring to make three positions.",
        first: "Set the step in mm and peak effort in N. Start with the guided pair or fit a self-guiding plate to your stock.",
        check: "The self-guiding plate still needs a spring and linkage. Check travel and braking in both directions, beam stress and minimum gap.",
        links: [["/builder#detent", "Guided pair"], ["/builder#detent-plate", "Self-guiding plate"]]},
      {key: "cycles", title: "Compare loading and release", summary: "See when a toggle snaps or how piezo position depends on the direction of travel.",
        first: "Simulate a cycle with a drive stiffness in N/mm, or open a synthetic CSV example to see the required format.",
        check: "The toggle model uses idealized jumps. Compare switching and release at the same command. Use measured V and µm for piezo hysteresis.",
        links: [["/builder#cycles", "Open switching & hysteresis"]]},
    ]},
    {key: "loads", title: "Set a force or a pivot", cards: [
      {key: "clamp", title: "Hold a steady clamp force", summary: "Keep the reaction within a force band across a stroke.",
        first: "Set the working interval in mm and the target force and tolerance in N.",
        check: "The toggle uses an ideal guide and parallel spring. Check both ends and the full interval for force error and stress.",
        links: [["/builder#clamp", "Open clamp study"], ["/builder#preload", "Set preload"]]},
      {key: "gravity", title: "Counterbalance a weight", summary: "Support a vertical load while allowing lift and lower travel.",
        first: "Set moving mass in kg and installed, lift and lower travel in mm.",
        check: "The model moves the load 1:1 with the toggle. Check net force across travel and test free-load stability separately.",
        links: [["/builder#gravity", "Open gravity study"]]},
      {key: "pivot", title: "Pivot about a remote point", summary: "Rotate a part about a centre away from its flexures.",
        first: "Set the centre offset in mm, angle in degrees and allowed centre drift in mm. Choose Check pivot.",
        check: "Compare centre drift and migration over the full angle range. The planar beam study prescribes the angle.",
        links: [["/builder#pivot", "Open pivot study"]]},
    ]},
  ];

  const arrow = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h9m-4-4 4 4-4 4"/></svg>';
  const cardMarkup = card => `
    <article class="start-card">
      <div class="start-diagram"><svg viewBox="0 0 144 68" aria-hidden="true">${diagrams[card.key]}</svg></div>
      <div class="start-card-copy">
        <h4>${card.title}</h4>
        <p>${card.summary}</p>
        <p class="start-step"><strong>First step.</strong> ${card.first}</p>
        <details><summary>What to check</summary><p>${card.check}</p></details>
        <div class="start-actions">
          ${card.links.map(([href, caption]) =>
            `<a href="${href}" data-start-route="${card.links.length === 1 ? card.title : caption}">${caption}${arrow}</a>`).join("")}
        </div>
      </div>
    </article>`;
  const guide = document.createElement("dialog");
  guide.id = "start-guide";
  guide.setAttribute("aria-labelledby", "start-guide-title");
  guide.innerHTML = `
    <header class="start-guide-header">
      <span>Design guide</span>
      <form method="dialog"><button type="submit" aria-label="Close design guide">×</button></form>
    </header>
    <div class="start-guide-body">
      <div class="start-guide-intro">
        <h2 id="start-guide-title" tabindex="-1" autofocus>What are you trying to make?</h2>
        <p>A flexure moves by bending. Choose a starting point for the motion, force or feel your part needs.</p>
      </div>
      <nav class="start-guide-nav" aria-label="Guide sections">
        <button type="button" data-start-jump="motion">Motion</button>
        <button type="button" data-start-jump="switch">Holding &amp; switching</button>
        <button type="button" data-start-jump="loads">Force &amp; rotation</button>
        <button type="button" data-start-jump="primer">Read the results</button>
      </nav>
      ${sections.map(section => `
        <section class="start-section" aria-labelledby="start-${section.key}">
          <h3 id="start-${section.key}" tabindex="-1">${section.title}</h3>
          <div class="start-grid start-grid-${section.key}">${section.cards.map(cardMarkup).join("")}</div>
        </section>`).join("")}
      <section class="start-section start-primer" aria-labelledby="start-primer">
        <h3 id="start-primer" tabindex="-1">Read the results</h3>
        <dl>
          <div><dt>Stroke</dt><dd>Distance moved. 1 mm = 1,000 µm. A piezo’s rated free stroke is measured without load.</dd></div>
          <div><dt>Preload</dt><dd>Force already applied at installation. Include it when checking contact, load limits and stress.</dd></div>
          <div><dt>Unwanted motion</dt><dd>Sideways motion or rotation that comes with the intended travel. Read it at your working point.</dd></div>
          <div><dt>Stable position</dt><dd>After a small disturbance, the mechanism tends to return there. Check stability with the actual drive and load.</dd></div>
        </dl>
        <p>Use beam results to compare candidates. Look for agreement with a plate check where available. Before cutting, check material limits, tool radius and clearance through the stroke. Measure travel and force on the first part.</p>
      </section>
    </div>`;
  const nav = guide.querySelector(".start-guide-nav");
  const scrollBody = guide.querySelector(".start-guide-body");
  nav.addEventListener("click", event => {
    const target = event.target.closest("[data-start-jump]");
    if (!target) return;
    const heading = guide.querySelector("#start-" + target.dataset.startJump);
    const offset = heading.getBoundingClientRect().top - scrollBody.getBoundingClientRect().top;
    scrollBody.scrollBy({top: offset - nav.offsetHeight - 10});
    heading.focus({preventScroll: true});
  });
  return guide;
}
