"""TDD: every port in the MODULE_REGISTRY must have a non-empty display_name.

Part B spec: after adding display_name: str = "" to PortSpec and setting it on
all registered primitives, this test must pass.
"""
from __future__ import annotations

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY


def test_every_port_has_nonempty_display_name() -> None:
    """For every entry in MODULE_REGISTRY, assert every port.display_name is
    a non-empty string."""
    assert MODULE_REGISTRY, "MODULE_REGISTRY is empty — modules failed to register"
    failures: list[str] = []
    for module_id, entry in MODULE_REGISTRY.items():
        for port in entry.ports:
            if not isinstance(port.display_name, str) or not port.display_name.strip():
                failures.append(
                    f"{module_id}.{port.id}: display_name is {port.display_name!r}"
                )
    assert not failures, (
        "The following ports have empty or missing display_name:\n"
        + "\n".join(f"  {f}" for f in failures)
    )
