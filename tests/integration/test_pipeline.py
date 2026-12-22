from collections import Counter

import pytest

from app.api import get_document, graph_documents
from app.ingestion.indexer import SyncBusy, _mark_missing, index_item, recover_stale_runs, start_run
from app.ingestion.versions import resolve_statuses
from app.search import SearchFilters, search_documents

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]

FILLER = "Настоящий документ регулирует порядок работы подразделений организации. " * 3


async def add(pool, embedder, source_id, name, title, text, run_id=None):
    return await index_item(pool, embedder, source_id, run_id, f"https://ex.org/{name}.txt", "text/plain",
                            text.encode(), title, Counter())


async def doc(pool, doc_id):
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT * FROM documents WHERE id = %s", (doc_id,))
        return await cur.fetchone()


async def test_migrations_applied(pool):
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        assert [r["version"] for r in await cur.fetchall()] == [1, 2, 3, 4]


async def test_index_extracts_metadata_and_chunks(clean, embedder, source_id):
    d = await add(clean, embedder, source_id, "p1", "Приказ о стоимости обучения",
                  f"ПРИКАЗ\n\n02.04.2026 № 0869/о\n\nОб утверждении стоимости обучения.\n\n{FILLER}")
    row = await doc(clean, d)
    assert row["doc_type"] == "order" and row["doc_number"] == "0869/о" and str(row["doc_date"]) == "2026-04-02"
    async with clean.connection() as conn:
        cur = await conn.execute("SELECT count(*) AS n FROM chunks WHERE document_id = %s", (d,))
        assert (await cur.fetchone())["n"] >= 1
    # повторная индексация тех же байтов ничего не меняет
    stats = Counter()
    await index_item(clean, embedder, source_id, None, "https://ex.org/p1.txt", "text/plain",
                     f"ПРИКАЗ\n\n02.04.2026 № 0869/о\n\nОб утверждении стоимости обучения.\n\n{FILLER}".encode(),
                     "Приказ о стоимости обучения", stats)
    assert stats["unchanged"] == 1


async def test_revoked_document_leaves_current_search(clean, embedder, source_id):
    old = await add(clean, embedder, source_id, "old", "Приказ о стоимости обучения в бакалавриате",
                    f"ПРИКАЗ\n\n15.05.2025 № 1371/о\n\nСтоимость обучения в бакалавриате составляет 400 000 рублей.\n\n{FILLER}")
    new = await add(clean, embedder, source_id, "new", "Приказ о стоимости обучения в бакалавриате",
                    f"ПРИКАЗ\n\n02.04.2026 № 0869/о\n\nСтоимость обучения в бакалавриате составляет 450 000 рублей.\n\n"
                    f"{FILLER}\n\nПризнать утратившим силу приказ от 15.05.2025 № 1371/о.")
    await resolve_statuses(clean)
    assert (await doc(clean, old))["status"] == "revoked"
    assert (await doc(clean, new))["status"] == "active"

    current = await search_documents(clean, embedder, "стоимость обучения в бакалавриате", SearchFilters())
    assert [d["document_id"] for d in current] == [new]
    everything = await search_documents(clean, embedder, "стоимость обучения в бакалавриате",
                                        SearchFilters(only_current=False))
    assert {d["document_id"] for d in everything} == {old, new}
    for mode in ("fts", "vector"):
        assert await search_documents(clean, embedder, "стоимость обучения", SearchFilters(), mode=mode)


async def test_graph_document_selection_and_projection(clean, embedder, source_id):
    assert await graph_documents(q="", p=clean) == []
    target = await add(clean, embedder, source_id, "a", "Приказ о закупках",
                       f"Приказ от 01.03.2025 № 15. {FILLER}")
    root = await add(clean, embedder, source_id, "b", "Изменения",
                     f"Приказ от 12.05.2025 № 33. {FILLER}\n"
                     "1. Признать утратившим силу приказ от 01.03.2025 № 15.\n"
                     "2. Внести изменения в приказ от 05.03.2025 № 17.")
    await resolve_statuses(clean)
    rows = await graph_documents(q="", p=clean)
    assert [(r["id"], r["links"]) for r in rows] == [(root, 2), (target, 1)]
    assert (await graph_documents(q=" ЗАКУПК ", p=clean))[0]["id"] == target
    assert await graph_documents(q="%", p=clean) == []
    node = await get_document(root, p=clean, compact=True)
    assert "text" not in node and "text" in await get_document(root, p=clean)
    assert {r["target_document_id"] for r in node["relations"]} == {target, None}
    assert (await get_document(target, p=clean, compact=True))["referenced_by"][0]["id"] == root


async def test_amendment_is_not_revocation(clean, embedder, source_id):
    revoked = await add(clean, embedder, source_id, "a", "Приказ о закупках",
                        f"Приказ от 01.03.2025 № 15. {FILLER}")
    amended = await add(clean, embedder, source_id, "b", "Приказ о поставках",
                        f"Приказ от 05.03.2025 № 17. {FILLER}")
    await add(clean, embedder, source_id, "c", "Приказ об изменениях",
              f"Приказ от 12.05.2025 № 33. {FILLER}\n"
              "1. Признать утратившим силу приказ от 01.03.2025 № 15.\n"
              "2. Внести изменения в приказ от 05.03.2025 № 17.")
    await resolve_statuses(clean)
    assert (await doc(clean, revoked))["status"] == "revoked"
    assert (await doc(clean, amended))["status"] == "active"


async def test_new_edition_supersedes_old(clean, embedder, source_id):
    t = "Прейскурант стоимости обучения по программам бакалавриата на {} учебный год"
    old = await add(clean, embedder, source_id, "pr25", t.format("2025/2026"),
                    f"ПРИКАЗ\n\n15.05.2025 № 1371/о\n\nПрейскурант стоимости обучения.\n\n{FILLER}")
    new = await add(clean, embedder, source_id, "pr26", t.format("2026/2027"),
                    f"ПРИКАЗ\n\n02.04.2026 № 0869/о\n\nПрейскурант стоимости обучения.\n\n{FILLER}")
    await resolve_statuses(clean)
    o = await doc(clean, old)
    assert o["status"] == "superseded" and o["superseded_by"] == new
    found = await search_documents(clean, embedder, "прейскурант стоимости обучения", SearchFilters())
    assert old not in [d["document_id"] for d in found]


async def test_relations_respect_dates(clean, embedder, source_id):
    x = await add(clean, embedder, source_id, "x", "Приказ о практике 2024",
                  f"ПРИКАЗ\n\n01.03.2024 № 100/о\n\nО практике.\n\n{FILLER}")
    y = await add(clean, embedder, source_id, "y", "Приказ о практике 2025",
                  f"ПРИКАЗ\n\n01.03.2025 № 100/о\n\nО практике.\n\n{FILLER}")
    # ссылка без даты → самый поздний документ с этим номером, изданный не позже ссылающегося
    z = await add(clean, embedder, source_id, "z", "Приказ об отмене",
                  f"ПРИКАЗ\n\n01.06.2025 № 205/о\n\n{FILLER}\n\nПризнать утратившим силу приказ № 100/о.")
    # ссылка с датой → документ именно с этой датой
    w = await add(clean, embedder, source_id, "w", "Приказ об отмене старого",
                  f"ПРИКАЗ\n\n10.01.2026 № 7/о\n\n{FILLER}\n\nПризнать утратившим силу приказ от 01.03.2024 № 100/о.")
    await resolve_statuses(clean)
    async with clean.connection() as conn:
        cur = await conn.execute("SELECT document_id, target_document_id FROM doc_relations WHERE relation = 'revokes'")
        links = {r["document_id"]: r["target_document_id"] for r in await cur.fetchall()}
    assert links[z] == y
    assert links[w] == x


async def test_missing_documents_removed_only_after_repeated_absence(clean, embedder, source_id):
    run1 = await start_run(clean, source_id)
    a = await add(clean, embedder, source_id, "a", "Документ А", f"Документ А.\n\n{FILLER}", run1)
    b = await add(clean, embedder, source_id, "b", "Документ Б", f"Документ Б.\n\n{FILLER}", run1)
    c = await add(clean, embedder, source_id, "c", "Документ В", f"Документ В.\n\n{FILLER}", run1)
    async with clean.connection() as conn:
        await conn.execute("UPDATE sync_runs SET status = 'ok' WHERE id = %s", (run1,))

    run2 = await start_run(clean, source_id)  # в этом обходе документы Б и В не встретились; В — ошибка загрузки
    await add(clean, embedder, source_id, "a", "Документ А", f"Документ А.\n\n{FILLER} ", run2)
    removed = await _mark_missing(clean, source_id, run2, {"https://ex.org/c.txt"}, threshold=2)
    assert removed == 0
    assert (await doc(clean, b))["missing_runs"] == 1 and (await doc(clean, c))["missing_runs"] == 0
    async with clean.connection() as conn:
        await conn.execute("UPDATE sync_runs SET status = 'ok' WHERE id = %s", (run2,))

    run3 = await start_run(clean, source_id)
    removed = await _mark_missing(clean, source_id, run3, set(), threshold=2)
    assert removed == 1
    assert (await doc(clean, b))["removed_at"] is not None
    assert (await doc(clean, a))["removed_at"] is None


async def test_parallel_runs_blocked_and_stale_runs_recovered(clean, source_id):
    await start_run(clean, source_id)
    with pytest.raises(SyncBusy):
        await start_run(clean, source_id)
    assert await recover_stale_runs(clean) == 1
    assert await start_run(clean, source_id)


async def test_answer_verifies_quotes_and_logs_query(clean, embedder, source_id, monkeypatch):
    import app.answer as answer

    d = await add(clean, embedder, source_id, "pay", "Порядок оплаты обучения",
                  f"Оплата обучения производится в личном кабинете банковской картой.\n\n{FILLER}")

    class FakeChat:
        async def complete(self, messages, json_mode=False, temperature=0.0):
            return ('{"claims": ['
                    '{"text": "Оплатить можно картой в личном кабинете", "source": 1, '
                    '"quote": "производится в личном кабинете банковской картой"},'
                    '{"text": "Можно платить криптовалютой", "source": 1, "quote": "оплата криптовалютой принимается"}]}')

    monkeypatch.setattr(answer, "get_chat", lambda: FakeChat())
    monkeypatch.setattr(answer, "get_embedder", lambda: embedder)
    result = await answer.answer_question(clean, "Как оплатить обучение?", channel="test")
    assert result["verification"] == {"total": 2, "verified": 1, "rejected": ["Можно платить криптовалютой"]}
    assert result["sources"][0]["document_id"] == d
    async with clean.connection() as conn:
        cur = await conn.execute("SELECT channel, verified, total FROM queries WHERE id = %s", (result["query_id"],))
        assert await cur.fetchone() == {"channel": "test", "verified": 1, "total": 2}


async def test_evaluation_on_golden_set(clean, embedder, source_id, monkeypatch):
    import app.evaluation as evaluation

    target = await add(clean, embedder, source_id, "rass", "Порядок предоставления рассрочки оплаты",
                       f"Рассрочка оплаты за обучение предоставляется по заявлению студента.\n\n{FILLER}")
    await add(clean, embedder, source_id, "obsh", "Плата за общежитие",
              f"Плата за проживание в общежитии вносится ежемесячно.\n\n{FILLER}")
    async with clean.connection() as conn:
        await conn.execute("INSERT INTO golden (question, document_ids) VALUES (%s, %s)",
                           ("как получить рассрочку оплаты обучения", [target]))
    monkeypatch.setattr(evaluation, "get_embedder", lambda: embedder)
    r = await evaluation.run_evaluation(clean, k=3)
    assert r["questions"] == 1
    assert r["modes"]["hybrid"]["hit"] == 1.0
    assert r["details"][0]["ranks"]["hybrid"] == 1
    assert r["id"]
