"""Architecture graph for Gen 3 candidates.

The architecture graph is the search unit. It compiles to a Gen 2
MultiPortProblem (linear FEA), a BeamNetwork (PRBM/triage), and a
NonlinearVerificationModel (co-rotational verifier).
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping

from flexure_designer_gen3.spec import Region

PRIMITIVE_FAMILIES: frozenset[str] = frozenset(
    {
        "parallel_blade",
        "folded_beam",
        "compound_parallelogram",
        "double_compound",
        "bridge",
        "lever",
        "rigid_link",
    }
)

COMPOSITE_FAMILIES: frozenset[str] = frozenset(
    {
        "compound_only",
        "lever_then_compound",
        "compound_then_lever",
        "lever_then_lever",
        "stacked_compound",
        "parallel_guide",
        # Day 90 first-experiment scaffold: a textbook V-arm bridge
        # displacement amplifier. Research-tier; no FAMILY_GATE_POLICY
        # entry yet (waits for kinematic-validity confirmation).
        "bridge_amplifier",
        # Day 93 first-experiment scaffold: Scott-Russell single-arm
        # linkage.  Asymmetric by construction — sidesteps the Day 90
        # bridge mirror-symmetry cancellation.  Research-tier; no
        # FAMILY_GATE_POLICY entry yet.
        "scott_russell",
        # Day 97+ M4.1: first-class compound_parallelogram carrier flexure.
        # FAMILY_GATE_POLICY entry in canonical_seed_pool.py; policy-level
        # gates wired (Task 4 / commit 64bf8c7). Factory dispatch wired in
        # families.py (Task B / M4.1).
        "compound_parallelogram",
        # M5 (2026-05-15): bridge_compound_v0 — two angled
        # compound-parallelogram arms converging on a central output bar.
        # Consumes compound_parallelogram_v0b as a sub-primitive
        # conceptually; the factory uses lower-level primitives
        # (compute_blade_offsets, rigid_link with waypoints) directly.
        # SCAFFOLD-TIER ONLY per FAMILY_GATE_POLICY entry; no canonical
        # promotion. Spec: bridge_compound_v0_spec().
        "bridge_compound",
        # M5-v1 P-α diagnostic (2026-05-15): bridge_compound_v1 — two-stage
        # M2 toggle-bridge per the Rev 3 sketch (commit 3983251). Distinct
        # family from bridge_compound (v0); v0 stays as captured-negative
        # reference. SCAFFOLD-TIER ONLY, no canonical promotion. The M5-v1-2.5
        # kinematic smoke is the load-bearing stop-gate; FAMILY_GATE_POLICY
        # entry deferred until smoke is reviewed. Spec:
        # bridge_compound_v1_spec().
        "bridge_compound_v1",
    }
)

VALID_FAMILY_IDS: frozenset[str] = PRIMITIVE_FAMILIES | COMPOSITE_FAMILIES

KINEMATIC_ROLE: Mapping[str, Literal["translational", "rotational"]] = MappingProxyType(
    {
        "parallel_blade": "translational",
        "folded_beam": "translational",
        "compound_parallelogram": "translational",
        "double_compound": "translational",
        "bridge": "translational",  # also a transform but kinematically translational
        "lever": "rotational",
    }
)


@dataclass(frozen=True)
class RigidBodyNode:
    name: str
    role: Literal["mount", "input", "carrier", "output", "grounded_reaction"]
    region_hint: Region | None


@dataclass(frozen=True)
class FlexureEdge:
    name: str
    source: str
    target: str
    family: Literal[
        "parallel_blade",
        "folded_beam",
        "compound_parallelogram",
        "double_compound",
        "bridge",
        "lever",
        "rigid_link",
    ]
    params: Mapping[str, float]
    # Day 83 (Q49 b reviewer F1 + F2): subset of params that NSGA-II is
    # allowed to mutate. None (default) = all params searchable, preserving
    # pre-Day-83 behavior for every existing family. () = empty tuple = no
    # params searchable (rigid coupler — search treats edge as fixed).
    # ("blade_thickness_mm", "n_blade_pairs") = only those two params
    # searchable (compliant blade with diagnostic-only blade_length_mm /
    # blade_spacing_mm frozen at factory defaults). Frozen params are
    # carried through GenomeBundle.frozen_params and merged back at
    # decode time.
    genome_active_params: tuple[str, ...] | None = None
    # Q-CP-1 Option B (2026-05-14): for rigid_link edges, optional polyline
    # of waypoints between source and target. Each (x, y) is in mm.
    # Empty = straight chord. Frozen at factory construction time; not
    # subject to NSGA-II mutation. Serialized as a JSON list of two-element
    # lists by the search.py encode/decode + archive paths (Tasks A5/A7).
    waypoints: tuple[tuple[float, float], ...] = ()
    # Q-CP-1 Option B (2026-05-14): for bilateral-symmetric mount_anchor
    # layouts, names the primary edge this edge mirrors. The decoder
    # (Task A6) copies the primary's active-parameter values onto this
    # edge after the standard decode pass. None = no mirroring (default).
    # Serialized verbatim by the GenomeBundle (Task A5) + archive
    # (Task A7) round-trips.
    mirror_of: str | None = None


@dataclass(frozen=True)
class ArchitectureCandidate:
    family_id: str
    bodies: tuple[RigidBodyNode, ...]
    flexures: tuple[FlexureEdge, ...]
    symmetry: Literal["none", "x", "y", "xy"]
    global_params: Mapping[str, float]

    def _replace_family_id(self, family_id: str) -> "ArchitectureCandidate":
        return ArchitectureCandidate(
            family_id=family_id,
            bodies=self.bodies,
            flexures=self.flexures,
            symmetry=self.symmetry,
            global_params=self.global_params,
        )

    def _replace_bodies(self, bodies: tuple["RigidBodyNode", ...]) -> "ArchitectureCandidate":
        return ArchitectureCandidate(
            family_id=self.family_id,
            bodies=bodies,
            flexures=self.flexures,
            symmetry=self.symmetry,
            global_params=self.global_params,
        )


def validate_candidate(candidate: ArchitectureCandidate) -> None:
    """Raise ValueError if the candidate is malformed.

    Validates: known family_id, no edges to unknown bodies, no duplicate
    body names, every edge family is a primitive.
    """
    if candidate.family_id not in VALID_FAMILY_IDS:
        raise ValueError(
            f"unknown family_id '{candidate.family_id}'; "
            f"expected one of {sorted(VALID_FAMILY_IDS)}"
        )
    body_names = {body.name for body in candidate.bodies}
    if len(body_names) != len(candidate.bodies):
        raise ValueError("duplicate body names")
    for edge in candidate.flexures:
        if edge.family not in PRIMITIVE_FAMILIES:
            raise ValueError(f"edge '{edge.name}' has non-primitive family '{edge.family}'")
        if edge.source not in body_names:
            raise ValueError(f"edge '{edge.name}' references unknown body '{edge.source}'")
        if edge.target not in body_names:
            raise ValueError(f"edge '{edge.name}' references unknown body '{edge.target}'")


def compatible_primitives(family: str) -> frozenset[str]:
    """Topology-slot compatibility: same kinematic role can swap.

    Used by mutation operator to decide which primitives can replace a
    slot during topology mutation.
    """
    role = KINEMATIC_ROLE.get(family)
    if role is None:
        return frozenset()
    return frozenset(name for name, r in KINEMATIC_ROLE.items() if r == role)
