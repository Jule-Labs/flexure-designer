"""Explicit wiring of FEA boundary conditions and measurement DOFs.

Today's `evaluate_candidate` in :mod:`flexure_designer.analysis` hardcodes:

* ``fixed_mount`` is the implicit clamp,
* ``actuator_pad`` is the implicit input,
* ``moving_platform`` is the implicit output.

This module factors that wiring out into explicit
:class:`Port` and :class:`AnalysisCase` dataclasses. The current single-output
behaviour is preserved by :meth:`AnalysisCase.from_spec`, which constructs the
default analysis case from a :class:`flexure_designer.spec.Spec`.

Why this matters
----------------
Making the wiring explicit opens the door to:

* multi-output (parallel-jaw grippers, dual-output kinematic stages,
  differential mechanisms) — ``output`` becomes ``tuple[Port, ...]``;
* multi-input (dual-actuator differentials);
* explicit ``theta_z`` measurements as regular ports (rather than special-
  cased branches in the load/measurement helpers);
* arbitrary parasitic measurement points (pinned plates etc).

The output field is singular today; the migration to ``tuple[Port, ...]`` is
a small, mechanical follow-up once a downstream consumer needs it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from flexure_designer.spec import Spec

DOF = Literal["x", "y", "theta_z"]
_VALID_DOFS: tuple[str, ...] = ("x", "y", "theta_z")


@dataclass(frozen=True)
class Port:
    """A named region + DOF coupling used as a load source or measurement point.

    Parameters
    ----------
    region:
        Spec region name, e.g. ``"fixed_mount"``, ``"actuator_pad"``,
        ``"moving_platform"``, ``"moving_platform_2"``.
    dof:
        One of ``"x"``, ``"y"``, ``"theta_z"``.

    For the clamped (fixed) port today the ``dof`` field is informational:
    :func:`evaluate_candidate` clamps **all** DOFs of every node inside
    ``region``. The field is kept so future per-DOF clamping (e.g. roller
    supports, pinned plates) is a non-breaking extension.
    """

    region: str
    dof: DOF

    def __post_init__(self) -> None:
        if self.dof not in _VALID_DOFS:
            raise ValueError(
                f"Port.dof must be one of {_VALID_DOFS!r}, got {self.dof!r}"
            )
        if not isinstance(self.region, str) or not self.region:
            raise ValueError(
                f"Port.region must be a non-empty str, got {self.region!r}"
            )


@dataclass(frozen=True)
class AnalysisCase:
    """Explicit specification of which regions are clamped, loaded, and measured.

    Today the codebase hardcodes::

        fixed     = Port("fixed_mount",     "x")          # all DOFs clamped; dof is informational
        input     = Port("actuator_pad",    actuator_dof)
        output    = Port("moving_platform", intended_dof)
        parasitic = (Port("moving_platform", perpendicular_dof), ...)

    This dataclass makes the wiring explicit, enabling multi-output (grippers,
    differential mechanisms) and explicit ``theta_z`` measurement without any
    special casing in the FEA driver.

    Notes
    -----
    ``output`` is singular today; it will become ``tuple[Port, ...]`` in the
    multi-output follow-up. Keeping it scalar avoids touching every call site
    in the current refactor.
    """

    fixed: Port
    input: Port
    output: Port
    parasitic: tuple[Port, ...]

    @classmethod
    def from_spec(cls, spec: Spec) -> AnalysisCase:
        """Construct the default analysis case from ``spec.regions`` + ``spec.motion``.

        Mirrors the legacy ``evaluate_candidate`` behaviour:

        * ``fixed``      → ``fixed_mount`` (all DOFs clamped; ``dof="x"`` placeholder).
        * ``input``      → ``actuator_pad`` with ``spec.motion.actuator_dof``.
        * ``output``     → ``moving_platform`` with ``spec.motion.intended_dof``.
        * ``parasitic``  → moving_platform measurements in the two DOFs other
          than the intended one. For ``intended_dof == "x"`` the parasitic
          DOFs are ``("y", "theta_z")``; ``"y"`` → ``("x", "theta_z")``;
          ``"theta_z"`` → ``("x", "y")``.
        """
        # Local import keeps `flexure_designer.core` importable without
        # pulling in pydantic-validated Spec when not needed (tests etc).
        from flexure_designer.spec import Spec

        if not isinstance(spec, Spec):
            raise TypeError(
                f"AnalysisCase.from_spec expects a Spec, got "
                f"{type(spec).__name__}"
            )

        actuator_dof = spec.motion.actuator_dof
        intended_dof = spec.motion.intended_dof

        # Parasitic = the two DOFs other than the intended one. For a planar
        # translational intended DOF, the perpendicular translation plus
        # theta_z. For theta_z intended, both translations.
        if intended_dof == "x":
            parasitic_dofs: tuple[DOF, ...] = ("y", "theta_z")
        elif intended_dof == "y":
            parasitic_dofs = ("x", "theta_z")
        else:  # theta_z
            parasitic_dofs = ("x", "y")

        return cls(
            fixed=Port(region="fixed_mount", dof="x"),
            input=Port(region="actuator_pad", dof=actuator_dof),
            output=Port(region="moving_platform", dof=intended_dof),
            parasitic=tuple(
                Port(region="moving_platform", dof=d) for d in parasitic_dofs
            ),
        )
