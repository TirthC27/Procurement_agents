import type { Trace } from '../../demo/HackathonDemo';
import type { TenderFinding } from '../../../services/tenderEvidence';

export type Language = 'en' | 'hi' | 'hinglish';
export type Mode = 'validated' | 'note' | 'call';
export type Config = {
  suppliers: { id: string; name: string }[];
  tenders: { id: string; title: string; items: { name: string; quantity: number }[] }[];
  samples: Record<string, { supplier: string; tender: string; language: Language }>;
  vapi_available: boolean;
  vapi_configured?: boolean;
  vapi_ungated_allowed?: boolean;
  linked_tender: { id: string; title: string; items: { name: string; quantity: number }[]; items_reason: string | null } | null;
};
/** `unit_price_inr` is the amount as spoken; `price_basis` says whether it was stated per unit or as a total. */
export type Offer = { unit_price_inr: number; offer_type: string; speaker: string; evidence: string; binding: boolean;
  tax_included: boolean | null; condition: string | null; price_basis?: 'unit' | 'total' | 'unknown' };
export type CounterofferWarning = { code: string; message: string; amount_inr?: number; supplier_unit_inr?: number; evidence?: string | null };
/** Savings are positive for a reduction and negative for an increase; `direction` states which. */
export type Price = {
  product: string | null; opening_inr: number | null; negotiated_inr: number | null;
  potential_savings_paise: number | null; opening_evidence: string | null; negotiated_evidence: string | null;
  potential_savings_gross_paise?: number | null; reduction_pct?: number | null; opening_source?: string | null;
  submitted_unit_net_inr?: number; negotiated_offer_type?: string | null; offers?: Offer[]; gst_pct?: number | null;
  opening_net_unit_inr?: number | null; revised_net_unit_inr?: number | null; direction?: string | null;
  negotiated_amount_inr?: number | null; negotiated_price_basis?: string | null; basis_issue?: string | null;
  savings_reason?: string | null; counteroffer_warnings?: CounterofferWarning[];
  opening_tax_included?: boolean | null; negotiated_tax_included?: boolean | null;
};
export type Revision = { status: string; submission_id?: string; run_id?: string; revision_number?: number; original_submission?: string;
  original_reference?: string; revised_reference?: string; evaluation_status?: string; original_gross_paise?: number;
  revised_gross_paise?: number; savings_net_paise?: number; savings_gross_paise?: number; reduction_pct?: number; reason?: string;
  direction?: string; savings_status?: string; savings_reason?: string };
export type Transcript = { text: string; language?: string };
export type VoiceRun = {
  _id: string; state: string; trace: Trace[]; error?: string;
  linked_tender?: string;
  voice: {
    mode: 'voice-note' | 'vapi-web-call';
    supplier_transcript?: Transcript; buyer_transcript?: Transcript; buyer_track_warning?: string;
    live_model?: string; live_transcriber?: string; processing_ms?: number;
    call?: { status: string; cost_usd?: number; vapi_transcript?: string; started_at?: string; ended_at?: string };
    commitments?: string[];
    submission?: string | null; submission_reference?: string | null;
    revision?: Revision; revision_note?: Revision;
    summary?: { prices: Price[]; potential_savings_paise: number | null; delivery_days: number | null; payment_days: number | null;
      potential_savings_gross_paise?: number | null; opening_gross_paise?: number | null; revised_gross_paise?: number | null;
      reduction_pct?: number | null; direction?: string | null;
      budget_check?: { status: string; compared_paise: number | null; compared_basis?: string; ceiling_paise: number; excess_paise: number | null } | null;
      budget_limits?: { max_net_unit_inr: number; max_gross_unit_inr: number } };
  };
  decision?: {
    status: string; recommendation: { supplier: string; total_paise: number; items: {sku: string; quantity: number; unit: string}[] } | null;
    quotes: { input_id: string; matches: { query: string; selected: string | null; reason: string }[];
      tender_evidence?: { findings: TenderFinding[] };
      flags: { code: string; level: string; message: string; evidence: unknown }[];
      checks: { rule: string; passed: boolean | null; observed: unknown; required: unknown }[] }[];
  };
  outbox: { id: string; status: string; text: string; guard: { verdict: string; model: string } }[];
  receipt?: { id: string; total_paise: number };
};

export const languageNames: Record<Language, string> = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
export const rupees = (amount: number | null | undefined) => amount == null ? '—' : currency.format(amount);
export const paise = (amount: number | null | undefined) => rupees(amount == null ? null : amount / 100);
export const label = (status: string) => status.replace(/_/g, ' ');
/** Backend savings (positive = reduction) worded so that a price increase is never shown as a saving. */
export const savingsText = (net: number | null | undefined, gross: number | null | undefined, pct: number | null | undefined) => {
  if (net == null) return null;
  if (net < 0) return `price increase ${paise(-net)} before GST, ${paise(gross == null ? null : -gross)} including GST${pct != null ? ` (${Math.abs(pct)}% higher)` : ''}`;
  if (net === 0) return 'no price change';
  return `saves ${paise(net)} before GST and ${paise(gross)} including GST${pct != null ? ` (${pct}% lower)` : ''}`;
};
/** Net (excl. GST) unit prices. Runs recorded before these fields existed fall back to the spoken price only when
 * it was explicitly stated excluding GST; otherwise the value is unknown. */
export const openingNetUnit = (price: Price) => price.opening_net_unit_inr ?? price.submitted_unit_net_inr
  ?? (price.opening_tax_included === false ? price.opening_inr : null);
export const revisedNetUnit = (price: Price) => price.revised_net_unit_inr !== undefined ? price.revised_net_unit_inr
  : price.negotiated_tax_included === false ? price.negotiated_inr : null;
export const basisLabel = (basis?: string) => basis === 'unit' ? 'per unit' : basis === 'total' ? 'total for the quantity' : basis ? 'basis not stated' : '';

/** Live-call duration from backend timestamps only; null when either timestamp is missing. */
export const callSeconds = (call?: { started_at?: string; ended_at?: string }) => {
  if (!call?.started_at || !call.ended_at) return null;
  const value = (Date.parse(call.ended_at) - Date.parse(call.started_at)) / 1000;
  return Number.isNaN(value) ? null : value;
};
