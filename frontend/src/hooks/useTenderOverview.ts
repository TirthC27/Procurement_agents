import { useEffect, useState } from 'react';
import apiService from '../services/api';
import { evidenceRequest, TenderDocument } from '../services/tenderEvidence';

/** Row returned by GET /tenders/<id>/submissions (only the fields the overview screens read). */
export type SubmissionRow = {
  submission_id: string;
  vendor_name?: string;
  active?: boolean;
  category?: string;
  current_stage?: number;
  evaluation_state?: string;
  evaluation_status?: string;
  awarded?: boolean;
  policy_rank?: number | null;
};

export type TenderRow = {
  tender_id: string;
  title: string;
  description?: string;
  stage?: string;
  end_date?: string;
  amount?: number;
  earnest_money_deposit?: number;
  award?: { award_id: string; supplier_name: string; amount_paise: number; submission_id?: string };
  submissions?: SubmissionRow[]; // undefined while loading or when the request failed
  documents?: TenderDocument[]; // indexed tender PDFs; undefined while loading or unavailable
};

/** Derived workflow phase, used for filters and labels. Uses only stored stage and real submissions. */
export const tenderPhase = (tender: TenderRow): 'draft' | 'active' | 'evaluation' | 'awarded' => {
  if (tender.stage === 'awarded' || tender.award) return 'awarded';
  if (tender.stage === 'live') return (tender.submissions?.length ?? 0) > 0 ? 'evaluation' : 'active';
  return 'draft';
};
export const PHASE_LABEL = { draft: 'Draft', active: 'Open for submissions', evaluation: 'Under evaluation', awarded: 'Awarded' } as const;

/** Index state across the tender's PDFs: ready if any PDF is ready, otherwise queued/failed, or none. */
export const indexState = (tender: TenderRow): 'ready' | 'indexing' | 'failed' | 'not_indexed' | undefined => {
  if (!tender.documents) return undefined;
  if (tender.documents.some(doc => doc.state === 'ready')) return 'ready';
  if (tender.documents.some(doc => doc.state === 'queued')) return 'indexing';
  if (tender.documents.some(doc => doc.state === 'failed')) return 'failed';
  return 'not_indexed';
};

/** Active (non-superseded) quotations, i.e. one per supplier. */
export const activeSubmissions = (tender: TenderRow) => (tender.submissions || []).filter(row => row.active);

async function pool<T>(items: T[], limit: number, work: (item: T) => Promise<void>) {
  const queue = [...items];
  await Promise.all(Array.from({ length: Math.min(limit, queue.length) }, async () => {
    while (queue.length) await work(queue.shift() as T);
  }));
}

/**
 * Loads all tenders, then each tender's submissions (and optionally its indexed documents) with read-only
 * GET requests. Never triggers evaluation or indexing.
 */
export function useTenderOverview({ documents = false }: { documents?: boolean } = {}) {
  const [tenders, setTenders] = useState<TenderRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [detailsLoading, setDetailsLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let stale = false;
    (async () => {
      try {
        const list = await apiService.getAllTenders();
        const rows: TenderRow[] = Array.isArray(list) ? list : [];
        if (stale) return;
        setTenders(rows);
        setLoading(false);
        await pool(rows, 4, async tender => {
          const id = encodeURIComponent(tender.tender_id);
          const [subs, docs] = await Promise.all([
            apiService.getTenderSubmissions(tender.tender_id).catch(() => undefined),
            documents ? evidenceRequest<{ documents: TenderDocument[] }>(`/tenders/${id}/intelligence`).then(v => v.documents).catch(() => undefined) : Promise.resolve(undefined),
          ]);
          if (!stale) setTenders(current => current.map(row => row.tender_id === tender.tender_id
            ? { ...row, submissions: Array.isArray(subs) ? subs : undefined, documents: docs } : row));
        });
      } catch (failure) {
        if (!stale) setError(failure instanceof Error ? failure.message : 'Tenders could not be loaded.');
      } finally {
        if (!stale) { setLoading(false); setDetailsLoading(false); }
      }
    })();
    return () => { stale = true; };
  }, [documents]);

  return { tenders, loading, detailsLoading, error };
}
