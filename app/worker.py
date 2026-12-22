"""Фоновые задачи (arq + Redis): синхронизация источников, индексация загруженных файлов,
переиндексация документа, ночное обновление. Запуск: arq app.worker.WorkerSettings"""

import logging
from collections import Counter
from pathlib import Path

from arq import cron
from arq.connections import RedisSettings

from app.config import get_settings
from app.db import get_pool, init_db
from app.ingestion.indexer import SyncBusy, index_item, recover_stale_runs, reindex_document, sync_website
from app.ingestion.versions import resolve_statuses
from app.models import get_embedder

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)
settings = get_settings()


async def startup(ctx: dict) -> None:
    await init_db()
    ctx["pool"] = await get_pool()
    ctx["embedder"] = get_embedder()
    recovered = await recover_stale_runs(ctx["pool"])
    if recovered:
        log.warning("closed %s runs interrupted by restart", recovered)


async def sync_source(ctx: dict, source_id: int) -> int | None:
    pool = ctx["pool"]
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT * FROM sources WHERE id = %s AND enabled", (source_id,))
        source = await cur.fetchone()
    if not source or source["kind"] != "website":
        log.warning("source %s not found, disabled or not a website", source_id)
        return None
    try:
        return await sync_website(pool, ctx["embedder"], source)
    except SyncBusy as e:
        log.info("%s", e)
        return None


async def index_upload(ctx: dict, source_id: int, path: str, filename: str) -> dict:
    stats: Counter = Counter()
    content = Path(path).read_bytes()
    url = f"upload://{source_id}/{filename}"
    title = Path(filename).stem.replace("_", " ")
    await index_item(ctx["pool"], ctx["embedder"], source_id, None, url, "", content, title, stats)
    await resolve_statuses(ctx["pool"])
    return dict(stats)


async def reindex_one(ctx: dict, doc_id: int) -> dict:
    return await reindex_document(ctx["pool"], ctx["embedder"], doc_id)


async def sync_all(ctx: dict) -> None:
    async with ctx["pool"].connection() as conn:
        cur = await conn.execute("SELECT id FROM sources WHERE enabled AND kind = 'website' ORDER BY id")
        ids = [r["id"] for r in await cur.fetchall()]
    for source_id in ids:
        await sync_source(ctx, source_id)


class WorkerSettings:
    functions = [sync_source, index_upload, reindex_one]
    cron_jobs = [cron(sync_all, hour={settings.resync_hour}, minute={0})]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    job_timeout = 6 * 3600
    max_jobs = 2
