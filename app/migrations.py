"""Версионированные миграции схемы.

Каждая миграция применяется один раз; номер записывается в schema_migrations.
Миграция 1 идемпотентна (IF NOT EXISTS), поэтому базы, созданные до появления
версионирования, подхватываются без потери данных."""

MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "initial schema", """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS sources (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL CHECK (kind IN ('website', 'upload')),
    config      JSONB NOT NULL DEFAULT '{{}}',
    enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id          SERIAL PRIMARY KEY,
    source_id   INT REFERENCES sources(id) ON DELETE CASCADE,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status      TEXT NOT NULL DEFAULT 'running',
    stats       JSONB NOT NULL DEFAULT '{{}}',
    error       TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id            SERIAL PRIMARY KEY,
    source_id     INT REFERENCES sources(id) ON DELETE CASCADE,
    url           TEXT NOT NULL UNIQUE,
    title         TEXT,
    mime          TEXT,
    doc_type      TEXT,
    doc_number    TEXT,
    doc_date      DATE,
    status        TEXT NOT NULL DEFAULT 'active',
    needs_ocr     BOOLEAN NOT NULL DEFAULT FALSE,
    content_hash  TEXT,
    text          TEXT,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    removed_at    TIMESTAMPTZ,
    last_seen_run INT
);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS excluded BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS ocr_used BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS documents_type_idx ON documents (doc_type);
CREATE INDEX IF NOT EXISTS documents_number_idx ON documents (lower(doc_number));

CREATE TABLE IF NOT EXISTS chunks (
    id           BIGSERIAL PRIMARY KEY,
    document_id  INT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    idx          INT NOT NULL,
    text         TEXT NOT NULL,
    embedding    vector({dim}),
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('russian', text)) STORED
);
CREATE INDEX IF NOT EXISTS chunks_doc_idx ON chunks (document_id);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS chunks_emb_idx ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS doc_relations (
    id                 SERIAL PRIMARY KEY,
    document_id        INT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    relation           TEXT NOT NULL,
    target_number      TEXT NOT NULL,
    target_date        DATE,
    target_document_id INT REFERENCES documents(id) ON DELETE SET NULL
);
"""),
    (2, "versions, crawl reliability, conditional requests", """
-- редакции периодических документов: период (учебный/календарный год) и ссылка на новую редакцию
ALTER TABLE documents ADD COLUMN IF NOT EXISTS period INT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS superseded_by INT REFERENCES documents(id) ON DELETE SET NULL;
-- надёжное удаление: сколько полных обходов подряд документ не встречался
ALTER TABLE documents ADD COLUMN IF NOT EXISTS missing_runs INT NOT NULL DEFAULT 0;
-- условные запросы: не скачивать неизменившиеся файлы
ALTER TABLE documents ADD COLUMN IF NOT EXISTS etag TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS last_modified TEXT;

ALTER TABLE sync_runs ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS crawl_errors (
    id        BIGSERIAL PRIMARY KEY,
    run_id    INT NOT NULL REFERENCES sync_runs(id) ON DELETE CASCADE,
    url       TEXT NOT NULL,
    stage     TEXT NOT NULL,          -- fetch | parse | index
    message   TEXT NOT NULL,
    at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS crawl_errors_run_idx ON crawl_errors (run_id);
"""),
    (3, "query log, feedback, golden set, evaluation", """
CREATE TABLE IF NOT EXISTS queries (
    id          BIGSERIAL PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    channel     TEXT NOT NULL DEFAULT 'api',
    question    TEXT NOT NULL,
    rewritten   TEXT,
    analysis    JSONB,
    answer      TEXT,
    claims      JSONB,
    sources     JSONB,
    verified    INT NOT NULL DEFAULT 0,
    total       INT NOT NULL DEFAULT 0,
    latency_ms  INT,
    feedback    SMALLINT,               -- 1 / -1
    error       TEXT
);
CREATE INDEX IF NOT EXISTS queries_created_idx ON queries (created_at DESC);

CREATE TABLE IF NOT EXISTS golden (
    id            SERIAL PRIMARY KEY,
    question      TEXT NOT NULL UNIQUE,
    document_ids  INT[] NOT NULL DEFAULT '{{}}',
    only_current  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS eval_runs (
    id          SERIAL PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    k           INT NOT NULL,
    questions   INT NOT NULL,
    results     JSONB NOT NULL
);
"""),
    (4, "ocr diagnostics", """
ALTER TABLE documents ADD COLUMN IF NOT EXISTS ocr_error TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS text_quality REAL;
"""),
]
