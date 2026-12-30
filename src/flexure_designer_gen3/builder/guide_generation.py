"""Turn ranked guide search candidates into an editable builder project."""

from html import escape

from .composition import composition_to_dict
from .guide_checks import missed_checks
from .guide_pin import PANEL, pin_button
from .guide_search import FAMILIES, GuideSearch, build, resized


def generation_project(req: GuideSearch, rows: list[dict], *, mode: str, generation: int) -> dict:
    """Create one editable builder design for each ranked search survivor."""
    if not rows:
        raise ValueError("At least one guide search result is required.")
    designs = []
    for row in rows:
        family = row["family"]
        composition = composition_to_dict(resized(build(req.selection, family), row["widths"]))
        label = f"#{row['id']} · {FAMILIES[family]} · {row['status']}"
        settings = {
            "tuning": {
                "objective": req.objective,
                "stroke": req.brief.stroke,
                "ratio": req.brief.ratio,
                "min_web": req.min_web,
                "locked": list(req.locked),
            },
            "analysis": {"realizedProcess": req.process},
        }
        source = {
            "kind": "studio",
            "composition": composition,
            "settings": settings,
            "beamBrief": req.brief.model_dump(),
            "pointSource": {
                "name": label,
                "brief": req.selection.spec.model_dump(),
                "selection": req.selection.model_dump(exclude={"spec"}),
            },
            "guideFamily": family,
            "search": {
                "objective": req.objective,
                "seed": req.seed,
                "budget": req.budget,
                "min_web": req.min_web,
                "locked": list(req.locked),
                "process": req.process,
            },
        }
        designs.append(
            {
                "id": row["id"],
                "route": "/builder",
                "label": label,
                "parentId": None,
                "data": {
                    "composition": composition,
                    "source": source,
                    "reference": None,
                    "settings": settings,
                },
            }
        )
    return {
        "format": "flexure-designer-project",
        "version": 1,
        "units": "mm",
        "name": f"Evolve · {mode} · generation {generation}",
        "active": rows[0]["id"],
        "designs": designs,
    }


def _changes(row: dict, trials: list[dict]) -> str:
    """Describe the starting widths or the edits relative to the actual parent."""
    current = row["widths"]
    if row["parent"] is None:
        return ", ".join(f"{key} {value:g} mm" for key, value in current.items())
    parent = trials[row["parent"]]
    previous = parent["widths"]
    changes = [f"From #{parent['id']}"]
    if row["family"] != parent["family"]:
        changes.append(f"{parent['family']} → {row['family']}")
    for key in sorted(previous.keys() | current.keys()):
        if key not in previous:
            changes.append(f"added {key} at {current[key]:g} mm")
        elif key not in current:
            changes.append(f"removed {key}")
        elif current[key] != previous[key]:
            changes.append(f"{key} {previous[key]:g} → {current[key]:g} mm")
    return " · ".join(changes)


def _trial_details(rows: list[dict], trials: list[dict], survivors: list[int]) -> str:
    parts = [f"<details><summary>New trials ({len(rows)})</summary><ol>"]
    for row in rows:
        trial_id = row["id"]
        outcome = "retained" if trial_id in survivors else "not retained"
        reason = row.get("reason") or missed_checks(row.get("metrics", {}).get("failed", []))
        parts.append(
            f"<li><b>#{trial_id} · {escape(row['family'])}</b> · {outcome}"
            f"<small>{escape(_changes(row, trials))}</small>"
            f"<strong class='{escape(row['status'])}'>{escape(row['status'])}</strong> "
            f"{escape(reason)}</li>"
        )
    return "".join(parts) + "</ol></details>"


def _generation_index(report: dict) -> str:
    """Count the survivors at each step, including retained parents."""
    parts = [
        "<div id='generations'><table><caption>Survivors by generation</caption>",
        "<thead><tr><th scope='col'>Generation</th>",
    ]
    for run in report["runs"]:
        parts.append(f"<th scope='col'>{escape(run['mode'].capitalize())}</th>")
    parts.append("</tr></thead><tbody>")
    for generation in range(report["generations"]):
        parts.append(
            f"<tr><th scope='row'><a href='#generation-{generation}'>"
            f"Generation {generation}</a></th>"
        )
        for run in report["runs"]:
            if generation >= len(run["survivors"]):
                parts.append("<td>Stopped</td>")
                continue
            rows = [run["trials"][i] for i in run["survivors"][generation]]
            if not rows:
                parts.append("<td>No survivors</td>")
                continue
            direct = sum(row["family"] == "direct" for row in rows)
            promising = sum(row["status"] == "promising" for row in rows)
            parts.append(
                f"<td>{direct} direct · {len(rows) - direct} compound · {promising} promising</td>"
            )
        parts.append("</tr>")
    return "".join(parts) + "</tbody></table></div>"


def gallery(report: dict) -> str:
    """Side-by-side summary with links to the editable generation files."""
    parts = [
        """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Evolve · Parallel guide</title>
<style>
body{font:16px/1.45 system-ui;color:#192f45;background:#f1f5f8;margin:3vw}
main{max-width:1180px;margin:auto} h1,h2{letter-spacing:-.03em;margin-bottom:.3em}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(295px,100%),1fr));gap:16px}
article{border:1px solid #cad6df;background:white;border-radius:12px;padding:16px}
h3{margin:0} a{color:#1555a1} p,small{color:#476075} ol{padding:0;list-style:none}
li{border-top:1px solid #dae2e9;padding:10px 0;font-variant-numeric:tabular-nums}
details{margin-top:12px;overflow-wrap:anywhere} summary{cursor:pointer;color:#1555a1}
.inconclusive{color:#805409} strong{color:#12654d} .failed{color:#96420c} small{display:block}
#generations{overflow:auto;max-height:45vh;border-radius:12px;background:white}
#generations caption{text-align:left;font-weight:bold;padding:12px}
#generations thead th{position:sticky;top:0;background:#e1edf6}
#generations td,#generations th{white-space:nowrap}
h2[id],#generations,li[id]{scroll-margin-top:6rem}
li:target{background:#edf5ff;outline:2px solid #1555a1;outline-offset:2px}
</style><main><h1>Evolve · Parallel guide</h1>""",
        f"<p>Seed {report['seed']} · planned up to {report['budget_per_mode']} per strategy · "
        f"Locked widths: {escape(', '.join(report['locked']) or 'none')}</p>",
        "<p>Linear beam and geometry screening only. No verified designs. "
        "Open a downloaded generation with Project → Open project. "
        "IDs are local to each strategy. See <a href='run.json'>all trials</a> for details.</p>",
    ]
    new_trials = {}
    for run in report["runs"]:
        for row in run["trials"]:
            new_trials.setdefault((run["mode"], row["generation"]), []).append(row)
        parts.append(
            f"<p>{escape(run['mode'].capitalize())} · {len(run['trials'])} screens completed</p>"
        )
    parts.append(_generation_index(report))
    for generation in range(report["generations"]):
        parts.append(f"<h2 id='generation-{generation}'>Generation {generation}</h2><section>")
        for run in report["runs"]:
            mode = run["mode"]
            parts.append(f"<article><h3>{mode.capitalize()}</h3>")
            if generation >= len(run["survivors"]):
                parts.append("<p>Search stopped earlier.</p></article>")
                continue
            ids = run["survivors"][generation]
            details = _trial_details(new_trials[mode, generation], run["trials"], ids)
            if not ids:
                parts.append(
                    "<p>No resolved survivors. Search stopped.</p>" + details + "</article>"
                )
                continue
            parts.append("<ol>")
            for index in ids:
                row = run["trials"][index]
                metrics = row["metrics"]
                parent = "start"
                if row["parent"] is not None:
                    # A retained child can appear long after the selection that produced it.
                    source = row["generation"] - 1
                    target = f"survivor-{mode}-{source}-{row['parent']}"
                    parent = f"<a href='#{target}'>from #{row['parent']} · G{source}</a>"
                misses = escape(missed_checks(metrics["failed"]))
                parts.append(
                    f"<li id='survivor-{mode}-{generation}-{index}' tabindex='-1'>"
                    f"<b>#{index} · {row['family']}</b> · {parent}"
                    f"<small>{metrics['force']:.3f} N · {metrics['stress']:.1f} MPa</small>"
                    f"<strong class='{row['status']}'>{row['status']}</strong> {misses}"
                    f"{pin_button(mode, generation, row)}</li>"
                )
            parts.append(
                f"</ol><a download href='{mode}-{generation}.flexure.json'>"
                f"Download generation</a>{details}</article>"
            )
        parts.append("</section><p><a href='#generations'>Back to generation index</a></p>")
    parts.append(PANEL)
    return "\n".join(parts) + "</main></html>\n"
