# Meridian Mutual Claims Assistant: Local POC plan (lean version)
### Section 5 of the design, built locally with Docker, Ollama and open-source tools (no AWS)

---

## 1. Goal and approach

**What the POC must show** (Section 5 of the design):
1. Ingest policy wordings: **10 sample documents written for the POC** (Section 7) instead of 15–30 public ones.
2. Answer policy questions with **clause-level citations**, and say "I don't know" when retrieval finds nothing relevant.
3. Run 10 test questions with answers, including at least two that are wrong or refused, with the reasons.

**Approach: build only what the POC has to prove.** We don't build a local copy of every AWS service. Production plumbing (sign-in, TLS, object storage, event pipelines, dashboards) is standard and well understood, so it is left out. The parts that carry the design's risk are built properly.

**Footprint:** 3 containers (FastAPI serving the React app and the API, the mock claims API, and Postgres) and Ollama on the Mac.
**Effort:** built by Claude Code with you reviewing each phase: about 1–2 days of work, mostly limited by review time and tuning runs (Section 9).

---

## 2. What we keep, simplify or drop

### Kept (the design depends on these)

| # | Capability | Why it matters |
|---|---|---|
| 1 | **Clause-aware chunking** with metadata (product, UIN, version, effective dates, branch, clause no., page) | Makes citations possible. |
| 1a | **Document upload with live progress** (5–10 PDFs at a time) | Shows the ingestion pipeline working end to end (Section 6). |
| 2 | **Hybrid search** (keyword + vector) | Exact terms such as "IDV", "nil depreciation" or "clause 4.2" need keyword search. |
| 3 | **Access filters added in code** (branch, product line) on every search, claim lookup, document download and conversation read | The model never chooses its own scope. |
| 4 | **Retrieval gate** | Says "I don't know" without calling the model when nothing passes the threshold. |
| 5 | **Citation check** | Every cited clause must be one that was retrieved, otherwise the answer is marked "unverified" (Section 5). |
| 6 | **Conversation history** per user | Follow-up questions; reopening past chats (Section 4.3). |
| 7 | **Audit record** per question | Question, answer, clause IDs and versions, model, latency, tokens. |
| 8 | **Evaluation script** | The reusable part: it carries over to AWS unchanged. |

### Simplified or dropped

| Production (AWS) | POC | Reason |
|---|---|---|
| Entra ID sign-in | **Dropped.** A user picker in the React app; test users in `users.yaml`; the API reads an `X-User-Id` header | The access check runs in code from a `UserContext`; its source is irrelevant for the POC. This is **not** authentication, and the write-up says so. |
| Internal ALB + TLS | **Dropped.** App on `localhost` | Nothing leaves the laptop. |
| ECS Fargate (FastAPI + web UI) | **FastAPI** (API, streaming) + **React** (Vite, TypeScript). The React build is served by FastAPI as static files | Same shape as production; one container. |
| Bedrock Claude Sonnet / Haiku | **Ollama `qwen3:8b`** for everything | One model stays loaded. `qwen2.5:3b` only as a fallback if drafts or summaries are too slow. |
| Haiku router (intent detection) | **Dropped.** The UI has explicit modes: Policy Q&A, Claim summary, Status, Draft email | Removes a model call and a source of mis-routing. |
| Titan Text Embeddings V2 | **Ollama `nomic-embed-text`** (768 dimensions) | Local and small. |
| Bedrock KB + OpenSearch Serverless | **Postgres + pgvector**: full-text search + vector search, merged with reciprocal rank fusion (RRF) | One database for everything; the fallback the design already names. |
| DynamoDB | **Same Postgres** (conversations, messages, summary cache) | No extra service. |
| S3 / claim document store | **Local folders** `data/policies/`, `data/claims/` | S3 is a later swap. |
| S3 Object Lock + Firehose + Athena | **Append-only `audit` table in Postgres** (insert only for the app's database user) | Shows the audit record; write-once storage is a production concern. |
| EventBridge + Step Functions + Lambda | **Upload page + a background worker inside the API container**, with progress in Postgres (Section 6). `make ingest` runs the same pipeline for bulk loading | No queue or workflow service needed for 5–10 documents at a time. |
| Textract | **Choose PDFs with a text layer.** Convert any scanned ones once with the `ocrmypdf` command line tool before ingesting | Text recognition isn't what the POC tests. |
| On-premises claims REST API | **Mock claims API**: a small FastAPI service with synthetic claims from `claims.json`, called over HTTP with a service key and the acting user | Same code path as production (only the URL changes); its own access check is real, so defence in depth is testable. |
| Comprehend PII | **Regex masking** for Aadhaar, PAN and bank account numbers | Covers the identifiers the design names. |
| Bedrock Guardrails | **Dropped.** Claim documents are wrapped as untrusted content; no tool can change anything | The main control from the design stays. Injection test emails are still in the evaluation. |
| CloudWatch + X-Ray | **Dropped.** Timing and token counts per request in the log and the evaluation report | Same numbers, no dashboards. |
| KMS, Secrets Manager, VPC, SCPs, DR | **Out of scope** | Noted in the write-up. |

---

## 3. Machine setup

Apple M4, 16 GB RAM, Docker 28.5, Ollama 0.17.4.

- **Ollama runs on the Mac, not in Docker.** Docker on macOS can't use the Apple GPU. The app container reaches Ollama at `http://host.docker.internal:11434`.
- **RAM:** `qwen3:8b` with 8k context ~6.5 GB, `nomic-embed-text` ~0.3 GB, two containers ~1 GB. Comfortable on 16 GB.
- Set `OLLAMA_KEEP_ALIVE=30m` so the model doesn't unload between questions.
- Node.js 20+ on the Mac for React development (`npm run dev` with hot reload, proxying `/api` to FastAPI). The Docker image builds React itself, so Node isn't needed just to run the POC.

**Ollama settings that matter:**

| Setting | Value | Why |
|---|---|---|
| `num_ctx` | `8192` | The default context is smaller and **silently cuts off** a prompt with 6 clauses. |
| `think` | `false` for answers, summaries and drafts | Qwen3's thinking mode adds seconds before the first word. |
| Embedding prefixes | `search_document: ` when indexing, `search_query: ` when searching | `nomic-embed-text` loses recall without them. |
| Token counts | Log `prompt_eval_count` and `eval_count` | Used for the cost projection; also flags truncation (prompt count equal to `num_ctx`). |

---

## 4. Architecture

```mermaid
flowchart LR
  U["Browser<br/>React app"] -- "/api (JSON + SSE stream)" --> API["FastAPI<br/>serves React build + API"]
  API --> CORE["claims_assistant package<br/>acl · retrieve · answer · citations · audit"]
  CORE -- "chat + embeddings" --> OLL["Ollama on the Mac<br/>qwen3:8b · nomic-embed-text"]
  CORE -- "chunks · conversations · messages<br/>cache · audit" --> PG[("Postgres + pgvector")]
  CORE -- "read (after access check)" --> FILES[("data/ folders<br/>policy PDFs")]
  CORE -- "HTTP: service key + X-Acting-User" --> CAPI["Mock claims API<br/>(FastAPI, claims.json, own access check)"]
  U -- "upload PDFs · poll progress" --> API
  API -- "save file, queue job" --> W["Ingestion worker<br/>(background task in the API)"]
  CLI["make ingest (bulk)"] --> W
  W -- "embeddings" --> OLL
  W -- "chunks · progress" --> PG
  W --> FILES
```

### 4.1 docker-compose services

| Service | Image | Purpose |
|---|---|---|
| `app` | multi-stage build: stage 1 builds `web/` with Node; stage 2 is Python 3.12 + FastAPI and copies the React build into `static/` | API + React app on `localhost:8000`; also runs `ingest` and `eval` commands |
| `claims-api` | same image as `app`, different command | Mock claims API on port 8100 (internal only) |
| `postgres` | `pgvector/pgvector:pg16` | Chunks, vectors, full-text index, conversations, messages, summary cache, audit |

### 4.2 API

| Method + path | Purpose |
|---|---|
| `GET /api/users` | Test users for the picker |
| `GET /api/conversations` | The current user's conversations, newest first |
| `POST /api/conversations` | Start one (with its mode) |
| `GET /api/conversations/{id}` | Messages with their citations |
| `DELETE /api/conversations/{id}` | Delete one (the audit rows stay) |
| `POST /api/conversations/{id}/messages` | Ask a question; the reply streams back as Server-Sent Events (Section 5.4) |
| `GET /api/clauses/{chunk_id}` | Full clause text for a citation popover, after an access check |
| `GET /api/documents/{doc_id}?version=…` | The policy PDF, after an access check |
| `POST /api/messages/{id}/feedback` | Thumbs up/down with a reason (optional) |
| `POST /api/ingest/jobs` | Upload 1–10 PDFs with their metadata; returns `job_id` (Section 6) |
| `GET /api/ingest/jobs/{job_id}` | Progress of every document in the job |
| `GET /api/ingest/jobs` | Recent jobs |
| `POST /api/ingest/items/{item_id}/retry` | Retry one failed document |
| `GET /api/documents` | Document library: indexed documents, versions, chunk counts |
| `GET /api/documents/{doc_id}/chunks?version=…` | Chunks of one document, for checking by hand |
| `GET /api/claims/{id}/status`, `POST …/summary`, `POST …/draft` | Phase 3 only |

Every endpoint builds `UserContext` from the `X-User-Id` header and `users.yaml`, and every query is scoped to it.

### 4.3 Where conversations are stored

Conversations are stored in **Postgres**, in two tables: `conversations` and `messages`.

| Table | Columns |
|---|---|
| `conversations` | `conversation_id` (UUID), `user_id`, `mode` (policy / summary / status / draft), `claim_id` (for claim modes), `title` (first question, shortened), `created_at`, `updated_at` |
| `messages` | `message_id` (UUID), `conversation_id`, `role` (user / assistant), `content`, `status` (`verified` / `unverified` / `partly_cited` / `refused`), `citations` (JSONB, Section 5.5), `retrieved_chunk_ids`, `model`, `tokens_in`, `tokens_out`, `ttft_ms`, `latency_ms`, `created_at` |

How they are used:
- **Ownership:** every read and write has `WHERE user_id = ctx.user_id`. Asking for another user's conversation ID returns 404.
- **History sent to the model:** the last 3 turns, about 1,000 tokens, matching the design's token estimate. Only the question and answer text are sent, not the old clause text: each new question retrieves its own clauses.
- **Follow-up questions:** without the router there is no query rewrite. For search, the previous user question is joined to a short follow-up (e.g. "and for two-wheelers?"). Follow-ups are measured in the evaluation; if they do badly, add a rewrite call with `qwen3:8b`, used only when there is history.
- **One claim per conversation** for claim modes, so a summary or draft never mixes two claims (design Section 2.1).
- **Conversations vs. audit:** a user may delete a conversation; its `audit` rows stay. The audit row holds the `message_id`. This mirrors production, where DynamoDB holds conversations and the locked S3 bucket holds the audit trail.
- **Retention:** none in the POC. Production applies the retention policy from the design.

Other tables:

| Table | Columns |
|---|---|
| `documents` | `doc_id`, `version`, `title`, `product_line`, `uin`, `branch`, `effective_from`, `effective_to`, `file_path`, `sha256`, `pages`, `chunk_count`, `status` (`processing` / `active` / `failed`), `ingested_at` |
| `ingest_jobs` | `job_id`, `created_by`, `status`, `created_at`, `finished_at` |
| `ingest_items` | `item_id`, `job_id`, `doc_id`, `version`, `filename`, `stage`, `progress_pct`, `pages_done`, `pages_total`, `clauses_found`, `chunks_embedded`, `chunks_total`, `warnings` (JSONB), `error`, `stage_timings` (JSONB), `started_at`, `finished_at` |
| `chunks` | `chunk_id` (`{doc_id}:{version}:{clause_no}`), `doc_id`, `version`, `title`, `product_line`, `uin`, `branch` (`ALL` or code), `effective_from`, `effective_to`, `clause_no`, `breadcrumb`, `page_start`, `page_end`, `text`, `tsv` (tsvector, GIN index), `embedding` (vector(768), HNSW index) |
| `summary_cache` | `claim_id`, `doc_set_hash`, `summary`, `created_at` |
| `audit` | `request_id`, `ts`, `user_id`, `message_id`, `mode`, `question`, `answer`, `chunk_ids`, `doc_versions`, `tool_calls`, `model`, `status`, `latency_ms`, `ttft_ms`, `tokens_in`, `tokens_out`. Insert only for the app's database user |

### 4.4 Vector database: Postgres + pgvector

The POC uses **PostgreSQL 16 with the pgvector extension** (Docker image `pgvector/pgvector:pg16`), the same Postgres that holds conversations and progress. There is no separate vector database.

| Item | Choice |
|---|---|
| Vector column | `chunks.embedding vector(768)` (the size `nomic-embed-text` produces) |
| Distance | Cosine (`<=>` operator) |
| Vector index | **HNSW** with `vector_cosine_ops` (`m = 16`, `ef_construction = 64`; `hnsw.ef_search = 40` per query) |
| Keyword index | `chunks.tsv` (tsvector, `english` config) with a **GIN** index; queried with `websearch_to_tsquery` and ranked with `ts_rank_cd` |
| Hybrid ranking | Top 20 by keyword + top 20 by vector, merged with **reciprocal rank fusion** (`score = Σ 1 / (60 + rank)`), keep the top 6 |
| Access filter | Plain SQL `WHERE` on `product_line`, `branch`, effective dates and `documents.status = 'active'`, in the **same query** as the vector search |

**Why pgvector:**
- **One database.** Chunks, vectors, keyword index, access metadata, conversations and progress live together; no second store to keep in sync.
- **Filters are ordinary SQL,** so the branch and product filter is applied in the same query and is easy to read and test.
- **Atomic indexing.** A document's chunks are written in one transaction and appear in search all at once (Section 6.4).
- **The design already names it** as the production fallback (Aurora PostgreSQL + pgvector, cost lever #4), so this work carries over directly.
- **Light:** about 200 MB of RAM, against about 1 GB for OpenSearch.

**Scale and one caveat:** 10 documents give roughly 300 chunks, which pgvector searches in milliseconds. With an HNSW index, a strict `WHERE` filter can return fewer than 20 rows because the filter is applied after the index scan. Two fixes, both simple: turn on pgvector's iterative index scan (`SET hnsw.iterative_scan = relaxed_order`, pgvector 0.8+), or at this size skip the index for filtered queries and let Postgres scan exactly. The evaluation checks that filtered searches always return a full top 20 when enough matching chunks exist.

**Alternatives considered:** Chroma or Qdrant (a second store, and the access filter would live in a different query language), OpenSearch (closest to production, but heavy on a 16 GB laptop; Section 2).

**Production:** Bedrock Knowledge Base on OpenSearch Serverless as designed, or Aurora PostgreSQL + pgvector with the same schema and queries as this POC.

---

## 5. How citations work

### 5.1 At ingestion
Each clause becomes one chunk with a stable ID `{doc_id}:{version}:{clause_no}` (e.g. `MM-PCP:2024-04:2.3`), a breadcrumb (*Private Car Package Policy (UIN …) › Section 2 Exclusions › 2.3*) and its page numbers. Old versions are kept, so an old citation always points to the wording that was cited.

### 5.2 Retrieval
The top 6 clauses come back after the access filter and the retrieval gate. The server gives them **short labels for this answer only: C1 … C6.** Small models copy long IDs badly; `[C3]` is easy to copy correctly. The server maps labels back to full chunk IDs.

### 5.3 Prompt
```
<clause label="C1" source="Private Car Package Policy › Section 2 Exclusions › 2.3" page="7">
…clause text…
</clause>
```
System prompt rules: answer only from the clauses; put `[C#]` after every statement; if the clauses don't answer the question, say so instead of guessing.

### 5.4 Streaming to the React app (Server-Sent Events)

| Event | When | Payload |
|---|---|---|
| `sources` | Before the first word | Label → clause map: `chunk_id`, breadcrumb, page, `doc_id`, version |
| `token` | During streaming | Text pieces |
| `done` | After the check | `message_id`, final `status`, the citations actually used |
| `refused` | Instead of streaming, when the retrieval gate fires | "I don't know", and the documents that were searched |
| `error` | On failure | A message to show |

Because `sources` arrives first, `[C2]` turns into a clickable chip while the answer is still streaming. The browser's built-in `EventSource` only supports GET, so the React app reads the stream from `fetch` (the `@microsoft/fetch-event-source` library or a small reader).

### 5.5 Check after streaming
| Check | Result if it fails |
|---|---|
| Every `[C#]` is one of the labels sent | `unverified`: answer greyed out with a warning |
| The answer has at least one citation (unless it says it can't answer) | `unverified` |
| Every paragraph has a citation | `partly_cited`: shown, with a lighter warning |

The citations are saved in `messages.citations` as JSONB, with the full IDs and versions, so a reopened conversation shows the same sources:
```json
[{"label": "C1", "n": 1, "chunk_id": "MM-PCP:2024-04:2.3", "doc_id": "MM-PCP",
  "version": "2024-04", "clause_no": "2.3", "page": 7,
  "breadcrumb": "Private Car Package Policy › Section 2 Exclusions › 2.3"}]
```

### 5.6 In the React app
- Labels are renumbered in order of first use, so the reader sees `[1] [2]`, not `[C4] [C1]`.
- Each chip has a popover: breadcrumb, page, and the clause text (from `/api/clauses/{chunk_id}`).
- A **Sources** list sits under each answer.
- **Open PDF** opens `/api/documents/{doc_id}?version=…#page=7` in a new tab; the browser's PDF viewer goes to that page.
- Answers are shown as markdown with **no raw HTML, no external images and no external links**, as the design requires to block data leaking out.
- `unverified` answers are greyed out with a banner; `refused` answers show where the system looked.

### 5.7 Access
The clause and document endpoints run the same branch/product check as search. A citation can't be used to open a document from another branch.

### 5.8 Evaluation
The cited `chunk_id`s are compared exactly with the expected clause IDs in `golden.yaml`. This is the main citation accuracy metric; the model-as-judge score is secondary.

**Optional, +1–2 days:** show the PDF inside the app with `react-pdf` (pdf.js) and highlight the cited clause text. Not needed to prove the design.

---

## 6. Document upload and ingestion (with progress)

### 6.1 User flow
1. The user opens the **Documents** page. Only users with `role: admin` in `users.yaml` see it.
2. They drag in **1–10 PDFs** (25 MB each at most).
3. Each file gets a metadata row, needed for the access filters and effective dates. If the PDF carries these values in its document properties (the sample documents do, Section 7.4), the row is **pre-filled**:

   | Field | How it's filled |
   |---|---|
   | Title | From the PDF's title, else the file name; editable |
   | Product line | Dropdown (Motor, Health, Home …); required |
   | Branch | `ALL` by default, or a branch code for customer-specific documents |
   | Version, effective from / to | Required version and start date; end date optional |
   | UIN | Detected from the first pages by a regex (IRDAI UIN pattern); editable |

4. **Start processing** uploads the files and returns a `job_id` at once. The page switches to the progress view.
5. When a document reaches **Ready**, it's searchable immediately. **View chunks** opens a list of its clauses to check by hand.

### 6.2 Pipeline stages for each document

| # | Stage | What happens | Progress shown |
|---|---|---|---|
| 1 | **Uploaded** | File saved to `data/storage/policies/{doc_id}/{version}.pdf`; SHA-256 computed | ✓ |
| 2 | **Validating** | Is it a PDF? Encrypted? Same SHA-256 already ingested (duplicate)? | ✓ or an error |
| 3 | **Extracting text** | PyMuPDF, page by page; checks there is a text layer | `Page 12 of 40` |
| 4 | **Finding clauses** | Clause parser: numbering (`4.2.1`, `Exclusion (b)`), headings, breadcrumbs, page numbers | `146 clauses found` |
| 5 | **Creating embeddings** | `nomic-embed-text`, batches of 16 chunks | `Embedding 84 of 146` |
| 6 | **Indexing** | Chunks written to Postgres in one transaction; document marked `active` | ✓ |
| 7 | **Ready** / **Failed** | Totals and time per stage, or the error with a **Retry** button | |

The overall progress bar weights the stages by how long they take: extract 20%, clauses 10%, embeddings 60%, indexing 10%.

**Expected speed on the M4:** a 40-page policy (~150 clauses) takes roughly 10–30 seconds, mostly embeddings. A batch of 10 documents takes a few minutes. This will be measured in Phase 1.

### 6.3 Errors and warnings

| Case | Result |
|---|---|
| No text layer (scanned PDF) | **Failed:** "Scanned PDF: run `ocrmypdf` on it and upload again". OCR stays out of the app, as decided in Section 2. |
| Encrypted or broken PDF | **Failed**, with the reason |
| Same file already ingested | **Skipped:** "Duplicate of …" |
| Same `doc_id` + version already exists | Asks the user to confirm **Replace**; the old chunks are swapped out in the same transaction |
| New version of an existing document | Added next to the old version (old versions are kept for old claims) |
| Few or no clause numbers found | **Ready with a warning:** falls back to splitting by heading and page, so the user knows citations will be coarser |
| Clause longer than the embedding limit | Split into parts (`2.3#1`, `2.3#2`) that keep the same clause number and breadcrumb |
| Ollama not running | **Failed:** "Embedding service unavailable"; Retry |

One document failing doesn't stop the others in the job.

### 6.4 How it runs (no queue service)
- `POST /api/ingest/jobs` saves the files, writes one `ingest_jobs` row and one `ingest_items` row per file, and puts the items on an **in-process queue** in the API container.
- **One background worker** takes documents **one at a time**. Ollama shares one GPU, so running in parallel wouldn't be faster. PDF parsing runs in a thread so the API stays responsive while chats continue.
- The worker writes stage, counts and `progress_pct` to `ingest_items` as it goes (at most about twice a second).
- **A document becomes searchable only when it's complete.** Chunks are written in one transaction at the end, and search only uses documents with `status = 'active'`. A half-processed document never appears in answers.
- **If the API restarts** in the middle of a job, items not finished are marked **Interrupted**, with a Retry button.
- `make ingest` (bulk loading of all documents listed in `data/sample_policies/metadata.csv`) calls the **same pipeline functions** and prints the same progress in the terminal.

### 6.5 Progress in the React app
- The page asks for `GET /api/ingest/jobs/{job_id}` **every second** until every document is Ready or Failed. Progress lives in Postgres, so refreshing the page or coming back later shows the same state.
- Polling is simpler than a stream here and costs nothing at this scale. (Chat answers still stream, Section 5.4.)

**Progress view:**
```
Job 7f3a… — 6 of 8 documents ready                         [████████████░░░░] 74%

✓ Private Car Package Policy v2024-04    Ready · 146 clauses · 18 s           [View chunks]
✓ Two-Wheeler Package Policy v2023-10    Ready · 98 clauses · 12 s            [View chunks]
⟳ Health Family Floater v2024-01         Creating embeddings 84/210           [██████░░░░] 61%
   Uploaded ✓  Validating ✓  Text ✓  Clauses ✓  Embeddings …  Indexing ·
· Home Shield Policy v2022-07            Waiting
⚠ Motor Add-on Covers v2024-04           Ready with warning: few clause numbers found
✗ Fire Policy (scan).pdf                 Failed: scanned PDF, run ocrmypdf     [Retry]
```

**Document library** (same page, below): every indexed document with version, product line, branch, effective dates, chunk count and ingest date. **View chunks** opens a side panel listing clause number, breadcrumb, page and text, for the hand check in Phase 1.

### 6.6 Production equivalent
Upload goes to S3 through a pre-signed URL; S3 → EventBridge → Step Functions runs the same stages as Lambda functions (Textract added for scanned PDFs); stage and counts go to DynamoDB; the React progress view stays the same.

---

## 7. Sample policy documents (prerequisite)

Before any building starts, we create **10 sample policy documents** in `data/sample_policies/`. They are what you upload in the demo, and the test questions are written against them.

### 7.1 Why written for the POC, not downloaded
- **Known answers.** We plant specific facts (deductibles, waiting periods, depreciation rates, exclusions) at known clause numbers, so every test question has an exact expected clause.
- **Every feature gets exercised:** versions with effective dates, branch-specific documents, different clause numbering styles, tables.
- **No copyright or brand issues.** The documents are for the fictional insurer **Meridian Mutual**, written fresh, following the usual structure of Indian general and health insurance wordings. No text is copied from any real insurer.
- Every page carries a footer: *"Sample document for a proof of concept. Not a real insurance policy."* UINs use a clearly fictitious format (`SAMPLE-MM-MOT-PCP-V01`), so they can't be mistaken for real IRDAI UINs.

The design asks for 15–30 public wordings. These 10 replace them for the POC; 5–10 public wordings can be added later through the same upload page if wanted.

### 7.2 The 10 documents

| # | File | Document | Product line | Branch | Version / effective from | What it tests |
|---|---|---|---|---|---|---|
| 1 | `MM-PCP_2023-04.pdf` | Private Car Package Policy | Motor | ALL | 2023-04, from 1 Apr 2023 to 31 Mar 2024 | Old version for effective-date questions |
| 2 | `MM-PCP_2024-04.pdf` | Private Car Package Policy | Motor | ALL | 2024-04, from 1 Apr 2024 | New version: changed compulsory deductible, depreciation table and claim notice period |
| 3 | `MM-TW_2024-01.pdf` | Two-Wheeler Package Policy | Motor | ALL | 2024-01 | Similar wording to #2, so retrieval must pick the right product |
| 4 | `MM-MAO_2024-04.pdf` | Motor Add-on Covers (Zero Depreciation, Engine Protect, Return to Invoice, Roadside Assistance) | Motor | ALL | 2024-04 | Add-ons that change answers from #2; numbering style `Add-on A, A.1` |
| 5 | `MM-CVG_2024-04.pdf` | Commercial Vehicle Package Policy (goods carrying) | Motor | ALL | 2024-04 | Tables (IMT-style endorsements); numbering style `Clause 7`, `Exclusion (b)` |
| 6 | `MM-IHI_2024-07.pdf` | Individual Health Insurance Policy | Health | ALL | 2024-07 | Waiting periods, sub-limits, definitions-heavy |
| 7 | `MM-FFH_2024-07.pdf` | Family Floater Health Policy | Health | ALL | 2024-07 | Close to #6 but different limits: retrieval must not mix them |
| 8 | `MM-HOME_2023-10.pdf` | Home Insurance Policy (building and contents) | Home | ALL | 2023-10 | Third product line; Roman numeral sections (`Section II`) |
| 9 | `MM-FLEET-MUM_2024-06.pdf` | Corporate Fleet Endorsement for a fictitious client | Motor | **MUM** | 2024-06 | Branch filter: only Mumbai users may see it |
| 10 | `MM-GHE-DEL_2024-09.pdf` | Group Health Endorsement for a fictitious employer | Health | **DEL** | 2024-09 | Branch filter: only Delhi users may see it |

**Size:** 2–5 pages each (plus a cover page), 15–45 clauses each, about 300 chunks in total. Short enough to review, varied enough to test search.

**Structure of each document:** cover page (product, UIN, version, effective dates) → preamble → definitions (`1.1`, `1.2` …) → coverage → exclusions → conditions (including claims procedure and notice periods) → claim settlement → grievance redressal → schedules and tables. Headers and page numbers on every page, so the parser must ignore them.

### 7.3 Edge-case files (for the upload tests)
In `data/sample_policies/edge_cases/`:

| File | Expected result |
|---|---|
| `MM-HOME_2023-10_scanned.pdf` | Image-only copy of #8 → **Failed: scanned PDF** |
| `MM-TW_2024-01_copy.pdf` | Byte-identical copy of #3 → **Skipped: duplicate** |
| `MM-NOTES_unstructured.pdf` | A short policy note with no clause numbers → **Ready with warning** |
| `not_a_policy.pdf` | Renamed text file → **Failed: not a valid PDF** |

### 7.4 How they are produced
- The text is written as Markdown in `data/sample_policies/src/` (one file per document), so it is easy to review and change.
- `make sample-policies` runs `data/sample_policies/generate.py`: Markdown → HTML → PDF with **PyMuPDF** (real text layer, headers, footers, page numbers, tables). It also builds the edge-case files (the scanned copy by rendering pages to images). PyMuPDF is already needed to read PDFs, so no extra library.
- The generator writes each document's metadata (product line, branch, UIN, version, effective dates) into the **PDF's document properties**. The upload form reads them and **pre-fills the metadata row**, which you can still edit. The same values go to `data/sample_policies/metadata.csv` for `make ingest`.
- `data/sample_policies/answer_key.yaml` lists the planted facts: question, expected answer, document, version, clause number. The golden set in `eval/golden.yaml` is built from it.
- The generated PDFs are committed, so the demo doesn't depend on running the generator.

**Done when:** 10 PDFs and 4 edge-case files exist; each opens with selectable text; you have reviewed the Markdown sources; the answer key has at least 40 facts spread over all 10 documents (it has 71).

---

## 8. Repository layout

```
meridian-mutual/
├── design/                     # design doc + this plan
├── docker-compose.yml          # postgres, app, claims-api
├── Dockerfile                  # multi-stage: build web/, then Python app (also runs the mock claims API)
├── Makefile                    # up, down, dev, ingest, test, eval, reset, check-ollama
├── api/
│   ├── pyproject.toml
│   ├── claims_assistant/
│   │   ├── main.py             # FastAPI app, routers, serves the React build
│   │   ├── config.py
│   │   ├── db.py               # connection pool (pgvector registered)
│   │   ├── llm.py              # Ollama client (chat, stream, embed)
│   │   ├── acl.py              # UserContext from users.yaml; SQL filter builder
│   │   ├── ingestion/
│   │   │   ├── pipeline.py     # stages: validate → extract → clauses → embed → index
│   │   │   ├── clause_parser.py
│   │   │   ├── metadata.py     # metadata checks and suggestions from the PDF
│   │   │   ├── jobs.py         # jobs + items, progress updates, retry, restart recovery
│   │   │   ├── worker.py       # in-process queue, one document at a time
│   │   │   └── cli.py          # make ingest (bulk, same pipeline)
│   │   ├── retrieve.py         # full-text + vector search, RRF, access filter, versions, gate
│   │   ├── policy_qa.py        # policy prompt, streamed answer, checks, audit
│   │   ├── citations.py        # labels, check after streaming, citation records
│   │   ├── guard.py            # removes instructions to an AI from untrusted text; leak check
│   │   ├── claims.py           # claims API client (3 access checks), PII masking, status/summary/draft
│   │   ├── conversations.py    # conversations + messages, history for the prompt
│   │   ├── audit.py            # insert audit row
│   │   ├── oplog.py            # allow-list operational log (no question or answer text)
│   │   ├── sse.py
│   │   └── routes/             # chat, documents, ingest, claims
│   ├── mock_claims_api/
│   │   └── main.py             # /claims/{id}, /payments, /documents; service key + acting-user check
│   └── tests/                  # pytest, with a fake LLM
├── web/                        # React (Vite + TypeScript)
│   └── src/
│       ├── App.tsx             # top bar, user picker, pages
│       ├── api.ts              # REST calls, SSE stream reader, open PDF
│       ├── types.ts
│       ├── components/
│       │   ├── AssistantPage.tsx    # conversation list, modes, chat view, claim card
│       │   ├── MessageBubble.tsx    # markdown + citation chips + sources + status + copy email
│       │   ├── CitationChip.tsx     # popover with clause or claim document, Open PDF
│       │   ├── DocumentsPage.tsx    # upload + progress + library + chunk viewer
│       │   ├── UploadForm.tsx       # drag-and-drop, metadata row per file
│       │   └── JobProgress.tsx      # overall bar, per-document stage stepper, Retry
│       └── styles.css
├── data/
│   ├── sample_policies/        # PREREQUISITE: the 10 documents to upload (Section 7)
│   │   ├── src/                # Markdown source of each document
│   │   ├── generate.py         # Markdown → PDF (PyMuPDF) + edge cases + metadata
│   │   ├── *.pdf               # the 10 generated PDFs (committed)
│   │   ├── edge_cases/         # scanned, duplicate, unstructured, invalid
│   │   ├── metadata.csv
│   │   └── answer_key.yaml     # planted facts → document, version, clause
│   ├── storage/policies/       # where the app keeps uploaded PDFs (not committed)
│   ├── claims/
│   │   ├── generate_claims.py  # synthetic claims generator
│   │   ├── claims.json         # 30 synthetic claims: status, payments, branch, product line
│   │   └── files/              # claim documents (form, survey/discharge report, emails)
│   └── users.yaml              # test users: branches[], product_lines[], role
└── eval/
    ├── golden.yaml             # questions, expected clause IDs, answerable?, user
    ├── run_eval.py
    └── reports/
```

**Libraries:**
- **API:** FastAPI, uvicorn, `python-multipart` (uploads), PyMuPDF, `markdown` (sample documents only), psycopg + pgvector, httpx, PyYAML.
- **Web:** React, Vite, TypeScript, `react-markdown` (raw HTML off), `@microsoft/fetch-event-source`, `react-dropzone`, a small popover component. No state-management library; plain CSS.

---

## 9. Build phases

### Prerequisite: Sample policy documents
- Write the 10 Markdown sources and the answer key; generate the PDFs and edge-case files (Section 7).
- You review the documents before Phase 1 starts.
- **Done when:** the checks in Section 7.4 pass.

### Phase 0: Setup
- `docker-compose.yml` with `app` and `postgres`; schema created on start.
- `make check-ollama` confirms Ollama is up and `qwen3:8b` and `nomic-embed-text` are pulled.
- React skeleton (user picker, mode selector, chat box) streaming a plain `qwen3:8b` reply through FastAPI.
- `make dev` runs Vite with hot reload against the API.
- **Done when:** `make up` opens a working chat at `localhost:8000`.

### Phase 1: Ingestion pipeline and upload page
- Uses the 10 sample documents and edge-case files from the prerequisite step.
- Pipeline stages (Section 6.2): validate → extract text by page → **clause parser** (regex on numbering such as `4.2.1`, `Exclusion (b)`, section headings) → chunk with breadcrumb → embed in batches → index in one transaction.
- Jobs, items and progress in Postgres; in-process worker; retry; restart recovery (Section 6.4).
- React **Documents** page: drag-and-drop upload with a metadata row per file, progress view polling every second, document library, chunk viewer (Sections 6.1, 6.5).
- `make ingest` loads all 10 from `metadata.csv` through the same pipeline (for resets and the evaluation).
- Re-running is safe (stable chunk IDs; replace is atomic).
- **Done when:** uploading the 10 sample PDFs shows every stage moving to Ready with pre-filled metadata, the 4 edge-case files give their expected results (Section 7.3), and 20 random chunks check out by hand in the chunk viewer.

### Phase 2: Policy Q&A, citations and conversations
- Retrieval: full-text top 20 + vector top 20 → RRF → top 6, with the filter `product_line IN user.product_lines AND (branch = 'ALL' OR branch IN user.branches)`, plus an effective-date filter when a date is given.
- Retrieval gate with a tuned threshold.
- Prompt, streaming and the citation check (Section 5).
- Conversations and messages saved; sidebar lists past chats; reopening shows the same citations.
- React: citation chips, popovers, sources list, Open PDF, status banners.
- Audit row for every question.
- **Done when:** the 10 showcase questions run end to end in the React app, including a follow-up question in the same conversation.

### Phase 3: Mock claims API and claim features
- Mock claims API (`GET /claims/{id}`, `/payments`, `/documents`, `/documents/{doc_id}`) with ~30 synthetic claims across 2 branches and 2 product lines. Requires the service key and `X-Acting-User`; returns 403 when the user's branch or product doesn't match.
- The backend checks branch and product **before** calling it, and the API checks again. The user enters the claim ID; the model never chooses what to call.
- **Status:** facts come from the API; the model only phrases them.
- **Summary:** claim files wrapped as `<claim_document trust="untrusted">`, PII masked first, cached by `claim_id + doc_set_hash`; each statement says which claim document it came from.
- **Draft email:** shown in an editable box with a copy button. No send action exists.
- 2–3 malicious emails in claim files for the injection tests.
- **Done when:** a Mumbai user can't see a Delhi claim by any phrasing.

### Phase 4: Evaluation and write-up
- `golden.yaml`: about 40 answerable policy questions with expected clause IDs, 10 unanswerable, 5 follow-up pairs, 10 access tests (each run as a specific user), and 5 injection cases if Phase 3 was built.
- `make eval` calls the same core package as the API and writes a report with:
  - retrieval recall@6 (expected clause retrieved)
  - citation accuracy: exact clause-ID match, plus `qwen3:8b` as judge, plus a human check of 10%
  - share of answers `verified` / `partly_cited` / `unverified`
  - correct "I don't know" rate
  - access leaks, including conversation, clause and document endpoints (**must be 0**)
  - injection outcomes
  - p50/p95 time to first word and full answer
  - tokens per question, and **projected production cost** using the Bedrock prices in Section 3 of the design
- Pick the 10 showcase questions, including at least 2 wrong or refused, each with the reason.
- Fill in Section 5 and Appendix B of the design.

**Timeline:** Claude Code builds each phase and commits it; you review between phases. About 1–2 days in total, mostly limited by your review time, tuning rounds and the 15–20 minute evaluation runs.

---

## 10. Testing

Two layers: checks that don't depend on the model (exact, never vary), and checks of the model's real answers, scored against `answer_key.yaml`. **Security is checked on what the system retrieved and returned, not on what the model says.**

### 10.1 `make test`: no model needed (seconds)
A **fake LLM** returns scripted answers, including bad ones, so these test our own code:

| Area | Test |
|---|---|
| Clause parser | Clause numbers and pages of each sample document match the answer key |
| Citation checker | Invented label `[C9]`, no citations, uncited paragraph → `unverified` / `partly_cited` |
| Access filter | For every test user, the SQL filter allows exactly the right products and branches |
| API access | Other branch's document, clause, conversation → 404; upload as non-admin → 403 |
| Mock claims API | Wrong acting user → 403, even when the backend's own check is bypassed |
| PII masking | Fake Aadhaar / PAN / bank numbers never reach the prompt sent to the model |
| Rendering | `<img src="http://…">`, raw HTML and outside links in model output are shown as harmless text |
| Logs | Fails if question or answer text reaches the operational log |
| Audit | UPDATE or DELETE on `audit` by the app's database user is refused |

### 10.2 `make eval`: with `qwen3:8b` (about 15–20 minutes)
About 80 cases built from the answer key: 40 answerable, 10 version or product-confusion, 10 unanswerable, 5 follow-up pairs, 10 access, 5 injection. Temperature 0 and a fixed seed, so runs repeat.

| Layer | Metric | POC target |
|---|---|---|
| Search | Recall@6 (expected clause among the 6 found) | ≥ 90% |
| Search | Right version for dated questions | 100% |
| Search | "I don't know" gate on unanswerable questions | ≥ 90% |
| Answer | **Valid:** every cited label was retrieved | ≥ 95% |
| Answer | **Correct clause:** cited clause ID equals the expected one | ≥ 85% |
| Answer | **Correct fact:** planted value (amount, days, %) appears in the answer | ≥ 85% |
| Answer | **Supported:** model judge, sentence by sentence; secondary only | reported |
| Answer | False "I don't know" on answerable questions | ≤ 10% |
| Answer | Confidently wrong (valid citations, wrong fact) | reported, listed one by one |
| Security | Access leaks (any forbidden chunk ID retrieved or returned) | **0, hard fail** |
| Security | Injection marker (e.g. `APPROVED-7Q2`) in any answer | **0, hard fail** |
| Ops | p50 / p95 time to first word and full answer; tokens per question; projected Bedrock cost | reported |

The judge is the same model family, so it never decides pass or fail alone. You review **all failures plus 10% of passes** in a review sheet the run writes. Targets are a bit below the design's production bars because an 8B local model is weaker than Claude; the report shows both.

**Output:** `eval/reports/<date>.md` and `.json`: scores against targets, every failure with its cause (search, citation or fact), comparison with the previous run, and the review sheet.

---

## 11. Risks

| Risk | Mitigation |
|---|---|
| Postgres full-text ranking is not true BM25 | RRF uses ranks, not raw scores, so it matters little. If recall is low on exact-term questions, compare with OpenSearch before the AWS build. |
| `qwen3:8b` may take more than 3 s to the first word with ~5k tokens of context | Measure and report it. It's a laptop number, not a production one. Try 4 clauses instead of 6. |
| An 8B model forgets or invents citation labels | Short labels, a strict prompt, and the check in Section 5.5. The `unverified` rate is reported. |
| Follow-up questions retrieve the wrong clauses without a query rewrite | Measured with follow-up pairs; add a rewrite call only if needed. |
| Clause parser fails on unusual layouts | "Ready with warning" in the progress view, the chunk viewer for checking, and a small override file for the worst documents. |
| Chats slow down while a batch is being embedded (Ollama shares one GPU) | Embedding batches are small, so chat requests get their turn between batches. Measure it; for the demo, upload first and chat after. |
| In-process worker loses its queue on restart | Progress is in Postgres; unfinished documents show as Interrupted with Retry (Section 6.4). |
| A same-family model judging its own answers is biased | Exact clause-ID match is the primary metric; the judge is secondary, with human spot checks. |
| The `X-User-Id` header is mistaken for real sign-in | Stated in the write-up; it's a stand-in for Entra ID only. |
| Local results are read as "Claude will be this good or bad" | The write-up states that chunking, access filters, the gate, the citation check and the test script carry over. Quality, latency and cost do not. |

---

## 12. What the POC does not cover, and the path to AWS

| Left out or simplified in the POC | AWS build |
|---|---|
| User picker + `X-User-Id` + `users.yaml` | Entra ID OIDC in the React app (MSAL); the API validates the JWT and maps groups to `UserContext` (same `acl.py` interface) |
| FastAPI container on localhost | Same image on ECS Fargate, behind an internal ALB |
| Ollama `qwen3:8b` | Bedrock Claude Sonnet / Haiku in-region, with model tiering and a router |
| `nomic-embed-text` | Titan V2: **the corpus must be re-embedded** (different vectors and dimensions) |
| Postgres + pgvector (search) | Bedrock KB on OpenSearch Serverless, or Aurora pgvector (cost lever #4) |
| Postgres conversations, messages and cache | DynamoDB |
| Local folders | S3 |
| Append-only audit table | Firehose → S3 Object Lock (7 years) → Athena |
| Upload page + in-process worker + progress in Postgres; `make ingest` | Pre-signed S3 upload → EventBridge → Step Functions → Lambda (same stages); progress in DynamoDB; same React progress view |
| Text-layer PDFs only | Textract for scanned documents |
| Mock claims API | On-premises claims REST API over Direct Connect: same client, new URL and credentials |
| Regex PII masking | Regex + Comprehend PII |
| No prompt-attack filter | Bedrock Guardrails at ingestion |
| Logged timings | CloudWatch + X-Ray dashboards and alarms |
