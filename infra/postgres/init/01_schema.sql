-- Schema for the Meridian Mutual claims assistant POC.
-- Runs once, when the Postgres volume is first created (`make reset` recreates it).

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------- Policy documents and chunks ----------

CREATE TABLE documents (
    doc_id          text        NOT NULL,
    version         text        NOT NULL,
    title           text        NOT NULL,
    product_line    text        NOT NULL,
    uin             text,
    branch          text        NOT NULL DEFAULT 'ALL',
    effective_from  date        NOT NULL,
    effective_to    date,
    file_path       text        NOT NULL,
    sha256          text        NOT NULL,
    pages           int,
    chunk_count     int         NOT NULL DEFAULT 0,
    parse_mode      text,                       -- 'clauses' or 'fallback'
    status          text        NOT NULL DEFAULT 'processing'
                                CHECK (status IN ('processing', 'active', 'failed')),
    ingested_at     timestamptz,
    PRIMARY KEY (doc_id, version)
);
CREATE UNIQUE INDEX documents_sha256 ON documents (sha256) WHERE status = 'active';

CREATE TABLE chunks (
    chunk_id        text        PRIMARY KEY,    -- {doc_id}:{version}:{clause_no}
    doc_id          text        NOT NULL,
    version         text        NOT NULL,
    title           text        NOT NULL,
    product_line    text        NOT NULL,
    uin             text,
    branch          text        NOT NULL,
    effective_from  date        NOT NULL,
    effective_to    date,
    clause_no       text        NOT NULL,
    clause_title    text,
    breadcrumb      text        NOT NULL,
    page_start      int         NOT NULL,
    page_end        int         NOT NULL,
    seq             int         NOT NULL,       -- order within the document
    text            text        NOT NULL,
    tsv             tsvector    GENERATED ALWAYS AS (
                        setweight(to_tsvector('english', coalesce(clause_title, '')), 'A') ||
                        setweight(to_tsvector('english', text), 'B') ||
                        setweight(to_tsvector('english', breadcrumb), 'C')
                    ) STORED,
    embedding       vector(768) NOT NULL,
    FOREIGN KEY (doc_id, version) REFERENCES documents (doc_id, version) ON DELETE CASCADE
);
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX chunks_filter ON chunks (product_line, branch);
CREATE INDEX chunks_doc ON chunks (doc_id, version, seq);

-- ---------- Ingestion jobs and progress ----------

CREATE TABLE ingest_jobs (
    job_id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    created_by      text        NOT NULL,
    status          text        NOT NULL DEFAULT 'running'
                                CHECK (status IN ('running', 'done')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz
);

CREATE TABLE ingest_items (
    item_id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id          uuid        NOT NULL REFERENCES ingest_jobs (job_id) ON DELETE CASCADE,
    seq             int         NOT NULL,
    filename        text        NOT NULL,
    file_path       text        NOT NULL,       -- where the upload is kept until processed
    metadata        jsonb       NOT NULL,       -- doc_id, title, product_line, branch, uin, version, dates
    replace_existing boolean    NOT NULL DEFAULT false,
    doc_id          text,
    version         text,
    stage           text        NOT NULL DEFAULT 'waiting',
    -- waiting, validating, extracting, clauses, embedding, indexing, ready, failed, skipped, interrupted
    progress_pct    int         NOT NULL DEFAULT 0,
    pages_done      int         NOT NULL DEFAULT 0,
    pages_total     int         NOT NULL DEFAULT 0,
    clauses_found   int         NOT NULL DEFAULT 0,
    chunks_embedded int         NOT NULL DEFAULT 0,
    chunks_total    int         NOT NULL DEFAULT 0,
    warnings        jsonb       NOT NULL DEFAULT '[]',
    error           text,
    stage_timings   jsonb       NOT NULL DEFAULT '{}',
    started_at      timestamptz,
    finished_at     timestamptz
);
CREATE INDEX ingest_items_job ON ingest_items (job_id, seq);

-- ---------- Conversations ----------

CREATE TABLE conversations (
    conversation_id uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         text        NOT NULL,
    mode            text        NOT NULL CHECK (mode IN ('policy', 'summary', 'status', 'draft')),
    claim_id        text,
    title           text        NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX conversations_user ON conversations (user_id, updated_at DESC);

CREATE TABLE messages (
    message_id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id     uuid        NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    role                text        NOT NULL CHECK (role IN ('user', 'assistant')),
    content             text        NOT NULL,
    status              text        CHECK (status IN ('verified', 'unverified', 'partly_cited', 'refused', 'error', 'info')),
    citations           jsonb       NOT NULL DEFAULT '[]',
    retrieved_chunk_ids text[]      NOT NULL DEFAULT '{}',
    model               text,
    tokens_in           int,
    tokens_out          int,
    ttft_ms             int,
    latency_ms          int,
    feedback            jsonb,
    created_at          timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX messages_conversation ON messages (conversation_id, created_at);

-- ---------- Claim summary cache ----------

CREATE TABLE summary_cache (
    claim_id        text        NOT NULL,
    doc_set_hash    text        NOT NULL,
    summary         text        NOT NULL,
    sources         jsonb       NOT NULL DEFAULT '[]',
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (claim_id, doc_set_hash)
);

-- ---------- Audit (insert-only for the app) ----------

CREATE TABLE audit (
    audit_id        bigserial   PRIMARY KEY,
    request_id      uuid        NOT NULL,
    ts              timestamptz NOT NULL DEFAULT now(),
    user_id         text        NOT NULL,
    message_id      uuid,
    mode            text        NOT NULL,
    question        text,
    answer          text,
    chunk_ids       text[]      NOT NULL DEFAULT '{}',
    doc_versions    text[]      NOT NULL DEFAULT '{}',
    tool_calls      jsonb       NOT NULL DEFAULT '[]',
    model           text,
    status          text,
    latency_ms      int,
    ttft_ms         int,
    tokens_in       int,
    tokens_out      int
);
