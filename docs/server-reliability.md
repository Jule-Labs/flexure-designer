# Local server and numeric artifacts

The builder runs synthesis, modal analysis, coupling, plate ratio and realized deformation in AnyIO worker processes. This lets gmsh install signal handlers on a worker's main thread while the HTTP server continues to answer health checks. A worker imports the solver code separately, so a first solve can take longer. Use a single server process for the local UI. Driver admission and cancellation are coordinated within that process.

The server waits for search drivers and generation jobs in background threads even when nobody polls. A driver cancellation first requests termination. After five seconds it requests a forced stop and allows two more seconds for exit. If exit remains unconfirmed, HTTP 504 leaves the driver registered until it actually exits. An active driver remains cancellable only through the server instance that started it.

A generation job succeeds when it exits with code zero and writes a report. The server saves the exit code in `ui_exit_code` in the run folder. For historical runs without an exit code, the report is the only evidence available after restart. A failed job can still have a report that is useful for diagnosis.

On child exit the server keeps the last 4 MiB of each new driver or generation log. Live logs can exceed that size. Existing run directories and design artifacts remain in place. Status reads the last 2,000 characters and the dedicated log route returns up to 20,000.

A missing input stroke uses 1 mm for audit, fatigue and tolerance estimates. Set the input stroke explicitly for design decisions. Unknown material names raise a density lookup error unless the caller supplies a fallback. Numeric result files use JSON `null` for non-finite results. Saved design inputs reject non-finite numbers.
