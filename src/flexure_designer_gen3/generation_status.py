"""Exit code shared by the tree proposer CLI and the generation gallery."""

# Distinct from Python exceptions (1) and argparse errors (2). The CLI still
# signals that no candidate passed, but the gallery can display the report.
NO_VERIFIED_CANDIDATE = 3
