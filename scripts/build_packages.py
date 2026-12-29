#!/usr/bin/env python3
"""Stages the reusable packages, and checks the rule that keeps them reusable (D1–D6).

    python scripts/build_packages.py            stage every package into dist/packages/
    python scripts/build_packages.py --check    fail if a package is missing or imports a service
    python scripts/build_packages.py --wheel    stage, then build a wheel with pip

A package is a module that does not know what a service is. The rule is one sentence: a package may
not import from `services/`, because anything that does is not reusable — it is the product wearing a
library's clothes. This script is the mechanical form of that sentence.

The staging directory is a plain installable tree (`pyproject.toml` + the module), so
`pip install dist/packages/jinx-vram` gives any other project the same code this stack runs.
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "services"
PACKAGES = ROOT / "packages"
STAGE = ROOT / "dist" / "packages"

# What a service module is. A package that imports any of these is not a package.
SERVICE_NAMES = {"brain", "memory", "voice", "agent", "sync", "avatar_router", "gateway", "jinx_cli"}
# The core of the stack, shipped inside the image and not published on its own: every service runs on
# it, and every package may depend on it. It is not a product in its own right.
INFRA = {"jinx_runtime", "jinx_contract", "jinx_cli"}


def manifests() -> dict:
    """dist name -> its pyproject metadata and the module it ships."""
    out = {}
    for folder in sorted(p for p in PACKAGES.iterdir() if (p / "package.json").exists()) \
            if PACKAGES.exists() else []:
        body = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        out[body["name"]] = {**body, "dir": folder}
    return out


def imports_of(path: Path) -> set:
    """Every top-level module a file imports, without running it."""
    found = set()
    for file in sorted(path.rglob("*.py")):
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"))
        except SyntaxError:                                   # a broken file is another test's problem
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return found


def problems() -> list:
    """Everything that would make a package not reusable."""
    found = manifests()
    out = []
    for name, body in found.items():
        source = SERVICES / body["module"]
        if not source.exists():
            out.append(f"{name}: {body['module']} is not in services/")
            continue
        leaks = imports_of(source) & SERVICE_NAMES
        if leaks:
            out.append(f"{name}: imports {', '.join(sorted(leaks))} — a package may not import from services/")
        unknown = imports_of(source) - SERVICE_NAMES - set(body.get("imports", [])) - set(sys.stdlib_module_names) - {
            body["module"], "jinx_runtime", "jinx_contract", "jinx_testkit", "jinx_ladder", "jinx_vram",
            "jinx_speech", "jinx_guard", "jinx_observe"}
        if unknown:
            out.append(f"{name}: imports {', '.join(sorted(unknown))}, which is not declared in package.json")
    for module in sorted(p.name for p in SERVICES.iterdir() if p.is_dir() and p.name.startswith("jinx_")):
        if module in INFRA:
            continue
        if module not in {body["module"] for body in found.values()}:
            out.append(f"{module} has no package/package.json entry")
    return out


def stage() -> list:
    """Writes an installable tree per package. The source stays in services/; this is a copy."""
    staged = []
    for name, body in manifests().items():
        target = STAGE / name
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        shutil.copytree(SERVICES / body["module"], target / body["module"],
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (target / "pyproject.toml").write_text(pyproject(body), encoding="utf-8")
        (target / "README.md").write_text(body["description"] + "\n", encoding="utf-8")
        staged.append(name)
    return staged


def pyproject(body) -> str:
    deps = "".join(f'  "{d}",\n' for d in body.get("depends", []))
    return (f'[build-system]\nrequires = ["setuptools>=68"]\nbuild-backend = "setuptools.build_meta"\n\n'
            f'[project]\nname = "{body["name"]}"\nversion = "{body.get("version", "2.0.0")}"\n'
            f'description = "{body["description"]}"\nrequires-python = ">=3.11"\n'
            f'dependencies = [\n{deps}]\n\n'
            f'[tool.setuptools]\npackages = ["{body["module"]}"]\n')


def main(argv=()) -> int:
    found = problems()
    if "--check" in argv or found:
        for problem in found:
            print(f"STOP  {problem}")
        if found:
            return 1
        if "--check" in argv:
            print(f"{len(manifests())} packages, no leaks.")
            return 0
    staged = stage()
    print(f"staged {len(staged)}: {', '.join(staged)}  ->  {STAGE.relative_to(ROOT)}")
    if "--wheel" in argv:
        for name in staged:
            subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(STAGE / "wheels"),
                            str(STAGE / name)], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
