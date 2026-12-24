"""Run strict Python checks, allowing only recorded counts per diagnostic code."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "quality-baseline.json"


def diagnostics(tool, *args):
    result = subprocess.run(
        [sys.executable, "-m", tool, *args], cwd=ROOT, text=True, stdout=subprocess.PIPE
    )
    if result.returncode not in (0, 1) or (result.returncode and not result.stdout.strip()):
        raise SystemExit(f"{tool} did not complete (exit {result.returncode})")
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="replace the reviewed counts")
    args = parser.parse_args()
    reports = {
        "ruff": diagnostics("ruff", "check", ".", "--output-format=json-lines"),
        "mypy": diagnostics("mypy", "src", "--platform=linux", "--output=json"),
    }
    counts = {
        tool: Counter(
            item["code"] or "other" for item in items if item.get("severity", "error") == "error"
        )
        for tool, items in reports.items()
    }
    if args.record:
        BASELINE.write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return 0
    limits = json.loads(BASELINE.read_text(encoding="utf-8"))
    failed = False
    for tool, current in counts.items():
        excess = current - Counter(limits[tool])
        print(f"{tool}: {current.total()} diagnostics, {excess.total()} above baseline")
        if excess:
            failed = True
            for code, number in sorted(excess.items()):
                print(f"{tool} {code} increased by {number}")
            for item in reports[tool]:
                if item["code"] in excess:
                    path = item.get("file") or item.get("filename")
                    line = item.get("line") or item.get("location", {}).get("row")
                    print(f"{path}:{line} {item['code']} {item['message']}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
