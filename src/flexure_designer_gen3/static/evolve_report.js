// A results snapshot has one row per trial, even for survivors retained across generations.
function evolveGuideReport(run) {
  return {
    format: "flexure-designer-evolve-report",
    version: 1,
    units: {widths: "mm", force: "N", stress: "MPa", drift: "%", tilt: "µrad",
      travel_mm: "mm", error: "mm", minimum: "mm", k_cross: "N/mm", k_z: "N/mm", k_travel: "N/mm"},
    params: run.params,
    generations: run.steps.map(({generation, survivors}) => ({generation, survivors})),
    trials: Array.from(run.rows.values(), row => ({
      id: row.id,
      parent: row.parent ?? null,
      generation: row.generation,
      family: row.family,
      widths: row.widths,
      screen: {status: row.status, metrics: row.metrics ?? null, reason: row.reason ? "Screening inconclusive" : null},
      // Exceptions, notes and scorecards may contain local paths from the solver.
      verification: row.verification ? {
        status: row.verification.status,
        checks: row.verification.checks,
      } : null,
      request_failed: Boolean(row.verifyError),
    })),
  };
}

if (typeof module !== "undefined") module.exports = evolveGuideReport;
