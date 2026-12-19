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
  page: number;
  breadcrumb: string;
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
};

export type Conversation = {
  conversation_id: string;
  mode: Mode;
  claim_id: string | null;
  title: string;
  updated_at: string;
};
