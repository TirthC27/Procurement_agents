/** Types, API transport and formatters shared by the AI Lab (hackathon demo) components. */
import type { TenderFinding } from '../../services/tenderEvidence';
import { accessHeaders, API_ROOT } from '../../services/http';

export type QuoteFormat = 'pdf' | 'image' | 'text' | 'spreadsheet';
export type Language = 'en' | 'hi' | 'hinglish';
export type Input = { format: QuoteFormat; language: Language; asset?: string; text?: string; file?: File };
export type Scenario = { id: string; name: string; description: string; tender: string; inputs: Input[] };
export type Metadata = {
  scenarios: Scenario[];
  tenders: Array<{ id: string; title: string }>;
  dataset: Record<string, number>;
  providers: { sie: boolean; groq: boolean };
};
export type Trace = {
  at: string; stage: string; provider: string; model: string | null; status: string;
  duration_ms?: number; output?: unknown; error?: string; usage?: Record<string, number>;
  estimated_cost_usd?: number | null;
  request_id?: string; served_by?: string;
  cached_request_id?: string; cached_at?: string; reused?: string;
};
export type Candidate = { sku: string; name: string; rerank_score: number; embedding_cosine: number; reason: string };
export type Match = { query: string; normalized_query?: string; selected: string | null; reason: string; candidates: Candidate[] };
export type Flag = { code: string; level: string; message: string; evidence: unknown };
export type Quote = {
  input_id: string; status: string; supplier: { name: string; on_time_pct: number } | null;
  extracted: { reference: string | null; delivery_days: number | null; payment_days: number | null };
  net_paise: number | null; gross_paise: number | null; gst_paise: number | null; score?: number; rank?: number;
  matches: Match[]; flags: Flag[]; source_text: string; score_components?: Record<string, number>;
  tender_evidence?: { findings: TenderFinding[] };
  checks?: Array<{ rule: string; passed: boolean | null; observed: unknown; required: unknown }>;
};
export type OutboxNotice = {
  id: string; language: Language; text: string; status: string; channel: string;
  guard: { verdict: string; model: string; error?: string };
  decision: { input_id: string; outcome: string };
};
export type Recommendation = {
  supplier: string; quote_reference: string; total_paise: number; gst_paise: number;
  historical_net_savings_paise: number | null; historical_net_baseline_paise: number | null;
  least_eligible_total_paise: number; delivery_days: number; payment_days: number; state: string;
  items: Array<{ sku: string; quantity: number; unit: string; gross_paise: number }>;
};
export type Run = {
  _id: string; scenario: string; state: string; trace: Trace[]; outbox: OutboxNotice[]; error?: string;
  linked_tender?: string;
  sources: Array<{ id: string; name: string; format: QuoteFormat; text?: string }>;
  decision?: {
    status: string; recommendation: Recommendation | null; quotes: Quote[];
    explanation: { text: string; model: string; provider?: string } | null;
    failed_inputs: Array<{ input_id: string; error: string }>;
  };
  review?: { reviewer: string; action: string };
  receipt?: { id: string; total_paise: number; at: string; simulated: boolean };
  submission?: string | null;
  award?: { award_id: string; tender_id: string; submission_id: string; supplier_name: string; amount_paise: number };
};
export type Metrics = {
  status: string; tested: number; total: number; accuracy?: number | null; incorrect_matches?: number;
  abstention_rate?: number | null; median_ms?: number | null; p95_ms?: number | null; batch_ms?: number | null;
  recall_at_4?: number | null; retrieval_mrr?: number | null; rows: unknown[];
};
export type Benchmark = {
  _id: string; state: string; trace: Trace[]; error?: string; finished_at?: string;
  results: Partial<Record<'exact_alias' | 'groq_only' | 'sie_original' | 'sie_rerank', Metrics>> & {
    extraction?: { status: string; field_accuracy: number | null; tested_fields: number; total_fields: number; rows: unknown[] };
    proposed_reasoning?: { explanation?: string; error?: string };
  };
};

export const API = `${API_ROOT}/demo-api`;
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
export const inr = (paise: number | null | undefined) => paise == null ? '—' : money.format(paise / 100);
export const label = (status: string) => status.replace(/_/g, ' ');
export const running = (state: string | undefined) => state === 'queued' || state === 'running';
export const formatNames = { text: 'WhatsApp text', pdf: 'PDF quotation', image: 'Photo or scan', spreadsheet: 'Excel / Spreadsheet quotation' };
export const languageNames = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };
export const formatTimestamp = (value?: string | null) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
};

export async function demoRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { ...options, headers: accessHeaders((options?.headers || {}) as Record<string, string>) });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.error || `Demo request failed (HTTP ${response.status}).`);
  }
  return response.json();
}

export function downloadDecision(run: Run) {
  const data = { run_id: run._id, simulated: true, decision: run.decision, outbox: run.outbox, review: run.review, receipt: run.receipt };
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `bidtrust-${run._id}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
