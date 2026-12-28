"""Group small Evolve reducer compositions by module and anchor connectivity."""

import argparse
import json
from collections import Counter
from pathlib import Path

from .composition import Composition, composition_from_json
from .connectivity import build_connectivity_graph, check_port_connectivity
from .design_bench.pilot_baselines import (
    s6_floating_stage_negative_example,
    s6_reference_two_lever_guided,
)
from .registry import MODULE_REGISTRY

_Graph = tuple[dict[str, str], dict[str, set[str]]]


def _graph(comp: Composition, issues: list[str] | None = None) -> _Graph:
    """Collapse port contacts to undirected links between distinct owners."""
    labels = {m.instance_id: "module:" + m.module_id for m in comp.modules}
    labels.update({a.id: "anchor:" + a.role for a in comp.anchors})
    if len(labels) != len(comp.modules) + len(comp.anchors):
        raise ValueError("Duplicate module or anchor IDs.")
    if any(not key or "." in key for key in labels):
        raise ValueError("Use nonempty IDs without port separators.")
    if any(m.module_id not in MODULE_REGISTRY for m in comp.modules):
        raise ValueError("Unknown module type.")
    graph = build_connectivity_graph(comp)
    if issues is None and graph.connection_warnings:
        raise ValueError("; ".join(graph.connection_warnings))
    if issues is not None:
        problems, warnings = check_port_connectivity(comp, graph)
        issues.extend(problems)
        issues.extend(warnings)
        for anchor in comp.anchors:
            if anchor.role == "mount" and not any("." in ref for ref in graph.neighbors(anchor.id)):
                issues.append(f"Mount {anchor.id!r} has no connection to a module port.")
    for module in comp.modules:
        entry = MODULE_REGISTRY[module.module_id]
        if any(f"{module.instance_id}.{port.id}" not in graph.nodes for port in entry.ports):
            raise ValueError(f"Unresolved module or port on {module.instance_id}.")
        if issues is not None and module.module_id == "fixed_guided_blade":
            for port in entry.ports:
                ref = f"{module.instance_id}.{port.id}"
                has_external_contact = any(
                    neighbor.partition(".")[0] != module.instance_id
                    for neighbor in graph.neighbors(ref)
                )
                if not has_external_contact:
                    issues.append(
                        f"Port {ref!r} on fixed_guided_blade has no connection "
                        "to another module or anchor."
                    )
    neighbors: dict[str, set[str]] = {key: set() for key in labels}

    def endpoint(owner: str, ref: str) -> str:
        # Attach external links to a named lever port. Other ends are interchangeable.
        if labels[owner] != "module:lever":
            return owner
        labels[ref] = "lever-port:" + ref.partition(".")[2]
        neighbors.setdefault(ref, set()).add(owner)
        neighbors[owner].add(ref)
        return ref

    for left, right in graph.edges:
        a, b = left.partition(".")[0], right.partition(".")[0]
        if a != b:
            a, b = endpoint(a, left), endpoint(b, right)
            neighbors[a].add(b)
            neighbors[b].add(a)
    return labels, neighbors


def same_family(a: Composition, b: Composition) -> bool:
    """Find an exact type- and role-preserving bijection for small candidate graphs."""
    return _match(_graph(a), _graph(b))


def _match(a: _Graph, b: _Graph) -> bool:
    left, adj = a
    right, other = b
    if Counter(left.values()) != Counter(right.values()):
        return False

    # Neighborhood labels prune candidates. Only a complete adjacency match counts.
    left_neighbors = {u: Counter(left[n] for n in adj[u]) for u in left}
    right_neighbors = {v: Counter(right[n] for n in other[v]) for v in right}
    choices = {
        u: [v for v in right if right[v] == left[u] and left_neighbors[u] == right_neighbors[v]]
        for u in left
    }
    matched: dict[str, str] = {}

    def search() -> bool:
        if len(matched) == len(left):
            return True
        u = min(
            left.keys() - matched.keys(),
            key=lambda k: (len(choices[k]), -len(adj[k] & matched.keys()), k),
        )
        for v in choices[u]:
            if v in matched.values():
                continue
            if all((x in adj[u]) == (y in other[v]) for x, y in matched.items()):
                matched[u] = v
                if search():
                    return True
                del matched[u]
        return False

    return search()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidates", type=Path, nargs="*", help="Builder composition JSON files")
    args = parser.parse_args()
    groups: list[list[str]] = []
    representatives: list[_Graph] = []
    connectivity_issues = {}
    try:
        cases = [
            ("platform drive", s6_reference_two_lever_guided()),
            ("intermediate drive", s6_floating_stage_negative_example()),  # type: ignore[no-untyped-call]
        ]
        for path in args.candidates:
            cases.append((str(path), composition_from_json(path.read_text(encoding="utf-8"))))
        for name, comp in cases:
            issues: list[str] = []
            graph = _graph(comp, issues)
            connectivity_issues[name] = issues
            for index, base in enumerate(representatives):
                if _match(base, graph):
                    groups[index].append(name)
                    break
            else:
                representatives.append(graph)
                groups.append([name])
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps({"families": groups, "connectivity_issues": connectivity_issues}, indent=2))


if __name__ == "__main__":
    main()
