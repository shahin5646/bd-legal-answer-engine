export interface CitationMetadata {
  chunk_id: string;
  act_id: number;
  act_title: string;
  act_no: string | null;
  year: number | null;
  section_number: string;
  section_heading: string | null;
  section_text?: string | null;
  amendment_notes?: string | null;
  source_url: string;
  crawled_at: string;
  status: "repeal_notice_found" | "no_repeal_notice_found" | string;
  status_evidence: string | null;
  repealed_by: string | null;
  repealed_by_kind?: string | null;
  repealing_instrument_identified?: boolean;
}

export interface StreamedSentence {
  index: number;
  sentence_text: string;
  citations: CitationMetadata[];
}

export interface HistoryTurn {
  role: "user" | "assistant";
  content: string;
}

export interface DonePayload {
  mode: "answered" | "withheld" | "abstained" | "refused" | string;
  withheld_reason: string | null;
  reason_code?: string | null;
  used_context?: boolean;
  include_repealed?: boolean;
  repeal_reason?: string | null;
  rewrite_used?: boolean;
  rewrite_reason?: string | null;
  rewrite_latency_ms?: number;
  cache_hit: boolean;
  rerank_fallback: boolean;
  not_legal_advice: string;
}

export interface NoticePayload {
  text: string;
  mode: string;
}

export interface CrawlerOps {
  crawl_pages: number;
  acts_parsed: number;
  kill_switch: boolean;
  crawl_delay_seconds: number;
  pages_per_sec?: number;
  error_rate?: number;
  queue_length?: number;
}

export type RequestErrorKind =
  | "network"
  | "rate_limit"
  | "spend_cap"
  | "not_ready"
  | "server";

export interface ExchangeError {
  kind: RequestErrorKind;
  message: string;
}

export interface Exchange {
  id: number;
  question: string;
  sentences: StreamedSentence[];
  notice: string | null;
  done: DonePayload | null;
  feedbackSent: -1 | 1 | null;
  error?: ExchangeError | null;
  aborted?: boolean;
}

export interface Conversation {
  id: string;
  title: string;
  updatedAt: number;
  exchanges: Exchange[];
}

export type ThemeMode = "light" | "dark";

export interface ContextPreview {
  turns_used: number;
  turns_cap: number;
  carries_context: boolean;
  reason: string;
  detected_act_ids: number[];
  include_repealed: boolean;
  repeal_reason: string | null;
}

export interface ClarifyQuestion {
  id: string;
  question: string;
  choices: string[];
}

export interface ClarifyResponse {
  questions: ClarifyQuestion[];
  boundary_notice: string | null;
}

export interface ClarificationAnswer {
  q: string;
  a: string;
}
