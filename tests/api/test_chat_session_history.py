from hello_agents.api.trading_storage import TradingStorage


def test_history_hides_empty_sessions_and_keeps_real_sessions(tmp_path):
    storage = TradingStorage(str(tmp_path / "history.db"), migrate_json=False)
    storage.create_session("empty", "user-1", title="failed request")
    storage.create_session("real", "user-1", title="working request")
    storage.append_messages("real", [("user", "hello", None)])

    rows = storage.list_sessions("user-1")

    assert [row["session_id"] for row in rows] == ["real"]


def test_empty_session_cleanup_never_deletes_sessions_with_messages(tmp_path):
    storage = TradingStorage(str(tmp_path / "history.db"), migrate_json=False)
    storage.create_session("empty", "user-1", title="failed request")
    storage.create_session("real", "user-1", title="working request")
    storage.append_messages("real", [("user", "hello", None)])

    assert storage.delete_session_if_empty("empty", "user-1") is True
    assert storage.get_session_owner("empty") is None
    assert storage.delete_session_if_empty("real", "user-1") is False
    assert storage.get_session_owner("real") == "user-1"


def test_list_messages_pagination_and_session_detail_endpoint(tmp_path, monkeypatch):
    import importlib
    import base58
    from fastapi.testclient import TestClient
    from nacl.signing import SigningKey
    import hello_agents.api.configuration as config_mod
    from hello_agents.api.context_budget import prepare_session_context

    db_path = tmp_path / "session-pagination.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(config_mod, "_probe_llm_api_key", lambda: None)

    app_module = importlib.import_module("hello_agents.api.app")
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    key = SigningKey.generate()
    address = base58.b58encode(bytes(key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    sig = base58.b58encode(key.sign(nonce["message"].encode()).signature).decode()
    linked = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": sig,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    ).json()
    uid = linked["user_id"]

    storage = TradingStorage(str(db_path), migrate_json=False)
    try:
        storage.create_session("sess-pag", uid, title="Paginated")
        ids = storage.append_messages(
            "sess-pag",
            [("user" if i % 2 == 0 else "assistant", f"msg-{i}", None) for i in range(5)],
        )
        assert [row["id"] for row in storage.list_messages("sess-pag", limit=2, latest=True)] == ids[-2:]
        assert [row["id"] for row in storage.list_messages("sess-pag", after_id=ids[1], limit=2)] == ids[2:4]
        assert [row["id"] for row in storage.list_messages("sess-pag", before_id=ids[3], limit=2, latest=True)] == ids[1:3]

        page1 = client.get("/chat/sessions/sess-pag", params={"user_id": uid, "limit": 2}).json()
        assert page1["ok"] is True
        assert [m["content"] for m in page1["messages"]] == ["msg-3", "msg-4"]
        assert page1["has_more"] is True
        assert page1["next_before_id"] == ids[3]

        page2 = client.get(
            "/chat/sessions/sess-pag",
            params={"user_id": uid, "limit": 2, "before_id": page1["next_before_id"]},
        ).json()
        assert [m["content"] for m in page2["messages"]] == ["msg-1", "msg-2"]
        assert page2["has_more"] is True
        assert page2["next_before_id"] == ids[1]

        page3 = client.get(
            "/chat/sessions/sess-pag",
            params={"user_id": uid, "limit": 2, "before_id": page2["next_before_id"]},
        ).json()
        assert [m["content"] for m in page3["messages"]] == ["msg-0"]
        assert page3["has_more"] is False
        assert page3["next_before_id"] is None

        # prepare_session_context skips messages already folded into rolling summary
        for batch in range(6, 36):
            storage.append_messages(
                "sess-pag",
                [("user", f"第 {batch} 轮：我只看 SOL，不碰新币。" * 30, None)],
            )
        prepare_session_context(storage, "sess-pag", model_id="mini")
        summary = storage.get_session_summary("sess-pag")
        assert summary is not None and summary["summarized_through_message_id"] > 0

        calls: list[dict[str, object]] = []
        orig_list = storage.list_messages

        def spy_list_messages(session_id, *, limit=None, after_id=None, before_id=None, latest=False):
            calls.append({"limit": limit, "after_id": after_id, "before_id": before_id, "latest": latest})
            return orig_list(session_id, limit=limit, after_id=after_id, before_id=before_id, latest=latest)

        storage.list_messages = spy_list_messages  # type: ignore[method-assign]
        prepared = prepare_session_context(storage, "sess-pag", model_id="mini")
        assert len(calls) == 1
        assert calls[0]["after_id"] == summary["summarized_through_message_id"]
        assert prepared["total_messages"] > 0
    finally:
        storage.close()
