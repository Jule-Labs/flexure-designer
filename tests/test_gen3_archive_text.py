"""Stored gen3 archive text is escaped before it is written into the page (issue #122)."""

from __future__ import annotations

import os
import subprocess
from html.parser import HTMLParser
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "src" / "flexure_designer" / "static" / "gen3.html"
PAYLOAD = (
    '<div style="position:fixed;inset:0;z-index:99999;background:#fff;padding:2em">'
    '<a href="https://example.invalid">updated viewer</a></div>'
)

# Runs the archive renderers in gen3.html against the payload from issue #122.
_RUNNER = r"""
const fs = require("fs");
const vm = require("vm");

async function main() {
const RAW = process.env.GEN3_PAYLOAD;
const page = fs.readFileSync(process.env.GEN3_PAGE, "utf8").replace(/\r\n?/g, "\n");
const found = page.match(/<script>([\s\S]*?)<\/script>/);
if (!found) {
  console.error("gen3.html has no page script");
  process.exit(2);
}
let script = found[1].replace(/\nloadArchives\(\);\s*$/, "\n");
script += `
globalThis.__done = (async () => {
  const mark = RAW;
  _archives = [
    {
      timestamp: "1x", seed: 7, pop_size: 20, n_gen: 5, families: ["leaf"],
      track_a: true, has_finite_stroke_rerank: true, top1_candidate_id: "cand_ok",
      top1_closeness: 0.2, top1_signed_ratio: -1.25, top1_sign_ok: false,
    },
    {
      timestamp: mark, seed: mark, pop_size: mark, n_gen: mark, families: [mark],
      track_a: false, has_finite_stroke_rerank: true, top1_candidate_id: mark,
      top1_closeness: 0.125, top1_signed_ratio: 1.5, top1_sign_ok: true,
    },
  ];
  renderArchiveList();
  renderDetailMeta({
    timestamp: mark, has_track_a: false, track_b_active: false,
    config: {seed: mark, pop_size: mark, n_gen: mark, polish_top_n: mark, families: [mark, "leaf"]},
  });
  const row = {
    candidate_id: mark, family: mark, source: mark, pool_source: mark,
    closeness_to_target: 0.125, finite_transform_signed_ratio: 1.5,
    finite_transform_sign_ok: true, stress_proxy_mpa: 40,
    bending_stress_proxy_in_plane_mpa: 12, track_b_diagnostic_dirs: ["track_b_diagnostic_1"],
  };
  renderTrackBLeaderboard({
    track_b_active: true,
    ranked_track_b_stress: [row],
    ranked_track_b_near_target_subyield: [row],
    track_b_summary: {
      track_b_active: true, target_yield_mpa: 1200,
      archive_kinematic_stress_hit_count: 1,
      archive_near_target_subyield_hit_count: 0,
      rerank_pool_track_b_count: 1,
    },
  }, "1x");
  _rankedRows = [row];
  _sortCol = 3;
  _sortAsc = true;
  applySortAndRender("1x");
  renderCandidateDetail({
    candidate_id: mark, timestamp: mark,
    rerank_entry: {
      family: mark, source: mark, closeness_to_target: 0.125,
      finite_transform_signed_ratio: 1.5, finite_transform_sign_ok: true,
      arc_error_to_stroke_ratio: 0.001, max_abs_element_rotation_rad: 0.02,
      stress_proxy_mpa: 40, bending_stress_proxy_in_plane_mpa: 12,
    },
    architecture: {candidate_metadata: {parameter_values: {[mark]: mark, length_mm: 1.25}}},
    track_b_diagnostics: [{
      diagnostic_dir: mark, file: mark + ".json",
      data: {convergence_verdict: mark, hotspot_body: mark, peak_bending_stress_mpa: 12.5},
    }],
  });
  renderCandidateDetail({
    candidate_id: "cand_flex", timestamp: "1x", rerank_entry: {},
    architecture: {flexures: [{
      name: mark, family: mark, kind: "blade", params: {[mark]: mark, t_mm: 0.5},
    }]},
    track_b_diagnostics: [],
  });
  _tbLoaded = false;
  await loadTrackB();
})();
`;

const markup = [];
function element() {
  const el = {
    style: {}, dataset: {}, textContent: "",
    classList: {add() {}, remove() {}, contains: () => false},
  };
  Object.defineProperty(el, "innerHTML", {
    get() { return ""; },
    set(value) { markup.push(String(value)); },
  });
  return el;
}
const diagnostics = [
  {
    name: "track_b_diagnostic_ok", rollup_verdict: "all_same",
    candidates: ["cand_ok.json"],
    summary: {pairwise_hotspot_verdicts: [
      {a_candidate_id: "left", b_candidate_id: "right", verdict: "different-body"},
    ]},
  },
  {
    name: "track_b_diagnostic_empty", rollup_verdict: null, candidates: [], summary: null,
  },
  {
    name: RAW, rollup_verdict: RAW, candidates: [RAW + ".json"],
    summary: {pairwise_hotspot_verdicts: [
      {a_candidate_id: RAW, b_candidate_id: RAW, verdict: RAW},
    ]},
  },
];
const context = {
  RAW, console,
  document: {
    getElementById: element,
    querySelector: element,
    querySelectorAll: () => Array.from({length: 12}, element),
    addEventListener() {},
  },
  fetch: async () => ({json: async () => ({diagnostics})}),
};
vm.createContext(context);
try {
  vm.runInContext(script, context, {filename: "gen3.html"});
  await context.__done;
} catch (err) {
  console.error(err && err.stack || err);
  process.exit(1);
}
if (!markup.length) {
  console.error("renderer wrote no HTML");
  process.exit(1);
}
process.stdout.write(markup.join("\n"));
}

main().catch(err => {
  console.error(err && err.stack || err);
  process.exit(1);
});
"""


class _Markup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.attrs = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.attrs.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def _render() -> str:
    env = os.environ.copy()
    env["GEN3_PAGE"] = str(PAGE)
    env["GEN3_PAYLOAD"] = PAYLOAD
    result = subprocess.run(
        ["node", "-e", _RUNNER],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_stored_gen3_archive_text_is_not_inserted_as_html():
    html = _render()
    assert '<div style="position:fixed' not in html, "stored archive text was inserted as HTML"
    assert '<a href="https://example.invalid">' not in html
    assert "verdict-<" not in html
    parsed = _Markup()
    parsed.feed(html)
    text = "".join(parsed.text)
    assert "updated viewer" in text
    assert "position:fixed" in text
    assert "1.2500" in text
    assert "seed 7" in text
    assert "cand_ok" in text
    assert "verdict-\u2014" in html
    for _tag, attrs in parsed.attrs:
        assert "example.invalid" not in attrs.get("href", "")
        assert "position:fixed" not in attrs.get("style", "")
    classes = " ".join(attrs.get("class", "") for _, attrs in parsed.attrs)
    assert "verdict-all_same" in classes
    assert "verdict-different-body" in classes
