export type User = {
  user_id: string;
  name: string;
  branches: string[];
  product_lines: string[];
  role: "handler" | "admin";
};

export type Mode = "policy" | "summary" | "status" | "draft";

export type Citation = {
  label: string;
  n: number;
  chunk_id: string;
  doc_id: string;
  version: string;
  clause_no: string;
  clause_title?: string;
  title: string;
  page: number | null;
  breadcrumb: string;
  /** policy clause (default), or a claim's record or document */
  kind?: "policy" | "claim_record" | "claim_checks" | "claim_document";
  claim_id?: string;
  instructions_removed?: number;
};

export type Source = Omit<Citation, "n"> & { score?: number };

export type MessageStatus = "verified" | "unverified" | "partly_cited" | "refused" | "error" | "info";

export type Message = {
  message_id?: string;
  role: "user" | "assistant";
  content: string;
  status?: MessageStatus | null;
  citations?: Citation[];
  sources?: Source[];
  searched?: string[];
  warnings?: string[];
  streaming?: boolean;
  ttft_ms?: number | null;
  latency_ms?: number | null;
  feedback?: { rating: "up" | "down"; reason?: string } | null;
  cached?: boolean;
  injection_leak?: boolean;
};

export type Language = "en" | "hi";

export type ClaimCheck = {
  id: string;
  title: string;
  result: "ok" | "attention" | "info";
  detail: string;
  basis: string;
};

export type Benefit = {
  /** null when a product-specific figure is not known; `missing` says which */
  amount: number | null;
  formula: string;
  lines: { label: string; amount: number }[];
  notes: string[];
  missing: string[];
};

export type ClaimCard = {
  claim_id: string;
  claim_type: string;
  policy_no: string;
  status: string;
  product_line: string;
  branch: string;
  life_assured: string;
  claimant: string;
  nominees: { name: string; relationship: string; share_pct: number }[];
  event_date: string;
  amount_claimed: number;
  amount_approved: number | null;
  paid: number;
  policy: { plan: string; doc_id: string | null; version: string | null; issue_date: string; sum_assured: number };
  assessment: { checks: ClaimCheck[]; benefit: Benefit; missing_documents: string[] };
  handler: string;
  documents: string[];
};

export type Conversation = {
  conversation_id: string;
  mode: Mode;
  claim_id: string | null;
  title: string;
  updated_at: string;
};

export type DocMeta = {
  doc_id: string;
  title: string;
  product_line: string;
  branch: string;
  uin: string;
  version: string;
  effective_from: string;
  effective_to: string;
};

export type PolicyDocument = DocMeta & {
  pages: number;
  chunk_count: number;
  parse_mode: string;
  ingested_at: string;
};

export type Stage =
  | "waiting" | "validating" | "extracting" | "clauses" | "embedding" | "indexing"
  | "ready" | "failed" | "skipped" | "interrupted";

export type IngestItem = {
  item_id: string;
  filename: string;
  metadata: DocMeta;
  doc_id: string;
  version: string;
  stage: Stage;
  progress_pct: number;
  pages_done: number;
  pages_total: number;
  clauses_found: number;
  chunks_embedded: number;
  chunks_total: number;
  warnings: string[];
  error: string | null;
  stage_timings: Record<string, number>;
  started_at: string | null;
  finished_at: string | null;
};

export type IngestJob = {
  job_id: string;
  status: "running" | "done";
  created_at: string;
  items: IngestItem[];
  summary: { total: number; finished: number; ready: number; failed: number; skipped: number; progress_pct: number };
};

export type ChunkRow = {
  chunk_id: string;
  clause_no: string;
  clause_title: string | null;
  breadcrumb: string;
  page_start: number;
  page_end: number;
  text: string;
};
