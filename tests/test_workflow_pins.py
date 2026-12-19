"""Every GitHub Action used by CI is pinned to a full commit SHA (issue #97).

A tag such as ``v4`` can be moved to other code; a 40-character commit SHA
cannot. The version is kept as a trailing comment so a reader (and an
update tool) can still see which release the SHA belongs to.
"""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<ref>\S+)(?P<rest>.*)$")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"^\s+#\s*v\d+(\.\d+)*\s*$")


def _uses_lines():
    files = sorted(WORKFLOWS.glob("*.y*ml"))
    assert files, f"no workflow files found in {WORKFLOWS}"
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            match = USES.match(line)
            if match:
                yield f"{path.name}:{number}", match["ref"], match["rest"]


def test_workflows_use_actions():
    assert list(_uses_lines()), "expected at least one `uses:` line"


def test_every_action_is_pinned_to_a_commit_sha_with_version_comment():
    problems = []
    for where, ref, rest in _uses_lines():
        if ref.startswith("./") or ref.startswith("docker://"):
            continue
        if not PINNED.match(ref):
            problems.append(f"{where}: {ref} is not pinned to a 40-character commit SHA")
        elif not VERSION_COMMENT.match(rest):
            problems.append(f"{where}: {ref} has no '# vX.Y.Z' version comment")
    assert not problems, "\n".join(problems)
