"""Legacy archive browser router mounted by the first-generation FastAPI app.

The current Studio and Freeform app is flexure_designer_gen3.server:app.

Routes
------
GET  /gen3/                            — archive browser index page
GET  /gen3/about                       — in-UI docs / glossary page
GET  /api/gen3/archives                — list all run archives (summary cards)
GET  /api/gen3/archives/<ts>           — detail for one archive
GET  /api/gen3/archives/<ts>/candidates/<id>  — per-candidate detail
GET  /api/gen3/track_b_diagnostics     — list track-B diagnostic runs
GET  /api/gen3/track_b_diagnostics/<ts_suffix>  — diagnostic summary + candidates

All JSON reads are lazy (no pre-loading at import time).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from flexure_designer.page_policy import html_response, page_response

router = APIRouter()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_HERE = Path(__file__).parent
_STATIC_DIR = _HERE / "static"
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_GEN3_BASE = _REPO_ROOT / "runs_gen3" / "wli_v0"
_DOCS_UI_DIR = _REPO_ROOT / "docs_ui"


def _plain_id(value: str) -> bool:
    """One path segment: not empty, not ``.`` or ``..``, and no slash."""
    return bool(value) and value not in {".", ".."} and "/" not in value and "\\" not in value


def _path_inside(root: Path, name: str) -> Path | None:
    """Join ``name`` onto ``root``. None if it is not a plain id or leaves ``root``.

    Resolved so ``..`` and a symlink cannot leave ``root``.
    """
    if not _plain_id(name):
        return None
    try:
        joined = root / name
        inside = joined.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):  # RuntimeError: symlink loop on Python 3.12
        return None
    return joined if inside else None


def _archive_dir(ts: str) -> Path:
    archive_dir = _path_inside(_GEN3_BASE, ts)
    if archive_dir is None or not archive_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Archive not found: {ts}")
    return archive_dir


# ---------------------------------------------------------------------------
# Small Markdown → HTML renderer (headings, paragraphs, bullet lists, tables,
# bold, inline code, horizontal rules).  Uses markdown-it-py which is already
# a transitive dep (via mdit-py-plugins / jupytext etc.).
# ---------------------------------------------------------------------------

def _md_to_html(text: str) -> str:
    try:
        from markdown_it import MarkdownIt
        md = MarkdownIt()
        return md.render(text)
    except Exception:
        # Fallback: return escaped plain text in a <pre>
        import html as _html
        return f"<pre>{_html.escape(text)}</pre>"


# ---------------------------------------------------------------------------
# Archive helpers
# ---------------------------------------------------------------------------

def _ts_archives() -> list[str]:
    """Return sorted list of timestamp archive names (newest first)."""
    if not _GEN3_BASE.exists():
        return []
    names = sorted(
        [p.name for p in _GEN3_BASE.iterdir()
         if p.is_dir() and p.name[0].isdigit()],
        reverse=True,
    )
    return names


def _track_b_dirs() -> list[str]:
    """Return sorted list of track_b_diagnostic_* directory names (newest first)."""
    if not _GEN3_BASE.exists():
        return []
    names = sorted(
        [p.name for p in _GEN3_BASE.iterdir()
         if p.is_dir() and p.name.startswith("track_b_diagnostic_")],
        reverse=True,
    )
    return names


def _load_json(path: Path) -> Any:
    """Load a JSON file, return None on missing/parse error."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _archive_summary_card(ts: str) -> dict[str, Any]:
    """Build a summary card dict for one timestamp archive."""
    archive_dir = _GEN3_BASE / ts
    config = _load_json(archive_dir / "config.json") or {}
    rerank_data = _load_json(archive_dir / "finite_stroke_rerank.json")

    # Extract top-1 from ranked list
    top1: dict[str, Any] | None = None
    if rerank_data and isinstance(rerank_data.get("ranked"), list) and rerank_data["ranked"]:
        top1 = rerank_data["ranked"][0]

    card: dict[str, Any] = {
        "timestamp": ts,
        "seed": config.get("seed"),
        "pop_size": config.get("pop_size"),
        "n_gen": config.get("n_gen"),
        "families": config.get("families", []),
        "track_a": bool(config.get("finite_stroke_in_loop_scorer", False)),
        "has_finite_stroke_rerank": rerank_data is not None,
        "top1_candidate_id": top1.get("candidate_id") if top1 else None,
        "top1_closeness": top1.get("closeness_to_target") if top1 else None,
        "top1_signed_ratio": top1.get("finite_transform_signed_ratio") if top1 else None,
        "top1_sign_ok": top1.get("finite_transform_sign_ok") if top1 else None,
        "top1_stress_proxy_mpa": top1.get("stress_proxy_mpa") if top1 else None,
        "top1_bending_stress_in_plane_mpa": (
            top1.get("bending_stress_proxy_in_plane_mpa") if top1 else None
        ),
    }
    return card


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

@router.get("/api/gen3/archives")
def list_archives() -> dict[str, Any]:
    """Return summary cards for all timestamp archives, newest first."""
    timestamps = _ts_archives()
    cards = []
    for ts in timestamps:
        try:
            cards.append(_archive_summary_card(ts))
        except Exception as exc:
            cards.append({"timestamp": ts, "error": str(exc)})
    return {"archives": cards, "count": len(cards)}


@router.get("/api/gen3/archives/{ts}")
def archive_detail(ts: str) -> dict[str, Any]:
    """Return full finite_stroke_rerank.json ranked list + config for one archive."""
    archive_dir = _archive_dir(ts)

    config = _load_json(archive_dir / "config.json") or {}
    rerank = _load_json(archive_dir / "finite_stroke_rerank.json")
    gate1 = _load_json(archive_dir / "gate1_evaluation.json")

    ranked = rerank.get("ranked", []) if rerank else []

    # Determine which candidates have Track-B diagnostic outputs
    tb_dirs = _track_b_dirs()
    candidates_with_tb: dict[str, list[str]] = {}
    for tb_dir_name in tb_dirs:
        tb_path = _GEN3_BASE / tb_dir_name
        for f in tb_path.iterdir():
            if f.suffix == ".json" and f.stem != "summary":
                # Per-candidate files are named like
                # lever_then_lever_cand_0092_seed42.json
                # or lever_then_lever_cand_0092_seed42__<ts>.json
                stem = f.stem
                # Extract candidate_id from stem: strip trailing _seed<N>[__<ts>] parts
                parts = stem.split("_seed")
                if len(parts) >= 2:
                    cand_id_raw = parts[0]
                    # cand_id_raw is like "lever_then_lever_cand_0092"
                    if cand_id_raw not in candidates_with_tb:
                        candidates_with_tb[cand_id_raw] = []
                    candidates_with_tb[cand_id_raw].append(tb_dir_name)

    # Annotate each ranked entry with Track-B availability
    annotated: list[dict] = []
    for entry in ranked:
        cid = entry.get("candidate_id", "")
        e = dict(entry)
        e["track_b_diagnostic_dirs"] = sorted(set(candidates_with_tb.get(cid, [])))
        annotated.append(e)

    # Track B leaderboard fields (Day 44 reviewer F1, 2026-05-09).
    ranked_track_b_stress = rerank.get("ranked_track_b_stress", []) if rerank else []
    ranked_track_b_near_target_subyield = (
        rerank.get("ranked_track_b_near_target_subyield", []) if rerank else []
    )
    track_b_summary = rerank.get("track_b_summary", {}) if rerank else {}

    return {
        "timestamp": ts,
        "config": config,
        "ranked": annotated,
        "ranked_track_b_stress": ranked_track_b_stress[:10],  # top-10
        "ranked_track_b_near_target_subyield": ranked_track_b_near_target_subyield,
        "track_b_summary": track_b_summary,
        "gate1": gate1,
        "has_track_a": bool(config.get("finite_stroke_in_loop_scorer", False)),
        "track_b_active": bool(track_b_summary.get("track_b_active", False)),
    }


@router.get("/api/gen3/archives/{ts}/candidates/{candidate_id}")
def candidate_detail(ts: str, candidate_id: str) -> dict[str, Any]:
    """Return architecture.json + rerank entry for a specific candidate."""
    archive_dir = _archive_dir(ts)
    cand_dir = _path_inside(archive_dir / "candidates", candidate_id)
    if cand_dir is None:
        raise HTTPException(
            status_code=404,
            detail=f"Candidate {candidate_id} not found in archive {ts}",
        )
    arch_path = cand_dir / "architecture.json"
    architecture = _load_json(arch_path) if arch_path.exists() else None

    # Find entry in rerank
    rerank = _load_json(archive_dir / "finite_stroke_rerank.json")
    rerank_entry: dict | None = None
    if rerank:
        for entry in rerank.get("ranked", []):
            if entry.get("candidate_id") == candidate_id:
                rerank_entry = entry
                break

    # Track-B diagnostic files for this candidate
    tb_diagnostics: list[dict] = []
    for tb_dir_name in _track_b_dirs():
        tb_path = _GEN3_BASE / tb_dir_name
        for f in tb_path.iterdir():
            if f.suffix == ".json" and f.stem != "summary":
                stem = f.stem
                parts = stem.split("_seed")
                if len(parts) >= 2 and parts[0] == candidate_id:
                    diag_data = _load_json(f)
                    tb_diagnostics.append({
                        "diagnostic_dir": tb_dir_name,
                        "file": f.name,
                        "data": diag_data,
                    })

    if architecture is None and rerank_entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"Candidate {candidate_id} not found in archive {ts}",
        )

    return {
        "timestamp": ts,
        "candidate_id": candidate_id,
        "architecture": architecture,
        "rerank_entry": rerank_entry,
        "track_b_diagnostics": tb_diagnostics,
    }


@router.get("/api/gen3/track_b_diagnostics")
def list_track_b_diagnostics() -> dict[str, Any]:
    """List all track_b_diagnostic_* directories with rollup verdicts."""
    dirs = _track_b_dirs()
    summaries = []
    for d in dirs:
        summary_path = _GEN3_BASE / d / "summary.json"
        summary = _load_json(summary_path)
        candidates_listed: list[str] = []
        tb_path = _GEN3_BASE / d
        for f in tb_path.iterdir():
            if f.suffix == ".json" and f.stem != "summary":
                candidates_listed.append(f.stem)
        summaries.append({
            "name": d,
            "rollup_verdict": summary.get("rollup_verdict") if summary else None,
            "candidates": sorted(candidates_listed),
            "summary": summary,
        })
    return {"diagnostics": summaries, "count": len(summaries)}


@router.get("/api/gen3/track_b_diagnostics/{ts_suffix}")
def track_b_diagnostic_detail(ts_suffix: str) -> dict[str, Any]:
    """Return summary + all per-candidate JSONs for a track_b_diagnostic directory."""
    if not _plain_id(ts_suffix):
        raise HTTPException(status_code=404, detail=f"Diagnostic not found: {ts_suffix}")
    dir_name = ts_suffix if ts_suffix.startswith("track_b") else f"track_b_diagnostic_{ts_suffix}"
    tb_path = _path_inside(_GEN3_BASE, dir_name)
    if tb_path is None or not tb_path.is_dir():
        raise HTTPException(status_code=404, detail=f"Diagnostic not found: {dir_name}")

    summary = _load_json(tb_path / "summary.json")
    candidates = {}
    for f in sorted(tb_path.iterdir()):
        if f.suffix == ".json" and f.stem != "summary":
            candidates[f.stem] = _load_json(f)

    return {
        "name": dir_name,
        "summary": summary,
        "candidates": candidates,
    }


# ---------------------------------------------------------------------------
# Static HTML pages
# ---------------------------------------------------------------------------

@router.get("/gen3/about", response_class=HTMLResponse)
def gen3_about() -> HTMLResponse:
    """Serve the in-UI documentation page (rendered from docs_ui/about.md)."""
    md_path = _DOCS_UI_DIR / "about.md"
    if md_path.exists():
        md_text = md_path.read_text(encoding="utf-8")
    else:
        md_text = "# Documentation not found\n\nThe file `docs_ui/about.md` is missing."
    body_html = _md_to_html(md_text)
    page = _STATIC_DIR / "gen3_about.html"
    if page.exists():
        return page_response(page)
    return html_response(_build_about_page(body_html))


@router.get("/gen3/", response_class=HTMLResponse)
def gen3_index() -> HTMLResponse:
    page = _STATIC_DIR / "gen3.html"
    if not page.exists():
        raise HTTPException(status_code=404, detail="gen3.html not found")
    return page_response(page)


# ---------------------------------------------------------------------------
# About page HTML builder (used if static gen3_about.html not present)
# ---------------------------------------------------------------------------

def _build_about_page(body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Flexure Designer — About / Docs</title>
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 14px;
    background: #0f1117;
    color: #e2e8f0;
    min-height: 100vh;
    display: flex;
    flex-direction: column;
  }}
  header {{
    background: #1a1d27;
    border-bottom: 1px solid #2d3147;
    padding: 14px 24px;
    display: flex;
    align-items: baseline;
    gap: 16px;
  }}
  header h1 {{ font-size: 18px; font-weight: 700; color: #a78bfa; }}
  nav a {{
    color: #94a3b8; text-decoration: none; font-size: 13px;
    padding: 4px 10px; border-radius: 4px;
  }}
  nav a:hover {{ background: #2d3147; color: #e2e8f0; }}
  main {{
    max-width: 860px;
    margin: 0 auto;
    padding: 32px 24px;
    flex: 1;
  }}
  /* Markdown rendered content */
  main h1 {{ font-size: 22px; font-weight: 700; color: #a78bfa; margin: 0 0 18px; }}
  main h2 {{ font-size: 17px; font-weight: 700; color: #c4b5fd; margin: 28px 0 10px; border-bottom: 1px solid #2d3147; padding-bottom: 6px; }}
  main h3 {{ font-size: 15px; font-weight: 600; color: #ddd6fe; margin: 18px 0 8px; }}
  main p {{ line-height: 1.7; color: #cbd5e1; margin-bottom: 12px; }}
  main ul, main ol {{ padding-left: 22px; margin-bottom: 12px; }}
  main li {{ line-height: 1.65; color: #cbd5e1; margin: 3px 0; }}
  main code {{
    font-family: "SF Mono", "Fira Code", monospace; font-size: 12px;
    background: #1e2235; border: 1px solid #2d3147; border-radius: 3px;
    padding: 1px 5px; color: #7dd3fc;
  }}
  main pre {{
    background: #1e2235; border: 1px solid #2d3147; border-radius: 6px;
    padding: 14px 16px; overflow-x: auto; margin-bottom: 14px;
  }}
  main pre code {{ background: none; border: none; padding: 0; }}
  main table {{ border-collapse: collapse; width: 100%; margin-bottom: 14px; }}
  main th {{
    background: #1e2235; border: 1px solid #2d3147;
    padding: 7px 12px; text-align: left; color: #94a3b8; font-size: 12px;
    text-transform: uppercase; letter-spacing: 0.05em;
  }}
  main td {{ border: 1px solid #2d3147; padding: 7px 12px; color: #cbd5e1; }}
  main tr:nth-child(even) td {{ background: #11141d; }}
  main hr {{ border: none; border-top: 1px solid #2d3147; margin: 24px 0; }}
  main strong {{ color: #f1f5f9; font-weight: 600; }}
  main a {{ color: #818cf8; }}
  main a:hover {{ color: #a5b4fc; }}
</style>
</head>
<body>
<header>
  <h1>Flexure Designer</h1>
  <nav>
    <a href="/">Gen 1</a>
    <a href="/gen2/">Gen 2</a>
    <a href="/v2a/">V2(a)</a>
    <a href="/gen3/">Gen 3 Browser</a>
    <a href="/gen3/about" style="color:#a78bfa;font-weight:600;">About / Docs</a>
  </nav>
</header>
<main>
{body_html}
</main>
</body>
</html>"""
