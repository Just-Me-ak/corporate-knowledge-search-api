"""REST API.

Публичная часть (для бота, MCP и других клиентов; ключ X-Api-Key, если заданы CLIENT_API_KEYS):
  /search, /ask, /feedback, а также /files/{id} — скачивание документа по ссылке из ответа.
Администрирование (заголовок X-Admin-Token): источники, обновления, документы, журнал вопросов,
эталонный набор и оценка качества. Веб-интерфейс администратора: /admin/."""

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Literal

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.answer import RagDisabled, answer_question, apply_analysis
from app.config import get_settings
from app.db import get_pool, init_db
from app.evaluation import run_evaluation
from app.ingestion.crawler import Crawler
from app.ingestion.indexer import upload_path
from app.models import get_embedder
from app.query_analysis import analyze_query
from app.search import SearchFilters, search_documents

logging.basicConfig(level=logging.INFO)
settings = get_settings()
ADMIN_DIR = Path(__file__).resolve().parent.parent / "admin"
ALLOWED_UPLOADS = (".pdf", ".docx", ".doc", ".txt")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    app.state.pool = await get_pool()
    app.state.arq = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    yield
    await app.state.arq.close()
    await app.state.pool.close()


app = FastAPI(title="KB Search", version="2.0.0", lifespan=lifespan)


def pool(request: Request):
    return request.app.state.pool


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if settings.admin_token and x_admin_token != settings.admin_token:
        raise HTTPException(401, "Неверный токен администратора")


def require_client(x_api_key: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
    keys = settings.client_keys
    if not keys:
        return
    if x_api_key in keys or (settings.admin_token and x_admin_token == settings.admin_token):
        return
    raise HTTPException(401, "Нужен ключ клиента в заголовке X-Api-Key")


public = APIRouter(dependencies=[Depends(require_client)])
admin = APIRouter(dependencies=[Depends(require_admin)])


# --- схемы ---------------------------------------------------------------
class WebsiteConfig(BaseModel):
    start_urls: list[str] = Field(min_length=1)
    stay_in_section: bool = True
    allowed_domains: list[str] | None = None
    include_patterns: list[str] = []
    exclude_patterns: list[str] = []
    max_pages: int = Field(300, ge=1, le=20000)
    max_files: int = Field(500, ge=0, le=20000)
    max_depth: int = Field(3, ge=0, le=10)
    use_sitemap: bool = False

    def validate_all(self) -> None:
        for u in self.start_urls:
            if not re.match(r"^https?://[^/\s]+", u):
                raise HTTPException(422, f"Адрес должен начинаться с http:// или https://: {u}")
        for p in self.include_patterns + self.exclude_patterns:
            try:
                re.compile(p)
            except re.error as e:
                raise HTTPException(422, f"Некорректное регулярное выражение «{p}»: {e}") from e


class SourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["website", "upload"]
    config: WebsiteConfig | None = None
    enabled: bool = True


class SourcePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    config: WebsiteConfig | None = None
    enabled: bool | None = None


class DocumentPatch(BaseModel):
    excluded: bool


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class SearchIn(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"query": "оплата обучения", "limit": 5}]}}

    query: str = Field(min_length=2, max_length=1000)
    limit: int = Field(5, ge=1, le=20)
    prefer_types: list[str] | None = None
    only_current: bool = True
    date_from: date | None = None
    source_ids: list[int] | None = None
    mode: Literal["hybrid", "vector", "fts"] = "hybrid"
    analyze: bool = False


class AskIn(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"question": "Как оплатить обучение?"}]}}

    question: str = Field(min_length=2, max_length=1000)
    history: list[Message] = Field(default_factory=list, max_length=12)
    prefer_types: list[str] | None = None
    only_current: bool = True
    date_from: date | None = None
    analyze: bool = True
    channel: str = Field("api", max_length=40)


class FeedbackIn(BaseModel):
    query_id: int
    value: Literal[1, -1]


class GoldenToggle(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    document_id: int
    only_current: bool = True


# --- служебное и публичное ---------------------------------------------------
@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/admin/")


@app.get("/health")
async def health(p=Depends(pool)):
    async with p.connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok"}


class Capabilities(BaseModel):
    rag_enabled: bool


@public.get("/capabilities")
async def capabilities() -> Capabilities:
    """Настройки функций установки. Доступность модели здесь не проверяется."""
    return Capabilities(rag_enabled=settings.rag_enabled)


@public.post("/search")
async def search(body: SearchIn, p=Depends(pool)):
    filters = SearchFilters(body.only_current, body.date_from, body.source_ids, body.prefer_types)
    qa, query = None, body.query
    if body.analyze:
        qa = await analyze_query(body.query)
        filters, query = apply_analysis(filters, qa), qa.query
    results = await search_documents(p, get_embedder(), query, filters, body.limit, body.mode)
    return {"results": results, "query_analysis": qa.as_dict() if qa else None}


@public.post("/ask", responses={403: {"description": "Генерация ответов отключена в этой установке"}})
async def ask(body: AskIn, p=Depends(pool)):
    filters = SearchFilters(body.only_current, body.date_from, None, body.prefer_types)
    history = [m.model_dump() for m in body.history]
    try:
        return await answer_question(p, body.question, filters, history=history, analyze=body.analyze,
                                     channel=body.channel)
    except RagDisabled as exc:
        raise HTTPException(403, str(exc)) from exc


@public.post("/feedback", status_code=204)
async def feedback(body: FeedbackIn, p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute("UPDATE queries SET feedback = %s WHERE id = %s", (body.value, body.query_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Вопрос не найден")


@app.get("/files/{doc_id}")
async def download(doc_id: int, p=Depends(pool)):
    """Ссылка на первоисточник из ответа: загруженный файл отдаём сами, остальное — редирект."""
    async with p.connection() as conn:
        cur = await conn.execute("SELECT url, title FROM documents WHERE id = %s AND NOT excluded", (doc_id,))
        doc = await cur.fetchone()
    if doc is None:
        raise HTTPException(404, "Документ не найден")
    if doc["url"].startswith("upload://"):
        path = upload_path(doc["url"])
        if not path.is_file():
            raise HTTPException(404, "Файл удалён из хранилища")
        return FileResponse(path, filename=path.name)
    return RedirectResponse(doc["url"])


# --- администрирование: сводка ------------------------------------------------
@admin.get("/auth/check", status_code=204)
async def auth_check():
    return None


@admin.get("/stats")
async def stats(p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            """SELECT
                 count(*) FILTER (WHERE removed_at IS NULL AND NOT excluded)                          AS documents,
                 (SELECT count(*) FROM chunks)                                                          AS chunks,
                 count(*) FILTER (WHERE status = 'revoked' AND removed_at IS NULL)                      AS revoked,
                 count(*) FILTER (WHERE status = 'superseded' AND removed_at IS NULL)                   AS superseded,
                 count(*) FILTER (WHERE needs_ocr AND removed_at IS NULL AND NOT excluded)              AS needs_ocr,
                 count(*) FILTER (WHERE ocr_used AND removed_at IS NULL)                                AS ocr_used,
                 count(*) FILTER (WHERE excluded)                                                       AS excluded,
                 count(*) FILTER (WHERE removed_at IS NOT NULL)                                         AS removed,
                 count(*) FILTER (WHERE doc_type IN ('order', 'directive') AND doc_number IS NULL
                                  AND removed_at IS NULL AND NOT excluded)                               AS no_number,
                 (SELECT count(*) FROM doc_relations WHERE target_document_id IS NOT NULL)              AS relations
               FROM documents"""
        )
        totals = await cur.fetchone()
        cur = await conn.execute(
            """SELECT coalesce(doc_type, 'file') AS doc_type, count(*) AS n FROM documents
               WHERE removed_at IS NULL AND NOT excluded GROUP BY 1 ORDER BY 2 DESC"""
        )
        totals["by_type"] = {r["doc_type"]: r["n"] for r in await cur.fetchall()}
        cur = await conn.execute(
            """SELECT r.*, s.name AS source_name FROM sync_runs r JOIN sources s ON s.id = r.source_id
               ORDER BY r.id DESC LIMIT 1"""
        )
        totals["last_run"] = await cur.fetchone()
        cur = await conn.execute(
            """SELECT count(*) AS n FROM crawl_errors WHERE run_id IN (
                   SELECT DISTINCT ON (source_id) id FROM sync_runs ORDER BY source_id, id DESC)"""
        )
        totals["recent_errors"] = (await cur.fetchone())["n"]
        cur = await conn.execute(
            """SELECT count(*) AS total,
                      count(*) FILTER (WHERE verified > 0)            AS answered,
                      count(*) FILTER (WHERE feedback = 1)            AS liked,
                      count(*) FILTER (WHERE feedback = -1)           AS disliked,
                      coalesce(round(avg(latency_ms)), 0)::int        AS avg_latency_ms
               FROM queries WHERE created_at > now() - interval '7 days'"""
        )
        totals["queries_7d"] = await cur.fetchone()
    return totals


# --- источники -----------------------------------------------------------
@admin.get("/sources")
async def list_sources(p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            """SELECT s.*,
                      (SELECT count(*) FROM documents d
                       WHERE d.source_id = s.id AND d.removed_at IS NULL AND NOT d.excluded) AS documents,
                      (SELECT row_to_json(r) FROM sync_runs r WHERE r.source_id = s.id
                       ORDER BY r.id DESC LIMIT 1) AS last_run
               FROM sources s ORDER BY s.id"""
        )
        return await cur.fetchall()


@admin.post("/sources", status_code=201)
async def create_source(body: SourceIn, p=Depends(pool)):
    if body.kind == "website":
        if body.config is None:
            raise HTTPException(422, "Для сайта укажите адрес раздела")
        body.config.validate_all()
    config = body.config.model_dump() if body.config and body.kind == "website" else {}
    async with p.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO sources (name, kind, config, enabled) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (name) DO NOTHING RETURNING *",
            (body.name, body.kind, Jsonb(config), body.enabled),
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(409, "Источник с таким названием уже есть")
    return row


@admin.patch("/sources/{source_id}")
async def update_source(source_id: int, body: SourcePatch, p=Depends(pool)):
    if body.config:
        body.config.validate_all()
    async with p.connection() as conn:
        cur = await conn.execute(
            """UPDATE sources SET
                 name = coalesce(%(name)s, name),
                 config = coalesce(%(config)s, config),
                 enabled = coalesce(%(enabled)s, enabled)
               WHERE id = %(id)s RETURNING *""",
            {"id": source_id, "name": body.name, "enabled": body.enabled,
             "config": Jsonb(body.config.model_dump()) if body.config else None},
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(404, "Источник не найден")
    return row


@admin.delete("/sources/{source_id}", status_code=204)
async def delete_source(source_id: int, p=Depends(pool)):
    async with p.connection() as conn:
        await conn.execute("DELETE FROM sources WHERE id = %s", (source_id,))


@admin.post("/sources/preview")
async def preview_source(config: WebsiteConfig):
    """Пробный обход: до 30 страниц без индексации, файлы только перечисляются.
    Показывает, что попадёт в базу, до долгого настоящего обхода."""
    config.validate_all()
    cfg = config.model_dump()
    cfg["max_pages"] = min(config.max_pages, 30)
    cfg["delay"] = 0.2
    crawler = Crawler(cfg, settings, preview=True)

    async def consume():
        async for _ in crawler.crawl():
            pass

    timed_out = False
    try:
        await asyncio.wait_for(consume(), timeout=60)
    except asyncio.TimeoutError:
        timed_out = True
    return {
        "pages": crawler.visited_pages,
        "files": [{"url": u, "title": t} for u, t in crawler.discovered_files[:300]],
        "files_total": len(crawler.discovered_files),
        "errors": [{"url": u, "stage": s, "message": m} for u, s, m in crawler.errors[:50]],
        "limited": timed_out or not crawler.exhausted,
    }


async def _running_run(p, source_id: int) -> dict | None:
    async with p.connection() as conn:
        cur = await conn.execute("SELECT id FROM sync_runs WHERE source_id = %s AND status = 'running'", (source_id,))
        return await cur.fetchone()


@admin.post("/sources/{source_id}/sync", status_code=202)
async def sync_source(source_id: int, request: Request, p=Depends(pool)):
    if await _running_run(p, source_id):
        raise HTTPException(409, "Обновление этого источника уже идёт")
    # повторный клик до старта задачи безопасен: воркер откажется запускать второй обход (SyncBusy)
    job = await request.app.state.arq.enqueue_job("sync_source", source_id)
    return {"job_id": job.job_id if job else None}


@admin.post("/sources/{source_id}/upload", status_code=202)
async def upload(source_id: int, request: Request, files: list[UploadFile] = File(...)):
    target_dir = Path(settings.data_dir) / "uploads" / str(source_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    queued = []
    for file in files:
        safe_name = re.sub(r"[^\w.\-]+", "_", Path(file.filename or "file").name)
        if not safe_name.lower().endswith(ALLOWED_UPLOADS):
            raise HTTPException(422, f"Формат не поддерживается: {file.filename}. Можно PDF, DOCX, DOC, TXT")
        (target_dir / safe_name).write_bytes(await file.read())
        job = await request.app.state.arq.enqueue_job("index_upload", source_id, str(target_dir / safe_name),
                                                      safe_name)
        queued.append({"file": safe_name, "job_id": job.job_id if job else None})
    return {"queued": queued}


# --- обновления --------------------------------------------------------------
@admin.get("/runs")
async def list_runs(source_id: int | None = None, limit: int = Query(30, le=200), p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            """SELECT r.*, s.name AS source_name,
                      extract(epoch FROM coalesce(r.finished_at, now()) - r.started_at)::int AS duration_s,
                      (SELECT count(*) FROM crawl_errors e WHERE e.run_id = r.id) AS error_count
               FROM sync_runs r JOIN sources s ON s.id = r.source_id
               WHERE (%(sid)s::int IS NULL OR r.source_id = %(sid)s)
               ORDER BY r.id DESC LIMIT %(lim)s""",
            {"sid": source_id, "lim": limit},
        )
        return await cur.fetchall()


@admin.get("/runs/{run_id}/errors")
async def run_errors(run_id: int, p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            "SELECT url, stage, message, at FROM crawl_errors WHERE run_id = %s ORDER BY id LIMIT 500", (run_id,))
        return await cur.fetchall()


@admin.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(run_id: int, p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            "UPDATE sync_runs SET cancel_requested = TRUE WHERE id = %s AND status = 'running'", (run_id,))
    if cur.rowcount == 0:
        raise HTTPException(409, "Это обновление уже завершено")
    return {"ok": True}


# --- документы -----------------------------------------------------------
@admin.get("/documents")
async def list_documents(
    source_id: int | None = None,
    doc_type: str | None = None,
    status: Literal["active", "revoked", "superseded"] | None = None,
    state: Literal["indexed", "needs_ocr", "no_number", "excluded", "removed", "all"] = "indexed",
    q: str | None = Query(None, description="подстрока в названии, номере или адресе"),
    limit: int = Query(50, le=200),
    offset: int = 0,
    p=Depends(pool),
):
    state_sql = {
        "indexed": "d.removed_at IS NULL AND NOT d.excluded",
        "needs_ocr": "d.removed_at IS NULL AND NOT d.excluded AND d.needs_ocr",
        "no_number": "d.removed_at IS NULL AND NOT d.excluded AND d.doc_type IN ('order', 'directive') "
                     "AND d.doc_number IS NULL",
        "excluded": "d.excluded",
        "removed": "d.removed_at IS NOT NULL",
        "all": "TRUE",
    }[state]
    where = f"""{state_sql}
        AND (%(sid)s::int IS NULL OR d.source_id = %(sid)s)
        AND (%(dt)s::text IS NULL OR coalesce(d.doc_type, 'file') = %(dt)s)
        AND (%(st)s::text IS NULL OR d.status = %(st)s)
        AND (%(q)s::text IS NULL OR d.title ILIKE '%%' || %(q)s || '%%'
             OR d.doc_number ILIKE %(q)s OR d.url ILIKE '%%' || %(q)s || '%%')"""
    params = {"sid": source_id, "dt": doc_type, "st": status, "q": q, "lim": limit, "off": offset}
    async with p.connection() as conn:
        cur = await conn.execute(f"SELECT count(*) AS n FROM documents d WHERE {where}", params)
        total = (await cur.fetchone())["n"]
        cur = await conn.execute(
            f"""SELECT d.id, d.source_id, d.url, d.title, d.mime, d.doc_type, d.doc_number, d.doc_date, d.period,
                       d.status, d.superseded_by, d.needs_ocr, d.ocr_used, d.excluded, d.updated_at, d.removed_at,
                       (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunks
                FROM documents d WHERE {where}
                ORDER BY d.doc_date DESC NULLS LAST, d.id DESC
                LIMIT %(lim)s OFFSET %(off)s""",
            params,
        )
        items = await cur.fetchall()
    return {"items": items, "total": total}


@admin.get("/graph/documents")
async def graph_documents(q: str = Query("", max_length=200), p=Depends(pool)):
    """Подборка начальных узлов. Считаем и входящие, и несопоставленные ссылки."""
    async with p.connection() as conn:
        cur = await conn.execute(
            """WITH endpoints AS (
                   SELECT document_id AS id FROM doc_relations
                   UNION ALL SELECT target_document_id FROM doc_relations WHERE target_document_id IS NOT NULL
                   UNION ALL SELECT id FROM documents WHERE superseded_by IS NOT NULL
                   UNION ALL SELECT superseded_by FROM documents WHERE superseded_by IS NOT NULL
               ), counts AS (
                   SELECT id, count(*) AS links FROM endpoints GROUP BY id
               )
               SELECT d.id, d.title, d.doc_number, coalesce(c.links, 0) AS links
               FROM documents d LEFT JOIN counts c USING (id)
               WHERE %(q)s = '' OR d.id::text = %(q)s
                  OR strpos(lower(d.title), lower(%(q)s)) > 0
                  OR strpos(lower(d.doc_number), lower(%(q)s)) > 0
               ORDER BY (d.id::text = %(q)s) DESC, links DESC, d.id DESC LIMIT 20""",
            {"q": q.strip()},
        )
        return await cur.fetchall()


@admin.get("/documents/{doc_id}")
async def get_document(doc_id: int, p=Depends(pool), compact: bool = False):
    # При просмотре графа не передаём текст и служебные поля документа.
    fields = ("d.id, d.title, d.doc_number, d.doc_date, d.doc_type, d.source_id, d.superseded_by"
              if compact else "d.*")
    async with p.connection() as conn:
        cur = await conn.execute(
            f"""SELECT {fields}, s.name AS source_name, n.title AS superseded_by_title,
                      (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunks
               FROM documents d
               LEFT JOIN sources s ON s.id = d.source_id
               LEFT JOIN documents n ON n.id = d.superseded_by
               WHERE d.id = %s""",
            (doc_id,),
        )
        doc = await cur.fetchone()
        if doc is None:
            raise HTTPException(404, "Документ не найден")
        cur = await conn.execute(
            """SELECT r.relation, r.target_number, r.target_date, r.target_document_id, t.title AS target_title
               FROM doc_relations r LEFT JOIN documents t ON t.id = r.target_document_id
               WHERE r.document_id = %s ORDER BY r.relation, r.target_number, r.target_date""",
            (doc_id,),
        )
        doc["relations"] = await cur.fetchall()
        cur = await conn.execute(
            """SELECT s.id, s.title, s.doc_number, s.doc_date, r.relation
               FROM doc_relations r JOIN documents s ON s.id = r.document_id
               WHERE r.target_document_id = %s ORDER BY s.id, r.relation""",
            (doc_id,),
        )
        doc["referenced_by"] = await cur.fetchall()
        cur = await conn.execute(
            "SELECT id, title, period, doc_date FROM documents WHERE superseded_by = %s ORDER BY period DESC",
            (doc_id,),
        )
        doc["older_versions"] = await cur.fetchall()
    return doc


@admin.patch("/documents/{doc_id}")
async def update_document(doc_id: int, body: DocumentPatch, p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            "UPDATE documents SET excluded = %s WHERE id = %s RETURNING id, excluded", (body.excluded, doc_id)
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(404, "Документ не найден")
    return row


@admin.post("/documents/reocr", status_code=202)
async def reocr_documents(request: Request, p=Depends(pool)):
    """Перераспознать все сканы без текста и документы с нечитаемым текстом."""
    from app.cli import REOCR_SQL

    async with p.connection() as conn:
        cur = await conn.execute(REOCR_SQL)
        ids = [r["id"] for r in await cur.fetchall()]
    for doc_id in ids:
        await request.app.state.arq.enqueue_job("reindex_one", doc_id)
    return {"queued": len(ids)}


@admin.post("/documents/{doc_id}/reindex", status_code=202)
async def reindex_document(doc_id: int, request: Request):
    job = await request.app.state.arq.enqueue_job("reindex_one", doc_id)
    return {"job_id": job.job_id if job else None}


# --- журнал вопросов ---------------------------------------------------------
@admin.get("/queries")
async def list_queries(
    filter: Literal["all", "unanswered", "disliked", "liked"] = "all",
    q: str | None = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
    p=Depends(pool),
):
    cond = {"all": "TRUE", "unanswered": "verified = 0", "disliked": "feedback = -1", "liked": "feedback = 1"}[filter]
    where = f"{cond} AND (%(q)s::text IS NULL OR question ILIKE '%%' || %(q)s || '%%')"
    params = {"q": q, "lim": limit, "off": offset}
    async with p.connection() as conn:
        cur = await conn.execute(f"SELECT count(*) AS n FROM queries WHERE {where}", params)
        total = (await cur.fetchone())["n"]
        cur = await conn.execute(
            f"""SELECT id, created_at, channel, question, rewritten, answer, claims, sources, verified, total,
                       latency_ms, feedback, error
                FROM queries WHERE {where} ORDER BY id DESC LIMIT %(lim)s OFFSET %(off)s""",
            params,
        )
        return {"items": await cur.fetchall(), "total": total}


# --- эталонный набор и оценка ------------------------------------------------
@admin.get("/golden")
async def list_golden(p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            """SELECT g.id, g.question, g.only_current, g.created_at,
                      coalesce(json_agg(json_build_object('id', d.id, 'title', d.title))
                               FILTER (WHERE d.id IS NOT NULL), '[]') AS documents
               FROM golden g LEFT JOIN documents d ON d.id = ANY(g.document_ids)
               GROUP BY g.id ORDER BY g.id DESC"""
        )
        return await cur.fetchall()


@admin.post("/golden/toggle")
async def toggle_golden(body: GoldenToggle, p=Depends(pool)):
    """Отмечает (или снимает отметку) документ как правильный ответ на вопрос."""
    question = body.question.strip()
    async with p.connection() as conn, conn.transaction():
        cur = await conn.execute("SELECT id, document_ids FROM golden WHERE question = %s FOR UPDATE", (question,))
        row = await cur.fetchone()
        if row is None:
            cur = await conn.execute(
                "INSERT INTO golden (question, document_ids, only_current) VALUES (%s, %s, %s) RETURNING *",
                (question, [body.document_id], body.only_current))
            return await cur.fetchone()
        ids = list(row["document_ids"])
        ids = [i for i in ids if i != body.document_id] if body.document_id in ids else ids + [body.document_id]
        if not ids:
            await conn.execute("DELETE FROM golden WHERE id = %s", (row["id"],))
            return {"id": row["id"], "question": question, "document_ids": []}
        cur = await conn.execute("UPDATE golden SET document_ids = %s WHERE id = %s RETURNING *", (ids, row["id"]))
        return await cur.fetchone()


@admin.get("/golden/lookup")
async def golden_lookup(question: str, p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute("SELECT document_ids FROM golden WHERE question = %s", (question.strip(),))
        row = await cur.fetchone()
    return {"document_ids": row["document_ids"] if row else []}


@admin.delete("/golden/{golden_id}", status_code=204)
async def delete_golden(golden_id: int, p=Depends(pool)):
    async with p.connection() as conn:
        await conn.execute("DELETE FROM golden WHERE id = %s", (golden_id,))


@admin.post("/eval/run")
async def eval_run(k: int = Query(5, ge=1, le=20), p=Depends(pool)):
    return await run_evaluation(p, k=k)


@admin.get("/eval/runs")
async def eval_runs(p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute(
            "SELECT id, created_at, k, questions, results->'modes' AS modes FROM eval_runs ORDER BY id DESC LIMIT 20")
        return await cur.fetchall()


@admin.get("/eval/runs/{run_id}")
async def eval_run_detail(run_id: int, p=Depends(pool)):
    async with p.connection() as conn:
        cur = await conn.execute("SELECT id, created_at, k, questions, results FROM eval_runs WHERE id = %s", (run_id,))
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(404, "Оценка не найдена")
    return row


app.include_router(public)
app.include_router(admin)

if ADMIN_DIR.is_dir():
    app.mount("/admin", StaticFiles(directory=ADMIN_DIR, html=True), name="admin")
