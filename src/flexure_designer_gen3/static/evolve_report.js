// A results snapshot has one row per trial, even for survivors retained across generations.
function evolveGuideReport(run) {
  return {
    format: "flexure-designer-evolve-report",
    version: 1,
    units: {widths: "mm", force: "N", stress: "MPa"},
    params: run.params,
    generations: run.steps.map(({generation, survivors}) => ({generation, survivors})),
    trials: Array.from(run.rows.values(), row => ({
      id: row.id,
      parent: row.parent ?? null,
      generation: row.generation,
      family: row.family,
      widths: row.widths,
      screen: {status: row.status, metrics: row.metrics ?? null, reason: row.reason ?? null},
      verification: row.verification ?? null,
      request_failed: Boolean(row.verifyError),
    })),
  };
}

if (typeof module !== "undefined") module.exports = evolveGuideReport;
