"""Утилиты командной строки.

  python -m app.cli seed config/sources.yaml   # создать источники из YAML
  python -m app.cli sync 1                     # поставить синхронизацию источника в очередь
  python -m app.cli reindex 1                  # переобработать все документы ИСТОЧНИКА №1 (после правок парсинга)
  python -m app.cli reindex-doc 305            # переобработать один ДОКУМЕНТ №305
  python -m app.cli ocr 305                    # диагностика распознавания документа №305 (в базу не пишет)
  python -m app.cli reocr all                  # перераспознать все сканы без текста и нечитаемые документы
  python -m app.cli search "приказ о ВКР"      # быстрый поиск из консоли
  python -m app.cli eval 5                     # оценка качества на эталонном наборе (top-k)
"""

import asyncio
import sys

import yaml
from arq import create_pool
from arq.connections import RedisSettings
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.db import get_pool, init_db
from app.evaluation import run_evaluation
from app.models import get_embedder
from app.search import search_documents


async def seed(path: str) -> None:
    await init_db()
    pool = await get_pool()
    data = yaml.safe_load(open(path, encoding="utf-8"))
    async with pool.connection() as conn:
        for src in data["sources"]:
            cur = await conn.execute(
                "INSERT INTO sources (name, kind, config) VALUES (%s, %s, %s) "
                "ON CONFLICT (name) DO UPDATE SET config = EXCLUDED.config RETURNING id",
                (src["name"], src["kind"], Jsonb(src.get("config", {}))),
            )
            print(f"source #{(await cur.fetchone())['id']}: {src['name']}")


async def sync(source_id: int) -> None:
    redis = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    job = await redis.enqueue_job("sync_source", source_id)
    print(f"queued job {job.job_id if job else '-'}")


async def reindex(source_id: int) -> None:
    async with (await get_pool()).connection() as conn:
        cur = await conn.execute("UPDATE documents SET content_hash = NULL WHERE source_id = %s", (source_id,))
        print(f"reset {cur.rowcount} documents")
    await sync(source_id)


REOCR_SQL = """
    SELECT id FROM documents
    WHERE removed_at IS NULL AND NOT excluded AND mime = 'application/pdf'
      AND (needs_ocr OR (ocr_used AND coalesce(text_quality, 0) < 0.6))
    ORDER BY id"""


async def _enqueue_docs(ids: list[int]) -> None:
    redis = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    for doc_id in ids:
        await redis.enqueue_job("reindex_one", doc_id)
    print(f"поставлено в очередь документов: {len(ids)}. Ход работы: docker compose logs -f worker")


async def reindex_doc(doc_id: int) -> None:
    await _enqueue_docs([doc_id])


async def reocr(_: str) -> None:
    await init_db()
    async with (await get_pool()).connection() as conn:
        cur = await conn.execute(REOCR_SQL)
        ids = [r["id"] for r in await cur.fetchall()]
    await _enqueue_docs(ids)


async def ocr_check(doc_id: int) -> None:
    """Скачивает документ и прогоняет разбор с OCR прямо в консоли, показывая причину неудачи."""
    import time

    import httpx

    from app.ingestion.indexer import upload_path
    from app.ingestion.parsers import OcrOptions, parse

    async with (await get_pool()).connection() as conn:
        cur = await conn.execute("SELECT url, title FROM documents WHERE id = %s", (doc_id,))
        doc = await cur.fetchone()
    if doc is None:
        print("документ не найден")
        return
    s = get_settings()
    print(f"документ: {doc['title']}\n{doc['url']}")
    if doc["url"].startswith("upload://"):
        content, ctype = upload_path(doc["url"]).read_bytes(), ""
    else:
        async with httpx.AsyncClient(follow_redirects=True, timeout=120,
                                     headers={"User-Agent": s.crawl_user_agent}) as client:
            r = await client.get(doc["url"])
            r.raise_for_status()
            content, ctype = r.content, r.headers.get("content-type", "")
    print(f"размер: {len(content) // 1024} КБ; распознаю, это может занять несколько минут…")
    t0 = time.perf_counter()
    parsed = await asyncio.to_thread(
        parse, doc["url"], ctype, content, doc["title"],
        OcrOptions(enabled=True, max_pages=s.ocr_max_pages, languages=s.ocr_languages))
    print(f"время: {time.perf_counter() - t0:.0f} с")
    if parsed is None:
        print("формат не поддерживается")
        return
    q = f"{parsed.quality:.2f}" if parsed.quality is not None else "—"
    print(f"OCR применён: {parsed.ocr_used}; качество текста: {q}; символов: {len(parsed.text)}")
    if parsed.ocr_error:
        print(f"ошибка: {parsed.ocr_error}")
    print("\nначало текста:\n" + " ".join(parsed.text.split())[:600])


async def search(query: str) -> None:
    docs = await search_documents(await get_pool(), get_embedder(), query)
    for d in docs:
        print(f"{d['score']:.4f}  [{d['doc_type']}] {d['title']}  {d['url']}")
        print("        " + d["chunks"][0][:200].replace("\n", " "))


async def evaluate(k: int) -> None:
    await init_db()
    r = await run_evaluation(await get_pool(), k=k)
    if not r["questions"]:
        print("Эталонный набор пуст: отметьте правильные документы в админке, раздел «Проверка поиска».")
        return
    print(f"вопросов: {r['questions']}, k={k}\n")
    print(f"{'режим':8} {'Hit@k':>7} {'Recall@k':>9} {'MRR':>6} {'мс':>6}")
    for mode, m in r["modes"].items():
        print(f"{mode:8} {m['hit']:7.3f} {m['recall']:9.3f} {m['mrr']:6.3f} {m['ms']:6}")


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    cmd, arg = sys.argv[1], sys.argv[2]
    coro = {"seed": lambda: seed(arg), "sync": lambda: sync(int(arg)), "reindex": lambda: reindex(int(arg)),
            "reindex-doc": lambda: reindex_doc(int(arg)), "reocr": lambda: reocr(arg),
            "ocr": lambda: ocr_check(int(arg)),
            "eval": lambda: evaluate(int(arg)),
            "search": lambda: search(arg)}.get(cmd)
    if coro is None:
        print(__doc__)
        sys.exit(1)
    asyncio.run(coro())


if __name__ == "__main__":
    main()
