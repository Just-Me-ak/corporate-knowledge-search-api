"""Статусы документов: отменён (явная ссылка «признать утратившим силу»),
заменён новой редакцией (серия периодических документов), действует.

Пересчитывается целиком после каждой синхронизации — так статусы не «залипают»,
если связь или документ исчезли."""

import logging
from collections import defaultdict

from psycopg_pool import AsyncConnectionPool

from app.ingestion.metadata import same_series, series_similarity, title_signature

log = logging.getLogger(__name__)


async def resolve_relations(conn) -> None:
    """Привязывает ссылки «№ N от ДАТА» к документам.
    Номера вроде «1228/о» повторяются каждый год, поэтому:
    - если в ссылке есть дата — нужна точная дата;
    - если даты нет — берётся самый поздний документ с этим номером, изданный не позже ссылающегося."""
    await conn.execute("UPDATE doc_relations SET target_document_id = NULL WHERE target_document_id IS NOT NULL")
    await conn.execute(
        """
        UPDATE doc_relations r SET target_document_id = m.target_id
        FROM (
            SELECT DISTINCT ON (r2.id) r2.id AS rel_id, d.id AS target_id
            FROM doc_relations r2
            JOIN documents src ON src.id = r2.document_id
            JOIN documents d
              ON lower(d.doc_number) = lower(r2.target_number)
             AND d.id <> r2.document_id
             AND d.removed_at IS NULL
            WHERE (r2.target_date IS NULL OR d.doc_date IS NULL OR d.doc_date = r2.target_date)
              AND (r2.target_date IS NOT NULL OR src.doc_date IS NULL OR d.doc_date IS NULL
                   OR d.doc_date <= src.doc_date)
            ORDER BY r2.id,
                     (r2.target_date IS NOT NULL AND d.doc_date = r2.target_date) DESC,
                     d.doc_date DESC NULLS LAST
        ) m
        WHERE r.id = m.rel_id
        """
    )


def pick_supersessions(docs: list[dict]) -> dict[int, int]:
    """Для документов с периодом находит новую редакцию в той же серии.
    Возвращает {id устаревшего: id самой новой редакции}."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for d in docs:
        d["_sig"] = title_signature(d["title"] or "")
        groups[(d["source_id"], d["doc_type"])].append(d)

    result: dict[int, int] = {}
    for items in groups.values():
        for a in items:
            newest, best_key = None, None
            for b in items:
                if b["period"] <= a["period"] or not same_series(a["_sig"], b["_sig"]):
                    continue
                # самая новая редакция; при равенстве — самая похожая по названию
                key = (b["period"], series_similarity(a["_sig"], b["_sig"]), b["doc_date"] or "")
                if best_key is None or key > best_key:
                    newest, best_key = b, key
            if newest is not None:
                result[a["id"]] = newest["id"]
    return result


async def resolve_versions(conn) -> int:
    cur = await conn.execute(
        """SELECT id, source_id, doc_type, title, period, doc_date FROM documents
           WHERE period IS NOT NULL AND removed_at IS NULL AND NOT excluded"""
    )
    docs = await cur.fetchall()
    for d in docs:
        d["doc_date"] = d["doc_date"].isoformat() if d["doc_date"] else ""
    mapping = pick_supersessions(docs)
    await conn.execute("UPDATE documents SET superseded_by = NULL WHERE superseded_by IS NOT NULL")
    if mapping:
        async with conn.cursor() as c:
            await c.executemany("UPDATE documents SET superseded_by = %s WHERE id = %s",
                                [(new, old) for old, new in mapping.items()])
    return len(mapping)


async def resolve_statuses(pool: AsyncConnectionPool) -> dict:
    async with pool.connection() as conn, conn.transaction():
        await resolve_relations(conn)
        superseded = await resolve_versions(conn)
        cur = await conn.execute(
            """
            UPDATE documents d SET status = s.new_status
            FROM (
                SELECT id, CASE
                    WHEN EXISTS (SELECT 1 FROM doc_relations r
                                 WHERE r.target_document_id = documents.id AND r.relation = 'revokes') THEN 'revoked'
                    WHEN superseded_by IS NOT NULL THEN 'superseded'
                    ELSE 'active' END AS new_status
                FROM documents
            ) s
            WHERE d.id = s.id AND d.status IS DISTINCT FROM s.new_status
            """
        )
        log.info("statuses resolved: %s superseded, %s changed", superseded, cur.rowcount)
        return {"superseded": superseded, "changed": cur.rowcount}
