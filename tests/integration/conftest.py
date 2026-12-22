"""Интеграционные тесты на настоящем PostgreSQL + pgvector.

Запуск: docker compose --profile test run --rm tests
База kb_test создаётся заново при каждом запуске; рабочая база не затрагивается.
Вместо модели эмбеддингов — детерминированный «мешок слов», поэтому Ollama не нужен."""

import hashlib
import os
import re

import numpy as np
import psycopg
import pytest
import pytest_asyncio


class FakeEmbedder:
    """Вектор = частоты основ слов, разложенные хешем по 1024 измерениям.
    Похожие по словам тексты получают близкие векторы — достаточно для проверки SQL и логики."""

    dim = 1024
    model = "fake"

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for w in re.findall(r"\w+", text.lower()):
            v[int(hashlib.md5(w[:5].encode()).hexdigest(), 16) % self.dim] += 1.0
        n = np.linalg.norm(v)
        if not n:
            v[0] = 1.0
            return v
        return v / n

    async def embed_passages(self, texts):
        return [self._vec(t) for t in texts]

    async def embed_query(self, text):
        return self._vec(text)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def pool():
    url = os.environ["DATABASE_URL"]
    base, dbname = url.rsplit("/", 1)
    async with await psycopg.AsyncConnection.connect(base + "/postgres", autocommit=True) as conn:
        await conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{dbname}"')

    from app.db import close_pool, get_pool, init_db
    await init_db()
    await init_db()  # повторный запуск не должен ничего ломать
    p = await get_pool()
    yield p
    await close_pool()


@pytest.fixture(scope="session")
def embedder():
    return FakeEmbedder()


@pytest_asyncio.fixture(loop_scope="session")
async def clean(pool):
    async with pool.connection() as conn:
        await conn.execute(
            "TRUNCATE sources, documents, chunks, doc_relations, sync_runs, crawl_errors, queries, golden, eval_runs "
            "RESTART IDENTITY CASCADE")
    return pool


@pytest_asyncio.fixture(loop_scope="session")
async def source_id(clean):
    async with clean.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO sources (name, kind, config) VALUES ('test', 'website', '{}') RETURNING id")
        return (await cur.fetchone())["id"]
