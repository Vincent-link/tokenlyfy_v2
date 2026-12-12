"""Exercise an installed Noa wheel using production dependencies only.

Run with the fresh environment's Python and -I. No keys, real wallets, network
requests or developer databases are used. Only model transport and startup
credential probing are replaced; the API, native engine and storage are real.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def check_distributions(directory: Path) -> None:
    wheels = list(directory.glob("*.whl"))
    sources = list(directory.glob("*.tar.gz"))
    assert len(wheels) == len(sources) == 1, "Expected one wheel and one sdist"
    with zipfile.ZipFile(wheels[0]) as wheel:
        members = wheel.namelist()
    with tarfile.open(sources[0], "r:gz") as source:
        members += [name.partition("/")[2] for name in source.getnames()]
    forbidden = {
        "legacy",
        "node_modules",
        ".venv",
        "memory_data",
        "artifacts",
        "tests",
        "__pycache__",
    }
    for name in members:
        parts = Path(name).parts
        assert not forbidden.intersection(parts), f"Unexpected package content: {name}"
        assert not any(part.startswith(".env") for part in parts), name
        assert not name.endswith((".db", ".pyc", ".tsbuildinfo")), name
    assert "hello_agents/trading/data/solana_facts.v1.json" in members


class OfflineModel:
    def invoke_with_tools(self, messages, **kwargs):
        assert messages[-1]["role"] == "user"
        assert kwargs["tools"]
        return SimpleNamespace(
            content="Noa runtime ready", tool_calls=[], reasoning_content=None
        )


async def exercise_runtime(database_path: Path) -> None:
    import httpx

    from hello_agents.api.app import create_app
    from hello_agents.api.trading_storage import TradingStorage
    from hello_agents.api.worker import reconcile_pending_trades, trade_recovery_enabled
    from hello_agents.trading import create_trading_assistant

    with (
        patch("dotenv.load_dotenv", return_value=False),
        patch("hello_agents.api.configuration._probe_llm_api_key", return_value=None),
    ):
        app = create_app()
    assert Path(app.state.services.storage.db_path) == database_path
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            assert (await client.get("/health/live")).json() == {"status": "ok"}
            ready = await client.get("/health/ready")
            assert ready.status_code == 200, ready.text
            assert ready.json()["checks"]["database"]
            assert (await client.get("/health")).json()[
                "solana_trading_enabled"
            ] is False

        storage = app.state.services.storage
        storage.update_profile("smoke-user", notes="Runtime smoke")
        storage.create_session("smoke-session", "smoke-user", title="Runtime smoke")
        ids = storage.append_messages("smoke-session", [("user", "查看持仓", None)])
        reopened = TradingStorage(str(database_path), migrate_json=False)
        assert reopened.get_profile("smoke-user").notes == "Runtime smoke"
        assert reopened.get_session_owner("smoke-session") == "smoke-user"
        assert reopened.get_message("smoke-session", ids[0])["content"] == "查看持仓"

        assistant = create_trading_assistant(llm=OfflineModel())
        assert (
            assistant.run([{"role": "user", "content": "Hello Noa"}])
            == "Noa runtime ready"
        )

        # Empty durable queue exercises the real worker/service/store path.
        # Replay gates are closed while canonical read-only reconciliation is on.
        assert not trade_recovery_enabled()
        assert await reconcile_pending_trades(app.state.services.solana_trading) == 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path)
    args = parser.parse_args()
    if args.dist_dir:
        check_distributions(args.dist_dir.resolve())

    import hello_agents

    installed_path = Path(hello_agents.__file__).resolve()
    assert "site-packages" in installed_path.parts, installed_path
    assert installed_path.is_relative_to(Path(sys.prefix).resolve()), installed_path

    with tempfile.TemporaryDirectory(prefix="noa-runtime-smoke-") as directory:
        database_path = Path(directory).resolve() / "product.db"
        environment = {
            "APP_ENV": "development",
            "USER_PROFILE_DB_PATH": str(database_path),
            "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
            "SOLANA_TRADING_ENABLED": "0",
            "SOLANA_SUBMIT_ENABLED": "0",
            "SOLANA_RECONCILE_ENABLED": "1",
            "PRICE_ALERT_MONITOR_ENABLED": "0",
            "FOLLOW_UP_LLM_ENABLED": "0",
            "TRADING_INTENT_LLM": "0",
        }
        with (
            patch.dict(os.environ, environment, clear=True),
            patch(
                "socket.socket.connect",
                side_effect=AssertionError("Network disabled in runtime smoke"),
            ),
        ):
            asyncio.run(exercise_runtime(database_path))
    print(
        "Installed runtime passed: API, SQLite persistence, native agent, read-only worker"
    )


if __name__ == "__main__":
    main()
