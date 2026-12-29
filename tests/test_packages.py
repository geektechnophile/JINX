"""D1–D6: the reusable packages, and the one rule that keeps them reusable.

A package may not import from `services/`. That is not a style preference: a library that reaches
into the product cannot be given to another project, and the extraction stops being real the first
time someone takes the short path. The check is mechanical (`scripts/build_packages.py --check`) and
the staged tree is imported with `services/` off the path, which is the honest proof.
"""
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "dist" / "packages"
SCRIPT = ROOT / "scripts/build_packages.py"
EXPECTED = {"jinx-vram": "jinx_vram", "jinx-ladder": "jinx_ladder", "jinx-testkit": "jinx_testkit",
            "jinx-speech": "jinx_speech", "jinx-guard": "jinx_guard", "jinx-observe": "jinx_observe"}


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def test_every_package_is_declared_and_has_its_metadata():
    declared = {}
    for folder in sorted(ROOT.joinpath("packages").iterdir()):
        body = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        declared[body["name"]] = body["module"]
        assert body["description"] and body["version"]
    assert declared == EXPECTED


def test_no_package_imports_a_service():
    r = run("--check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no leaks" in r.stdout


def test_the_staged_packages_import_without_services_on_the_path():
    """The real test of reusability: stage them, then import them with no services/ anywhere.

    Two of the six declare `jinx-runtime` as a dependency (it is the stack's own core, shipped in the
    image and not published), so the names that need nothing at all are the ones importable alone.
    """
    assert run().returncode == 0
    standalone = ["jinx_guard", "jinx_ladder", "jinx_speech", "jinx_vram"]
    path = ":".join(str(STAGE / dist) for dist in EXPECTED)
    script = ("import importlib\nfor name in " + repr(standalone) +
              ":\n    importlib.import_module(name)\nprint('ok')\n")
    env = {"PYTHONPATH": path, "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                       cwd=str(STAGE.parent), env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().endswith("ok")


def test_the_packages_that_need_the_runtime_say_so():
    """jinx-runtime is the one thing a package may lean on, and it must be declared."""
    for dist in ("jinx-testkit", "jinx-observe"):
        body = json.loads((ROOT / "packages" / dist / "package.json").read_text(encoding="utf-8"))
        assert "jinx-runtime" in body["depends"] and "jinx_runtime" in body["imports"]


def test_a_staged_package_can_be_used_on_its_own():
    """jinx-vram alone, with nothing else installed: the shape `pip install` would give a stranger."""
    import jinx_vram
    broker = jinx_vram.Broker({"day": {"name": "big"}}, {"vram_mb": 1024, "estimates_mb": {"big": 4096}})
    assert broker.capacity == 1024 and broker.estimate("day") == 4096
    assert Path(jinx_vram.__file__).name == "__init__.py"
