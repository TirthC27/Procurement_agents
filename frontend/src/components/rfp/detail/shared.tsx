import { ReactNode } from 'react';
import { CheckCircle2, AlertCircle, HelpCircle } from 'lucide-react';
import { tenderApi } from '../../../services/tenderEvidence';
import { Badge, cx } from '../../ui';
import { CellEvidence, CellRefChips } from './SpreadsheetEvidence';

/** Leaderboard row mapped from GET /tenders/<id>/submissions. */
export interface VendorRow {
  id: string;
  name: string;
  rank: number | null;
  active: boolean;
  category: string;
  version?: number;
  versions?: number;
  supersededBy?: string;
  revisionOf?: string;
  source?: string;
  negotiation?: any;
  quoteReference?: string;
  providerFailures: any[];
  tenderEvidenceStatus?: string;
  score: number | null;
  evaluationState?: string;
  evaluationRunId?: string;
  quoteTotal?: number | null;
  policyRank?: number | null;
  policyScore?: number | null;
  policyComponents?: Record<string, number> | null;
  evaluationStatus?: string;
  evaluationError?: string;
  pricingFinalized?: boolean;
  /** Block from the tender's current mandatory budget ceiling (backend), if any. */
  budgetBlock?: { code: string; level: string; message: string } | null;
  awarded?: boolean;
  supplierId?: string;
  /** Backend evaluation stage (0–2 RFI, 3 technical, 4 financial, 5 final review, 6 awarded). */
  currentStage?: number;
  /** Agent Mode result for this quotation (state, failing stage, reasons), if the agent has checked it. */
  agent?: { state: string; stage?: string; reasons?: string[]; evaluation_id?: string; at?: string } | null;
  // Section scores (0-100) or null when the section could not be assessed. Never defaulted to 0.
  verification: number | null;
  elegibility: number | null;
  technical: number | null;
  financial: number | null;
  legal: number | null;
}

// Leaderboard sections. Only the "eligible" section is ranked; every other row is shown for remediation or audit.
export const LEADERBOARD_GROUPS: Record<string, string> = {
  eligible: 'Eligible · ranked by policy',
  provider_pending: 'Awaiting model provider (temporary)',
  clarification: 'Needs supplier clarification',
  pending: 'Evaluation in progress',
  held: 'Held · not eligible',
  failed: 'Evaluation failed',
  no_quotation: 'Submissions without an accepted quotation file',
  superseded: 'Superseded versions · audit only',
};

export const providerText = (failure: any) => [failure.provider, failure.kind?.replace(/_/g, ' '),
  failure.status_code && `HTTP ${failure.status_code}`, failure.limit_scope,
  failure.retry_after_s != null && `retry after ${Math.round(failure.retry_after_s)} s`].filter(Boolean).join(' · ');

export const human = (value?: string | null) => (value || '').replace(/_/g, ' ');

/** One compliance line: passed (green), held/not met (red), or needs clarification (yellow). */
export function CheckLine({ state, title, detail, aside }: {
  state: 'pass' | 'fail' | 'clarify'; title: ReactNode; detail?: ReactNode; aside?: ReactNode;
}) {
  const icon = state === 'pass' ? <CheckCircle2 className="h-[18px] w-[18px] text-[#3E9B4B]" />
    : state === 'clarify' ? <HelpCircle className="h-[18px] w-[18px] text-[#A88E12]" />
    : <AlertCircle className="h-[18px] w-[18px] text-danger" />;
  return (
    <li className="flex items-start gap-3 py-2.5">
      <span className="mt-0.5 flex-shrink-0">{icon}</span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ink">{title}</p>
        {detail && <p className="text-xs text-muted">{detail}</p>}
      </div>
      {aside && <div className="flex-shrink-0">{aside}</div>}
    </li>
  );
}

export function CheckBadge({ state, held }: { state: 'pass' | 'fail' | 'clarify'; held?: boolean }) {
  return state === 'pass' ? <Badge tone="green">Passed</Badge>
    : state === 'clarify' ? <Badge tone="yellow">Requires clarification</Badge>
    : <Badge tone="red">{held ? 'Held' : 'Not met'}</Badge>;
}

/** Titled block inside an evaluation tab. */
export function Section({ title, description, actions, children, className }: {
  title: ReactNode; description?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={cx('rounded-card border border-hairline bg-surface p-5', className)}>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="bt-h3">{title}</h3>
          {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** Score summary shown in a quiet well: score on the right, reasoning below. */
export function ScoreSummary({ label, score, reasoning }: { label: ReactNode; score?: number | null; reasoning?: ReactNode }) {
  return (
    <div className="rounded-xl bg-subtle px-4 py-3">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm font-semibold text-ink">{label}</p>
        <span className="text-[15px] font-bold text-ink bt-num">{score == null ? '—' : `${score}/100`}</span>
      </div>
      {reasoning && <p className="mt-1 text-[13px] text-[#4A524B]">{reasoning}</p>}
    </div>
  );
}

/** URL of the latest quotation attachment, or undefined. */
export const quotationUrl = (details: any): string | undefined => {
  const files = details?.attachments;
  return files?.length ? `${tenderApi}${files[files.length - 1].url}` : undefined;
};

/** Clickable quotation page references, e.g. "p. 1, 5". Opens the supplier PDF at that page. */
export function PageRefs({ details, pages }: { details: any; pages?: number[] }) {
  const url = quotationUrl(details);
  if (!pages?.length) return <span className="text-muted">—</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {pages.slice(0, 6).map(page => url
        ? <a key={page} href={`${url}#page=${page}`} target="_blank" rel="noreferrer"
          className="rounded-md border border-hairline px-1.5 py-0.5 text-xs font-semibold text-ink hover:border-line bt-num">p. {page}</a>
        : <span key={page} className="rounded-md bg-subtle px-1.5 py-0.5 text-xs bt-num">p. {page}</span>)}
    </span>
  );
}

const FIELD_LABEL: Record<string, string> = {
  supplier: 'Supplier name', reference: 'Quotation reference', delivery_days: 'Delivery period', payment_days: 'Payment terms',
  total_inr: 'Printed total', product: 'Product description', quantity: 'Quantity', unit_price_inr: 'Unit price', gst_pct: 'GST rate',
  unit: 'Unit', stated_net: 'Stated amount before GST', stated_gst: 'Stated GST amount', stated_gross: 'Stated line total',
  amount_inr: 'Amount', percent: 'Percentage',
};
export const fieldLabel = (key: string) => {
  const line = key.match(/^(lines|charges)\.(\d+)\.(.+)$/);
  return line ? `${line[1] === 'lines' ? 'Line' : 'Charge'} ${Number(line[2]) + 1} · ${FIELD_LABEL[line[3]] || human(line[3])}`
    : FIELD_LABEL[key] || human(key);
};

/**
 * Where each extracted quotation field was read, from evaluation.document.page_refs. Only the fields
 * matching `only` are listed when given (e.g. ['delivery_days', 'payment_days']).
 */
export function ExtractionEvidence({ details, only }: { details: any; only?: (key: string) => boolean }) {
  const document = details?.evaluation?.document;
  if (document?.format === 'spreadsheet') {
    // Spreadsheets cite worksheet cells, never page numbers.
    const cells = Object.entries((document.cell_refs || {}) as Record<string, CellEvidence[]>).filter(([key]) => !only || only(key));
    if (!cells.length) return <p className="text-[13px] text-muted">No cell references were recorded for these fields.</p>;
    return (
      <dl className="divide-y divide-hairline" data-testid="cell-evidence">
        {cells.map(([key, refs]) => (
          <div key={key} className="flex items-center justify-between gap-3 py-2">
            <dt className="text-[13px] text-ink">{fieldLabel(key)}</dt>
            <dd><CellRefChips refs={refs} preview={document.spreadsheet} /></dd>
          </div>
        ))}
      </dl>
    );
  }
  const refs = document?.page_refs as Record<string, number[]> | undefined;
  const entries = Object.entries(refs || {}).filter(([key]) => !only || only(key));
  if (!entries.length) return <p className="text-[13px] text-muted">No page references were recorded for this quotation.</p>;
  return (
    <dl className="divide-y divide-hairline">
      {entries.map(([key, pages]) => (
        <div key={key} className="flex items-center justify-between gap-3 py-2">
          <dt className="text-[13px] text-ink">{fieldLabel(key)}</dt>
          <dd><PageRefs details={details} pages={pages} /></dd>
        </div>
      ))}
    </dl>
  );
}
