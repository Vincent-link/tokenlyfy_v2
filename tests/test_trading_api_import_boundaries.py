"""Production import-boundary checks for the lightweight trading API extra."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_trading_api_import_does_not_require_offline_evaluation_dependencies():
    project_root = Path(__file__).resolve().parents[1]
    script = r"""
import builtins
import sys

blocked = (
    "datasets",
    "evaluate",
    "huggingface_hub",
    "trl",
    "torch",
    "transformers",
    "sentence_transformers",
    "chromadb",
    "qdrant_client",
    "neo4j",
    "pymongo",
    "legacy",
    "hello_agents.memory",
    "hello_agents.protocols",
    "hello_agents.evaluation",
    "hello_agents.rl",
    "hello_agents.assistants",
    "hello_agents.tools.builtin",
)
original_import = builtins.__import__

def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    target = name
    if level > 0:
        pkg = (globals or {}).get("__package__") or ""
        parts = pkg.split(".") if pkg else []
        up = level - 1
        base = parts[:-up] if up else parts
        target = ".".join(base + ([name] if name else []))
    candidates = [target] if target else []
    if target and fromlist:
        candidates.extend(f"{target}.{sub}" for sub in fromlist if sub != "*")
    if any(c in blocked or c.startswith(tuple(prefix + "." for prefix in blocked)) for c in candidates):
        raise ImportError(f"blocked optional dependency: {target or name}")
    return original_import(name, globals, locals, fromlist, level)

builtins.__import__ = guarded_import
from hello_agents.api.app import create_app
from hello_agents.tools import ToolRegistry

assert callable(create_app)
assert ToolRegistry.__name__ == "ToolRegistry"
assert not any(name == prefix or name.startswith(prefix + ".") for name in sys.modules for prefix in blocked)
assert "hello_agents.tools.builtin.gaia_evaluation_tool" not in sys.modules
assert "hello_agents.tools.builtin.llm_judge_tool" not in sys.modules
assert "hello_agents.tools.builtin.rl_training_tool" not in sys.modules
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project_root)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def _module_parts_for_file(project_root: Path, file_path: Path) -> list[str]:
    rel = file_path.relative_to(project_root).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return parts


def _collect_imported_modules(project_root: Path, file_path: Path) -> set[str]:
    import ast

    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    pkg_parts = _module_parts_for_file(project_root, file_path)
    if file_path.name != "__init__.py":
        pkg_parts = pkg_parts[:-1]
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                up = node.level - 1
                base = pkg_parts[:-up] if up else list(pkg_parts)
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            if mod:
                imported.add(mod)
                for alias in node.names:
                    imported.add(f"{mod}.{alias.name}")
    return imported


def test_core_and_domain_packages_have_no_reverse_imports_into_api() -> None:
    project_root = Path(__file__).resolve().parents[1]
    hello_dir = project_root / "hello_agents"

    no_api_dirs = ("trading", "solana_trading", "core", "infrastructure")
    for subpkg in no_api_dirs:
        for py_file in sorted((hello_dir / subpkg).rglob("*.py")):
            mods = _collect_imported_modules(project_root, py_file)
            forbidden = sorted(
                m for m in mods if m == "hello_agents.api" or m.startswith("hello_agents.api.")
            )
            assert not forbidden, f"{py_file.relative_to(project_root)} imports forbidden api module(s): {forbidden}"

    for py_file in sorted((hello_dir / "core").rglob("*.py")):
        mods = _collect_imported_modules(project_root, py_file)
        forbidden = sorted(
            m
            for m in mods
            if m in {"hello_agents.trading", "hello_agents.solana_trading"}
            or m.startswith(("hello_agents.trading.", "hello_agents.solana_trading."))
        )
        assert not forbidden, f"{py_file.relative_to(project_root)} imports forbidden domain module(s): {forbidden}"

    assert not (hello_dir / "solana_trading" / "api.py").exists()
