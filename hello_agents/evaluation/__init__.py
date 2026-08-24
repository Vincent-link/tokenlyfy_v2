"""评估模块导出。

重依赖（huggingface_hub / datasets）延迟加载，避免交易 API 冷启动失败。
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = [
    "BFCLDataset",
    "GAIADataset",
    "AIDataset",
    "BFCLEvaluator",
    "GAIAEvaluator",
    "LLMJudgeEvaluator",
    "WinRateEvaluator",
]


def __getattr__(name: str):
    if name == "BFCLDataset":
        from hello_agents.evaluation.benchmarks.bfcl.dataset import BFCLDataset

        return BFCLDataset
    if name == "BFCLEvaluator":
        from hello_agents.evaluation.benchmarks.bfcl.evaluator import BFCLEvaluator

        return BFCLEvaluator
    if name == "GAIADataset":
        from hello_agents.evaluation.benchmarks.gaia.dataset import GAIADataset

        return GAIADataset
    if name == "GAIAEvaluator":
        from hello_agents.evaluation.benchmarks.gaia.evaluator import GAIAEvaluator

        return GAIAEvaluator
    if name == "AIDataset":
        from hello_agents.evaluation.benchmarks.data_generation.dataset import AIDataset

        return AIDataset
    if name == "LLMJudgeEvaluator":
        from hello_agents.evaluation.benchmarks.data_generation.llm_judge import LLMJudgeEvaluator

        return LLMJudgeEvaluator
    if name == "WinRateEvaluator":
        from hello_agents.evaluation.benchmarks.data_generation.win_rate import WinRateEvaluator

        return WinRateEvaluator
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
