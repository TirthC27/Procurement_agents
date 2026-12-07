import { useEffect, useState } from 'react';
import { ArrowRight, FileText, MessageSquare, Package, ShieldCheck } from 'lucide-react';
import { evidenceRequest, documentUrl, TenderDocument } from '../../services/tenderEvidence';
import { authUrl } from '../../services/http';
import { Badge, Card, CardHeader, Disclosure, StatusBadge, TableFrame, cx } from '../ui';
import { JsonBlock } from './TraceTimeline';
import { API, inr, label, languageNames, type QuoteFormat, type Quote, type Run } from './demoShared';
import { CellRefChips, SheetPreview, SpreadsheetFilePreview, SpreadsheetPreview } from '../rfp/detail/SpreadsheetEvidence';
import { fieldLabel } from '../rfp/detail/shared';

export function OriginalPreview({ kind, url, text, name, file, sheet, highlight }: {
  kind: QuoteFormat; url?: string; text?: string; name: string; file?: File; sheet?: SheetPreview; highlight?: string[];
}) {
  if (kind === 'spreadsheet') {
    if (sheet) return <SpreadsheetPreview preview={sheet} highlight={highlight} maxHeight="max-h-72" />;
    if (file) return <SpreadsheetFilePreview file={file} />;
    return url ? <a href={url} className="text-[13px] font-semibold text-ink underline">Download {name}</a> : null;
  }
  if (kind === 'text') {
    return <pre className="whitespace-pre-wrap break-words rounded-xl bg-subtle p-3 text-[13px] leading-relaxed text-ink">{text}</pre>;
  }
  if (!url) return null;
  return kind === 'image'
    ? <img src={url} alt={name} className="max-h-64 w-full rounded-xl border border-hairline bg-subtle object-contain" />
    : <iframe src={url} title={name} className="h-48 w-full rounded-xl border border-hairline bg-subtle" />;
}

const decisionStatus = (status: string) =>
  status === 'ready_for_approval' ? 'awaiting_review' : status === 'needs_clarification' ? 'clarification' : status;

/** Structured fields extracted from each quotation, ranked by the existing policy score. */
export function ExtractedQuotes({ quotes }: { quotes: Quote[] }) {
  const ordered = [...quotes].sort((a, b) => (a.rank ?? Infinity) - (b.rank ?? Infinity));
  return (
    <Card className="overflow-hidden p-0">
      <CardHeader className="px-5 pt-5" icon={<FileText className="h-4 w-4" />} title="Extracted quotation data"
        description="Fields grounded in each supplier's quotation. Only policy-eligible quotes are ranked." />
      <TableFrame className="mt-4">
        <table className="bt-table min-w-[760px]">
          <thead>
            <tr>{['Supplier', 'Net', 'GST', 'Total', 'Delivery', 'Payment', 'On time', 'Rank / status'].map(title => <th key={title}>{title}</th>)}</tr>
          </thead>
          <tbody>
            {ordered.map(quote => (
              <tr key={quote.input_id}>
                <td><span className="font-semibold text-ink">{quote.supplier?.name || quote.input_id}</span>
                  <div className="text-xs text-muted">{quote.extracted.reference || '—'}</div></td>
                <td className="bt-num">{inr(quote.net_paise)}</td>
                <td className="bt-num">{inr(quote.gst_paise)}</td>
                <td className="bt-num font-semibold">{inr(quote.gross_paise)}</td>
                <td className="bt-num">{quote.extracted.delivery_days == null ? '—' : `${quote.extracted.delivery_days} days`}</td>
                <td className="bt-num">{quote.extracted.payment_days == null ? '—' : `${quote.extracted.payment_days} days`}</td>
                <td className="bt-num">{quote.supplier ? `${quote.supplier.on_time_pct}%` : '—'}</td>
                <td>{quote.rank
                  ? <Badge tone={quote.rank === 1 ? 'accent' : 'green'}>#{quote.rank} · {quote.score}/100</Badge>
                  : <StatusBadge status={quote.status} />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableFrame>
      <p className="px-5 py-3 text-xs text-muted">Score weights: 65 price, 20 on-time history, 10 delivery, 5 payment.</p>
    </Card>
  );
}

/** Catalogue matching outcome per quoted line, without the candidate detail (that lives in evidence). */
export function MatchingSummary({ quotes }: { quotes: Quote[] }) {
  const rows = quotes.flatMap(quote => quote.matches.map((match, index) => ({ quote, match, index })));
  if (!rows.length) return null;
  return (
    <Card className="p-5">
      <CardHeader icon={<Package className="h-4 w-4" />} title="Product matching"
        description="Quoted line items resolved against the catalogue. Abstentions are left for a person to resolve." />
      <ul className="mt-4 divide-y divide-hairline">
        {rows.map(({ quote, match, index }) => (
          <li key={`${quote.input_id}-${index}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5 text-sm">
            <span className="min-w-0 flex-1">
              <span className="text-ink">{match.query}</span>
              {match.normalized_query && match.normalized_query !== match.query &&
                <span className="block text-xs text-muted">Normalised: {match.normalized_query}</span>}
            </span>
            <ArrowRight className="h-4 w-4 flex-shrink-0 text-muted" aria-hidden />
            {match.selected
              ? <span className="font-semibold text-ink">{match.selected}</span>
              : <Badge tone="yellow">Abstained</Badge>}
            {quotes.length > 1 && <span className="w-full text-xs text-muted sm:w-auto">{quote.supplier?.name || quote.input_id}</span>}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function DecisionSummary({ run }: { run: Run }) {
  const decision = run.decision;
  if (!decision) return null;
  return (
    <Card strong className="p-5">
      <CardHeader icon={<ShieldCheck className="h-4 w-4" />} title="Procurement decision"
        actions={<StatusBadge status={decisionStatus(decision.status)} label={label(decision.status).replace(/^\w/, c => c.toUpperCase())} />} />
      {decision.explanation && <div className="mt-4 rounded-xl bg-lilac px-4 py-3 text-[13px] text-lilac-ink">
        <p className="leading-relaxed">{decision.explanation.text}</p>
        <p className="mt-1 text-xs opacity-80">{decision.explanation.provider || 'Groq'} explanation{decision.explanation.model ? ` · ${decision.explanation.model}` : ''}</p>
      </div>}
      {decision.failed_inputs.length > 0 && <ul className="mt-3 space-y-1">
        {decision.failed_inputs.map(item => <li key={item.input_id} className="text-[13px] text-danger">{item.input_id}: {item.error}</li>)}
      </ul>}
      {!decision.explanation && !decision.failed_inputs.length && <p className="mt-3 text-[13px] text-muted">No explanation was recorded for this decision.</p>}
    </Card>
  );
}

export function Outbox({ run }: { run: Run }) {
  return (
    <Card className="p-5">
      <CardHeader icon={<MessageSquare className="h-4 w-4" />} title="Supplier communication"
        description="Simulated WhatsApp outbox. Nothing is sent to real suppliers." />
      {!run.outbox.length && <p className="mt-3 text-[13px] text-muted">No supplier notice was dispatched.</p>}
      <div className="mt-4 space-y-3">{run.outbox.map(notice => (
        <article key={notice.id} className="rounded-xl border border-hairline p-4 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={notice.status === 'dispatched' ? 'green' : 'yellow'}>{label(notice.status)}</Badge>
            <span className="font-semibold text-ink">{notice.decision.input_id}</span>
            <span className="text-xs text-muted">{languageNames[notice.language] || notice.language} · {label(notice.decision.outcome)}</span>
          </div>
          <p className="my-3 whitespace-pre-wrap rounded-xl bg-subtle px-3.5 py-2.5 text-[13px] leading-relaxed text-ink">{notice.text}</p>
          <p className="text-xs text-muted">Guard verdict {notice.guard.verdict} · {notice.guard.model}</p>
          {notice.guard.error && <p className="mt-1 text-xs text-danger">{notice.guard.error}</p>}
        </article>
      ))}</div>
    </Card>
  );
}

export function QuoteEvidence({ run, quote }: { run: Run; quote: Quote }) {
  const source = run.sources.find(item => item.id === quote.input_id);
  const [documents, setDocuments] = useState<TenderDocument[]>([]);
  useEffect(() => {
    if (run.linked_tender) void evidenceRequest<{documents: TenderDocument[]}>(
      `/tenders/${encodeURIComponent(run.linked_tender)}/intelligence`,
    ).then(result => setDocuments(result.documents)).catch(() => undefined);
  }, [run.linked_tender]);
  const flagged = quote.flags.length;
  return (
    <Disclosure title={`${quote.supplier?.name || quote.input_id} · ${quote.extracted.reference || 'Unconfirmed reference'}`}
      summary={<>{flagged > 0 && <Badge tone="yellow">{flagged} {flagged === 1 ? 'flag' : 'flags'}</Badge>}<span>{quote.input_id}</span></>}>
      <div className="space-y-4">
        <div className="grid gap-4 lg:grid-cols-2">
          <div>
            <h4 className="mb-2 text-[13px] font-semibold text-ink">Original input</h4>
            {source && <OriginalPreview kind={source.format} name={source.name} text={source.text} sheet={(quote as any).document?.spreadsheet}
              highlight={Object.values(((quote as any).document?.cell_refs || {}) as Record<string, { ref: string }[]>).flat().map(item => item.ref)}
              url={authUrl(`${API}/runs/${run._id}/original/${source.id}`)} />}
            {(quote as any).document?.format === 'spreadsheet' && <dl className="mt-2 divide-y divide-hairline" data-testid="lab-cell-evidence">
              {Object.entries(((quote as any).document?.cell_refs || {}) as Record<string, any[]>).map(([key, refs]) => (
                <div key={key} className="flex items-center justify-between gap-3 py-1.5"><dt className="text-xs text-ink">{fieldLabel(key)}</dt>
                  <dd><CellRefChips refs={refs} preview={(quote as any).document?.spreadsheet} /></dd></div>))}
            </dl>}
            {source?.format !== 'text' && <details className="mt-2 text-[13px]"><summary className="cursor-pointer text-muted hover:text-ink">Extracted source text</summary>
              <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-xl bg-subtle p-3 text-xs">{quote.source_text}</pre></details>}
          </div>
          <div>
            <h4 className="mb-2 text-[13px] font-semibold text-ink">Grounded structured fields</h4>
            <JsonBlock value={quote.extracted} />
          </div>
        </div>
        {quote.matches.length > 0 && <div>
          <h4 className="mb-2 text-[13px] font-semibold text-ink">Catalogue candidates</h4>
          <div className="space-y-2">{quote.matches.map((match, index) => (
            <div key={index} className="rounded-xl border border-hairline p-3 text-sm">
              <p className="font-semibold text-ink">{match.query} <ArrowRight className="mx-1 inline h-3.5 w-3.5" /> {match.selected || 'Abstained'}</p>
              {match.normalized_query && match.normalized_query !== match.query &&
                <p className="mt-1 text-xs text-muted">Normalized for retrieval: {match.normalized_query}</p>}
              <p className="my-2 text-[13px] text-muted">{match.reason} Scores are model scores, not calibrated probabilities.</p>
              <div className="space-y-1">{match.candidates.map(candidate => (
                <div key={candidate.sku} className="rounded-lg bg-subtle px-3 py-2">
                  <p className="text-[13px] font-medium text-ink">{candidate.sku} · {candidate.name}</p>
                  <p className="text-xs text-muted bt-num">Cosine {candidate.embedding_cosine.toFixed(3)} · rerank {candidate.rerank_score.toFixed(4)} · {candidate.reason}</p>
                </div>
              ))}</div>
            </div>
          ))}</div>
        </div>}
        {quote.tender_evidence?.findings.length ? <div>
          <h4 className="mb-2 text-[13px] font-semibold text-ink">Tender document findings</h4>
          <div className="space-y-2">{quote.tender_evidence.findings.map((finding, index) => (
            <div className="rounded-xl border border-hairline p-3 text-[13px]" key={index}>
              <p className="font-semibold text-ink">{finding.topic} · {finding.status}</p>
              <p className="mt-1">{finding.finding}</p>
              {finding.evidence.map((ref, position) => {
                const file = documents.find(item => item.document_id === ref.document_id);
                return <p key={position} className="mt-1 text-muted">{file && <a className="bt-link" target="_blank" rel="noreferrer"
                  href={documentUrl(`${file.url}#page=${ref.page}`)}>Page {ref.page}</a>} · {ref.quote}</p>;
              })}
            </div>
          ))}</div>
        </div> : null}
        {quote.flags.map((flag, index) => (
          <details key={`${flag.code}-${index}`} className={cx('rounded-xl px-3.5 py-2.5 text-[13px]',
            flag.level === 'hold' ? 'bg-danger-surface text-danger'
              : flag.level === 'provider' ? 'border border-dashed border-[#B9C0B6] bg-subtle text-[#3E4740]' : 'bg-butter text-butter-ink')}>
            <summary className="cursor-pointer"><span className="font-semibold capitalize">{flag.level}.</span> {flag.message}</summary>
            <div className="mt-2"><JsonBlock value={flag.evidence} /></div>
          </details>
        ))}
        {quote.checks && <details className="rounded-xl border border-hairline px-3.5 py-2.5 text-[13px]">
          <summary className="cursor-pointer font-semibold text-ink">Policy checks</summary>
          <div className="mt-2 divide-y divide-hairline">
            {quote.checks.map(check => <div key={check.rule} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>{check.rule} · observed {JSON.stringify(check.observed)} · required {JSON.stringify(check.required)}</span>
              <Badge tone={check.passed == null ? 'neutral' : check.passed ? 'green' : 'red'}>{check.passed == null ? 'Unknown' : check.passed ? 'Passed' : 'Failed'}</Badge>
            </div>)}
          </div>
        </details>}
      </div>
    </Disclosure>
  );
}
