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
