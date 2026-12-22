"""Контракт API в режимах с генератором и без него. Работаем без внешних сервисов."""

from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app import answer, api, query_analysis
from app.query_analysis import analyze_rules
from app.search import SearchFilters


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api.settings, "client_api_keys", "test-client")
    monkeypatch.setattr(api.settings, "admin_token", "test-admin")
    monkeypatch.setitem(api.app.dependency_overrides, api.pool, object)
    # Без входа в lifespan, чтобы не открывать соединения с PostgreSQL и Redis.
    session = TestClient(api.app, headers={"X-Api-Key": "test-client"})
    yield session
    session.close()


@pytest.mark.parametrize("enabled", [False, True])
def test_capabilities(client, monkeypatch, enabled):
    monkeypatch.setattr(api.settings, "rag_enabled", enabled)
    assert client.get("/capabilities").json() == {"rag_enabled": enabled}
    assert client.get("/capabilities", headers={"X-Api-Key": "invalid"}).status_code == 401


def test_disabled_ask_does_not_start_retrieval(client, monkeypatch):
    monkeypatch.setattr(api.settings, "rag_enabled", False)
    retrieval = AsyncMock(return_value=[])
    monkeypatch.setattr(answer, "search_documents", retrieval)
    response = client.post("/ask", json={"question": "Где найти положение?"})
    assert response.status_code == 403
    assert "/search" in response.json()["detail"]
    retrieval.assert_not_awaited()


@pytest.mark.parametrize("mode", ["fts", "vector", "hybrid"])
def test_search_without_chat(client, monkeypatch, mode):
    monkeypatch.setattr(api.settings, "rag_enabled", False)
    monkeypatch.setattr(api.settings, "query_analysis", "always")
    chat = Mock(side_effect=AssertionError("Генератор отключён"))
    monkeypatch.setattr(query_analysis, "get_chat", chat)
    retrieve = AsyncMock(return_value=[])
    monkeypatch.setattr(api, "search_documents", retrieve)
    monkeypatch.setattr(api, "get_embedder", object)
    response = client.post("/search", json={
        "query": "старый приказ", "mode": mode, "analyze": True, "only_current": True,
    })
    assert response.status_code == 200
    assert response.json()["query_analysis"]["source"] == "rules"
    chat.assert_not_called()
    retrieve.assert_awaited_once()
    assert retrieve.await_args.args[3].only_current is True
    assert retrieve.await_args.args[5] == mode


def test_explicit_archive_filter_is_preserved():
    filters = SearchFilters(only_current=False)
    assert not answer.apply_analysis(filters, analyze_rules("приказы")).only_current
    assert not answer.apply_analysis(None, analyze_rules("старые приказы")).only_current
