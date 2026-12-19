"""Assemble web/dist/: pages, static assets, wheels manifest and the browser runtime.

Called by web/build.sh after the wheels are in ``<dist>/wheels``.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

SOURCE_URL = "https://github.com/Jule-Labs/flexure-designer"
# URL path -> page in src/flexure_designer_gen3/static (as the FastAPI routes serve them).
PAGES = {
    "index.html": "builder.html",
    "builder/index.html": "builder.html",
    "studio/index.html": "studio.html",
    "stage/index.html": "stage.html",
}


def _commit(root: Path) -> str:
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _footer(commit: str, source_url: str) -> str:
    link = html.escape(source_url, quote=True)
    return (
        '<footer class="fd-web-footer">Flexure Designer, browser preview. '
        "Runs on your computer in WebAssembly (Pyodide); nothing is uploaded. "
        "Plate meshes come from a pure-Python mesher, not gmsh: confirm a design "
        "with the desktop app before cutting it. "
        'Free software under the <a href="/LICENSE.txt">GNU GPL v3</a>. '
        f'<a href="{link}">Source code</a> (build {html.escape(commit)}).</footer>'
    )


# Controls that only work in the desktop app, relabelled in the preview's pages. The new
# button has no id, so the page's own lock and unlock code cannot enable it again.
PREVIEW_EDITS = {
    "builder.html": [(
        '<button class="gnr-start-btn" id="gnr-start-btn" onclick="startGenerateRun()">'
        "Start run (LLM proposer)</button>",
        '<button class="gnr-start-btn" type="button" disabled title="The AI proposer calls an '
        'external service from the desktop app. Use Compact (templates) here.">'
        "AI proposer: desktop app only</button>",
    )],
}


def preview_page(source: str, text: str) -> str:
    for old, new in PREVIEW_EDITS.get(source, ()):
        if text.count(old) != 1:
            raise SystemExit(f"{source}: expected one {old[:60]!r}; update PREVIEW_EDITS")
        text = text.replace(old, new)
    return text


def _page(text: str, footer: str) -> str:
    head = (
        '<link rel="stylesheet" href="/static/fd-web.css">\n'
        '<script src="/static/fd-shim.js"></script>\n'
    )
    if "<head>" not in text or "</body>" not in text:
        raise SystemExit("page without <head> or </body>")
    text = text.replace("<head>", "<head>\n" + head, 1)
    # The last </body>: builder.html also writes "</body>" inside a script string.
    end = text.rindex("</body>")
    return text[:end] + footer + "\n" + text[end:]


def _runtime_zip(root: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted((root / "web" / "py" / "flexure_web").glob("*.py")):
            zf.write(path, f"flexure_web/{path.name}")
    return buf.getvalue()


def _wheel_key(name: str) -> str:
    return name.split("-", 1)[0].lower().replace("-", "_")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--dist", type=Path, required=True)
    ap.add_argument("--pyodide", required=True)
    ap.add_argument("--source-url", default=SOURCE_URL)
    args = ap.parse_args()
    root, dist = args.root, args.dist
    # Rebuild everything except the downloaded wheels.
    for item in dist.iterdir():
        if item.name != "wheels":
            shutil.rmtree(item) if item.is_dir() else item.unlink()

    static = dist / "static"
    shutil.copytree(root / "src" / "flexure_designer_gen3" / "static", static)
    shutil.copytree(root / "web" / "src" / "static", static, dirs_exist_ok=True)

    footer = _footer(_commit(root), args.source_url)
    for target, source in PAGES.items():
        out = dist / target
        out.parent.mkdir(parents=True, exist_ok=True)
        page = (root / "src" / "flexure_designer_gen3" / "static" / source).read_text("utf-8")
        out.write_text(_page(preview_page(source, page), footer), "utf-8")

    data = _runtime_zip(root)
    runtime = f"flexure_web-{hashlib.sha256(data).hexdigest()[:12]}.zip"
    (dist / "py").mkdir()
    (dist / "py" / runtime).write_bytes(data)

    (dist / "wheels" / ".gitignore").unlink(missing_ok=True)  # written by uv build
    wheels = {_wheel_key(p.name): p.name for p in sorted((dist / "wheels").glob("*.whl"))}
    manifest = {
        "pyodide": args.pyodide,
        "indexURL": f"https://cdn.jsdelivr.net/pyodide/v{args.pyodide}/full/",
        "runtime": runtime,
        "wheels": wheels,
    }
    (static / "fd-manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")

    shutil.copy(root / "LICENSE", dist / "LICENSE.txt")
    shutil.copy(root / "web" / "src" / "_headers", dist / "_headers")


if __name__ == "__main__":
    main()
