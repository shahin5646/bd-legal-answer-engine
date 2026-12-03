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
