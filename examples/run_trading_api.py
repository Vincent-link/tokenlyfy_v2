"""
启动交易助手 HTTP API（POST /trading/chat、POST /wallet/link）。

依赖：pip install fastapi uvicorn
环境：.env 中配置 LLM_* 或 OPENAI_API_KEY 等；可选 SOLANA_RPC_URL 等以支持多链余额。

运行：uv run python examples/run_trading_api.py
或：  uvicorn hello_agents.api.app:create_app --factory --host 0.0.0.0 --port 8000
"""

import sys

from dotenv import load_dotenv

load_dotenv()


def main():
    try:
        import uvicorn
    except ImportError:
        print("请先安装: pip install fastapi uvicorn", file=sys.stderr)
        sys.exit(1)
    from hello_agents.api import create_app
    app = create_app()
    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
