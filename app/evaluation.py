"""Оценка качества поиска на эталонном наборе (таблица golden).

Метрики на уровне документов для каждого режима поиска (fts / vector / hybrid):
  Hit@k    — доля вопросов, где хотя бы один правильный документ попал в top-k;
  Recall@k — средняя доля найденных правильных документов в top-k;
  MRR      — средний обратный ранг первого правильного документа.
Вектор запроса считается один раз и переиспользуется во всех режимах."""

import time

from psycopg.types.json import Jsonb

from app.models import get_embedder
from app.search import SearchFilters, search_documents

MODES = ("fts", "vector", "hybrid")


def score(ranked_ids: list[int], expected: set[int], k: int) -> tuple[float, float, float, int | None]:
    found = [i for i, doc_id in enumerate(ranked_ids[:k], 1) if doc_id in expected]
    first = found[0] if found else None
    hit = 1.0 if found else 0.0
    recall = len(found) / len(expected) if expected else 0.0
    rr = 1.0 / first if first else 0.0
    return hit, recall, rr, first


async def run_evaluation(pool, k: int = 5, save: bool = True) -> dict:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, question, document_ids, only_current FROM golden "
            "WHERE cardinality(document_ids) > 0 ORDER BY id")
        golden = await cur.fetchall()
    if not golden:
        return {"k": k, "questions": 0, "modes": {}, "details": []}

    embedder = get_embedder()
    totals = {m: {"hit": 0.0, "recall": 0.0, "mrr": 0.0, "ms": 0.0} for m in MODES}
    details = []
    for g in golden:
        expected = set(g["document_ids"])
        t0 = time.perf_counter()
        qvec = await embedder.embed_query(g["question"])
        embed_ms = (time.perf_counter() - t0) * 1000
        row = {"id": g["id"], "question": g["question"], "ranks": {}}
        for mode in MODES:
            t0 = time.perf_counter()
            docs = await search_documents(pool, embedder, g["question"], SearchFilters(only_current=g["only_current"]),
                                          limit=k, mode=mode, qvec=qvec)
            ms = (time.perf_counter() - t0) * 1000 + (embed_ms if mode != "fts" else 0)
            hit, recall, rr, first = score([d["document_id"] for d in docs], expected, k)
            t = totals[mode]
            t["hit"] += hit
            t["recall"] += recall
            t["mrr"] += rr
            t["ms"] += ms
            row["ranks"][mode] = first
        details.append(row)

    n = len(golden)
    modes = {m: {"hit": round(t["hit"] / n, 3), "recall": round(t["recall"] / n, 3),
                 "mrr": round(t["mrr"] / n, 3), "ms": round(t["ms"] / n)} for m, t in totals.items()}
    result = {"k": k, "questions": n, "modes": modes, "details": details}
    if save:
        async with pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO eval_runs (k, questions, results) VALUES (%s, %s, %s) RETURNING id, created_at",
                (k, n, Jsonb(result)))
            row = await cur.fetchone()
            result["id"], result["created_at"] = row["id"], row["created_at"].isoformat()
    return result
