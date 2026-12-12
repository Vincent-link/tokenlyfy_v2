"""
Benchmarks 模块

包含各种智能体评估基准测试:
- BFCL: Berkeley Function Calling Leaderboard
- GAIA: General AI Assistants Benchmark
- Data Generation: 数据生成质量评估
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hello_agents.evaluation.benchmarks.bfcl.evaluator import BFCLEvaluator
    from hello_agents.evaluation.benchmarks.data_generation.llm_judge import (
        LLMJudgeEvaluator,
    )
    from hello_agents.evaluation.benchmarks.data_generation.win_rate import (
        WinRateEvaluator,
    )
    from hello_agents.evaluation.benchmarks.gaia.evaluator import GAIAEvaluator


_LAZY_EXPORTS = {
    "BFCLEvaluator": (
        "hello_agents.evaluation.benchmarks.bfcl.evaluator",
        "BFCLEvaluator",
    ),
    "GAIAEvaluator": (
        "hello_agents.evaluation.benchmarks.gaia.evaluator",
        "GAIAEvaluator",
    ),
    "LLMJudgeEvaluator": (
        "hello_agents.evaluation.benchmarks.data_generation.llm_judge",
        "LLMJudgeEvaluator",
    ),
    "WinRateEvaluator": (
        "hello_agents.evaluation.benchmarks.data_generation.win_rate",
        "WinRateEvaluator",
    ),
}


def __getattr__(name: str) -> Any:
    """Load optional benchmark implementations only when explicitly requested.

    Importing one lightweight benchmark must not require every optional
    evaluation dependency.  Resolved attributes are cached in this module so
    existing ``from ...benchmarks import BFCLEvaluator`` callers keep the same
    behavior after their first access.
    """

    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(import_module(module_name), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "BFCLEvaluator",
    "GAIAEvaluator",
    "LLMJudgeEvaluator",
    "WinRateEvaluator",
]
