"use strict";

// A drawing aid in Freeform world coordinates. It deliberately lives outside
// the editable composition, its undo snapshots and all analysis payloads.
const stageReference = (() => {
  const panel = document.getElementById("stage-reference-panel");
  const toggle = document.getElementById("show-reference");
  const details = document.getElementById("stage-conversion-details");
  let source = null;
  let savedLink = null;
  let notes = [];
  let editable = false;

  // Persist the stage recipe separately from the transient drawing underlay.
  function restoreLink(tuning, coupled) {
    savedLink = tuning?.spec && typeof tuning.id === "string" ?
      {name: "Saved moving stage", project: {spec: tuning.spec}, tuning, coupled: Array.isArray(coupled) ? coupled.filter(Array.isArray) : []} : null;
  }
  function clear() {
    source = null;
    savedLink = null;
    notes = [];
    editable = false;
    panel.hidden = true;
    document.getElementById("stage-underlay")?.remove();
  }

  function isDrawing(data) {
    const point = value => Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);
    const ring = value => Array.isArray(value) && value.length >= 3 && value.every(point);
    return !!data && [data.width, data.height].every(v => Number.isFinite(v) && v >= 35 && v <= 250) &&
      typeof data.name === "string" && typeof data.path === "string" && /^M[MLZ0-9., -]+$/.test(data.path) &&
      Array.isArray(data.stacks) && data.stacks.every(corners =>
        Array.isArray(corners) && corners.length === 4 && corners.every(point)) &&
      (data.contour_mm == null || (ring(data.contour_mm.exterior) &&
        Array.isArray(data.contour_mm.holes) && data.contour_mm.holes.every(ring)));
  }

  function restore(data) {
    clear();
    if (!data) return;
    if (data.path == null) {
      restoreLink(data.tuning, data.coupled);
      return;
    }
    if (!isDrawing(data)) throw new Error("The project contains an invalid stage drawing.");
    const {notes: conversion, editable: canEdit, visible, ...reference} = data;
    source = reference;
    notes = Array.isArray(conversion) ? conversion.filter(note => typeof note === "string") : [];
    editable = canEdit === true;
    toggle.checked = visible !== false;
    document.getElementById("stage-reference-heading").textContent =
      editable ? "Editable stage approximation" : "Stage reference";
    document.getElementById("stage-reference-name").textContent = reference.name;
    document.getElementById("stage-edit-hint").hidden = !editable;
    document.getElementById("piezo-hint").hidden = reference.tuning?.spec.drive !== "piezo";
    document.getElementById("stage-trace-hint").hidden = editable;
    const noteItems = notes.map(note => {
      const li = document.createElement("li");
      li.textContent = note;
      return li;
    });
    details.querySelector("ul").replaceChildren(...noteItems);
    details.hidden = !editable || !noteItems.length;
    details.open = false;
    document.getElementById("reopen-stage").hidden = !reference.project;
    panel.hidden = false;
  }

  function capture() {
    return source ? {...source, notes, editable, visible: toggle.checked} : savedLink;
  }

  function open() {
    if (location.hash !== "#stage") return;
    history.replaceState(null, "", location.pathname + location.search);
    try {
      const data = flexureWorkspace.take();
      const {composition, notes, ...reference} = data;
      const canEdit = composition != null;
      if (canEdit && (!Array.isArray(composition.modules) || !composition.modules.length ||
          !Array.isArray(composition.anchors))) {
        throw new Error("Missing editable stage");
      }
      if (!isDrawing(reference)) throw new Error("Missing stage drawing");
      restore({...reference, notes, editable: canEdit, visible: !canEdit});
      if (canEdit) {
        _loadCompositionIntoState(composition, {stageEdit: true});
        return true;
      }
      state.composition.envelope = {width_mm: data.width, height_mm: data.height};
      _syncEnvelopeInputs();
    } catch {
      clear();
      showExportError("Open a generated stage and choose Edit in Freeform or Trace in Freeform.");
    }
    return false;
  }

  function draw(root) {
    if (!source || !toggle.checked) return;
    const ns = "http://www.w3.org/2000/svg";
    const g = document.createElementNS(ns, "g");
    g.id = "stage-underlay";
    g.setAttribute("pointer-events", "none");
    g.setAttribute("opacity", "0.66");
    g.setAttribute("stroke-width", "0.12");
    const plate = document.createElementNS(ns, "path");
    plate.setAttribute("d", source.path);
    plate.setAttribute("stroke", "#4680ad");
    plate.setAttribute("fill", "#91b6db");
    plate.setAttribute("fill-rule", "evenodd");
    g.append(plate);
    for (const corners of source.stacks) {
      const stack = document.createElementNS(ns, "polygon");
      stack.setAttribute("points", corners.map(pt => pt.join(",")).join(" "));
      stack.setAttribute("fill", "#eab555");
      stack.setAttribute("stroke", "#a37027");
      g.append(stack);
    }
    root.append(g);
  }

  toggle.onchange = () => redraw();
  document.getElementById("remove-reference").onclick = () => {
    clear();
    schedulePrbm();
    redraw();
  };
  document.getElementById("reopen-stage").onclick = () => {
    if (source?.project) flexureWorkspace.open("/stage#reference", source.project, source.name);
  };
  return {open, draw, clear, capture, restore, isDrawing, restoreLink,
    source: () => source ?? savedLink, active: () => !!source, editable: () => editable};
})();
