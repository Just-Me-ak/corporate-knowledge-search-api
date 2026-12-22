"""Гибридный поиск: векторный (pgvector, HNSW) + полнотекстовый (tsvector, русская морфология),
объединение рангов методом Reciprocal Rank Fusion, фильтры по статусу и периоду,
мягкое предпочтение типа документа и опциональный реранкер.

Режимы vector / fts / hybrid нужны для сравнительного эксперимента (app/evaluation.py)."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np
from psycopg_pool import AsyncConnectionPool

from app.config import get_settings
from app.models import Embedder, get_reranker

RRF_K = 60
TYPE_BOOST = 1.3
Mode = Literal["hybrid", "vector", "fts"]


@dataclass
class SearchFilters:
    only_current: bool = True               # без отменённых и заменённых новой редакцией
    date_from: date | None = None
    source_ids: list[int] | None = None
    prefer_types: list[str] | None = None   # мягкое предпочтение: повышает, но не отсекает


def build_tsquery(query: str) -> str | None:
    """Запрос на естественном языке → OR-запрос по словам.
    websearch_to_tsquery требует совпадения ВСЕХ слов, что для вопросов слишком строго;
    стоп-слова отбросит словарь russian, ранжирование поднимет документы с большим числом совпадений."""
    words = re.findall(r"[0-9A-Za-zА-Яа-яЁё]{2,}", query)
    return " | ".join(dict.fromkeys(w.lower() for w in words)) or None


def _where(f: SearchFilters) -> str:
    conds = ["d.removed_at IS NULL", "NOT d.excluded"]
    if f.only_current:
        conds.append("d.status = 'active'")
    if f.date_from:
        # у веб-страниц даты нет — не теряем их из-за фильтра по периоду
        conds.append("(d.doc_date IS NULL OR d.doc_date >= %(date_from)s)")
    if f.source_ids:
        conds.append("d.source_id = ANY(%(source_ids)s)")
    return " AND ".join(conds)


async def search_chunks(
    pool: AsyncConnectionPool,
    embedder: Embedder,
    query: str,
    filters: SearchFilters | None = None,
    limit: int = 10,
    mode: Mode = "hybrid",
    qvec: np.ndarray | None = None,
) -> list[dict]:
    s = get_settings()
    f = filters or SearchFilters()
    where = _where(f)
    k = s.search_candidates

    if mode == "fts":
        qvec = np.zeros(s.embed_dim, dtype=np.float32)
    elif qvec is None:
        qvec = await embedder.embed_query(query)
    params = {
        "qvec": qvec,
        "tsq": build_tsquery(query) if mode != "vector" else None,
        "k_vec": k if mode != "fts" else 0,
        "k_fts": k,
        "pool_size": max(limit * 3, 20),
        "date_from": f.date_from,
        "source_ids": f.source_ids,
    }
    sql = f"""
    WITH vec AS (
        SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> %(qvec)s) AS rnk
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE {where}
        ORDER BY c.embedding <=> %(qvec)s
        LIMIT %(k_vec)s
    ), fts AS (
        SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q) DESC) AS rnk
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        CROSS JOIN to_tsquery('russian', %(tsq)s) AS q
        WHERE c.tsv @@ q AND {where}
        ORDER BY ts_rank_cd(c.tsv, q) DESC
        LIMIT %(k_fts)s
    ), fused AS (
        SELECT id, SUM(1.0 / ({RRF_K} + rnk)) AS score
        FROM (SELECT * FROM vec UNION ALL SELECT * FROM fts) u
        GROUP BY id
    )
    SELECT c.id AS chunk_id, c.document_id, c.text, f.score::float AS score,
           d.title, d.url, d.doc_type, d.doc_number, d.doc_date, d.status, d.superseded_by
    FROM fused f
    JOIN chunks c ON c.id = f.id
    JOIN documents d ON d.id = c.document_id
    ORDER BY f.score DESC
    LIMIT %(pool_size)s
    """
    async with pool.connection() as conn:
        # при фильтрах HNSW иначе может вернуть меньше кандидатов, чем просили (pgvector ≥ 0.8)
        async with conn.transaction():
            await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
            cur = await conn.execute(sql, params)
            rows = await cur.fetchall()

    reranker = get_reranker()
    if reranker and rows:
        scores = await reranker.rerank(query, [r["text"] for r in rows])
        for r, sc in zip(rows, scores):
            r["score"] = sc

    prefer = set(f.prefer_types or [])
    for r in rows:
        if r["doc_type"] in prefer:
            r["score"] *= TYPE_BOOST
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows[:limit]


def group_by_document(hits: list[dict], max_chunks_per_doc: int = 3) -> list[dict]:
    """Сворачивает фрагменты в документы, сохраняя порядок по лучшему фрагменту."""
    docs: dict[int, dict] = {}
    for h in hits:
        doc = docs.get(h["document_id"])
        if doc is None:
            doc = docs[h["document_id"]] = {
                k: h.get(k) for k in ("document_id", "title", "url", "doc_type", "doc_number", "doc_date",
                                      "status", "superseded_by")
            }
            doc["score"] = h["score"]
            doc["chunks"] = []
        if len(doc["chunks"]) < max_chunks_per_doc:
            doc["chunks"].append(h["text"])
    return list(docs.values())


async def search_documents(pool, embedder, query, filters=None, limit=5, mode: Mode = "hybrid",
                           qvec: np.ndarray | None = None) -> list[dict]:
    hits = await search_chunks(pool, embedder, query, filters, limit=limit * 4, mode=mode, qvec=qvec)
    return group_by_document(hits)[:limit]
