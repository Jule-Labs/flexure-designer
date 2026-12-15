"""Loader for the labeled manufacturability corpus (the gate's correctness harness)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_PACKAGED = Path(__file__).with_name("_fixtures")
_ROOT = _PACKAGED if _PACKAGED.is_dir() else Path(__file__).resolve().parents[3]
_MANIFEST = _ROOT / "docs/experiments/artifacts/manufacturability-corpus/corpus.json"


@dataclass(frozen=True)
class CorpusEntry:
    id: str
    tree: dict            # raw fixture dict: a proposer tree, OR a builder
                          # Composition dict when ``format == "composition"``
    process: str
    label: str
    expected_checks: tuple[str, ...]
    notes: str = ""
    format: str = "tree"  # "tree" (expand_tree) | "composition" (composition_from_dict)

    def build_comp(self):
        """Build the gate-ready Composition from this entry's fixture."""
        if self.format == "composition":
            from flexure_designer_gen3.builder.composition import (  # noqa: PLC0415
                composition_from_dict,
            )
            return composition_from_dict(self.tree)
        from flexure_designer_gen3.builder.tree import (  # noqa: PLC0415
            expand_tree, tree_from_dict,
        )
        return expand_tree(tree_from_dict(self.tree))


def load_corpus(manifest: Path | None = None) -> list[CorpusEntry]:
    path = manifest or _MANIFEST
    data = json.loads(path.read_text())
    out: list[CorpusEntry] = []
    for e in data.get("entries", []):
        tree = json.loads((_ROOT / e["tree_path"]).read_text())
        out.append(CorpusEntry(
            id=e["id"], tree=tree, process=e.get("process", "wire_edm"),
            label=e["label"], expected_checks=tuple(e.get("expected_checks", [])),
            notes=e.get("notes", ""), format=e.get("format", "tree"),
        ))
    return out
