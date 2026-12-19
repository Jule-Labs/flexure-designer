# Security and privacy

This preview is for a trusted local machine. The server can write files, start compute jobs and consume substantial memory and CPU time. Keep it bound to the default loopback address. It has no multi-user authentication, job quotas or tenant isolation. It does refuse designs, searches and request bodies above fixed size limits, listed in the [user guide](docs/guide.md#design-and-request-size-limits). Open design files only from people you trust: a file made to be slow can stay within the limits and still keep the server busy for a long time.

## What stays local

Point design, Moving stage, Freeform, the beam and plate solvers, and ordinary project exports run locally. A source checkout writes generated studies to `runs_gen3/` and measurement records to `measurements/`. An installed wheel uses `~/.flexure-designer/`. Browser downloads go to your chosen location. Treat saved projects and measurements as sensitive design data.

The separate legacy research viewer at `/viewer` loads Plotly from a public CDN. Two earlier standalone pages load js-yaml from a CDN. Each of these script tags names an exact version and carries its hash, so a browser refuses a changed file. These pages are outside the three main workspaces.

The local server sends a Content-Security-Policy with every page. It allows only the scripts that are in the page file, the package's own script files and those exact CDN files. FastAPI's `/docs` and `/redoc` pages are off because they load unpinned CDN scripts. `/openapi.json` still describes the API.

## Optional AI features

The web endpoint that starts AI proposals is disabled by default. Setting `FLEXURE_ENABLE_PROPOSER=1` in the server environment enables it. The CLI backend uses an existing Claude login. The API backend requires the optional `proposer` extra and a key supplied through the process environment. These services may receive design information and incur charges. Never commit credentials or put them in a project file.

The experimental design-agent Python tools can execute generated Python with your account's permissions. A timeout does not isolate a process. Only run trusted code and inputs in an appropriate isolated environment. The main Studio workflows do not require these tools.

## Report privately

Please use the hosting platform's private vulnerability reporting feature if available, or contact the maintainers privately. Include the release version, operating system, affected workflow and minimal reproduction. Omit keys and proprietary files. Avoid posting security-sensitive details to public issues. If a credential was exposed, revoke or rotate it with its provider.
