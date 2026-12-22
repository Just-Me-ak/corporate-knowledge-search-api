"""Конвейер индексации: проверка изменений → разбор → метаданные → фрагменты → векторы → БД.

Надёжность обхода:
- ошибки сохраняются по адресам (таблица crawl_errors) и видны в админке;
- документ убирается из поиска, только если его нет N полных обходов подряд
  (сетевой сбой или ошибка разбора не считаются исчезновением);
- неизменившиеся файлы не скачиваются повторно (ETag / Last-Modified);
- обход можно остановить из админки."""

import asyncio
import hashlib
import logging
from collections import Counter
from pathlib import Path

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.config import get_settings
from app.ingestion.chunker import chunk_text
from app.ingestion.crawler import Crawler, CrawlItem
from app.ingestion.metadata import extract_metadata, extract_period
from app.ingestion.parsers import OcrOptions, parse
from app.ingestion.versions import resolve_statuses
from app.models import Embedder

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 80
PROGRESS_EVERY = 10


class SyncBusy(RuntimeError):
    pass


def contextualize(title: str, meta, chunk: str) -> str:
    """Каждый фрагмент получает «шапку» документа: без неё кусок из середины
    приказа теряет связь с темой, номером и датой."""
    head = title
    if meta.doc_number:
        head += f" (№ {meta.doc_number}"
        head += f" от {meta.doc_date:%d.%m.%Y})" if meta.doc_date else ")"
    return f"{head}\n\n{chunk}"


async def mark_seen(pool: AsyncConnectionPool, url: str, run_id: int | None,
                    etag: str | None = None, last_modified: str | None = None) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            """UPDATE documents SET last_seen_run = %s, fetched_at = now(), removed_at = NULL, missing_runs = 0,
                      etag = coalesce(%s, etag), last_modified = coalesce(%s, last_modified)
               WHERE url = %s""",
            (run_id, etag, last_modified, url),
        )


async def index_item(
    pool: AsyncConnectionPool,
    embedder: Embedder,
    source_id: int,
    run_id: int | None,
    url: str,
    content_type: str,
    content: bytes,
    title_hint: str | None,
    stats: Counter,
    etag: str | None = None,
    last_modified: str | None = None,
) -> int | None:
    # Изменения определяем по хешу исходных байтов: неизменившийся файл не парсим вовсе
    # (важно для сканов — OCR занимает минуты)
    content_hash = hashlib.sha256(content).hexdigest()
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT id, content_hash FROM documents WHERE url = %s", (url,))
        existing = await cur.fetchone()
    if existing and existing["content_hash"] == content_hash:
        await mark_seen(pool, url, run_id, etag, last_modified)
        stats["unchanged"] += 1
        return existing["id"]

    s = get_settings()
    ocr = OcrOptions(enabled=s.ocr_enabled, max_pages=s.ocr_max_pages, languages=s.ocr_languages)
    # парсинг и OCR — синхронная CPU-работа, выносим из event loop
    parsed = await asyncio.to_thread(parse, url, content_type, content, title_hint, ocr)
    if parsed is None:
        stats["skipped"] += 1
        return None

    meta = extract_metadata(parsed.title, parsed.text, url, is_page=parsed.mime == "text/html")
    period = extract_period(parsed.title)
    has_text = len(parsed.text) >= MIN_TEXT_CHARS
    chunks = chunk_text(parsed.text, s.chunk_size, s.chunk_overlap) if has_text else []
    texts = [contextualize(parsed.title, meta, c) for c in chunks]
    vectors = await embedder.embed_passages(texts) if texts else []

    async with pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            """
            INSERT INTO documents (source_id, url, title, mime, doc_type, doc_number, doc_date, period,
                                   needs_ocr, ocr_used, content_hash, text, last_seen_run, etag, last_modified,
                                   ocr_error, text_quality)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (url) DO UPDATE SET
                title = EXCLUDED.title, mime = EXCLUDED.mime, doc_type = EXCLUDED.doc_type,
                doc_number = EXCLUDED.doc_number, doc_date = EXCLUDED.doc_date, period = EXCLUDED.period,
                needs_ocr = EXCLUDED.needs_ocr, ocr_used = EXCLUDED.ocr_used,
                content_hash = EXCLUDED.content_hash, text = EXCLUDED.text,
                last_seen_run = EXCLUDED.last_seen_run, etag = EXCLUDED.etag,
                last_modified = EXCLUDED.last_modified,
                ocr_error = EXCLUDED.ocr_error, text_quality = EXCLUDED.text_quality,
                updated_at = now(), fetched_at = now(), removed_at = NULL, missing_runs = 0
            RETURNING id
            """,
            (source_id, url, parsed.title, parsed.mime, meta.doc_type, meta.doc_number, meta.doc_date, period,
             parsed.needs_ocr, parsed.ocr_used, content_hash, parsed.text, run_id,
             etag, last_modified, parsed.ocr_error, parsed.quality),
        )
        doc_id = (await cur.fetchone())["id"]
        if parsed.ocr_error and run_id:
            await conn.execute(
                "INSERT INTO crawl_errors (run_id, url, stage, message) VALUES (%s, %s, 'parse', %s)",
                (run_id, url, f"OCR: {parsed.ocr_error}"))
        await conn.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
        await conn.execute("DELETE FROM doc_relations WHERE document_id = %s", (doc_id,))
        async with conn.cursor() as c:
            if texts:
                await c.executemany(
                    "INSERT INTO chunks (document_id, idx, text, embedding) VALUES (%s, %s, %s, %s)",
                    [(doc_id, i, t, v) for i, (t, v) in enumerate(zip(texts, vectors))],
                )
            if meta.relations:
                await c.executemany(
                    "INSERT INTO doc_relations (document_id, relation, target_number, target_date) "
                    "VALUES (%s, %s, %s, %s)",
                    [(doc_id, rel, num, dt) for rel, num, dt in meta.relations],
                )

    stats["updated" if existing else "new"] += 1
    if parsed.ocr_used:
        stats["ocr"] += 1
    if parsed.ocr_error:
        stats["ocr_failed"] += 1
    if not has_text:
        stats["needs_ocr" if parsed.needs_ocr else "empty"] += 1
    return doc_id


# --- синхронизация сайта -----------------------------------------------------------

async def _save_progress(pool, run_id: int, stats: Counter, errors: list, flushed: int) -> int:
    stats["fetch_errors"] = sum(1 for _, stage, _ in errors if stage == "fetch")
    async with pool.connection() as conn:
        await conn.execute("UPDATE sync_runs SET stats = %s WHERE id = %s", (Jsonb(dict(stats)), run_id))
        new = errors[flushed:]
        if new:
            async with conn.cursor() as c:
                await c.executemany(
                    "INSERT INTO crawl_errors (run_id, url, stage, message) VALUES (%s, %s, %s, %s)",
                    [(run_id, u, st, m) for u, st, m in new],
                )
    return len(errors)


async def _finish(pool, run_id: int, stats: Counter, status: str, error: str | None = None) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE sync_runs SET stats = %s, status = %s, error = %s, finished_at = now() WHERE id = %s",
            (Jsonb(dict(stats)), status, error, run_id),
        )


async def _cancel_requested(pool, run_id: int) -> bool:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT cancel_requested FROM sync_runs WHERE id = %s", (run_id,))
        row = await cur.fetchone()
    return bool(row and row["cancel_requested"])


async def start_run(pool: AsyncConnectionPool, source_id: int) -> int:
    """Регистрирует запуск; отказывает, если обход этого источника уже идёт."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(7311, %s)", (source_id,))
        cur = await conn.execute("SELECT 1 FROM sync_runs WHERE source_id = %s AND status = 'running'", (source_id,))
        if await cur.fetchone():
            raise SyncBusy(f"обход источника {source_id} уже идёт")
        cur = await conn.execute("INSERT INTO sync_runs (source_id) VALUES (%s) RETURNING id", (source_id,))
        return (await cur.fetchone())["id"]


async def sync_website(pool: AsyncConnectionPool, embedder: Embedder, source: dict) -> int:
    run_id = await start_run(pool, source["id"])
    stats: Counter = Counter()
    s = get_settings()

    # Проверка модели эмбеддингов до обхода: иначе каждая страница упадёт с одной и той же ошибкой
    try:
        await embedder.embed_passages(["проверка"])
    except Exception as e:
        await _finish(pool, run_id, stats, "failed", f"Модель эмбеддингов недоступна: {e}")
        return run_id

    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT url, etag, last_modified FROM documents WHERE source_id = %s AND removed_at IS NULL "
            "AND (etag IS NOT NULL OR last_modified IS NOT NULL)", (source["id"],))
        validators = {r["url"]: (r["etag"], r["last_modified"]) for r in await cur.fetchall()}

    crawler = Crawler(source["config"], s, validators=validators)
    flushed = 0
    cancelled = False
    try:
        async for item in crawler.crawl():
            stats["fetched"] += 1
            await _process(pool, embedder, source["id"], run_id, item, stats, crawler)
            if stats["fetched"] % PROGRESS_EVERY == 0:
                stats["pages"], stats["files"] = crawler.pages_fetched, crawler.files_fetched
                flushed = await _save_progress(pool, run_id, stats, crawler.errors, flushed)
                if await _cancel_requested(pool, run_id):
                    cancelled = True
                    break

        stats["pages"], stats["files"] = crawler.pages_fetched, crawler.files_fetched
        await _save_progress(pool, run_id, stats, crawler.errors, flushed)

        if crawler.exhausted and not cancelled:
            stats["removed"] = await _mark_missing(pool, source["id"], run_id, crawler.failed_urls,
                                                   s.missing_runs_to_remove)
        stats.update({f"status_{k}": v for k, v in (await resolve_statuses(pool)).items()})

        if cancelled:
            await _finish(pool, run_id, stats, "cancelled", "Остановлено администратором")
        elif stats["fetched"] and stats["errors"] >= stats["fetched"]:
            await _finish(pool, run_id, stats, "failed", "Все документы завершились ошибкой — см. список ошибок")
        else:
            await _finish(pool, run_id, stats, "ok")
    except Exception as e:
        log.exception("sync failed for source %s", source["id"])
        await _finish(pool, run_id, stats, "failed", str(e)[:500])
    return run_id


async def _process(pool, embedder, source_id: int, run_id: int, item: CrawlItem, stats: Counter,
                   crawler: Crawler) -> None:
    if item.not_modified:
        await mark_seen(pool, item.url, run_id)
        stats["not_modified"] += 1
        return
    try:
        await index_item(pool, embedder, source_id, run_id, item.url, item.content_type, item.content,
                         item.title_hint, stats, item.etag, item.last_modified)
    except Exception as e:
        stats["errors"] += 1
        crawler._error(item.url, "index", f"{type(e).__name__}: {e}")
        log.exception("indexing failed: %s", item.url)


async def _mark_missing(pool, source_id: int, run_id: int, failed: set[str], threshold: int) -> int:
    """Документ, не встреченный в полном обходе, получает +1 к счётчику пропусков.
    Адреса с ошибками загрузки не считаются пропавшими. Убираем после N пропусков подряд."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            """UPDATE documents SET missing_runs = missing_runs + 1
               WHERE source_id = %s AND removed_at IS NULL AND last_seen_run IS DISTINCT FROM %s
                 AND NOT (url = ANY(%s::text[]))""",
            (source_id, run_id, list(failed)),
        )
        cur = await conn.execute(
            "UPDATE documents SET removed_at = now() WHERE source_id = %s AND removed_at IS NULL AND missing_runs >= %s",
            (source_id, threshold),
        )
        return cur.rowcount


async def recover_stale_runs(pool: AsyncConnectionPool) -> int:
    """Запуски, оставшиеся «идущими» после перезапуска воркера, закрываются как прерванные."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            """UPDATE sync_runs SET status = 'failed', finished_at = now(),
                      error = 'Обход прерван: воркер был перезапущен'
               WHERE status = 'running'"""
        )
        return cur.rowcount


# --- отдельные документы -------------------------------------------------------------

def upload_path(url: str) -> Path:
    _, _, rest = url.partition("upload://")
    source_id, _, filename = rest.partition("/")
    return Path(get_settings().data_dir) / "uploads" / source_id / filename


async def reindex_document(pool: AsyncConnectionPool, embedder: Embedder, doc_id: int) -> dict:
    """Повторно скачивает и обрабатывает один документ (кнопка в админке)."""
    import httpx

    async with pool.connection() as conn:
        cur = await conn.execute("SELECT id, source_id, url, title, mime FROM documents WHERE id = %s", (doc_id,))
        doc = await cur.fetchone()
    if doc is None:
        return {"error": "not found"}

    s = get_settings()
    if doc["url"].startswith("upload://"):
        content, content_type, etag, last_modified = upload_path(doc["url"]).read_bytes(), "", None, None
    else:
        async with httpx.AsyncClient(headers={"User-Agent": s.crawl_user_agent}, follow_redirects=True,
                                     timeout=60) as client:
            r = await client.get(doc["url"])
            r.raise_for_status()
            content, content_type = r.content, r.headers.get("content-type", "").split(";")[0].strip().lower()
            etag, last_modified = r.headers.get("etag"), r.headers.get("last-modified")

    async with pool.connection() as conn:
        await conn.execute("UPDATE documents SET content_hash = NULL WHERE id = %s", (doc_id,))
    stats: Counter = Counter()
    hint = doc["title"] if doc["mime"] != "text/html" else None
    await index_item(pool, embedder, doc["source_id"], None, doc["url"], content_type, content, hint, stats,
                     etag, last_modified)
    await resolve_statuses(pool)
    return dict(stats)
