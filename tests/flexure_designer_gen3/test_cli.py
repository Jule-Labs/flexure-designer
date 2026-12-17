import importlib, pathlib, subprocess, sys, tomllib

def test_cli_help_lists_subcommands():
    out = subprocess.run([sys.executable, "-m", "flexure_designer_gen3.cli", "--help"],
                         capture_output=True, text=True, check=True).stdout
    assert "serve" in out and "check" in out

def test_check_dry_run_prints_builder_tier_command():
    out = subprocess.run([sys.executable, "-m", "flexure_designer_gen3.cli", "check", "--dry-run"],
                         capture_output=True, text=True, check=True).stdout
    assert "tests/flexure_designer_gen3/builder" in out and "not slow" in out


# ---------------------------------------------------------------------------
# F12 — CLI entry-point coverage. The tests above only ever invoke
# `python -m flexure_designer_gen3.cli`, never the installed console-script
# target `pyproject.toml` declares, and never import/exercise the `serve`
# handler through the parser. A wheel/console-script mapping break (wrong
# module path, renamed function, `serve` handler renamed without updating
# `set_defaults`) would pass CI silently. These tests close that gap without
# needing an actual `pip install`: parse the committed mapping, import the
# named module:function, and confirm the parser really wires `serve` to it.
# ---------------------------------------------------------------------------

def test_pyproject_console_script_maps_to_a_real_callable():
    pyproject = pathlib.Path(__file__).resolve().parents[2] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text())
    entry = data["project"]["scripts"]["flexure-designer"]
    assert entry == "flexure_designer_gen3.cli:main"

    module_path, _, func_name = entry.partition(":")
    module = importlib.import_module(module_path)
    fn = getattr(module, func_name)
    assert callable(fn)

def test_server_module_importable_as_the_serve_target():
    # server.py is what `flexure-designer serve` (via cli._serve) launches
    # uvicorn against ("flexure_designer_gen3.server:app"); it must import
    # cleanly on its own, independent of any CLI subprocess.
    module = importlib.import_module("flexure_designer_gen3.server")
    assert hasattr(module, "app")

def test_serve_subcommand_parses_to_the_serve_handler():
    from flexure_designer_gen3.cli import _serve, build_parser

    args = build_parser().parse_args(["serve", "--port", "1"])
    assert args.cmd == "serve"
    assert args.port == 1
    assert args.fn is _serve   # never call it -- would try to bind uvicorn


def test_coupon_sizing_error_prints_message_not_traceback(tmp_path, monkeypatch, capsys):
    # A coupon that cannot be sized is a user-facing refusal: one error line, a hint and
    # exit code 2, not a Python traceback.
    from flexure_designer_gen3.builder import coupon
    from flexure_designer_gen3.cli import main

    message = "target 6.87 N at 2.0 mm is not reachable with blade thickness in [0.8, 6.0] mm"

    def refuse(*args, **kwargs):
        raise ValueError(message)

    monkeypatch.setattr(coupon, "write_kit", refuse)
    code = main(["coupon", "parallel_guide", "--out", str(tmp_path / "kit"),
                 "--material", "Al6061T6", "--depth", "3"])
    err = capsys.readouterr().err
    assert code == 2
    assert f"flexure-designer coupon: error: {message}" in err
    assert "--deflection" in err
    assert "Traceback" not in err
