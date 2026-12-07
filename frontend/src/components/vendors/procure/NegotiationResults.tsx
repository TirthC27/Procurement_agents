import { ReactNode, useEffect, useState } from 'react';
import { ArrowRight, ClipboardList, FileText, ReceiptText, ScrollText, ShieldCheck, Wrench } from 'lucide-react';
import { TraceView } from '../../demo/HackathonDemo';
import { evidenceRequest, TenderDocument, documentUrl } from '../../../services/tenderEvidence';
import { Badge, Button, ButtonLink, Card, CardHeader, Disclosure, Notice, StatusBadge, TableFrame, Tone, cx } from '../../ui';
import { basisLabel, label, openingNetUnit, paise, revisedNetUnit, rupees, savingsText, callSeconds, type Offer, type VoiceRun } from './types';

/** Offer classification as reported by the backend; only `binding` offers are supplier commitments. */
const offerTone = (offer: Offer): Tone =>
  offer.binding ? 'green' : offer.offer_type === 'conditional' ? 'yellow' : offer.offer_type === 'tentative' ? 'outline' : 'neutral';

function Figure({ title, value, hint, highlight }: { title: ReactNode; value: ReactNode; hint?: ReactNode; highlight?: boolean }) {
  return (
    <div className={cx('min-w-0 rounded-xl px-4 py-3.5', highlight ? 'border-[1.5px] border-line bg-accent' : 'border border-hairline bg-surface')}>
      <p className="text-xs font-semibold text-muted">{title}</p>
      <p className="mt-1 truncate text-[22px] font-[750] leading-tight text-ink bt-num">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function NegotiationResults({ run, review }: { run: VoiceRun; review: (action: 'approve' | 'reject') => Promise<void> }) {
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [documents, setDocuments] = useState<TenderDocument[]>([]);
  useEffect(() => {
    if (run.linked_tender) void evidenceRequest<{ documents: TenderDocument[] }>(
      `/tenders/${encodeURIComponent(run.linked_tender)}/intelligence`,
    ).then(result => setDocuments(result.documents)).catch(() => undefined);
  }, [run.linked_tender]);
  const summary = run.voice.summary;
  const proposal = run.decision?.recommendation;
  const credits = run.trace.reduce((total, step) =>
    total + (step.status === 'completed' ? Number(step.usage?.credits_charged || 0) : 0), 0);
  const estimates = run.trace.flatMap(step => step.estimated_cost_usd == null ? [] : [step.estimated_cost_usd]);
  const verdict = run.decision?.status;
  const single = summary?.prices.length === 1 ? summary.prices[0] : undefined;
  const multiLine = (summary?.prices.length || 0) > 1;
  const offers = summary?.prices.flatMap(price => price.offers || []) || [];
  // An increase is reported as negative savings by the backend; it is shown as an increase, never as a saving.
  const increase = summary?.direction === 'increase' || (summary?.potential_savings_paise ?? 0) < 0;
  const negate = (value?: number | null) => value == null ? null : increase ? -value : value;
  const warnings = summary?.prices.flatMap(price => price.counteroffer_warnings || []) || [];
  const basisIssues = summary?.prices.map(price => price.basis_issue).filter((issue): issue is string => !!issue && !issue.startsWith('Unit price derived')) || [];
  const duration = callSeconds(run.voice.call);
  const revision = run.voice.revision;
  const findings = run.decision?.quotes.flatMap(quote => quote.tender_evidence?.findings || []) || [];
  const flags = run.decision?.quotes.flatMap(quote => quote.flags) || [];
  const checks = run.decision?.quotes.flatMap(quote => quote.checks) || [];

  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
      <div className="flex flex-wrap items-center gap-2.5">
        <h2 className="bt-h2">Negotiation result</h2>
        <StatusBadge status={run.state} />
      </div>
      <p className="text-[13px] text-muted">{run.voice.mode === 'vapi-web-call' ? 'Live vendor call' : 'Voice note'}{run.linked_tender && ` · tender ${run.linked_tender}`}</p>
    </div>

    {summary && <Card strong as="section" className="p-5 sm:p-6">
      <CardHeader title="Price outcome" description="Figures come only from the recording and the linked quotation. Missing values show as —." />
      <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        <Figure title="Original unit price excl. GST" value={single ? rupees(openingNetUnit(single)) : '—'}
          hint={single ? single.opening_source : multiLine ? 'Several products, see the table below' : undefined} />
        <Figure title="Revised unit price excl. GST" value={single ? rupees(revisedNetUnit(single)) : '—'}
          hint={single?.negotiated_offer_type ? `${label(single.negotiated_offer_type)} supplier offer` : multiLine ? 'Several products, see the table below' : undefined} />
        <Figure highlight title={increase ? 'Total increase incl. GST' : 'Total savings incl. GST'} value={paise(negate(summary.potential_savings_gross_paise))}
          hint={summary.opening_gross_paise != null ? `${paise(summary.opening_gross_paise)} → ${paise(summary.revised_gross_paise)}` : undefined} />
        <Figure title={increase ? 'Increase before GST' : 'Savings before GST'} value={paise(negate(summary.potential_savings_paise))} />
        <Figure title={increase ? 'Price increase' : 'Price reduction'} value={summary.reduction_pct != null ? `${Math.abs(summary.reduction_pct)}%` : '—'} />
      </div>
      <p className="mt-4 text-[13px] text-muted bt-num" data-testid="savings-line">{increase ? 'Price increase' : 'Potential savings'} before GST {paise(negate(summary.potential_savings_paise))} · including GST {paise(negate(summary.potential_savings_gross_paise))}
        {summary.reduction_pct != null && ` · ${Math.abs(summary.reduction_pct)}% ${increase ? 'higher' : 'lower'}`}
        {summary.opening_gross_paise != null && ` · gross ${paise(summary.opening_gross_paise)} → ${paise(summary.revised_gross_paise)}`}
        {' '}· Delivery {summary.delivery_days ?? '—'} days · Payment {summary.payment_days ?? '—'} days</p>
      {summary.budget_check && <Notice className="mt-3" tone={summary.budget_check.status === 'exceeds' ? 'error' : 'success'} title="Mandatory budget ceiling"
        data-testid="negotiation-budget">
        {summary.budget_check.status === 'exceeds'
          ? `The negotiated total (${paise(summary.budget_check.compared_paise)}, ${summary.budget_check.compared_basis}) exceeds the ceiling of ${paise(summary.budget_check.ceiling_paise)} by ${paise(summary.budget_check.excess_paise)}. It cannot be awarded.`
          : `The negotiated total (${paise(summary.budget_check.compared_paise)}, ${summary.budget_check.compared_basis}) is within the ceiling of ${paise(summary.budget_check.ceiling_paise)}.`}
        {summary.budget_limits && ` Highest compliant unit price: ${rupees(summary.budget_limits.max_net_unit_inr)} excl. GST or ${rupees(summary.budget_limits.max_gross_unit_inr)} incl. GST.`}
      </Notice>}
      {basisIssues.length > 0 && <Notice className="mt-3" tone="warning" title="Price basis needs confirmation">{basisIssues.join(' ')}</Notice>}
      {warnings.length > 0 && <Notice className="mt-3" tone="warning" title="AI buyer counteroffer check">
        <ul className="list-disc space-y-0.5 pl-4">{warnings.map((warning, index) => <li key={index}>{warning.message}
          {warning.amount_inr != null && ` (proposed ${rupees(warning.amount_inr)}${warning.supplier_unit_inr != null ? `, supplier ${rupees(warning.supplier_unit_inr)} per unit` : ''})`}</li>)}</ul>
        Buyer proposals are never supplier commitments and do not change any calculated amount.
      </Notice>}
      {summary.potential_savings_paise == null && <Notice className="mt-3" tone="info">Savings appear when a supplier-established revised price, the quantity, GST rate and both tax bases are supported by the recording or the linked quotation.</Notice>}
    </Card>}

    {run.linked_tender && run.state === 'completed' && <Card as="section" className="p-5 sm:p-6" data-testid="tender-link">
      <CardHeader icon={<FileText className="h-[18px] w-[18px]" />} title="Tender submission link"
        actions={<ButtonLink size="sm" variant="secondary" to={`/tender-manager/${encodeURIComponent(run.linked_tender)}`} icon={<ArrowRight className="h-4 w-4" />}>Open the tender comparison</ButtonLink>} />
      {run.voice.submission ? <p className="mt-3 text-sm">Negotiated against submission {run.voice.submission}
        {run.voice.submission_reference && ` (${run.voice.submission_reference})`} on tender {run.linked_tender}. The original quotation is preserved.</p>
        : <p className="mt-3 text-sm">This supplier has no submission on tender {run.linked_tender}; no revised quotation was created.</p>}
      {revision && <div className="mt-4 rounded-xl border-[1.5px] border-line bg-mint p-4" data-testid="revision-created">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="font-semibold">Revised quotation {revision.revised_reference} · submission {revision.submission_id}</p>
          <StatusBadge status={revision.evaluation_status || 'pending'} label={`Evaluation ${label(revision.evaluation_status || 'pending')}`} />
        </div>
        <p className="mt-1.5 text-sm bt-num">{paise(revision.original_gross_paise)} → {paise(revision.revised_gross_paise)}
          {revision.savings_net_paise != null && ` · ${savingsText(revision.savings_net_paise, revision.savings_gross_paise, revision.reduction_pct)}`}</p>
        <p className="mt-2 text-[13px]">
          This revision{revision.revision_number != null && ` (version ${revision.revision_number})`} is a new submission on tender {run.linked_tender}, so it now appears in that tender's supplier comparison next to the original quotation.
          Award decisions are made on the tender, not here.
        </p>
      </div>}
      {run.voice.revision_note && <Notice className="mt-4" tone="warning" data-testid="revision-not-created">No revised quotation: {run.voice.revision_note.reason}</Notice>}
    </Card>}

    {offers.length > 0 && <Card as="section" className="p-5 sm:p-6">
      <CardHeader icon={<ScrollText className="h-[18px] w-[18px]" />} title="Offer timeline"
        description="Each price spoken in the conversation, in order. Only binding supplier offers count as commitments." />
      <ol className="mt-4 space-y-0">
        {offers.map((offer, index) => <li key={index} className="relative flex gap-4 pb-5 last:pb-0" data-testid="voice-offer">
          <span className="relative flex flex-col items-center" aria-hidden>
            <span className={cx('mt-1 h-3 w-3 rounded-full border-[1.5px] border-line', offer.binding ? 'bg-accent' : 'bg-surface')} />
            {index < offers.length - 1 && <span className="mt-1 w-px flex-1 bg-hairline" />}
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[15px] font-bold text-ink bt-num">{rupees(offer.unit_price_inr)}</span>
              <Badge tone={offerTone(offer)}>{label(offer.offer_type)}</Badge>
              <span className="text-[13px] text-muted">{offer.speaker}
                {offer.price_basis && ` · ${basisLabel(offer.price_basis)}`}
                {offer.tax_included != null && ` · ${offer.tax_included ? 'incl.' : 'excl.'} GST`} · {offer.binding ? 'binding supplier offer' : 'not a commitment'}</span>
            </div>
            {offer.condition && <p className="mt-1 text-[13px] text-butter-ink">Condition: {offer.condition}</p>}
            <p className="mt-1 text-[13px] text-muted">“{offer.evidence}”</p>
          </div>
        </li>)}
      </ol>
    </Card>}

    <Card as="section" className="p-5 sm:p-6">
      <CardHeader title="Transcript" />
      {run.voice.supplier_transcript && <div className="mt-4">
        <h3 className="text-[13px] font-semibold text-muted">Supplier · SIE Whisper {run.voice.mode === 'vapi-web-call' ? 'post-call' : ''}</h3>
        <p className="mt-1.5 whitespace-pre-wrap rounded-xl bg-subtle p-4 text-sm leading-relaxed">{run.voice.supplier_transcript.text}</p>
      </div>}
      {run.voice.buyer_transcript && <div className="mt-4">
        <h3 className="text-[13px] font-semibold text-lilac-ink">AI buyer · SIE Whisper post-call</h3>
        <p className="mt-1.5 whitespace-pre-wrap rounded-xl bg-lilac p-4 text-sm leading-relaxed">{run.voice.buyer_transcript.text}</p>
      </div>}
      {run.voice.buyer_track_warning && <Notice className="mt-3" tone="warning">{run.voice.buyer_track_warning}</Notice>}
      {run.voice.call?.vapi_transcript && <Disclosure className="mt-4" title="Vapi live transcript · turn order">
        <p className="whitespace-pre-wrap text-sm">{run.voice.call.vapi_transcript}</p>
      </Disclosure>}
      {!run.voice.supplier_transcript && <p className="mt-3 text-sm text-muted">The SIE transcript will appear after the audio is processed.</p>}
    </Card>

    {summary && <Card as="section" className="p-5 sm:p-6">
      <CardHeader icon={<ClipboardList className="h-[18px] w-[18px]" />} title="Negotiated commercial conditions" />
      <dl className="mt-4 grid gap-3 sm:grid-cols-2">
        <div className="bt-well px-4 py-3"><dt className="text-xs font-semibold text-muted">Delivery</dt><dd className="mt-0.5 text-sm font-semibold bt-num">{summary.delivery_days != null ? `${summary.delivery_days} days` : '—'}</dd></div>
        <div className="bt-well px-4 py-3"><dt className="text-xs font-semibold text-muted">Payment terms</dt><dd className="mt-0.5 text-sm font-semibold bt-num">{summary.payment_days != null ? `${summary.payment_days} days` : '—'}</dd></div>
      </dl>
      <h3 className="mt-5 bt-h3">Extracted supplier commitments</h3>
      {run.voice.commitments?.length ? <ul className="ml-4 mt-2 list-disc space-y-1 text-sm">{run.voice.commitments.map((item, index) => <li key={index}>{item}</li>)}</ul>
        : <p className="mt-1.5 text-sm text-muted">No verbatim commitment extracted.</p>}
      <h3 className="mt-5 bt-h3">Price by product</h3>
      <TableFrame className="mt-2 rounded-xl border border-hairline">
        <table className="bt-table min-w-[560px]">
          <thead><tr>{['Product', 'Opening / unit excl. GST', 'Final / unit excl. GST', 'Savings before GST', 'Savings incl. GST'].map(x => <th key={x}>{x}</th>)}</tr></thead>
          <tbody>{summary.prices.map((price, index) => <tr key={index}>
            <td>{price.product || 'Unclear'}{(price.opening_evidence || price.negotiated_evidence) && <details className="mt-1">
              <summary className="cursor-pointer text-xs font-semibold text-muted">Spoken evidence</summary>
              <p className="max-w-xs text-xs text-muted">{price.opening_evidence}</p>
              <p className="max-w-xs text-xs text-muted">{price.negotiated_evidence}</p>
            </details>}</td>
            <td className="bt-num">{rupees(openingNetUnit(price))}
              {price.opening_source && <span className="block text-xs text-muted">{price.opening_source}</span>}</td>
            <td className="bt-num">{rupees(revisedNetUnit(price))}
              {price.negotiated_offer_type && <span className="block text-xs text-muted">{label(price.negotiated_offer_type)} supplier offer</span>}</td>
            <td className="bt-num">{paise(price.potential_savings_paise)}
              {price.direction === 'increase' && <span className="block text-xs text-danger">increase, not a saving</span>}
              {price.potential_savings_paise == null && price.savings_reason && <span className="block text-xs text-muted">{price.savings_reason}</span>}</td>
            <td className="bt-num">{paise(price.potential_savings_gross_paise)}</td>
          </tr>)}</tbody>
        </table>
      </TableFrame>
    </Card>}

    {verdict && <Card as="section" className="p-5 sm:p-6">
      <CardHeader icon={<ShieldCheck className="h-[18px] w-[18px]" />} title={`Procurement decision · ${label(verdict)}`} />
      {run.decision?.quotes.flatMap(quote => quote.matches).map((match, index) =>
        <p key={index} className="mt-3 text-sm">{match.query} → <strong>{match.selected || 'Clarification needed'}</strong> · <span className="text-muted">{match.reason}</span></p>)}
      {(findings.length > 0 || flags.length > 0 || checks.length > 0) && <h3 className="mt-5 bt-h3">Risk and compliance</h3>}
      {findings.map((finding, index) =>
        <div key={index} className="mt-2 rounded-xl border border-hairline p-3 text-sm">
          <p className="font-semibold">{finding.topic} · {finding.status}</p>
          <p className="mt-0.5">{finding.finding}</p>
          {finding.evidence.map((source, position) => {
            const doc = documents.find(item => item.document_id === source.document_id);
            return <p key={position} className="mt-1 text-[13px] text-muted">{doc && <a className="bt-link" target="_blank" rel="noreferrer"
              href={documentUrl(`${doc.url}#page=${source.page}`)}>Page {source.page}</a>} · {source.quote}</p>;
          })}
        </div>)}
      {flags.map((flag, index) => <Disclosure key={index} className="mt-2" title={`${label(flag.level)} · ${flag.message}`}>
        <pre className="whitespace-pre-wrap break-words text-xs">{JSON.stringify(flag.evidence, null, 2)}</pre>
      </Disclosure>)}
      {checks.length > 0 && <ul className="mt-2 space-y-1">{checks.map((check, index) => <li className="flex flex-wrap items-center gap-2 text-sm" key={index}>
        <Badge tone={check.passed == null ? 'outline' : check.passed ? 'green' : 'red'}>{check.passed == null ? 'Unverified' : check.passed ? 'Passed' : 'Failed'}</Badge> {check.rule}
      </li>)}</ul>}
      {proposal && <div className="mt-5 rounded-xl border-[1.5px] border-line bg-mint p-4">
        <h3 className="bt-h3">Simulated quotation · {proposal.supplier} · {paise(proposal.total_paise)}</h3>
        {proposal.items.map((item, index) => <p className="mt-0.5 text-sm" key={index}>{item.sku} · {item.quantity} {item.unit}</p>)}
        {verdict === 'ready_for_approval' && revision && <p className="mt-2 text-sm">
          This negotiation is linked to the tender. Approve the revised quotation in the tender's Award Decision, not here.</p>}
        {verdict === 'ready_for_approval' && !revision && <>
          <label className="my-3 flex items-center gap-2 text-sm"><input type="checkbox" className="h-4 w-4 accent-[#26372D]" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> I reviewed the supplier's evidence and approve or reject only a simulated purchase order.</label>
          <div className="flex flex-wrap gap-2">
            {(['approve', 'reject'] as const).map(action => <Button variant={action === 'approve' ? 'primary' : 'secondary'}
              disabled={!confirmed || busy} key={action} onClick={() => {
                setBusy(true);
                void review(action).finally(() => setBusy(false));
              }}>{action === 'approve' ? 'Approve simulated order' : 'Reject recommendation'}</Button>)}
          </div>
        </>}
        {run.receipt && <p className="mt-2 flex items-center gap-2 text-sm font-semibold"><ReceiptText size={16} /> Simulated receipt {run.receipt.id} · {paise(run.receipt.total_paise)}</p>}
      </div>}
      {!proposal && <p className="mt-4 text-sm text-muted">Approval stays unavailable until the evidence and policy checks pass.</p>}
      {run.outbox.length > 0 && <Disclosure className="mt-4" title="Guarded simulated notices" summary={`${run.outbox.length}`}>
        {run.outbox.map(item => <div className="mt-2 rounded-xl border border-hairline p-3 text-sm first:mt-0" key={item.id}>
          <p className="font-semibold">{label(item.status)} · guard {item.guard.verdict}</p><p className="mt-0.5">{item.text}</p>
        </div>)}
      </Disclosure>}
      <Disclosure className="mt-2" title="Structured quotation and decision JSON">
        <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words text-xs">{JSON.stringify({ summary, decision: run.decision, receipt: run.receipt }, null, 2)}</pre>
      </Disclosure>
    </Card>}

    <Disclosure icon={<Wrench className="h-4 w-4" />} title="Processing and cost"
      summary={run.voice.processing_ms != null ? `${(run.voice.processing_ms / 1000).toFixed(2)} s` : undefined}>
      <div className="space-y-1 text-sm">
        {run.voice.processing_ms != null && <p>Post-call or voice-note processing · {(run.voice.processing_ms / 1000).toFixed(2)} s wall time</p>}
        {duration != null && <p>Live call duration · {duration.toFixed(1)} s</p>}
        {run.voice.live_model && <p>Live call · Groq {run.voice.live_model} · {run.voice.live_transcriber}</p>}
        {run.voice.call?.cost_usd != null && <p>Vapi-reported call cost · US${run.voice.call.cost_usd.toFixed(5)}</p>}
        {credits > 0 && <p>SIE provider-reported credits · {credits.toLocaleString()}</p>}
        {estimates.length > 0 && <p>List-price estimate for {estimates.length} metered steps · US${estimates.reduce((a, b) => a + b, 0).toFixed(6)}</p>}
        {run.voice.processing_ms == null && duration == null && !run.voice.live_model && run.voice.call?.cost_usd == null && credits === 0 && !estimates.length &&
          <p className="text-muted">No processing metrics reported yet.</p>}
      </div>
    </Disclosure>
    <Disclosure title="Inference trace" summary={`${run.trace.length} events`}>
      <TraceView trace={run.trace} />
    </Disclosure>
  </div>;
}
