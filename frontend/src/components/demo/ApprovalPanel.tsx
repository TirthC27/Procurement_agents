import { CheckCircle2, Download, ShieldCheck } from 'lucide-react';
import { Badge, Button, Card, KeyValue, Notice } from '../ui';
import { downloadDecision, formatTimestamp, inr, type Run } from './demoShared';

type Props = {
  run: Run;
  ready: boolean;
  reviewer: string;
  setReviewer: (value: string) => void;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
  reviewing: boolean;
  review: (action: 'approve' | 'reject') => void;
};

/** One decision: the recommended supplier and amount, the reviewer's confirmation, and the simulated receipt. */
export function ApprovalPanel({ run, ready, reviewer, setReviewer, confirmed, setConfirmed, reviewing, review }: Props) {
  const proposal = run.decision?.recommendation;
  if (!proposal) return null;
  const tenderReference = run.award?.tender_id || run.linked_tender || '—';
  const blocked = !confirmed || !reviewer.trim() || reviewing;
  return (
    <section aria-label="Final approval" className="space-y-4">
      <Card strong className="p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <ShieldCheck className="mt-0.5 h-5 w-5 flex-shrink-0 text-ink" aria-hidden />
            <div className="min-w-0">
              <h2 className="bt-h2">Final approval</h2>
              <p className="mt-0.5 text-[13px] text-muted">Recommended simulated purchase order for {proposal.supplier}.</p>
            </div>
          </div>
          <Badge tone="yellow">Simulated transaction</Badge>
        </div>

        <dl className="mt-5 grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
          <KeyValue label="Tender reference" value={tenderReference} />
          <KeyValue label="Selected supplier" value={proposal.supplier} />
          <KeyValue label="Quote reference" value={proposal.quote_reference || '—'} />
          <div className="min-w-0">
            <dt className="text-xs font-medium text-muted">Final amount</dt>
            <dd className="mt-0.5 text-[22px] font-[750] leading-tight text-ink bt-num">{inr(proposal.total_paise)}</dd>
            <dd className="text-xs text-muted">including {inr(proposal.gst_paise)} GST</dd>
          </div>
        </dl>

        <div className="mt-5 grid gap-4 border-t border-hairline pt-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
          <div>
            <h3 className="bt-h3">Evaluation summary</h3>
            <p className="mt-1 text-[13px] leading-relaxed text-ink">
              {run.decision?.explanation?.text || 'No evaluation explanation was recorded.'}
            </p>
            <p className="mt-2 text-xs text-muted">
              {proposal.delivery_days} days delivery · net {proposal.payment_days} days payment ·
              historical net baseline (synthetic history) {inr(proposal.historical_net_baseline_paise)} ·{' '}
              {proposal.historical_net_savings_paise == null ? `difference ${inr(null)}`
                : proposal.historical_net_savings_paise >= 0 ? `${inr(proposal.historical_net_savings_paise)} below the baseline before GST`
                : `${inr(-proposal.historical_net_savings_paise)} above the baseline before GST`}
            </p>
          </div>
          <div>
            <h3 className="bt-h3">Line items</h3>
            <ul className="mt-1 divide-y divide-hairline text-[13px]">
              {proposal.items.map((item, index) => (
                <li key={`${item.sku}-${index}`} className="flex justify-between gap-3 py-1.5">
                  <span className="min-w-0 truncate">{item.sku} · {item.quantity} {item.unit}</span>
                  <span className="flex-shrink-0 font-semibold bt-num">{inr(item.gross_paise)}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>

        {ready && <div className="mt-5 space-y-4 rounded-xl bg-subtle p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <label className="block min-w-0 flex-1 sm:max-w-xs">
              <span className="bt-label">Reviewer</span>
              <input value={reviewer} maxLength={80} onChange={event => setReviewer(event.target.value)} className="bt-input" />
            </label>
          </div>
          <label className="flex items-start gap-2.5 text-sm text-ink">
            <input type="checkbox" className="mt-0.5 h-4 w-4 flex-shrink-0 accent-[#26372D]" checked={confirmed}
              onChange={event => setConfirmed(event.target.checked)} />
            I reviewed the quote, policy checks, and evidence.
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="primary" loading={reviewing} disabled={blocked} onClick={() => review('approve')}>Approve simulated order</Button>
            <Button variant="secondary" disabled={blocked} onClick={() => review('reject')}>Reject recommendation</Button>
            <span className="text-xs text-muted">No real purchase order or payment is issued.</span>
          </div>
        </div>}

        {run.review?.action === 'reject' && <Notice className="mt-5" title={`Rejected by ${run.review.reviewer}.`}>No order issued.</Notice>}
      </Card>

      {run.receipt && <Receipt run={run} tenderReference={tenderReference} />}
      {!run.receipt && run.award && <Notice tone="success" title={`Final tender award ${run.award.award_id}`}>
        Tender {run.award.tender_id} · submission {run.award.submission_id} · {run.award.supplier_name} · {inr(run.award.amount_paise)}
      </Notice>}
    </section>
  );
}

function Receipt({ run, tenderReference }: { run: Run; tenderReference: string }) {
  const receipt = run.receipt!;
  const supplier = run.award?.supplier_name || run.decision?.recommendation?.supplier || '—';
  return (
    <Card className="p-5 sm:p-6" data-testid="simulated-receipt">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full border-[1.5px] border-line bg-accent text-ink">
            <CheckCircle2 className="h-[18px] w-[18px]" aria-hidden />
          </span>
          <div>
            <h2 className="bt-h2">Simulated receipt</h2>
            <p className="mt-0.5 text-[13px] text-muted">Approved {formatTimestamp(receipt.at)}. This is a simulated transaction for demonstration.</p>
          </div>
        </div>
        <Button size="sm" variant="ghost" icon={<Download className="h-4 w-4" />} onClick={() => downloadDecision(run)}>Download JSON</Button>
      </div>
      <dl className="mt-5 grid gap-x-6 gap-y-4 rounded-xl border border-hairline p-4 sm:grid-cols-2 lg:grid-cols-4">
        <KeyValue label="Award ID" value={run.award?.award_id || '—'} />
        <KeyValue label="Simulated PO ID" value={receipt.id} />
        <KeyValue label="Tender reference" value={tenderReference} />
        <KeyValue label="Submission" value={run.award?.submission_id || run.submission || '—'} />
        <KeyValue label="Supplier" value={supplier} />
        <KeyValue label="Approved amount" value={inr(receipt.total_paise)} />
        <KeyValue label="Reviewer" value={run.review?.reviewer || '—'} />
        <KeyValue label="Approval timestamp" value={formatTimestamp(receipt.at)} />
      </dl>
      {run.award && run.award.amount_paise !== receipt.total_paise &&
        <p className="mt-3 text-xs text-muted">Recorded tender award amount {inr(run.award.amount_paise)}.</p>}
    </Card>
  );
}
