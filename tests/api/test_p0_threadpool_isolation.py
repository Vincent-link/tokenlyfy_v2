from __future__ import annotations

import asyncio
from contextvars import ContextVar
import threading

import httpx
import pytest

from hello_agents.api import chat_runtime as chat_runtime_module
from hello_agents.api import configuration as configuration_module
from hello_agents.api import executors as executors_module
from hello_agents.api import price_alerts as price_alerts_module

_TEST_VAR: ContextVar[str] = ContextVar("_p0_test_var", default="unset")


def test_critical_db_bulkhead_stays_responsive_when_external_and_default_pools_saturate(
    monkeypatch,
) -> None:
    executors_module.shutdown_executors(wait_critical_db=False)
    monkeypatch.setenv("API_CRITICAL_DB_WORKERS", "4")
    monkeypatch.setenv("API_EXTERNAL_IO_WORKERS", "4")

    release = threading.Event()
    ext_started = threading.Event()
    default_started = threading.Event()
    ext_count = 0
    default_count = 0
    lock = threading.Lock()

    def block_external() -> None:
        nonlocal ext_count
        with lock:
            ext_count += 1
            if ext_count >= 4:
                ext_started.set()
        release.wait(timeout=5)

    def block_default() -> None:
        nonlocal default_count
        with lock:
            default_count += 1
            if default_count >= 4:
                default_started.set()
        release.wait(timeout=5)

    async def run() -> None:
        from concurrent.futures import ThreadPoolExecutor

        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=4, thread_name_prefix="test-def"))

        ext_tasks = [asyncio.create_task(executors_module.run_in_external_io(block_external)) for _ in range(4)]
        def_tasks = [asyncio.create_task(asyncio.to_thread(block_default)) for _ in range(4)]
        deadline = asyncio.get_running_loop().time() + 3.0
        while not (ext_started.is_set() and default_started.is_set()):
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)

        token = _TEST_VAR.set("trace-abc")
        try:
            critical_result = await asyncio.wait_for(
                executors_module.run_in_critical_db(lambda v: (_TEST_VAR.get(), v), 42),
                timeout=1.0,
            )
        finally:
            _TEST_VAR.reset(token)

        assert critical_result == ("trace-abc", 42)
        release.set()
        await asyncio.gather(*ext_tasks, *def_tasks)

        token2 = _TEST_VAR.set("ext-ctx")
        try:
            ext_ctx = await executors_module.run_in_external_io(lambda: _TEST_VAR.get())
        finally:
            _TEST_VAR.reset(token2)
        assert ext_ctx == "ext-ctx"

        executors_module.shutdown_executors(wait_critical_db=True)
        # Lazy recreation after shutdown works cleanly.
        assert await executors_module.run_in_critical_db(lambda: "recreated") == "recreated"
        executors_module.shutdown_executors(wait_critical_db=True)

    asyncio.run(run())


def test_session_turn_registry_async_and_redis_async_without_threadpool(monkeypatch) -> None:
    async def run() -> None:
        # 1. In-process SessionTurnRegistry async methods + helper wrappers
        mem = chat_runtime_module.SessionTurnRegistry()
        tok = await chat_runtime_module.acquire_turn_lock(mem, "s1")
        assert tok is not None
        assert await chat_runtime_module.acquire_turn_lock(mem, "s1") is None
        await chat_runtime_module.release_turn_lock(mem, "s1", tok)
        tok2 = await chat_runtime_module.acquire_turn_lock(mem, "s1")
        assert tok2 is not None
        await chat_runtime_module.release_turn_lock(mem, "s1", tok2)

        # 2. Duck-typed sync-only fallback still works via acquire_turn_lock / release_turn_lock
        class SyncOnlyRegistry:
            def __init__(self) -> None:
                self.released: list[tuple[str, str]] = []

            def acquire(self, sid: str) -> str:
                return f"sync:{sid}"

            def release(self, sid: str, token: str) -> None:
                self.released.append((sid, token))

        sync_only = SyncOnlyRegistry()
        assert await chat_runtime_module.acquire_turn_lock(sync_only, "s2") == "sync:s2"
        await chat_runtime_module.release_turn_lock(sync_only, "s2", "sync:s2")
        assert sync_only.released == [("s2", "sync:s2")]

        # 3. RedisSessionTurnRegistry.acquire_async / release_async use async client cleanly
        class FakeSyncRedis:
            def register_script(self, _src: str):
                return lambda **_kw: 1

            def ping(self) -> bool:
                return True

            def close(self) -> None:
                self.closed = True

        class FakeAsyncRedis:
            def __init__(self) -> None:
                self.kv: dict[str, str] = {}
                self.closed = False
                self.fail_next = False

            async def set(self, key: str, value: str, *, nx: bool = False, ex: int = 0) -> bool:
                del ex
                if self.fail_next:
                    raise ConnectionError("redis down")
                if nx and key in self.kv:
                    return False
                self.kv[key] = value
                return True

            def register_script(self, _src: str):
                async def _run(*, keys, args) -> int:
                    if self.kv.get(keys[0]) == args[0]:
                        self.kv.pop(keys[0], None)
                        return 1
                    return 0

                return _run

            async def aclose(self) -> None:
                self.closed = True

        import redis
        import redis.asyncio as redis_async

        fake_sync = FakeSyncRedis()
        fake_async = FakeAsyncRedis()
        monkeypatch.setattr(redis.Redis, "from_url", classmethod(lambda cls, *_a, **_k: fake_sync))
        monkeypatch.setattr(
            redis_async.Redis,
            "from_url",
            classmethod(lambda cls, *_a, **_k: fake_async),
        )

        # Guard against falling back to asyncio.to_thread when _redis_url is set
        async def fail_to_thread(*_a, **_kw):
            raise AssertionError("RedisSessionTurnRegistry async path must not use asyncio.to_thread")

        monkeypatch.setattr(asyncio, "to_thread", fail_to_thread)

        reg = chat_runtime_module.RedisSessionTurnRegistry("redis://127.0.0.1:6379/0", ttl_seconds=60)
        t1 = await chat_runtime_module.acquire_turn_lock(reg, "s-async")
        assert t1 is not None
        assert await chat_runtime_module.acquire_turn_lock(reg, "s-async") is None
        await chat_runtime_module.release_turn_lock(reg, "s-async", "wrong-token")
        assert await chat_runtime_module.acquire_turn_lock(reg, "s-async") is None
        await chat_runtime_module.release_turn_lock(reg, "s-async", t1)
        t2 = await chat_runtime_module.acquire_turn_lock(reg, "s-async")
        assert t2 is not None
        await chat_runtime_module.release_turn_lock(reg, "s-async", t2)

        fake_async.fail_next = True
        with pytest.raises(chat_runtime_module.TurnLockUnavailableError):
            await reg.acquire_async("s-fail")

        await reg.aclose()
        assert fake_async.closed is True and reg._async_redis is None

    asyncio.run(run())


def test_async_llm_probe_and_jupiter_prices_preserve_monkeypatch_and_avoid_sync_http(
    monkeypatch,
) -> None:
    mint = "So11111111111111111111111111111111111111112"

    def forbid_sync(*_a, **_kw):
        raise AssertionError("sync http_get must not be invoked by async helpers")

    monkeypatch.setattr(configuration_module, "http_get", forbid_sync)
    monkeypatch.setattr(price_alerts_module, "http_get", forbid_sync)

    class FakeAsyncClient:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def get(self, url: str, **_kwargs):
            self.calls.append(url)
            if url.endswith("/models"):
                return httpx.Response(200, json={"data": []}, request=httpx.Request("GET", url))
            return httpx.Response(
                200,
                json={mint: {"usdPrice": 150.25}},
                request=httpx.Request("GET", url),
            )

    fake_client = FakeAsyncClient()
    monkeypatch.setattr(configuration_module, "get_async_http_client", lambda: fake_client)
    monkeypatch.setattr(price_alerts_module, "get_async_http_client", lambda: fake_client)
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-valid-async-test-key-123456")

    async def run() -> None:
        assert await configuration_module._probe_llm_api_key_async() is None
        prices = await price_alerts_module.fetch_jupiter_prices_usd_async([mint])
        assert prices == {mint: 150.25}
        assert len(fake_client.calls) == 2

        # Monkeypatched sync hooks continue to be honored cleanly.
        monkeypatch.setattr(configuration_module, "_probe_llm_api_key", lambda: "patched-err")
        monkeypatch.setattr(price_alerts_module, "fetch_jupiter_prices_usd", lambda _m: {mint: 99.0})
        assert await configuration_module._probe_llm_api_key_async() == "patched-err"
        assert await price_alerts_module.fetch_jupiter_prices_usd_async([mint]) == {mint: 99.0}

    asyncio.run(run())
