import { ReactNode } from 'react';
import { FileSearch, RotateCcw, Sparkles } from 'lucide-react';
import { formatDate, formatPaise } from '../../../services/http';
import { Badge, Button, cx, Disclosure, EmptyState, KeyValue, LoadingState, Notice, StatusBadge, TableFrame } from '../../ui';
import { documentUrl } from '../../../services/tenderEvidence';
import { CheckBadge, CheckLine, ExtractionEvidence, human, providerText, ScoreSummary, Section, VendorRow } from './shared';
import { CellRefChips } from './SpreadsheetEvidence';

type Props = { details: any; row?: VendorRow; loading: boolean; processing: boolean };

const paise = (value?: number | null) => formatPaise(value);
/** Rupee amounts from the evaluation breakdown, formatted with two decimals like every other amount. */
const rupeeValue = (value?: number | null) => formatPaise(typeof value === 'number' ? Math.round(value * 100) : null);

/** Wording for a negotiated price change computed by the backend. An increase is never presented as a saving. */
export function priceChange(negotiation: any) {
  const net = negotiation?.savings_net_paise as number | null | undefined;
  const increase = negotiation?.direction === 'increase' || (net != null && net < 0);
  const pct = negotiation?.reduction_pct;
  const text = net == null ? 'savings not comparable'
    : increase ? `price increase ${paise(-net)} before GST, ${paise(negotiation.savings_gross_paise != null ? -negotiation.savings_gross_paise : null)} including GST`
      + (pct != null ? ` · ${Math.abs(pct)}% higher` : '')
    : net === 0 ? 'no price change'
    : `savings ${paise(net)} before GST, ${paise(negotiation.savings_gross_paise)} including GST` + (pct != null ? ` · ${pct}% lower` : '');
  return { increase, text };
}

const BUDGET_TEXT: Record<string, string> = {
  within: 'Within the tender estimate on either tax basis',
  depends_on_tax_basis: 'Within the estimate before GST but above it including GST; the estimate\u2019s tax basis is not recorded',
  exceeds: 'Exceeds the tender estimate even before GST',
};

/** Loading / AI processing / nothing-selected guard shared by every evaluation tab. */
function Guard({ details, loading, processing, children, what }: Props & { children: ReactNode; what: string }) {
  if (processing) return (
    <Notice tone="ai" title="Evaluation in progress">
      SIE is reading the quotation and applying procurement policy. Results appear here when the evaluation completes; this page refreshes automatically.
    </Notice>
  );
  if (loading) return <LoadingState label={`Loading ${what}…`} />;
  if (!details) return <EmptyState icon={<FileSearch className="h-5 w-5" />} title="Select a supplier submission" description="Choose a supplier on the left to review its evaluation." />;
  return <>{children}</>;
}

/** Hold / clarify / provider flags from the policy evaluation. */
function Flags({ flags }: { flags?: any[] }) {
  if (!flags?.length) return null;
  const holds = flags.filter(flag => flag.level === 'hold');
  const clarify = flags.filter(flag => flag.level === 'clarify');
  const other = flags.filter(flag => flag.level !== 'hold' && flag.level !== 'clarify');
  return (
    <div className="space-y-2">
      {holds.length > 0 && <Notice tone="error" title="Held by policy">
        <ul className="list-disc space-y-0.5 pl-4">{holds.map((flag, index) => <li key={index}>{flag.message}</li>)}</ul>
      </Notice>}
      {clarify.length > 0 && <Notice tone="warning" title="Requires supplier clarification">
        <ul className="list-disc space-y-0.5 pl-4">{clarify.map((flag, index) => <li key={index}>{flag.message}</li>)}</ul>
      </Notice>}
      {other.map((flag, index) => <Notice key={index} tone={flag.level === 'provider' ? 'provider' : 'info'}>{flag.level} · {flag.message}</Notice>)}
    </div>
  );
}

const IDENTITY_METHOD: Record<string, string> = {
  exact: 'Exact name', canonical: 'Same name after removing suffixes and abbreviations', variant: 'Minor spelling variation',
  code: 'Register code with a similar name', unresolved: 'Unresolved: clarification requested', none: 'No register match',
};

/** Evidence field prefixes relevant to the open hold and clarification flags. */
const FINDING_FIELDS = (flags: any[]) => Array.from(new Set(flags.filter(flag => ['hold', 'clarify'].includes(flag.level)).flatMap(flag => ({
  quote_arithmetic: ['total_inr', 'lines.'], line_values: ['lines.'], product_ambiguity: ['lines.'], incompatible_substitution: ['lines.'],
  budget_ceiling: ['total_inr', 'lines.'], delivery_deadline: ['delivery_days'], payment_terms: ['payment_days'],
  supplier_reference: ['supplier'], supplier_identity: ['supplier'], supplier_code: ['supplier'], conflicting_values: ['lines.', 'total_inr'],
  spreadsheet_formula: ['lines.', 'total_inr'],
} as Record<string, string[]>)[flag.code] || [])));

const evidenceSummary = (details: any) => details?.evaluation?.document?.format === 'spreadsheet' ? 'Source cells in the spreadsheet' : 'Source pages in the quotation';

/* ------------------------------------------------------------------ Vendor validation */

export function VendorValidationView(props: Props & {
  actionBusy: boolean; actionError: string; onEvaluate: () => void;
}) {
  const { details, row, actionBusy, actionError, onEvaluate } = props;
  const evaluation = details?.evaluation;
  const providerBlocked = evaluation?.provider_failures?.some((failure: any) => !failure.recovered && failure.affects_decision !== false);
  return (
    <Guard {...props} what="supplier details">
      <div className="space-y-4">
        <Section title="Submission" description="Supplier identity and the quotation under evaluation."
          actions={<Button size="sm" variant={providerBlocked ? 'primary' : 'secondary'} icon={<RotateCcw className="h-3.5 w-3.5" />}
            disabled={actionBusy || props.processing || (!details?.attachments?.length && !details?.revision_of) || !!details?.award}
            onClick={onEvaluate}>{providerBlocked ? 'Resume evaluation' : 'Re-run SIE evaluation'}</Button>}>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">
            <KeyValue label="Bidder" value={details?.bidder_name || '—'} />
            <KeyValue label="Registered supplier" value={details?.vendor_details?.name ? `${details.vendor_details.name} (${details.supplier_id})` : 'Not in the supplier register'} />
            <KeyValue label="Quotation" value={evaluation?.quotation?.reference || row?.quoteReference || '—'} />
            <KeyValue label="Quotation total" value={paise(evaluation?.quotation?.gross_paise)} />
            <KeyValue label="Evaluation" value={<span className="flex flex-wrap gap-1.5">
              <StatusBadge status={details?.evaluation_state || 'pending'} label={human(details?.evaluation_state) || 'not started'} />
              {evaluation?.status && <StatusBadge status={evaluation.status} />}
            </span>} />
            <KeyValue label="Submitted" value={formatDate(details?.submitted_at)} />
          </dl>
          {row && <p className="mt-4 text-xs text-muted" data-testid="version-status">
            Quotation version {row.version}/{row.versions} · {row.active ? 'active version' : row.category === 'superseded'
              ? `superseded by ${row.supersededBy}` : `not active (${row.category})`}
            {details?.revision_of && ` · negotiated revision of ${details.revision_of}`}
          </p>}
          {evaluation?.assessment === 'incomplete' && <p className="mt-1 text-xs text-muted">Incomplete assessment (no overall score).</p>}
        </Section>

        {details?.negotiation?.savings_net_paise != null && (
          <Notice tone={priceChange(details.negotiation).increase ? 'warning' : 'success'} title="Negotiated revision" data-testid="revision-savings">
            Negotiated from {details.negotiation.original_reference} ({paise(details.negotiation.original_gross_paise)})
            to {details.negotiation.revised_reference} ({paise(details.negotiation.revised_gross_paise)}) ·
            {' '}{priceChange(details.negotiation).text} · negotiation {details.negotiation.negotiation_id}
          </Notice>
        )}
        {details?.evaluation_error && <Notice tone="error" title="Evaluation error">{details.evaluation_error}</Notice>}
        {evaluation?.provider_failures?.map((failure: any, index: number) => (
          <Notice key={index} tone="provider" data-testid="provider-failure"
            title={failure.recovered ? `Provider failure recovered by ${failure.recovered_by}`
              : failure.affects_decision === false ? 'Provider failure in the optional explanation (decision unaffected)'
              : 'Provider failure (temporary, not a supplier issue)'}>
            {providerText(failure)}{failure.stage && ` · ${failure.stage}`}
            {failure.fallback?.provider && ` · fallback ${failure.fallback.provider} ${failure.fallback.kind?.replace(/_/g, ' ')}`}
          </Notice>
        ))}
        {actionError && <Notice tone="error">{actionError}</Notice>}
        {evaluation?.explanation && (
          <div className="rounded-card bg-lilac px-4 py-3 text-[13px] text-lilac-ink">
            <p className="mb-1 flex items-center gap-1.5 text-xs font-semibold"><Sparkles className="h-3.5 w-3.5" />{evaluation.explanation_provider || 'Model'} explanation</p>
            <p className="text-ink">{evaluation.explanation}</p>
          </div>
        )}
        <Flags flags={evaluation?.flags} />
        {!details?.attachments?.length && !details?.revision_of && <Notice>Upload the supplier quotation with “Add supplier submission” to start the evaluation.</Notice>}

        {evaluation?.verification && (
          <Section title="Register verification" description="Checks against the synthetic supplier register.">
            <ScoreSummary label="Verification" score={evaluation.verification.score} reasoning={evaluation.verification.reasoning} />
            <ul className="mt-2 divide-y divide-hairline">
              {(evaluation.verification.items || []).map((item: { passed: boolean; check: string }, index: number) => (
                <CheckLine key={index} state={item.passed ? 'pass' : 'fail'} title={item.check}
                  detail={item.passed ? 'Verification passed' : 'Verification failed or pending'} aside={<CheckBadge state={item.passed ? 'pass' : 'fail'} />} />
              ))}
            </ul>
          </Section>
        )}

        {evaluation?.identity && (
          <Section title="Supplier identity match" description="How the supplier named in the quotation was matched to the register.">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-4" data-testid="identity-match">
              <KeyValue label="Quoted name" value={evaluation.identity.quoted || '—'} />
              <KeyValue label="Register entry" value={evaluation.identity.supplier_id || 'No match'} />
              <KeyValue label="Match" value={IDENTITY_METHOD[evaluation.identity.method] || human(evaluation.identity.method)} />
              <KeyValue label="Name similarity" value={<span className="bt-num">{Number(evaluation.identity.score ?? 0).toFixed(2)} / 1.00</span>} />
            </dl>
            <p className="mt-2 text-xs text-muted">{evaluation.identity.scale} Accepted automatically at ≥ {evaluation.identity.thresholds?.accept}
              {' '}with a clear lead over the next register entry; a different registered supplier is never accepted.</p>
            {!evaluation.identity.supplier_id && evaluation.identity.candidates?.length > 0 && (
              <p className="mt-1 text-xs text-muted">Closest register entries: {evaluation.identity.candidates.map((item: any) =>
                `${item.name} (${item.supplier_id}) ${Number(item.score).toFixed(2)}`).join(' · ')}</p>
            )}
          </Section>
        )}

        {evaluation?.document && (
          <Disclosure title="AI analysis details" icon={<Sparkles className="h-4 w-4" />}
            summary={evaluation.document.format === 'spreadsheet'
              ? `${evaluation.document.spreadsheet?.sheet_count ?? evaluation.document.pages} worksheet(s) read natively`
              : `${evaluation.document.pages} page(s) read`}>
            {evaluation.document.format === 'spreadsheet' && <p className="mb-1 text-xs text-muted" data-testid="spreadsheet-coverage">
              {evaluation.document.spreadsheet?.name} · cells read with the native parser in {evaluation.document.parse_ms} ms, no OCR
              {evaluation.document.semantic_header_calls?.length > 0 && ` · SIE classified unknown headers on ${evaluation.document.semantic_header_calls.join(', ')}`}
            </p>}
            <p className="text-xs text-muted" data-testid="document-coverage">
              Read {evaluation.document.pages} page(s)
              {evaluation.document.ocr_pages?.length > 0 && ` · SIE OCR on page ${evaluation.document.ocr_pages.join(', ')}`}
              {evaluation.document.windows?.length > 1 && ` · ${evaluation.document.windows.length} extraction windows`}
              {evaluation.document.skipped_pages?.length > 0 && ` · no commercial terms on page ${evaluation.document.skipped_pages.join(', ')}`}
            </p>
            {evaluation.evaluation_id && <p className="mt-1 text-xs text-muted">Evaluation {evaluation.evaluation_id}</p>}
            <p className="mb-1 mt-3 text-xs font-semibold text-ink">Where each field was read</p>
            <ExtractionEvidence details={details} />
          </Disclosure>
        )}
      </div>
    </Guard>
  );
}

/* ------------------------------------------------------------------ RFI */

export function RfiView(props: Props & { approval: ReactNode }) {
  const { details } = props;
  const evaluation = details?.evaluation;
  const vendor = details?.vendor_details;
  const eligibility = evaluation?.eligibility?.items || [];
  const verification = evaluation?.verification?.items || [];
  const passed = [...verification.filter((i: any) => i.passed).map((i: any) => i.check), ...eligibility.filter((i: any) => i.met).map((i: any) => i.requirement)];
  const failed = [...verification.filter((i: any) => !i.passed).map((i: any) => i.check), ...eligibility.filter((i: any) => !i.met).map((i: any) => i.requirement)];
  const missing = [...(evaluation?.flags || []).filter((f: any) => f.level === 'clarify').map((f: any) => f.message),
    ...(evaluation?.ungrounded_fields || []).map((field: string) => `Not found in the quotation: ${human(field)}`)];
  const held = evaluation?.status === 'held';
  return (
    <Guard {...props} what="RFI evaluation">
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Section title="Registered supplier">
            {vendor ? <dl className="grid grid-cols-2 gap-x-6 gap-y-3">
              <KeyValue label="Company" value={vendor.name} />
              <KeyValue label="Supplier ID" value={vendor.id} />
              <KeyValue label="Company registration" value={vendor.company_registered ? 'Registered' : 'Not registered'} />
              <KeyValue label="GST" value={vendor.gst_verified ? `Verified (band ${vendor.gst_band})` : 'Not verified'} />
            </dl> : <Notice tone="warning">This bidder is not in the supplier register. Unregistered bidders are held by policy.</Notice>}
          </Section>
          <Section title="Quotation identity">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3">
              <KeyValue label="Reference" value={evaluation?.quotation?.reference || '—'} />
              <KeyValue label="Named supplier" value={evaluation?.quotation?.supplier || '—'} />
              <KeyValue label="Bidder" value={details?.bidder_name || '—'} />
              <KeyValue label="Supplier history" value={vendor?.on_time_pct != null ? `${vendor.on_time_pct}% on-time delivery` : '—'} />
            </dl>
          </Section>
        </div>

        <Section title="Eligibility requirements" actions={evaluation?.status && <StatusBadge status={evaluation.status} />}>
          <ScoreSummary label="Eligibility" score={evaluation?.eligibility?.score ?? null} reasoning={evaluation?.eligibility?.reasoning} />
          {eligibility.length > 0 && <ul className="mt-2 divide-y divide-hairline">
            {eligibility.map((item: { met: boolean; requirement: string }, index: number) => (
              <CheckLine key={index} state={item.met ? 'pass' : 'fail'} title={item.requirement}
                detail={item.met ? 'Requirement met' : 'Not met'} aside={<CheckBadge state={item.met ? 'pass' : 'fail'} held={held} />} />
            ))}
          </ul>}
        </Section>

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
          <Section title="Passed checks" actions={<Badge tone="green" dot={false}>{passed.length}</Badge>}>
            {passed.length ? <ul className="space-y-1.5 text-[13px]">{passed.map((text: string, i: number) => <li key={i}>{text}</li>)}</ul> : <p className="text-[13px] text-muted">None recorded.</p>}
          </Section>
          <Section title="Failed checks" actions={<Badge tone={failed.length ? 'red' : 'neutral'} dot={false}>{failed.length}</Badge>}>
            {failed.length ? <ul className="space-y-1.5 text-[13px] text-danger">{failed.map((text: string, i: number) => <li key={i}>{text}</li>)}</ul> : <p className="text-[13px] text-muted">No failed checks.</p>}
          </Section>
          <Section title="Missing information" actions={<Badge tone={missing.length ? 'yellow' : 'neutral'} dot={false}>{missing.length}</Badge>}>
            {missing.length ? <ul className="space-y-1.5 text-[13px] text-butter-ink">{missing.map((text: string, i: number) => <li key={i}>{text}</li>)}</ul> : <p className="text-[13px] text-muted">Nothing outstanding.</p>}
          </Section>
        </div>

        <Disclosure title="Evidence" summary={evidenceSummary(details)}>
          <ExtractionEvidence details={details} only={key => ['supplier', 'reference'].includes(key)} />
        </Disclosure>
        {props.approval}
      </div>
    </Guard>
  );
}

/* ------------------------------------------------------------------ Technical */

export function TechnicalView(props: Props & { approval: ReactNode }) {
  const { details } = props;
  const technical = details?.evaluation?.technical;
  const lines: any[] = details?.evaluation?.quotation?.lines || [];
  const requested: any[] = details?.tender?.items || [];
  const failures = (technical?.checklist || []).filter((item: any) => !item.met).length
    + (technical?.skus || []).reduce((sum: number, sku: any) => sum + (sku.specs || []).filter((spec: any) => !spec.met).length, 0);
  return (
    <Guard {...props} what="technical evaluation">
      <div className="space-y-4">
        {technical && <ScoreSummary label="Technical evaluation" score={technical.score} reasoning={technical.reasoning} />}
        {failures > 0 && <Notice tone="error">{failures} technical requirement{failures > 1 ? 's are' : ' is'} not met. See the matrix below.</Notice>}

        {technical?.skus?.length > 0 && (
          <Section title="Technical compliance matrix" description="Each tender component against the supplier's offer.">
            <TableFrame className="-mx-5">
              <table className="bt-table">
                <thead><tr><th>Requirement</th><th>Required</th><th>Component</th><th>Compliance</th></tr></thead>
                <tbody>
                  {technical.skus.flatMap((sku: any, index: number) => (sku.specs || []).map((spec: any, specIndex: number) => (
                    <tr key={`${index}-${specIndex}`} className={spec.met ? undefined : 'bg-danger-surface/50'}>
                      <td className="font-medium capitalize">{spec.spec}</td>
                      <td className="bt-num">{spec.required}</td>
                      <td className="text-[13px] text-muted">{sku.component}</td>
                      <td><CheckBadge state={spec.met ? 'pass' : 'fail'} /></td>
                    </tr>
                  )))}
                </tbody>
              </table>
            </TableFrame>
          </Section>
        )}

        {technical?.checklist?.length > 0 && (
          <Section title="Technical requirements" actions={<span className="text-[13px] text-muted bt-num">{technical.checklist.filter((i: any) => i.met).length}/{technical.checklist.length} met</span>}>
            <ul className="divide-y divide-hairline">
              {technical.checklist.map((item: any, index: number) => (
                <CheckLine key={index} state={item.met ? 'pass' : 'fail'} title={item.requirement} detail={item.met ? 'Requirement met' : 'Not met'}
                  aside={<CheckBadge state={item.met ? 'pass' : 'fail'} />} />
              ))}
            </ul>
          </Section>
        )}

        {(requested.length > 0 || lines.length > 0) && (
          <Section title="Product matching" description="Requested catalogue items and the products resolved from the quotation.">
            <TableFrame className="-mx-5">
              <table className="bt-table">
                <thead><tr><th>Requested product</th><th>Supplier description</th><th>Matched catalogue product</th><th className="!text-right">Quantity</th><th>Match</th></tr></thead>
                <tbody>
                  {Array.from({ length: Math.max(requested.length, lines.length) }).map((_, index) => {
                    const want = requested[index];
                    const line = lines[index];
                    return (
                      <tr key={index}>
                        <td className="font-medium">{want ? `${want.quantity} × ${want.sku}` : '—'}</td>
                        <td className="text-[13px] text-muted">{line?.product || line?.description || '—'}</td>
                        <td>{line?.sku || '—'}</td>
                        <td className="text-right bt-num">{line ? `${line.quantity} ${line.unit || ''}` : '—'}</td>
                        {/* Reranker and cosine scores are not calibrated probabilities, so no percentage is shown. */}
                        <td>{line?.sku && want?.sku ? <CheckBadge state={line.sku === want.sku ? 'pass' : 'fail'} /> : '—'}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </TableFrame>
          </Section>
        )}

        <Disclosure title="AI analysis details" icon={<Sparkles className="h-4 w-4" />} summary="Extraction sources">
          <ExtractionEvidence details={details} only={key => key.startsWith('lines.') || key === 'delivery_days'} />
          {details?.evaluation?.tender_evidence?.reviewer && <p className="mt-3 text-xs text-muted">
            Tender evidence reviewed by {details.evaluation.tender_evidence.reviewer.provider} · {details.evaluation.tender_evidence.reviewer.model}
            {details.evaluation.tender_evidence.reviewer.cached && ' · cached'} · coverage {details.evaluation.tender_evidence.coverage}</p>}
        </Disclosure>
        {props.approval}
      </div>
    </Guard>
  );
}

/* ------------------------------------------------------------------ Spreadsheet amounts */

const rupeeText = (value?: number | null) => value == null ? '—' : paise(Math.round(value * 100));

/** Supplier-stated cell amounts next to the amounts the financial engine computed from the grounded inputs. */
function SpreadsheetAmounts({ details }: { details: any }) {
  const evaluation = details.evaluation;
  const document = evaluation.document;
  const refs = document.cell_refs || {};
  const quotation = evaluation.quotation || {};
  const lines = quotation.lines || [];
  const stated = document.stated_lines || [];
  const issues = (document.formula_issues || []).filter((issue: any) => issue.status !== 'verified');
  const statedTotal = quotation.stated_total_inr;
  const totalDifference = statedTotal != null && quotation.gross_paise != null ? Math.round(statedTotal * 100) - quotation.gross_paise : null;
  return (
    <Section title="Spreadsheet amounts" description="Values read from the supplier's cells beside the amounts BidTrust calculated. Supplier values are never overwritten.">
      <TableFrame>
        <table className="bt-table text-[13px]" data-testid="spreadsheet-amounts">
          <thead><tr><th>Line</th><th>Quantity</th><th>Unit price</th><th>GST</th><th className="!text-right">Stated line total</th>
            <th className="!text-right">Calculated</th><th className="!text-right">Difference</th></tr></thead>
          <tbody>
            {(evaluation.quotation?.matched_products?.length ? evaluation.quotation.matched_products : lines).map((_: any, index: number) => {
              const row = stated.find((item: any) => item.line === index);
              const line = lines[index];
              const statedGross = row?.gross_inr;
              const computed = row?.computed?.gross_paise ?? line?.gross_paise;
              const difference = row?.differences?.gross_inr;
              return (
                <tr key={index}>
                  <td><span className="font-semibold text-ink">{quotation.matched_products?.[index]?.description || line?.sku}</span>
                    <div className="mt-0.5"><CellRefChips refs={refs[`lines.${index}.product`]} preview={document.spreadsheet} /></div></td>
                  <td className="bt-num">{line?.quantity ?? '—'} {line?.unit}<div className="mt-0.5"><CellRefChips refs={refs[`lines.${index}.quantity`]} preview={document.spreadsheet} /></div></td>
                  <td className="bt-num">{line ? paise(line.net_unit_paise) : '—'}<div className="text-xs text-muted">excl. GST</div>
                    <CellRefChips refs={refs[`lines.${index}.unit_price_inr`]} preview={document.spreadsheet} /></td>
                  <td className="bt-num">{line?.gst_pct != null ? `${line.gst_pct}%` : '—'}<div className="mt-0.5"><CellRefChips refs={refs[`lines.${index}.gst_pct`]} preview={document.spreadsheet} /></div></td>
                  <td className="text-right bt-num">{rupeeText(statedGross)}<div className="mt-0.5 flex justify-end"><CellRefChips refs={refs[`lines.${index}.stated_gross`]} preview={document.spreadsheet} /></div></td>
                  <td className="text-right font-semibold bt-num">{paise(computed)}</td>
                  <td className={cx('text-right bt-num', difference ? 'font-semibold text-danger' : 'text-muted')}>{difference == null ? '—' : paise(difference)}</td>
                </tr>
              );
            })}
            <tr>
              <td className="font-semibold">Grand total incl. GST</td><td /><td /><td />
              <td className="text-right bt-num">{rupeeText(statedTotal)}<div className="mt-0.5 flex justify-end"><CellRefChips refs={refs.total_inr} preview={document.spreadsheet} /></div></td>
              <td className="text-right font-semibold bt-num">{paise(quotation.gross_paise)}</td>
              <td className={cx('text-right bt-num', totalDifference ? 'font-semibold text-danger' : 'text-muted')} data-testid="total-difference">
                {totalDifference == null ? '—' : paise(totalDifference)}</td>
            </tr>
          </tbody>
        </table>
      </TableFrame>
      {totalDifference !== null && Math.abs(totalDifference) > 100 && <Notice tone="warning" className="mt-3" title="Financial discrepancy">
        The supplier's stated total differs from the calculated total by {paise(Math.abs(totalDifference))}. The quotation is held until the supplier resolves it.
      </Notice>}
      <Disclosure className="mt-3" title="Formula checks" summary={issues.length ? `${issues.length} to review` : 'All verified'}>
        {issues.length === 0 ? <p className="text-[13px] text-muted">Every formula that feeds an evaluated value was recalculated by BidTrust and agrees with its saved result.</p>
          : <ul className="space-y-1.5 text-[13px]">{issues.map((issue: any) => (
            <li key={issue.cell}><b className="bt-num">{issue.cell}</b> <code className="text-xs">{issue.formula}</code> · {human(issue.status)}
              {issue.cached != null && ` · saved ${issue.cached}`}{issue.computed != null && ` · recalculated ${issue.computed}`}
              {issue.reason && <span className="text-muted"> · {issue.reason}</span>}{issue.affects_evaluation ? '' : ' · does not affect the evaluation'}</li>
          ))}</ul>}
        <a className="mt-3 inline-block text-xs font-semibold text-ink underline" href={documentUrl(`/submissions/${encodeURIComponent(details.bid_id)}/quotation.csv`)}>
          Export extracted lines (CSV)</a>
      </Disclosure>
    </Section>
  );
}

/* ------------------------------------------------------------------ Financial */

export function FinancialView(props: Props & {
  approval: ReactNode; actionBusy: boolean; onFinalize: () => void; tenderAmount?: number; agentMode?: boolean;
}) {
  const { details, actionBusy, onFinalize } = props;
  const evaluation = details?.evaluation;
  const quotation = evaluation?.quotation;
  const financial = evaluation?.financial;
  const eligible = evaluation?.status === 'eligible';
  // The comparison is computed by the backend (GET /submissions/<id> budget_check). An unset or zero estimate has none.
  const budget = details?.budget_check as { estimate_paise: number; status: string } | null | undefined;
  const budgetPaise = budget?.estimate_paise ?? (props.tenderAmount != null && props.tenderAmount > 0 ? Math.round(props.tenderAmount * 100) : null);
  const change = priceChange(details?.negotiation);
  // Mandatory ceiling (backend tender budget state) and the backend comparison of this quotation against it.
  const mandatory = details?.budget_state as { status: string; ceiling: { amount_inr: number; includes_gst: boolean } | null } | undefined;
  const ceiling = mandatory?.status === 'confirmed' ? mandatory.ceiling : null;
  const ceilingCheck = (details?.budget_block?.evidence?.compared_paise != null ? details.budget_block.evidence
    : ceiling && quotation?.gross_paise != null ? {
      compared_basis: ceiling.includes_gst ? 'gross including GST' : 'net excluding GST',
      excess_paise: 0, headroom_paise: Math.round(ceiling.amount_inr * 100) - (ceiling.includes_gst ? quotation.gross_paise : quotation.net_paise),
    } : null) as { compared_basis: string; excess_paise: number; headroom_paise: number } | null;
  const commercial = quotation?.commercial as { lines_gross_paise: number; charges: any[] } | undefined;
  return (
    <Guard {...props} what="financial data">
      <div className="space-y-4">
        {!eligible && evaluation?.status && <Notice tone={evaluation.status === 'held' ? 'error' : 'warning'}>
          This quotation is {human(evaluation.status)}. Its figures are shown for review only and are not financially approved.
        </Notice>}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {[['Base amount (before GST)', quotation?.net_paise], ['GST', quotation?.gst_paise], ['Total quotation amount', quotation?.gross_paise]].map(([label, value], index) => (
            <div key={label as string} className={index === 2 ? 'rounded-card border-[1.5px] border-line bg-surface px-5 py-4' : 'rounded-card border border-hairline bg-surface px-5 py-4'}>
              <p className="text-xs font-medium text-muted">{label}</p>
              <p className="mt-1 text-[22px] font-[750] text-ink bt-num">{paise(value as number)}</p>
            </div>
          ))}
        </div>

        {details?.negotiation?.savings_net_paise != null && (
          <Section title="Negotiated pricing" description={`Revision ${details.negotiation.revised_reference} of ${details.negotiation.original_reference}`}>
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <KeyValue label="Original total" value={<s className="text-muted">{paise(details.negotiation.original_gross_paise)}</s>} />
              <KeyValue label="Revised total" value={paise(details.negotiation.revised_gross_paise)} />
              <KeyValue label={change.increase ? 'Increase before GST' : 'Savings before GST'}
                value={paise(change.increase ? -details.negotiation.savings_net_paise : details.negotiation.savings_net_paise)} />
              <KeyValue label={change.increase ? 'Increase' : 'Reduction'}
                value={details.negotiation.reduction_pct != null ? `${Math.abs(details.negotiation.reduction_pct)}%` : '—'} />
            </dl>
          </Section>
        )}

        {quotation?.lines?.length > 0 && (
          <Section title="Line items">
            <TableFrame className="-mx-5">
              <table className="bt-table">
                <thead><tr><th>Product</th><th className="!text-right">Quantity</th><th className="!text-right">Unit price excl. GST</th><th className="!text-right">GST</th><th className="!text-right">Total incl. GST</th></tr></thead>
                <tbody>
                  {quotation.lines.map((line: any, index: number) => (
                    <tr key={index}>
                      <td className="font-medium">{line.product || line.sku}</td>
                      <td className="text-right bt-num">{line.quantity} {line.unit}</td>
                      <td className="text-right bt-num">{paise(line.net_unit_paise)}</td>
                      <td className="text-right bt-num">{paise(line.gst_paise)}</td>
                      <td className="text-right font-semibold bt-num">{paise(line.gross_paise)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableFrame>
          </Section>
        )}

        {commercial && <Section title="Freight, charges and discounts" description="As stated by the supplier; totals above include them.">
          <TableFrame className="-mx-5">
            <table className="bt-table">
              <thead><tr><th>Item</th><th>Stated</th><th className="!text-right">Net effect</th><th className="!text-right">GST effect</th></tr></thead>
              <tbody>
                <tr><td className="text-muted">Line items (incl. GST)</td><td /><td /><td className="text-right bt-num">{paise(commercial.lines_gross_paise)}</td></tr>
                {commercial.charges.map((charge, index) => <tr key={index}>
                  <td className="capitalize">{charge.description || human(charge.kind)}</td>
                  <td className="text-[13px] text-muted">{charge.percent != null ? `${charge.percent}%` : rupeeValue(charge.amount_inr)}
                    {charge.gst_pct != null && ` · GST ${charge.gst_pct}%`}{charge.before_gst != null && (charge.before_gst ? ' · before GST' : ' · after GST')}</td>
                  <td className="text-right bt-num">{paise(charge.net_effect_paise)}</td>
                  <td className="text-right bt-num">{paise(charge.gst_effect_paise)}</td>
                </tr>)}
              </tbody>
            </table>
          </TableFrame>
        </Section>}

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Section title="Budget compliance">
            <dl className="grid grid-cols-2 gap-4">
              <KeyValue label="Tender estimate" value={paise(budgetPaise)} />
              <KeyValue label="Quotation total" value={paise(quotation?.gross_paise)} />
              <KeyValue label="Mandatory ceiling" value={ceiling
                ? `${rupeeValue(ceiling.amount_inr)} ${ceiling.includes_gst ? 'incl.' : 'excl.'} GST` : mandatory?.status && mandatory.status !== 'none' ? 'Not confirmed' : 'None set'} />
              {ceilingCheck && <KeyValue label={ceilingCheck.excess_paise ? 'Over the ceiling by' : 'Headroom'}
                value={paise(ceilingCheck.excess_paise || ceilingCheck.headroom_paise)} />}
            </dl>
            {mandatory?.status && mandatory.status !== 'none' && <p className="mt-3 text-[13px]" data-testid="ceiling-status">
              {props.details?.budget_block?.level === 'hold' ? <Badge tone="red">Exceeds the mandatory budget ceiling · not award-eligible</Badge>
                : props.details?.budget_block ? <Badge tone="yellow">Mandatory ceiling not confirmed · not award-eligible</Badge>
                : <Badge tone="green">Within the mandatory budget ceiling ({ceilingCheck?.compared_basis})</Badge>}
            </p>}
            {budget?.status && <p className="mt-3 text-[13px]">
              <Badge tone={budget.status === 'within' ? 'green' : budget.status === 'exceeds' ? 'red' : 'yellow'}>{BUDGET_TEXT[budget.status] || human(budget.status)}</Badge>
            </p>}
            {budgetPaise != null && <p className="mt-2 text-xs text-muted">The tender records an estimated value, not a mandatory ceiling.</p>}
          </Section>
          <Section title="Payment conditions">
            <dl className="grid grid-cols-2 gap-4">
              <KeyValue label="Payment terms" value={quotation?.payment_days != null ? `${quotation.payment_days} days` : '—'} />
              <KeyValue label="Delivery period" value={quotation?.delivery_days != null ? `${quotation.delivery_days} days` : '—'} />
            </dl>
          </Section>
        </div>

        {financial?.checklist?.length > 0 && (
          <Section title="Financial checks" actions={<span className="text-[13px] text-muted bt-num">{financial.checklist.filter((i: any) => i.met).length}/{financial.checklist.length} met</span>}>
            <ScoreSummary label="Financial evaluation" score={financial.score ?? null} reasoning={financial.reasoning || 'No financial evaluation summary available'} />
            <ul className="mt-2 divide-y divide-hairline">
              {financial.checklist.map((item: any, index: number) => (
                <CheckLine key={index} state={item.met ? 'pass' : 'fail'} title={item.requirement} aside={<CheckBadge state={item.met ? 'pass' : 'fail'} />} />
              ))}
              {details?.budget_block && !financial.checklist.some((item: any) => /mandatory budget/i.test(item.requirement)) &&
                <CheckLine state={details.budget_block.level === 'hold' ? 'fail' : 'clarify'} title={`Current tender budget · ${details.budget_block.message}`}
                  aside={<CheckBadge state={details.budget_block.level === 'hold' ? 'fail' : 'clarify'} held={details.budget_block.level === 'hold'} />} />}
            </ul>
          </Section>
        )}

        {financial?.breakdown && (
          <Disclosure title="Detailed cost breakdown" summary="As evaluated, in rupees">
            <TableFrame>
              <table className="bt-table">
                <thead><tr><th>Component</th><th className="!text-right">Qty</th><th className="!text-right">Rate/unit excl. GST</th><th className="!text-right">Total incl. GST</th></tr></thead>
                <tbody>
                  {Object.entries(financial.breakdown).filter(([key]) => key !== 'others' && key !== 'total_budget').map(([component, item]: [string, any]) => (
                    <tr key={component}>
                      <td>{component}</td>
                      <td className="text-right bt-num">{item.quantity ?? '—'}</td>
                      <td className="text-right bt-num">{rupeeValue(item.rate_per_unit)}</td>
                      <td className="text-right bt-num">{rupeeValue(item.total_cost)}</td>
                    </tr>
                  ))}
                  {Object.entries(financial.breakdown.others || {}).map(([service, cost]: [string, any]) => (
                    <tr key={service}><td className="capitalize text-muted">{service}</td><td /><td /><td className="text-right bt-num">{rupeeValue(cost)}</td></tr>
                  ))}
                  {financial.breakdown.total_budget != null && <tr><td className="font-semibold">Total</td><td /><td /><td className="text-right font-semibold bt-num">{rupeeValue(financial.breakdown.total_budget)}</td></tr>}
                </tbody>
              </table>
            </TableFrame>
          </Disclosure>
        )}

        {evaluation?.document?.format === 'spreadsheet' && <SpreadsheetAmounts details={details} />}

        <Section title="Pricing finalization">
          {details?.pricing ? <Notice tone="success">
            Finalized {details.pricing.pricing_id} · {paise(details.pricing.total_paise)} including {paise(details.pricing.gst_paise)} GST
            · quotation {details.pricing.quote_reference} · by {details.pricing.finalized_by}
            {details.pricing.actor_type === 'agent' ? ' (autonomous)' : ''} · {formatDate(details.pricing.at)}.
            This records pricing only; it does not award the tender or commit funds.
          </Notice> : props.agentMode ? (
            <p className="text-[13px] text-muted" data-testid="agent-pricing">Agent Mode: the BidTrust agent finalizes pricing ({paise(quotation?.gross_paise)})
              after the financial checks pass. It does not award the tender or commit funds.
              {details?.budget_block && <span className="mt-1 block text-xs text-butter-ink">{details.budget_block.message}</span>}</p>
          ) : <>
            <p className="text-[13px] text-muted">Records the evaluated quotation total ({paise(quotation?.gross_paise)}) for this submission.
              Only policy-eligible evaluations can be finalized. It does not award the tender.</p>
            <Button className="mt-3" variant="secondary" disabled={actionBusy || !eligible || !!details?.budget_block} onClick={onFinalize}>Finalize Pricing</Button>
            {details?.budget_block && <p className="mt-2 text-xs text-butter-ink">{details.budget_block.message}</p>}
            {evaluation?.status && !eligible && <p className="mt-2 text-xs text-butter-ink">Unavailable while the evaluation is {human(evaluation.status)}.</p>}
          </>}
        </Section>
        {props.approval}
      </div>
    </Guard>
  );
}

/* ------------------------------------------------------------------ Final review */

export function FinalReviewView(props: Props & { approval: ReactNode }) {
  const { details, row } = props;
  const evaluation = details?.evaluation;
  const quotation = evaluation?.quotation;
  const sectionState = (items?: any[], key = 'met') => !items?.length ? undefined : items.every(item => item[key]) ? 'pass' : 'fail';
  const unresolved = [...(evaluation?.flags || []).filter((f: any) => f.level === 'hold' || f.level === 'clarify'),
    ...(evaluation?.tender_evidence?.findings || []).map((f: any) => ({ level: 'finding', message: `${f.topic}: ${f.finding}` }))];
  const summary: Array<[string, ReactNode]> = [
    ['Supplier', details?.vendor_details ? `${details.vendor_details.name} (${details.supplier_id})` : `${details?.bidder_name || '—'} · not registered`],
    ['Technical compliance', sectionState([...(evaluation?.technical?.checklist || [])]) ? <CheckBadge state={sectionState(evaluation?.technical?.checklist) as 'pass' | 'fail'} /> : '—'],
    ['Financial compliance', sectionState(evaluation?.financial?.checklist) ? <CheckBadge state={sectionState(evaluation?.financial?.checklist) as 'pass' | 'fail'} /> : '—'],
    ['Delivery commitment', quotation?.delivery_days != null ? `${quotation.delivery_days} days` : '—'],
    ['Historical reliability', details?.vendor_details?.on_time_pct != null ? `${details.vendor_details.on_time_pct}% on-time` : '—'],
    ['Quotation total', paise(quotation?.gross_paise)],
  ];
  const recommendation = evaluation?.decision === 'ready_for_approval' ? 'Recommended for approval'
    : evaluation?.status === 'held' ? 'Held. Not eligible for award'
    : evaluation?.status ? human(evaluation.status) : '—';
  return (
    <Guard {...props} what="final review">
      <div className="space-y-4">
        <div className="rounded-card border-[1.5px] border-line bg-surface p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-xs font-medium text-muted">AI recommendation</p>
              <p className="mt-0.5 text-lg font-bold text-ink">{recommendation}</p>
            </div>
            <div className="flex items-center gap-2">
              {evaluation?.status && <StatusBadge status={evaluation.status} />}
              {row?.category === 'eligible' && row.rank != null && <Badge tone="accent" dot={false}>Policy rank {row.rank} · {row.policyScore}</Badge>}
            </div>
          </div>
          {evaluation?.explanation && <p className="mt-3 rounded-xl bg-lilac px-3.5 py-2.5 text-[13px] text-ink">{evaluation.explanation}</p>}
          {evaluation?.legal?.reasoning && <p className="mt-2 text-[13px] text-muted">{evaluation.legal.reasoning}</p>}
        </div>

        <Section title="Decision summary">
          <dl className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2 xl:grid-cols-3">
            {summary.map(([label, value]) => <KeyValue key={label} label={label} value={value} />)}
          </dl>
        </Section>

        <Section title="Unresolved findings" actions={<Badge tone={unresolved.length ? 'yellow' : 'green'} dot={false}>{unresolved.length}</Badge>}>
          {unresolved.length ? <ul className="divide-y divide-hairline">
            {unresolved.map((item: any, index: number) => <CheckLine key={index} state={item.level === 'hold' ? 'fail' : 'clarify'} title={item.message} />)}
          </ul> : <p className="text-[13px] text-muted">No open holds, clarifications or tender-evidence findings.</p>}
        </Section>

        {evaluation?.supplier_messages?.length > 0 && (
          <Section title="Supplier communication" description="Generated in the supplier's language and checked by the SIE guard. Simulated outbox: nothing is sent externally.">
            <ul className="space-y-2" data-testid="supplier-messages">
              {evaluation.supplier_messages.map((message: any, index: number) => (
                <li key={index} className="rounded-xl border border-hairline px-3.5 py-2.5 text-[13px]">
                  <p className="text-ink">{message.text}</p>
                  <p className="mt-1 text-xs text-muted">{human(message.language)} · guard {message.guard || '—'} · {message.status === 'dispatched'
                    ? 'placed in the simulated outbox' : 'blocked by the guard'}{message.created_at && ` · ${formatDate(message.created_at)}`}</p>
                </li>
              ))}
            </ul>
            {evaluation.document?.format === 'spreadsheet' && unresolved.length > 0 && <>
              <p className="mb-1 mt-3 text-xs font-semibold text-ink">Cells behind the open findings</p>
              <ExtractionEvidence details={details} only={key => FINDING_FIELDS(evaluation.flags || []).some(prefix => key.startsWith(prefix))} />
            </>}
          </Section>
        )}

        {evaluation?.legal?.items?.length > 0 && (
          <Section title="Compliance checks" actions={<span className="text-[13px] text-muted bt-num">{evaluation.legal.items.filter((i: any) => i.met).length}/{evaluation.legal.items.length} met</span>}>
            <ul className="divide-y divide-hairline">
              {evaluation.legal.items.map((item: any, index: number) => (
                <CheckLine key={index} state={item.met ? 'pass' : 'fail'} title={item.requirement}
                  detail={item.met ? 'Requirement met and verified' : 'Not met or requires attention'} aside={<CheckBadge state={item.met ? 'pass' : 'fail'} />} />
              ))}
            </ul>
          </Section>
        )}

        <Disclosure title="Score breakdown" summary={row?.score != null ? `Overall ${row.score}` : undefined}>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {([['Verification', row?.verification], ['Eligibility', row?.elegibility], ['Technical', row?.technical], ['Financial', row?.financial], ['Legal', row?.legal]] as const)
              .map(([label, value]) => <KeyValue key={label} label={label} value={value != null ? Math.round(value) : '—'} />)}
          </div>
          {row?.policyComponents && <>
            <p className="mb-1 mt-4 text-xs font-semibold text-ink">Policy score components</p>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {Object.entries(row.policyComponents).map(([key, value]) => <KeyValue key={key} label={human(key)} value={value} />)}
            </div>
          </>}
        </Disclosure>
        <Disclosure title="Evidence" summary={evidenceSummary(details)}>
          <ExtractionEvidence details={details} />
        </Disclosure>
        {props.approval}
      </div>
    </Guard>
  );
}
