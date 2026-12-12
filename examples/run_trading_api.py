"""
启动交易助手 HTTP API（POST /trading/chat、POST /wallet/link）。

依赖：uv sync --frozen --extra trading-api
环境：.env 中配置 LLM_* 或 OPENAI_API_KEY 等；可选 SOLANA_RPC_URL 等以支持多链余额。

运行：uv run --frozen --extra trading-api python examples/run_trading_api.py
或：  uv run --frozen --extra trading-api uvicorn hello_agents.api.app:create_app --factory --host 0.0.0.0 --port 8000
"""

import sys
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(_ROOT / ".env")
load_dotenv()  # 兼容 cwd 下的 .env

try:
    from hello_agents.core.deepseek_env import apply_deepseek_model_aliases

    for note in apply_deepseek_model_aliases(_ROOT / ".env"):
        print(f"[deepseek-env] {note}", file=sys.stderr)
except Exception as e:
    print(f"[deepseek-env] skip: {e}", file=sys.stderr)


def main():
    try:
        import uvicorn
    except ImportError:
        print("请先安装: uv sync --frozen --extra trading-api", file=sys.stderr)
        sys.exit(1)
    from hello_agents.api import create_app
    app = create_app()
    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
