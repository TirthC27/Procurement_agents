import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Award, ExternalLink, FileSpreadsheet, PhoneCall, RotateCcw, ShieldCheck, Trophy, XCircle } from 'lucide-react';
import apiService from '../../../services/api';
import { formatDate, formatPaise } from '../../../services/http';
import { SubmissionEvidence, documentUrl, TenderDocument } from '../../../services/tenderEvidence';
import { Badge, Button, Card, cx, Disclosure, EmptyState, LoadingState, Notice, StatusBadge, TableFrame } from '../../ui';
import { ExtractionEvidence, human, VendorRow } from './shared';

type Props = {
  rfp: any;
  vendors: VendorRow[];
  loading: boolean;
  selected: string | null;
  onSelect: (id: string) => void;
  indexedDocs: TenderDocument[];
  evidence?: SubmissionEvidence;
  evidenceError: string;
  evidenceBusy: boolean;
  actionBusy: boolean;
  onReevaluate: () => void;
  onNegotiate: () => void;
  onBack: () => void;
  onOpenApproval: (runId: string) => void;
  onDecisionPacket: () => void;
  /** Agent Mode: approval is offered only for a quotation the agent has fully prepared (final review, pricing). */
  agentMode?: boolean;
};

const COMPONENT_LABEL: Record<string, string> = { price: 'price', on_time: 'on-time history', delivery: 'delivery', payment: 'payment terms' };

export default function AwardDecision(props: Props) {
  const { rfp, vendors, loading, selected, onSelect } = props;
  const competing = useMemo(() => vendors.filter(vendor => vendor.active), [vendors]);
  const [details, setDetails] = useState<Record<string, any>>({});

  // Delivery period and supplier history come from each active submission (read-only GETs).
  const key = competing.map(row => row.id).join(',');
  useEffect(() => {
    let stale = false;
    competing.forEach(row => {
      apiService.getSubmissionById(row.id).then(value => { if (!stale) setDetails(current => ({ ...current, [row.id]: value })); }).catch(() => undefined);
    });
    return () => { stale = true; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const ranked = competing.filter(row => row.category === 'eligible' && row.rank != null).sort((a, b) => (a.rank || 0) - (b.rank || 0));
  const leader = ranked[0];
  const leaderDetails = leader ? details[leader.id] : undefined;
  const priced = competing.filter(row => row.quoteTotal != null).sort((a, b) => (a.quoteTotal || 0) - (b.quoteTotal || 0));
  const cheapest = priced[0];
  const chosen = vendors.find(vendor => vendor.id === selected);
  // The leaderboard category reflects the tender's current mandatory budget, so an over-budget row is never ready.
  const prepared = !props.agentMode || (chosen?.currentStage === 5 && !!chosen?.pricingFinalized);
  const ready = chosen?.evaluationStatus === 'eligible' && chosen?.category === 'eligible' && chosen?.evaluationRunId && !rfp?.award && prepared;

  const componentText = (row?: VendorRow) => row?.policyComponents
    ? Object.entries(row.policyComponents).map(([k, v]) => `${COMPONENT_LABEL[k] || human(k)} ${v}`).join(', ') : undefined;

  const cheapestNote = (() => {
    if (!leader || !cheapest || cheapest.id === leader.id) return null;
    if (cheapest.category !== 'eligible') {
      const reason = (details[cheapest.id]?.evaluation?.flags || []).filter((flag: any) => flag.level === 'hold').map((flag: any) => flag.message).join(' ');
      return `${cheapest.name} quoted the lowest total (${formatPaise(cheapest.quoteTotal)}) but is ${human(cheapest.category)}${reason ? `: ${reason}` : ''}. Only eligible quotations can be ranked or awarded.`;
    }
    return `${cheapest.name} quoted the lowest total (${formatPaise(cheapest.quoteTotal)}) but ranks ${cheapest.rank}. The policy score combines price with on-time history, delivery and payment terms`
      + (componentText(leader) && componentText(cheapest) ? ` (${leader.name}: ${componentText(leader)}; ${cheapest.name}: ${componentText(cheapest)}).` : '.');
  })();

  if (loading) return <LoadingState label="Loading supplier evaluations…" />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="bt-h2">Award Decision</h2>
          <p className="text-[13px] text-muted">Compare active quotations and open the approval for a policy-eligible supplier.</p>
        </div>
        {rfp?.items?.length > 0 && <p className="text-[13px] text-muted">Tender line items · {rfp.items.map((item: any) => `${item.quantity} × ${item.sku}`).join(', ')}
          {rfp.items_source?.method === 'derived_from_tender_document' && ' (derived from the tender PDF)'}</p>}
        {!rfp?.award && rfp?.procurement?.items_reason && !(rfp?.items?.length) && <Notice tone="warning">Tender line items: {rfp.procurement.items_reason}</Notice>}
      </div>

      {rfp?.award && (
        <Notice tone="success" title={`Awarded · ${rfp.award.award_id} · ${rfp.award.supplier_name} (${rfp.award.supplier_id})`}>
          {formatPaise(rfp.award.amount_paise)} including {formatPaise(rfp.award.gst_paise)} GST · submission {rfp.award.submission_id}
          {' '}· quotation {rfp.award.quote_reference} · simulated PO {rfp.award.receipt_id} · approved by {rfp.award.reviewer} · {formatDate(rfp.award.at)}
        </Notice>
      )}

      {vendors.length === 0 ? (
        <Card><EmptyState icon={<XCircle className="h-5 w-5" />} title="No supplier submissions yet" description="Submissions appear here once suppliers have quoted and been evaluated." /></Card>
      ) : (
        <>
          {leader ? (
            <Card strong className="p-5">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="flex items-start gap-3">
                  <span className="flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-full border-[1.5px] border-line bg-accent"><Trophy className="h-[18px] w-[18px]" /></span>
                  <div>
                    <p className="text-xs font-medium text-muted">{rfp?.award ? 'Policy leader' : 'Recommended supplier'}</p>
                    <p className="text-lg font-bold text-ink">{leader.name}</p>
                    <p className="text-[13px] text-muted">{leader.quoteReference}{leader.source === 'negotiation' && ' · negotiated revision'}</p>
                  </div>
                </div>
                <dl className="flex flex-wrap gap-8">
                  <div><dt className="text-xs text-muted">Final quotation</dt><dd className="text-[22px] font-[750] bt-num">{formatPaise(leader.quoteTotal)}</dd></div>
                  <div><dt className="text-xs text-muted">Policy score</dt><dd className="text-[22px] font-[750] bt-num">{leader.policyScore ?? '—'}</dd></div>
                </dl>
              </div>
              <ul className="mt-4 grid grid-cols-1 gap-2 text-[13px] sm:grid-cols-3">
                <li className="rounded-xl bg-subtle px-3 py-2"><span className="text-muted">Ranked </span><b>1 of {ranked.length}</b> eligible quotation{ranked.length > 1 ? 's' : ''}</li>
                <li className="rounded-xl bg-subtle px-3 py-2"><span className="text-muted">On-time history </span><b>{leaderDetails?.vendor_details?.on_time_pct != null ? `${leaderDetails.vendor_details.on_time_pct}%` : '—'}</b></li>
                <li className="rounded-xl bg-subtle px-3 py-2"><span className="text-muted">Delivery </span><b>{leaderDetails?.evaluation?.quotation?.delivery_days != null ? `${leaderDetails.evaluation.quotation.delivery_days} days` : '—'}</b></li>
              </ul>
              {leaderDetails?.evaluation?.explanation && <p className="mt-3 rounded-xl bg-lilac px-3.5 py-2.5 text-[13px]">{leaderDetails.evaluation.explanation}</p>}
              {cheapestNote && <p className="mt-3 text-[13px] text-muted"><b className="text-ink">Why not the cheapest? </b>{cheapestNote}</p>}
              {leaderDetails?.evaluation?.document && (
                <Disclosure className="mt-3" title="Recommended quotation evidence"
                  summary={leaderDetails.evaluation.document.format === 'spreadsheet'
                    ? `${leaderDetails.evaluation.quotation?.source_format || 'spreadsheet'} · cell references` : 'page references'}>
                  <ExtractionEvidence details={leaderDetails} only={key => key.startsWith('lines.') || ['total_inr', 'delivery_days', 'payment_days', 'supplier'].includes(key)} />
                </Disclosure>
              )}
            </Card>
          ) : <Notice tone="warning" title="No eligible quotation yet">None of the active quotations is policy-eligible, so there is no recommendation.</Notice>}

          <Card strong className="overflow-hidden">
            <div className="px-5 pb-2 pt-4">
              <h3 className="bt-h3">Supplier comparison</h3>
              <p className="text-[13px] text-muted">Active quotations only. Superseded versions are excluded; held quotations are shown but cannot be ranked.</p>
            </div>
            <TableFrame>
              <table className="bt-table">
                <thead>
                  <tr>
                    <th>Select</th><th>Supplier</th><th>Active quotation</th><th className="!text-right">Total amount</th><th className="!text-right">Delivery</th>
                    <th className="!text-right">On-time history</th><th>Eligibility</th><th className="!text-right">Policy score</th><th className="!text-right">Rank</th>
                  </tr>
                </thead>
                <tbody>
                  {competing.map(vendor => {
                    const info = details[vendor.id];
                    const isRanked = vendor.category === 'eligible' && vendor.rank != null;
                    return (
                      <tr key={vendor.id} className={cx('cursor-pointer', selected === vendor.id ? 'bg-mint/60' : 'hover:bg-canvas', !isRanked && 'text-muted')}
                        onClick={() => onSelect(vendor.id)}>
                        <td>
                          <input type="radio" name="award" value={vendor.id} checked={selected === vendor.id} onChange={() => onSelect(vendor.id)}
                            aria-label={`Select ${vendor.name}`} className="h-4 w-4 cursor-pointer accent-[#26372D]" />
                        </td>
                        <td className="font-semibold text-ink">{vendor.name}{vendor.awarded && <Badge tone="accent" className="ml-2">Awarded</Badge>}</td>
                        <td className="text-[13px]">{vendor.quoteReference || '—'}{vendor.source === 'negotiation' && <Badge tone="lilac" className="ml-1.5" dot={false}>Negotiated</Badge>}</td>
                        <td className="text-right font-semibold text-ink bt-num">{formatPaise(vendor.quoteTotal)}</td>
                        <td className="text-right bt-num">{info?.evaluation?.quotation?.delivery_days != null ? `${info.evaluation.quotation.delivery_days} d` : '—'}</td>
                        <td className="text-right bt-num">{info?.vendor_details?.on_time_pct != null ? `${info.vendor_details.on_time_pct}%` : '—'}</td>
                        <td><StatusBadge status={vendor.category} label={vendor.category === 'eligible' ? 'Eligible' : vendor.category === 'held' ? 'Held · not eligible' : undefined} /></td>
                        <td className="text-right bt-num">{isRanked ? vendor.policyScore : '—'}</td>
                        <td className="text-right font-bold text-ink bt-num">{isRanked ? vendor.rank : '—'}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </TableFrame>
          </Card>

          {props.indexedDocs.length > 0 && (
            <Disclosure title="Supplier evidence against the tender" icon={<ShieldCheck className="h-4 w-4" />}
              summary={props.evidence ? (props.evidence.needs_review ? 'Needs review' : 'No conflicts') : undefined} defaultOpen={!!props.evidence?.needs_review}>
              {props.evidence && <p className="text-[13px]">{props.evidence.needs_review ? 'Resolve the cited findings before award.' : 'No conflicts were identified in the retrieved clauses.'}</p>}
              {props.evidence?.findings.map((item, index) => (
                <div key={index} className="mt-3 border-t border-hairline pt-3 text-[13px]">
                  <p className="font-semibold">{item.topic} · {item.status}</p>
                  <p>{item.finding}</p>
                  {item.bid_quote && <p className="text-muted">Supplier quote · {item.bid_quote}</p>}
                  {item.evidence.map((source, position) => {
                    const document = props.indexedDocs.find(doc => doc.document_id === source.document_id);
                    return <p key={position} className="mt-1 text-muted">{document && <a className="font-semibold text-ink underline" target="_blank" rel="noreferrer"
                      href={documentUrl(`${document.url}#page=${source.page}`)}>Page {source.page}</a>} · {source.quote}</p>;
                  })}
                </div>
              ))}
              {props.evidenceError && <Notice tone="error" className="mt-2">{props.evidenceError}</Notice>}
            </Disclosure>
          )}

          <div className="flex flex-col gap-4 rounded-card border border-hairline bg-surface p-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap gap-2">
              <Button variant="ghost" icon={<ArrowLeft className="h-4 w-4" />} onClick={props.onBack}>Back to Evaluation</Button>
              <Button variant="secondary" icon={<RotateCcw className="h-4 w-4" />} disabled={!selected || props.evidenceBusy || props.actionBusy || !!rfp?.award}
                onClick={props.onReevaluate}>{props.evidenceBusy ? 'Starting evaluation…' : 'Re-evaluate selected supplier'}</Button>
              <Button variant="secondary" icon={<PhoneCall className="h-4 w-4" />} onClick={props.onNegotiate}>Negotiate in Procure OS</Button>
              <Button variant="ghost" icon={<FileSpreadsheet className="h-4 w-4" />} onClick={props.onDecisionPacket}>Demo decision packet</Button>
            </div>
            <div className="lg:text-right">
              <Button variant="dark" icon={<Award className="h-4 w-4" />} disabled={!ready}
                onClick={() => chosen?.evaluationRunId && props.onOpenApproval(chosen.evaluationRunId)}>
                Open Demo Approval<ExternalLink className="h-3.5 w-3.5 opacity-70" />
              </Button>
              <p className="mt-1.5 text-xs text-muted">{rfp?.award ? 'This tender is already awarded.'
                : !chosen ? 'Select a supplier.'
                : chosen.evaluationStatus !== 'eligible' ? `The selected evaluation is ${human(chosen.evaluationStatus || chosen.evaluationState || 'not started')}; approval needs a policy-eligible evaluation.`
                : chosen.category !== 'eligible' ? (chosen.budgetBlock?.message || 'The selected quotation is not eligible under the tender’s current mandatory budget.')
                : !prepared ? 'Agent Mode: the agent has not yet completed final review and pricing for this quotation.'
                : props.agentMode ? 'Final human approval: approve or reject the agent’s prepared recommendation in the approval screen.'
                : 'Approve or reject this evaluation in the existing approval screen.'}</p>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
