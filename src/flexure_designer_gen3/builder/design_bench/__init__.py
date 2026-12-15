"""design_bench: requirements + fail-closed scorecard data model (task A1).

evaluate() lives in a later task (A2); this package currently holds the types only.
"""
from flexure_designer_gen3.builder.design_bench.requirements import (  # noqa: F401
    KINEMATIC_CLASSES, MultiDofContract, Requirements,
)
from flexure_designer_gen3.builder.design_bench.scorecard import (  # noqa: F401
    DesignScorecard, Diagnostic, FIDELITY_KINDS, Num, TIERS, VERDICTS, validate_fidelity,
)
