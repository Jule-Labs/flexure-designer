"""flexure-designer command line: serve the builder, run the builder test tier, make coupons."""
from __future__ import annotations
import argparse, shlex, subprocess, sys

BUILDER_TIER = ["-m", "pytest", "tests/flexure_designer_gen3/builder", "-q", "-m", "not slow"]

def _serve(args) -> int:
    import uvicorn
    uvicorn.run("flexure_designer_gen3.server:app", host=args.host, port=args.port, reload=args.reload)
    return 0

def _mcp(args) -> int:
    try:
        from flexure_designer_gen3.mcp_server import main as serve_mcp
    except ImportError as exc:
        print(f"flexure-designer mcp needs the mcp extra ({exc.name} is missing). "
              "Run `uv sync --extra mcp` or `pip install 'flexure-designer[mcp]'`.",
              file=sys.stderr)
        return 2
    return serve_mcp()

def _check(args) -> int:
    cmd = [sys.executable, *BUILDER_TIER]
    print("builder tier:", shlex.join(cmd))
    if args.dry_run:
        return 0
    return subprocess.call(cmd)

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="flexure-designer", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    from flexure_designer_gen3.builder.width_review import add_review_parser
    add_review_parser(sub)
    s = sub.add_parser("serve", help="launch the builder web UI (gen3 server)")
    s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8078)
    s.add_argument("--reload", action="store_true"); s.set_defaults(fn=_serve)
    m = sub.add_parser("mcp", help="MCP server on stdio for AI assistants (needs the mcp extra)")
    m.set_defaults(fn=_mcp)
    c = sub.add_parser("check", help="run the fast builder test tier (< 5 min)")
    c.add_argument("--dry-run", action="store_true"); c.set_defaults(fn=_check)
    from flexure_designer_gen3.builder.width_coupon import add_width_coupon_parser
    add_width_coupon_parser(sub)
    from flexure_designer_gen3.builder.width_coupon_check import add_check_parser
    add_check_parser(sub)
    try:  # Task 6 registers `coupon`; import lazily so a missing module never breaks --help
        from flexure_designer_gen3.builder.coupon import add_cli_subparser
        add_cli_subparser(sub)
    except ImportError:
        pass
    return p

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.fn(args))

if __name__ == "__main__":
    raise SystemExit(main())
