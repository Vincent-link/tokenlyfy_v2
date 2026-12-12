import hello_agents.api.configuration as _noa_api_configuration
from hello_agents.api import app as app_module


def test_only_jupiter_v2_swap_routes_are_exposed(monkeypatch, tmp_path):
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "routes.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)

    app = app_module.create_app()
    paths = set(app.openapi()["paths"])

    assert {
        "/trading/solana/swap/preview",
        "/trading/solana/swap/order",
        "/trading/solana/swap/execute",
    } <= paths
    assert {
        "/trading/fee/status",
        "/trading/tokens/search",
        "/trading/tokens/{mint}",
        "/trading/jupiter/quote",
        "/trading/swap/preview",
        "/trading/jupiter/swap",
        "/trading/solana/blockhash",
        "/trading/solana/simulate",
        "/trading/solana/send",
        "/trading/solana/signature-status",
    }.isdisjoint(paths)


def test_public_api_brand_remains_noa(monkeypatch, tmp_path):
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "brand.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)

    app = app_module.create_app()

    assert app.title == "Noa Onchain API"
