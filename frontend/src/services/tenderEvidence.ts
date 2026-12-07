import { accessHeaders, API_ROOT, authUrl, reportUnauthorized } from './http';

export const tenderApi = API_ROOT;

/** Backend document URL (tender PDF, quotation file, CSV export) for an <iframe> or link, with the sign-in token. */
export const documentUrl = (path: string) => authUrl(tenderApi + path);

export interface TenderSource {
  document_id: string;
  page: number;
  section: string;
  quote: string;
}

export interface TenderDocument {
  document_id: string;
  filename: string;
  url: string;
  state: 'queued' | 'ready' | 'failed';
  page_count: number;
  chunk_count?: number;
  progress?: { stage: string; done: number; total: number };
  ocr_warnings?: number[];
  error?: string;
}

export async function evidenceRequest<T>(resource: string, data?: object | FormData) {
  const multipart = data instanceof FormData;
  const response = await fetch(tenderApi + resource, data ? {
    method: 'POST',
    headers: accessHeaders(multipart ? {} : { 'Content-Type': 'application/json' }),
    body: multipart ? data : JSON.stringify(data),
  } : { headers: accessHeaders() });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    reportUnauthorized(response.status);
    throw new Error(body.error || `Tender evidence is unavailable (HTTP ${response.status}).`);
  }
  return body as T;
}

export interface TenderFinding {
  topic: string;
  finding: string;
  status: string;
  evidence: TenderSource[];
  bid_quote?: string;
}

export interface SubmissionEvidence {
  coverage: string;
  needs_review: boolean;
  findings: TenderFinding[];
}

