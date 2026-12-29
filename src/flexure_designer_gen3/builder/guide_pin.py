"""Offline, page-local comparison of two Evolve survivor screens."""

import json
from html import escape

from .guide_checks import missed_checks


def pin_button(mode, generation, row):
    metrics = row["metrics"]
    label = f"{mode.capitalize()} · G{generation} · #{row['id']} · {row['family']}"
    data = {
        "label": label,
        "status": row["status"],
        "misses": missed_checks(metrics["failed"]) or "None",
        "force": metrics["force"],
        "stress": metrics["stress"],
        "error": metrics.get("error"),
        "tilt": metrics.get("tilt"),
        "cross": metrics.get("cross"),
        "z": metrics.get("z"),
        "widths": row["widths"],
    }
    encoded = escape(json.dumps(data, allow_nan=False))
    return (
        f'<button type="button" hidden data-screen="{encoded}" title="{escape(label)}">Pin</button>'
    )


PANEL = """
<style>
button{font:inherit;font-size:.88rem;color:#1555a1;background:white;border:1px solid #aac2d5;
 border-radius:6px;cursor:pointer;padding:4px 10px}
button:hover{background:#edf5ff} li button{margin-left:8px}
#reference{position:sticky;top:0;background:#163854;color:white;padding:10px;border-radius:8px}
#reference button{margin-left:10px}
dialog{color:inherit;box-sizing:border-box;border:1px solid #cad6df;border-radius:12px;
 max-width:min(90vw,780px)}
dialog::backdrop{background:#13293c77} table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:8px;border-bottom:1px solid #dae2e9;font-variant-numeric:tabular-nums}
th{font-size:.9rem} th,td{overflow-wrap:anywhere}
@media(max-width:520px){dialog{padding:10px} th,td{padding:5px;font-size:.8rem}}
</style>
<div id="reference" hidden><span role="status"></span><button>Clear pin</button></div>
<dialog aria-labelledby="compare-title">
<h2 id="compare-title">Compare survivors</h2>
<p>Linear screening only. Change is the second value minus the pinned value.</p>
<table></table>
<p>Stiffness ratios use travel-axis stiffness as the denominator.
Blade widths are in mm. A dash means a blade is absent or the value or change is unavailable.</p>
<form method="dialog"><button>Close</button></form>
</dialog>
<script>
(() => {
  const bar = document.querySelector("#reference");
  document.querySelector("main").prepend(bar);
  const dialog = document.querySelector("dialog");
  const buttons = document.querySelectorAll("[data-screen]");
  let pinned = null;

  function pin(button) {
    pinned = button;
    bar.hidden = !button;
    bar.querySelector("span").textContent = button ? "Pinned · " + button.title : "";
    for (const b of buttons) {
      b.hidden = false;
      b.textContent = !button ? "Pin" : b === button ? "Unpin" : "Compare";
      b.setAttribute("aria-label", b.textContent + " " + b.title);
    }
  }

  function compare(a, b) {
    const table = dialog.querySelector("table");
    table.replaceChildren();
    function row(name, left, right, digits) {
      const tr = table.insertRow();
      const numeric = digits !== undefined;
      const delta = numeric && left != null && right != null ? right - left : null;
      function rounded(value) {
        const text = value.toFixed(digits);
        return Number(text) === 0 ? (0).toFixed(digits) : text;
      }
      const values = [name, left, right, name === "Survivor" ? "Change" : delta];
      values.forEach((value, i) => {
        const cell = document.createElement(i && name !== "Survivor" ? "td" : "th");
        cell.textContent = value == null ? "—" : numeric && i ? rounded(value) : value;
        tr.append(cell);
      });
    }
    row("Survivor", "Pinned · " + a.label, b.label);
    row("Screen", a.status, b.status);
    row("Missed checks", a.misses, b.misses);
    row("Force (N)", a.force, b.force, 3);
    row("Stress (MPa)", a.stress, b.stress, 1);
    const microns = mm => mm == null ? null : mm * 1000;
    row("Absolute travel error (µm)", microns(a.error), microns(b.error), 3);
    row("Output rotation (µrad)", a.tilt, b.tilt, 3);
    row("Cross-axis stiffness ratio", a.cross, b.cross, 2);
    row("Z stiffness ratio", a.z, b.z, 3);
    const blades = new Set([...Object.keys(a.widths), ...Object.keys(b.widths)]);
    for (const id of blades) row(id, a.widths[id], b.widths[id], 3);
    dialog.showModal();
  }

  bar.querySelector("button").onclick = () => pin(null);
  for (const b of buttons) b.onclick = () => {
    if (!pinned || pinned === b) pin(pinned ? null : b);
    else compare(JSON.parse(pinned.dataset.screen), JSON.parse(b.dataset.screen));
  };
  pin(null);
})();
</script>"""
