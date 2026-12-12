#!/usr/bin/env python3
"""把仓库根目录 .env 里的 deepseek-chat/reasoner 改成 V4 模型名。"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    # 直接加载模块，避免触发 hello_agents 整包依赖
    import importlib.util

    mod_path = _ROOT / "hello_agents" / "core" / "deepseek_env.py"
    spec = importlib.util.spec_from_file_location("deepseek_env", mod_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    apply = mod.apply_deepseek_model_aliases

    env_path = _ROOT / ".env"
    if not env_path.is_file():
        example = _ROOT / ".env.example"
        if example.is_file():
            text = example.read_text(encoding="utf-8")
            env_path.write_text(text, encoding="utf-8")
            print(f"已从 .env.example 创建 {env_path}")
        else:
            print(f"未找到 {env_path}", file=sys.stderr)
            return 1

    notes = apply(env_path)
    if not notes:
        print(f"{env_path} 已是 V4 模型名，无需修改")
    else:
        for n in notes:
            print(n)
        print("已更新，请重启 API")
    # 再打印关键项方便核对
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith(("LLM_MODEL_ID=", "LLM_REASONING_MODEL_ID=", "LLM_BASE_URL=")):
            print(line)
        elif line.startswith("LLM_API_KEY="):
            print("LLM_API_KEY=***" if len(line) > 12 else line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
