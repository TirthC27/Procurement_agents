import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, FileSearch, FileText, Search } from 'lucide-react';
import apiService from '../../services/api';
import { evidenceRequest, TenderDocument } from '../../services/tenderEvidence';
import {
  Badge, Button, Card, CardHeader, cx, DASH, Disclosure, EmptyState, Field, Input, LoadingState, Notice, Page, PageHeader, Select,
  Spinner, StatusBadge, TableFrame, Textarea,
} from '../ui';

type TenderOption = { tender_id: string; title: string; stage?: string };

/** Read-only document summary from GET /tenders/<id>/intelligence. `undefined` while loading, `null` when unavailable. */
type DocumentSummary = { pdfs: number; documents: TenderDocument[] } | null;

const exampleQuestions = [
  'What is the earnest money deposit?',
  'What is the delivery or completion period?',
  'Which certifications must the bidder hold?',
  'What are the payment terms?',
];

/** Index state for the tender as a whole, derived only from the documents the backend reports. */
function indexStatus(summary: DocumentSummary | undefined) {
  if (summary === undefined) return { status: 'loading', label: 'Checking' };
  if (summary === null) return { status: 'unknown', label: DASH };
  const states = summary.documents.map(item => item.state);
  if (states.includes('ready')) return { status: 'ready', label: 'Indexed' };
  if (states.includes('queued')) return { status: 'indexing', label: 'Indexing' };
  if (states.includes('failed')) return { status: 'failed', label: 'Indexing failed' };
  if (summary.pdfs) return { status: 'not_indexed', label: 'Not indexed' };
  return { status: 'no_pdf', label: 'No PDF' };
}

/** Entry point for evidence-grounded tender consultation over the indexed tender documents. */
export default function ConsultOSPage() {
  const navigate = useNavigate();
  const [tenders, setTenders] = useState<TenderOption[]>([]);
  const [tenderId, setTenderId] = useState('');
  const [prompt, setPrompt] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [summaries, setSummaries] = useState<Record<string, DocumentSummary>>({});

  useEffect(() => {
    apiService.getAllTenders()
      .then((value: TenderOption[]) => {
        const list = Array.isArray(value) ? value : [];
        setTenders(list);
        if (list[0]) setTenderId(list[0].tender_id);
      })
      .catch((failure: Error) => setError(failure.message || 'Tenders are unavailable.'))
      .finally(() => setLoading(false));
  }, []);

  // Document availability per tender. GET only: this never starts indexing or inference.
  useEffect(() => {
    if (!tenders.length) return;
    let cancelled = false;
    const queue = tenders.map(item => item.tender_id);
    const worker = async () => {
      while (!cancelled && queue.length) {
        const id = queue.shift() as string;
        let summary: DocumentSummary = null;
        try {
          const value = await evidenceRequest<{ documents?: TenderDocument[]; attachments?: unknown[] }>(
            `/tenders/${encodeURIComponent(id)}/intelligence`);
          summary = { pdfs: value.attachments?.length ?? 0, documents: value.documents ?? [] };
        } catch { summary = null; }
        if (!cancelled) setSummaries(previous => ({ ...previous, [id]: summary }));
      }
    };
    void Promise.all([worker(), worker(), worker(), worker()]);
    return () => { cancelled = true; };
  }, [tenders]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return needle ? tenders.filter(item => `${item.tender_id} ${item.title}`.toLowerCase().includes(needle)) : tenders;
  }, [tenders, query]);

  const selected = tenders.find(item => item.tender_id === tenderId);
  const open = (tender: TenderOption | undefined, question?: string) => {
    if (!tender) return;
    navigate(`/consult-os/${encodeURIComponent(tender.tender_id)}`, {
      state: { tenderName: tender.title, initialQuestion: question?.trim() || undefined },
    });
  };
  const start = () => open(selected, prompt);

  return (
    <Page>
      <PageHeader
        eyebrow="ConsultOS"
        title="Understand your tenders."
        description="Ask questions about a tender's PDF. Answers come only from the indexed document and cite the pages they rely on."
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)]">
        {/* Question composer */}
        <div className="space-y-4 lg:sticky lg:top-20 lg:self-start">
          <Card strong className="p-5">
            <CardHeader title="Ask a tender" description="Pick a tender, then optionally type the first question." icon={<FileSearch className="h-[18px] w-[18px]" />} />
            <div className="mt-4 space-y-4">
              <Field label="Tender" htmlFor="consult-tender">
                {loading ? <LoadingState className="justify-start py-2" label="Loading tenders…" /> : (
                  <Select id="consult-tender" value={tenderId} onChange={event => setTenderId(event.target.value)} disabled={!tenders.length}>
                    {tenders.map(item => <option key={item.tender_id} value={item.tender_id}>{item.tender_id} · {item.title}</option>)}
                  </Select>
                )}
              </Field>
              <Field label="First question" hint="Optional. It is asked once the tender PDF index is ready. Press Enter to open." htmlFor="consult-question">
                <Textarea
                  id="consult-question"
                  value={prompt}
                  onChange={event => setPrompt(event.target.value)}
                  onKeyDown={event => {
                    if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); start(); }
                  }}
                  placeholder="Ask a question about this tender (optional)"
                  rows={2}
                  className="min-h-[72px] resize-none"
                />
              </Field>
              <div className="flex flex-wrap gap-2">
                {exampleQuestions.map(question => (
                  <button key={question} type="button" onClick={() => setPrompt(question)}
                    className={cx('rounded-full border px-3 py-1 text-[13px] font-medium transition-colors',
                      prompt === question ? 'border-line bg-accent text-ink' : 'border-hairline bg-surface text-muted hover:border-line hover:text-ink')}>
                    {question}
                  </button>
                ))}
              </div>
              <Button variant="primary" className="w-full" onClick={start} disabled={!selected} loading={loading}
                aria-label="Open consultation" icon={<ArrowRight className="h-4 w-4" />}>
                Open consultation
              </Button>
            </div>
          </Card>
          {error && <Notice tone="error">{error}</Notice>}
          <Disclosure title="How answers are produced">
            <p className="text-[13px] text-muted">
              Answers come only from the selected tender&apos;s indexed PDF, retrieved with Superlinked SIE (BGE-M3 and Qwen3
              reranking), explained by Groq, and returned with verified page citations. The consultant abstains when the
              indexed passages do not establish an answer. Verify cited pages before relying on them.
            </p>
          </Disclosure>
        </div>

        {/* Tender list */}
        <Card strong className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline px-5 py-4">
            <div>
              <h2 className="bt-h3">Tenders</h2>
              <p className="mt-0.5 text-[13px] text-muted">{loading ? DASH : `${filtered.length} of ${tenders.length}`}</p>
            </div>
            <div className="relative w-full sm:w-64">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden />
              <Input type="search" aria-label="Search tenders" placeholder="Search title or reference" value={query}
                onChange={event => setQuery(event.target.value)} className="pl-9" />
            </div>
          </div>
          {loading ? <LoadingState label="Loading tenders…" /> : !tenders.length ? (
            <EmptyState icon={<FileText className="h-5 w-5" />} title="No tenders yet"
              description="Create a tender in Tender Manager and attach its PDF to start a consultation." />
          ) : !filtered.length ? (
            <EmptyState icon={<Search className="h-5 w-5" />} title="No matching tenders" description="Try a different title or reference." />
          ) : (
            <TableFrame>
              <table className="bt-table w-full min-w-[560px]">
                <thead>
                  <tr>
                    <th className="text-left">Tender</th>
                    <th className="text-left">Documents</th>
                    <th className="text-left">Index</th>
                    <th className="text-right" aria-label="Action" />
                  </tr>
                </thead>
                <tbody>
                  {filtered.map(item => {
                    const summary = summaries[item.tender_id];
                    const index = indexStatus(summary);
                    const active = item.tender_id === tenderId;
                    return (
                      <tr key={item.tender_id} className={cx('bt-row-link', active && 'bg-mint/60')} onClick={() => setTenderId(item.tender_id)}>
                        <td className="max-w-[320px]">
                          <p className="truncate font-semibold text-ink" title={item.title}>{item.title || DASH}</p>
                          <p className="text-xs text-muted bt-num">{item.tender_id}</p>
                        </td>
                        <td className="whitespace-nowrap text-[13px] text-muted">
                          {summary === undefined ? DASH : summary === null ? DASH
                            : summary.pdfs ? `${summary.pdfs} PDF${summary.pdfs === 1 ? '' : 's'}` : 'No PDF'}
                        </td>
                        <td>
                          {index.status === 'loading' ? <span className="inline-flex items-center gap-1.5 text-xs text-muted"><Spinner className="h-3.5 w-3.5" />Checking</span>
                            : index.status === 'unknown' ? <span className="text-muted">{DASH}</span>
                              : index.status === 'no_pdf' ? <Badge tone="outline">No PDF</Badge>
                                : <StatusBadge status={index.status} label={index.label} />}
                        </td>
                        <td className="text-right">
                          <Button size="sm" variant={active ? 'primary' : 'secondary'} aria-label={`Open ${item.tender_id}`}
                            onClick={event => { event.stopPropagation(); open(item, active ? prompt : undefined); }}>
                            Open
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </TableFrame>
          )}
        </Card>
      </div>
    </Page>
  );
}
