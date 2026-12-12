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
    if name in blocked or name.startswith(tuple(prefix + "." for prefix in blocked)):
        raise ImportError(f"blocked optional dependency: {name}")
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
