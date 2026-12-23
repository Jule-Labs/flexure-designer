"""Turn ranked guide search candidates into an editable builder project."""

from .composition import composition_to_dict
from .guide_pin import PANEL, pin_button
from .guide_search import FAMILIES, GuideSearch, build, resized


def generation_project(
    req: GuideSearch, rows: list[dict], *, mode: str, generation: int
) -> dict:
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


def gallery(report: dict) -> str:
    """Side-by-side summary with links to the editable generation files."""
    from html import escape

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
strong{color:#12654d} .failed{color:#96420c} small{display:block}
</style><main><h1>Evolve · Parallel guide</h1>""",
        f"<p>Seed {report['seed']} · planned up to {report['budget_per_mode']} per strategy · "
        f"Locked widths: {escape(', '.join(report['locked']) or 'none')}</p>",
        "<p>Linear beam and geometry screening only. No verified designs. "
        "Open a downloaded generation with Project → Open project. "
        "IDs are local to each strategy. See <a href='run.json'>all trials</a> for details.</p>",
    ]
    for run in report["runs"]:
        parts.append(
            f"<p>{escape(run['mode'].capitalize())} · {len(run['trials'])} screens completed</p>"
        )
    for generation in range(report["generations"]):
        parts.append(f"<h2>Generation {generation}</h2><section>")
        for run in report["runs"]:
            mode = run["mode"]
            parts.append(f"<article><h3>{mode.capitalize()}</h3>")
            if generation >= len(run["survivors"]) or not run["survivors"][generation]:
                parts.append("<p>No resolved survivors. Search stopped.</p></article>")
                continue
            parts.append("<ol>")
            for index in run["survivors"][generation]:
                row = run["trials"][index]
                metrics = row["metrics"]
                parent = "start" if row["parent"] is None else f"from #{row['parent']}"
                misses = escape(", ".join(metrics["failed"]))
                parts.append(
                    f"<li><b>#{index} · {row['family']}</b> · {parent}"
                    f"<small>{metrics['force']:.3f} N · {metrics['stress']:.1f} MPa</small>"
                    f"<strong class='{row['status']}'>{row['status']}</strong> {misses}"
                    f"{pin_button(mode, generation, row)}</li>"
                )
            parts.append(
                f"</ol><a download href='{mode}-{generation}.flexure.json'>"
                "Download generation</a></article>"
            )
        parts.append("</section>")
    parts.append(PANEL)
    return "\n".join(parts) + "</main></html>\n"
