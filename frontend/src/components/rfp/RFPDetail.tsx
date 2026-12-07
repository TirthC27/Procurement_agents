import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Bot, CheckCircle2, ClipboardCheck, FileText, KanbanSquare, MessagesSquare, Scale, Award, UserCheck, Wrench, IndianRupee, Users, PanelRightClose, PanelRightOpen } from 'lucide-react';
import apiService from '../../services/api';
import { SubmissionEvidence, TenderDocument, evidenceRequest } from '../../services/tenderEvidence';
import { formatDate, formatPaise } from '../../services/http';
import { useAuth } from '../../contexts/AuthContext';
import SubmissionIntake from './SubmissionIntake';
import { Badge, Button, ButtonLink, Card, cx, EmptyState, formatDay, formatRupees, LoadingState, Modal, Notice, Page, Spinner, Step, Stepper, StatusBadge, Tabs } from '../ui';
import { human, LEADERBOARD_GROUPS, quotationUrl, VendorRow } from './detail/shared';
import { FinalReviewView, FinancialView, RfiView, TechnicalView, VendorValidationView } from './detail/EvaluationViews';
import AwardDecision from './detail/AwardDecision';
import { BudgetPanel } from './detail/BudgetPanel';
import { ActivityEvent, AgentActivity, AgentState, AgentStatus, ModeSwitch, ProcurementMode } from './detail/AgentPanel';
import { MultiAgentPanel } from './detail/MultiAgentPanel';
import { AttachmentPreview, isMessage, isSpreadsheet } from './detail/SpreadsheetEvidence';
import { tenderApi } from '../../services/tenderEvidence';

type ViewMode = 'vendor-validation' | 'compliance-checklist' | 'technical-agent' | 'pricing-agent' | 'legal-compliance' | 'award-decision';

// Tab labels are used verbatim by regression scripts (getByRole('button', { name, exact: true })).
const VIEWS: { id: ViewMode; label: string; icon: JSX.Element }[] = [
  { id: 'vendor-validation', label: 'Vendor Validation', icon: <UserCheck className="h-4 w-4" /> },
  { id: 'compliance-checklist', label: 'RFI Evaluation', icon: <ClipboardCheck className="h-4 w-4" /> },
  { id: 'technical-agent', label: 'Technical Evaluation', icon: <Wrench className="h-4 w-4" /> },
  { id: 'pricing-agent', label: 'Financial Evaluation', icon: <IndianRupee className="h-4 w-4" /> },
  { id: 'legal-compliance', label: 'Final review', icon: <Scale className="h-4 w-4" /> },
  { id: 'award-decision', label: 'Award Decision', icon: <Award className="h-4 w-4" /> },
];

function useWide(query = '(min-width: 1536px)') {
  const [wide, setWide] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setWide(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [query]);
  return wide;
}

const RFPDetail = () => {
  const navigate = useNavigate();
  const { id } = useParams();
  const [rfp, setRfp] = useState<any>(null);
  const [loadError, setLoadError] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!id) return;
    apiService.getTenderById(id)
      .then((t: any) => { setRfp(t); setLoadError(''); })
      .catch((err: Error) => { console.error('Failed to fetch tender:', err); setLoadError(err.message || 'The tender could not be loaded.'); });
  }, [id, refreshKey]);

  const [viewMode, setViewMode] = useState<ViewMode>('vendor-validation');
  const wide = useWide();
  const [docOpen, setDocOpen] = useState(() => window.matchMedia('(min-width: 1536px)').matches);
  const [vendors, setVendors] = useState<VendorRow[]>([]);
  const [isLoadingVendors, setIsLoadingVendors] = useState(true);
  const [submissionDetails, setSubmissionDetails] = useState<any>(null);
  const [isLoadingSubmission, setIsLoadingSubmission] = useState(false);
  const [selectedVendor, setSelectedVendor] = useState<string | null>(null);
  const [selectedAwardVendor, setSelectedAwardVendor] = useState<string | null>(null);
  const [indexedDocs, setIndexedDocs] = useState<TenderDocument[]>([]);
  const [awardEvidence, setAwardEvidence] = useState<SubmissionEvidence>();
  const [evidenceError, setEvidenceError] = useState('');
  const [evidenceBusy, setEvidenceBusy] = useState(false);
  const { user } = useAuth();
  const reviewerName = user?.fullName || 'Demo reviewer';
  const [actionError, setActionError] = useState('');
  const [actionBusy, setActionBusy] = useState(false);
  const [activity, setActivity] = useState<{ procurement_mode: ProcurementMode; agent?: AgentState; events: ActivityEvent[] } | null>(null);
  const [modeBusy, setModeBusy] = useState(false);
  const [modeError, setModeError] = useState('');

  // Persisted activity and agent state. The browser only reads; the backend agent performs every transition.
  useEffect(() => {
    if (!id) return;
    let stale = false;
    apiService.getTenderActivity(id).then((value: any) => { if (!stale) setActivity(value); }).catch(() => undefined);
    return () => { stale = true; };
  }, [id, refreshKey]);

  const mode: ProcurementMode = activity?.procurement_mode || rfp?.procurement_mode || 'manual';
  const agentMode = mode === 'agent';
  const lastEventAt = activity?.events?.[activity.events.length - 1]?.at;

  // In Agent Mode, re-read the persisted state every few seconds and refresh the workspace when a new event appears.
  useEffect(() => {
    if (!id || !agentMode || rfp?.award) return;
    const timer = window.setInterval(() => {
      apiService.getTenderActivity(id).then((value: any) => {
        const latest = value?.events?.[value.events.length - 1]?.at;
        if (latest !== lastEventAt || value?.agent?.state !== activity?.agent?.state) setRefreshKey(key => key + 1);
      }).catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [id, agentMode, rfp?.award, lastEventAt, activity?.agent?.state]);

  async function changeMode(next: ProcurementMode) {
    if (!id) return;
    setModeBusy(true);
    setModeError('');
    try {
      await apiService.setProcurementMode(id, next, reviewerName);
      setRefreshKey(key => key + 1);
    } catch (failure) {
      setModeError(failure instanceof Error ? failure.message : 'The mode could not be changed.');
    } finally {
      setModeBusy(false);
    }
  }

  useEffect(() => {
    if (id) void evidenceRequest<{ documents: TenderDocument[] }>(`/tenders/${encodeURIComponent(id)}/intelligence`)
      .then(value => setIndexedDocs(value.documents)).catch(() => undefined);
  }, [id]);

  useEffect(() => {
    setAwardEvidence(undefined);
    setEvidenceError('');
    if (!selectedAwardVendor || !indexedDocs.length) return;
    let stale = false;
    void evidenceRequest<{ evaluation: SubmissionEvidence | null }>(`/submissions/${encodeURIComponent(selectedAwardVendor)}/tender-evidence`)
      .then(value => { if (!stale) setAwardEvidence(value.evaluation || undefined); })
      .catch(error => { if (!stale) setEvidenceError(error.message); });
    return () => { stale = true; };
  }, [selectedAwardVendor, indexedDocs.length, refreshKey]);

  // Supplier leaderboard. The backend orders rows by category (eligible, provider pending, clarification, held,
  // failed, superseded) and ranks only each supplier's active, policy-eligible quotation.
  useEffect(() => {
    const fetchVendorSubmissions = async () => {
      if (!id) return;
      try {
        const submissions = await apiService.getTenderSubmissions(id);
        const mappedVendors: VendorRow[] = submissions.map((submission: any, index: number) => ({
          id: submission.submission_id || submission.bid_id || `vendor-${index + 1}`,
          name: submission.vendor_name || `Vendor ${index + 1}`,
          rank: submission.policy_rank ?? null,
          active: submission.active,
          category: submission.category || 'pending',
          version: submission.version,
          versions: submission.versions,
          supersededBy: submission.superseded_by,
          revisionOf: submission.revision_of,
          source: submission.source,
          negotiation: submission.negotiation,
          quoteReference: submission.quote_reference,
          providerFailures: submission.provider_failures || [],
          tenderEvidenceStatus: submission.tender_evidence_status,
          score: submission.total_score ?? null,
          evaluationState: submission.evaluation_state,
          evaluationRunId: submission.evaluation_run_id,
          quoteTotal: submission.quotation_total_paise,
          policyRank: submission.policy_rank,
          policyScore: submission.policy_score,
          policyComponents: submission.policy_components,
          evaluationStatus: submission.evaluation_status,
          evaluationError: submission.evaluation_error,
          pricingFinalized: submission.pricing_finalized,
          budgetBlock: submission.budget_block ?? null,
          currentStage: submission.current_stage,
          agent: submission.agent ?? null,
          awarded: submission.awarded,
          supplierId: submission.supplier_id,
          verification: submission.individual_scores?.verification_score ?? null,
          elegibility: submission.individual_scores?.elegibility_score ?? null,
          technical: submission.individual_scores?.technical_score ?? null,
          financial: submission.individual_scores?.financial_score ?? null,
          legal: submission.individual_scores?.legal_score ?? null,
        }));
        setVendors(mappedVendors);
        // Auto-select the top-ranked eligible quotation (or the first row) if available.
        if (mappedVendors.length > 0) {
          const competing = mappedVendors.filter(row => row.active);
          const leader = mappedVendors.find(row => row.category === 'eligible') || competing[0] || mappedVendors[0];
          setSelectedVendor(current => current && mappedVendors.some(row => row.id === current) ? current : leader.id);
          setSelectedAwardVendor(current => current && competing.some(row => row.id === current) ? current : leader.id);
        }
      } catch (error) {
        console.error('Failed to fetch vendor submissions:', error);
        setVendors([]);
      } finally {
        setIsLoadingVendors(false);
      }
    };
    fetchVendorSubmissions();
  }, [id, refreshKey]);

  useEffect(() => {
    const fetchSubmissionDetails = async () => {
      if (!selectedVendor) return;
      setIsLoadingSubmission(true);
      try {
        setSubmissionDetails(await apiService.getSubmissionById(selectedVendor));
      } catch (error) {
        console.error('Failed to fetch submission details:', error);
        setSubmissionDetails(null);
      } finally {
        setIsLoadingSubmission(false);
      }
    };
    fetchSubmissionDetails();
  }, [selectedVendor, refreshKey]);

  // Stage approvals are recorded by the backend stage workflow with the reviewer's name.
  const stageRecord = (stageNumber: number) =>
    (submissionDetails?.stage_history || []).filter((entry: any) => entry.from <= stageNumber && entry.to > stageNumber).slice(-1)[0];
  const isStageApproved = (stageNumber: number) =>
    typeof submissionDetails?.current_stage === 'number' && submissionDetails.current_stage > stageNumber;
  const isAIProcessing = () => ['queued', 'running'].includes(submissionDetails?.evaluation_state);
  const evaluationRunning = vendors.some(vendor => ['queued', 'running'].includes(vendor.evaluationState || ''));

  // Poll while an SIE evaluation is running so scores appear when it completes.
  useEffect(() => {
    if (!evaluationRunning && !isAIProcessing()) return;
    const timer = window.setTimeout(() => setRefreshKey(key => key + 1), 3000);
    return () => window.clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evaluationRunning, submissionDetails?.evaluation_state, refreshKey]);

  async function runAction(action: () => Promise<unknown>) {
    setActionBusy(true);
    setActionError('');
    try {
      await action();
      setRefreshKey(key => key + 1);
    } catch (failure) {
      setActionError(failure instanceof Error ? failure.message : 'The action failed.');
    } finally {
      setActionBusy(false);
    }
  }
  const advanceStage = () => selectedVendor && runAction(() => apiService.updateSubmissionStage(selectedVendor, reviewerName));
  const evaluateSelected = (bidId: string | null) => bidId && runAction(() => apiService.evaluateSubmission(bidId));

  // Agent Mode: no intermediate approval controls. Shows what the backend agent recorded for this stage.
  const agentStage = (stageNumber: number) => {
    const record = stageRecord(stageNumber);
    const row = vendors.find(vendor => vendor.id === selectedVendor);
    const held = row?.agent && ['held', 'provider_pending'].includes(row.agent.state) ? row.agent : null;
    const atFinal = stageNumber >= 5 && submissionDetails?.current_stage === 5;
    return (
      <div className="flex flex-col gap-3 rounded-card border-[1.5px] border-line bg-surface p-4 sm:flex-row sm:items-center sm:justify-between" data-testid="agent-stage">
        <div className="flex min-w-0 items-start gap-2.5">
          <Bot className="mt-0.5 h-5 w-5 flex-shrink-0 text-lilac-ink" />
          <div className="min-w-0">
            {isStageApproved(stageNumber) && record ? <>
              <p className="text-sm font-semibold text-ink">Completed by {record.by}</p>
              <p className="text-xs text-muted">{record.actor_type === 'agent' ? 'Autonomous action' : 'Human action'} · {formatDate(record.at)}</p>
            </> : atFinal ? <>
              <p className="text-sm font-semibold text-ink">Awaiting Final Human Approval</p>
              <p className="text-xs text-muted">The agent completed final review. Only a human reviewer can award the tender.</p>
            </> : held ? <>
              <p className="text-sm font-semibold text-ink">Held by the agent{held.stage ? ` at ${human(held.stage)}` : ''}</p>
              <p className="text-xs text-butter-ink">{(held.reasons || []).slice(0, 3).join(' · ') || 'Not eligible for autonomous progression.'}</p>
            </> : <>
              <p className="text-sm font-semibold text-ink">Agent Mode</p>
              <p className="text-xs text-muted">{submissionDetails?.evaluation_state !== 'completed' ? 'The agent continues when the evaluation completes.'
                : 'The BidTrust agent advances this stage when every policy check passes. Switch to Manual Mode to approve stages by hand.'}</p>
            </>}
          </div>
        </div>
        {atFinal && <Button variant="dark" icon={<Award className="h-4 w-4" />} onClick={() => setViewMode('award-decision')}>Go to final approval</Button>}
      </div>
    );
  };

  const stageApproval = (stageNumber: number, labelText: string) => {
    if (agentMode) return agentStage(stageNumber);
    const record = stageRecord(stageNumber);
    return (
      <div className="flex flex-col gap-3 rounded-card border-[1.5px] border-line bg-surface p-4 sm:flex-row sm:items-center sm:justify-between">
        {isStageApproved(stageNumber) ? (
          <div className="flex items-center gap-2.5">
            <CheckCircle2 className="h-5 w-5 text-[#3E9B4B]" />
            <div>
              <p className="text-sm font-semibold text-ink">Approved</p>
              <p className="text-xs text-muted">{record ? `Advanced by ${record.by} · ${formatDate(record.at)}` : 'Stage completed before reviewer names were recorded'}</p>
            </div>
          </div>
        ) : <>
          <div className="min-w-0">
            <p className="text-sm font-semibold text-ink">{stageNumber >= 5 ? 'Ready for the award decision?' : 'Reviewer approval'}</p>
            <p className="text-xs text-muted">{submissionDetails?.evaluation_state !== 'completed' ? 'Complete the supplier evaluation first.'
              : stageNumber >= 4 && submissionDetails?.budget_block ? submissionDetails.budget_block.message
              : stageNumber >= 5 ? 'Opens the supplier comparison. It does not award the tender.' : `Recorded as ${reviewerName}.`}</p>
            {actionError && <p role="alert" className="mt-1 text-xs font-medium text-danger">{actionError}</p>}
          </div>
          <Button variant="primary" loading={actionBusy && stageNumber < 5} icon={<CheckCircle2 className="h-4 w-4" />}
            disabled={!submissionDetails || actionBusy || submissionDetails?.evaluation_state !== 'completed'
              || (stageNumber >= 4 && !!submissionDetails?.budget_block)}
            onClick={() => stageNumber >= 5 ? setViewMode('award-decision') : void advanceStage()}
            title={submissionDetails?.evaluation_state !== 'completed' ? 'Complete the supplier evaluation first'
              : stageNumber >= 4 && submissionDetails?.budget_block ? submissionDetails.budget_block.message : undefined}>
            {labelText}
          </Button>
        </>}
      </div>
    );
  };

  if (loadError && !rfp) {
    return <Page><Card><EmptyState title="Tender could not be loaded" description={loadError}
      action={<ButtonLink to="/tender-manager" variant="secondary" size="sm">Back to tenders</ButtonLink>} /></Card></Page>;
  }
  if (!rfp) return <Page><LoadingState label="Loading tender details…" /></Page>;

  const selectedRow = vendors.find(vendor => vendor.id === selectedVendor);
  const activeCount = vendors.filter(vendor => vendor.active).length;
  const detailsCurrent = submissionDetails?.bid_id === selectedVendor ? submissionDetails : null;
  const stage = typeof detailsCurrent?.current_stage === 'number' ? detailsCurrent.current_stage : null;
  const stepState = (done: boolean, current: boolean): Step['state'] => done ? 'done' : current ? 'current' : 'upcoming';
  const steps: Step[] = [
    { id: 'rfi', label: 'RFI', state: stepState(stage != null && stage > 2, stage == null || stage <= 2) },
    { id: 'technical', label: 'Technical', state: stepState(stage != null && stage > 3, stage === 3) },
    { id: 'financial', label: 'Financial', state: stepState(stage != null && stage > 4, stage === 4) },
    { id: 'final', label: 'Final Review', state: stepState(!!rfp.award || (stage != null && stage > 5), stage === 5) },
    { id: 'award', label: 'Award', state: stepState(!!rfp.award, false) },
  ];
  const tenderStatus = rfp.award || rfp.stage === 'awarded' ? 'awarded' : rfp.stage === 'live' ? 'live' : 'draft';
  const pdfUrl = quotationUrl(detailsCurrent);
  const viewProps = { details: detailsCurrent, row: selectedRow, loading: isLoadingSubmission && !detailsCurrent, processing: isAIProcessing() };

  const lastFile = detailsCurrent?.attachments?.[detailsCurrent.attachments.length - 1];
  const documentPanel = (
    <div className="flex h-full flex-col">
      {lastFile && (isSpreadsheet(lastFile.file_name) || isMessage(lastFile)) ? <AttachmentPreview details={detailsCurrent} apiRoot={tenderApi} />
        : pdfUrl ? <iframe src={pdfUrl} className="h-full min-h-[480px] w-full flex-1 rounded-b-card" title="Supplier quotation" />
        : <EmptyState icon={<FileText className="h-5 w-5" />} title="No document available" description="This submission has no quotation file." />}
    </div>
  );

  return (
    <Page wide className="!pt-5">
      {/* Top section */}
      <Card strong className="mb-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-[24px] font-[750] leading-tight tracking-[-0.01em] text-ink md:text-[26px]">{rfp.title || 'Tender details'}</h1>
              <StatusBadge status={tenderStatus} />
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-[13px] text-muted">
              <span><span className="font-semibold text-ink">{rfp.tender_id}</span></span>
              <span>Estimated value <span className="font-semibold text-ink bt-num">{formatRupees(rfp.amount)}</span></span>
              <span>Closes <span className="font-semibold text-ink bt-num">{formatDay(rfp.end_date)}</span></span>
              <span className="inline-flex items-center gap-1"><Users className="h-3.5 w-3.5" /><span className="font-semibold text-ink bt-num">{isLoadingVendors ? '—' : activeCount}</span> active quotation{activeCount === 1 ? '' : 's'}</span>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <ModeSwitch mode={mode} busy={modeBusy} disabled={!!rfp.award || !activity} onChange={next => void changeMode(next)} />
            <ButtonLink to={`/dashboard/tender/${encodeURIComponent(id || '')}`} variant="ghost" size="sm" icon={<KanbanSquare className="h-4 w-4" />}>Stage board</ButtonLink>
            <Button variant="secondary" size="sm" icon={<MessagesSquare className="h-4 w-4" />}
              onClick={() => navigate(`/consult-os/${encodeURIComponent(id || '')}`, { state: { tenderName: rfp?.title } })}>View Tender</Button>
          </div>
        </div>
        {modeError && <Notice tone="error" className="mt-3" onDismiss={() => setModeError('')}>{modeError}</Notice>}
        <AgentStatus mode={mode} agent={activity?.agent} awarded={!!rfp.award} onOpenAward={() => setViewMode('award-decision')} />
        <BudgetPanel tenderId={rfp.tender_id} budget={rfp.procurement?.budget} awarded={!!rfp.award}
          actor={user?.fullName || 'Demo reviewer'} onChange={() => setRefreshKey(key => key + 1)} />
        <AgentActivity events={activity?.events || []} mode={mode} />
        <MultiAgentPanel block={detailsCurrent?.evaluation?.agents} supplier={selectedRow?.name}
          evaluationState={detailsCurrent?.evaluation_state} runId={detailsCurrent?.evaluation_run_id} />
        {rfp.award && <p className="mt-3 rounded-xl bg-mint px-3.5 py-2 text-[13px] text-[#1F4D25]">
          Awarded to <b>{rfp.award.supplier_name}</b> · <span className="bt-num">{formatPaise(rfp.award.amount_paise)}</span> · {rfp.award.award_id} · simulated PO {rfp.award.receipt_id}
        </p>}
        <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-hairline pt-4">
          <span className="text-xs font-medium text-muted">Progress{selectedRow ? ` · ${selectedRow.name}` : ''}</span>
          <Stepper steps={steps} />
        </div>
      </Card>

      <Tabs ariaLabel="Evaluation stage" className="mb-4" value={viewMode} onChange={value => setViewMode(value as ViewMode)}
        items={VIEWS.map(view => ({ id: view.id, label: view.label, icon: view.icon }))} />

      {viewMode === 'award-decision' ? (
        <AwardDecision rfp={rfp} vendors={vendors} loading={isLoadingVendors} selected={selectedAwardVendor} onSelect={setSelectedAwardVendor} agentMode={agentMode}
          indexedDocs={indexedDocs} evidence={awardEvidence} evidenceError={evidenceError} evidenceBusy={evidenceBusy} actionBusy={actionBusy}
          onReevaluate={async () => {
            setEvidenceBusy(true);
            setEvidenceError('');
            try {
              await apiService.evaluateSubmission(selectedAwardVendor || '');
              setRefreshKey(key => key + 1);
            } catch (error) {
              setEvidenceError((error as Error).message);
            } finally {
              setEvidenceBusy(false);
            }
          }}
          onNegotiate={() => navigate(`/procure-os?tender=${encodeURIComponent(id || '')}`)}
          onBack={() => setViewMode('vendor-validation')}
          onOpenApproval={runId => navigate(`/hackathon-demo?run=${encodeURIComponent(runId)}`)}
          onDecisionPacket={() => navigate('/hackathon-demo')} />
      ) : (
        <div className={cx('grid grid-cols-1 gap-4 lg:grid-cols-[300px_minmax(0,1fr)]', docOpen && wide && '2xl:grid-cols-[300px_minmax(0,1fr)_520px]')}>
          {/* Left panel: supplier submissions */}
          <Card as="aside" className="h-fit overflow-hidden lg:sticky lg:top-[72px]">
            <div className="flex items-center justify-between gap-2 border-b border-hairline px-4 py-3">
              <div>
                <h2 className="bt-h3">Supplier submissions</h2>
                <p className="text-xs text-muted">{vendors.length} version{vendors.length === 1 ? '' : 's'} · ranked by policy</p>
              </div>
              {evaluationRunning && <Spinner className="h-4 w-4" />}
            </div>
            <div className="max-h-[calc(100vh-260px)] overflow-y-auto px-2 py-2">
              {isLoadingVendors ? <LoadingState label="Loading suppliers…" className="py-8" />
                : vendors.length === 0 ? <EmptyState className="py-8" title="No submissions yet" description="Supplier submissions appear here once received." />
                : vendors.map((vendor, position) => {
                  const heading = position === 0 || vendors[position - 1].category !== vendor.category ? LEADERBOARD_GROUPS[vendor.category] || vendor.category : null;
                  const ranked = vendor.category === 'eligible' && vendor.rank != null;
                  const selected = selectedVendor === vendor.id;
                  return (
                    <div key={vendor.id} data-category={vendor.category}>
                      {heading && <p className="px-2 pb-1 pt-3 text-xs font-semibold text-muted first:pt-1" data-testid="leaderboard-group">{heading}</p>}
                      <button type="button" onClick={() => setSelectedVendor(vendor.id)} aria-pressed={selected}
                        className={cx('flex w-full items-start gap-3 rounded-xl border-[1.5px] px-2.5 py-2.5 text-left transition-colors',
                          selected ? 'border-line bg-canvas' : 'border-transparent hover:bg-canvas', vendor.category === 'superseded' && 'opacity-70')}>
                        <span className={cx('mt-0.5 flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full text-xs font-bold bt-num',
                          ranked ? (vendor.rank === 1 ? 'border-[1.5px] border-line bg-accent text-ink' : 'border-[1.5px] border-line bg-surface text-ink') : 'bg-subtle text-muted')}
                          title={ranked ? `Policy rank ${vendor.rank}` : 'Not ranked'}>
                          {ranked ? vendor.rank : '–'}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-1.5">
                            <h3 className="truncate text-sm font-semibold text-ink">{vendor.name}</h3>
                            {vendor.awarded && <Badge tone="accent" dot={false} className="!px-1.5">Awarded</Badge>}
                          </span>
                          <span className="mt-0.5 flex items-center justify-between gap-2">
                            <span className="text-[13px] font-semibold text-ink bt-num">{formatPaise(vendor.quoteTotal)}</span>
                            {ranked ? <span className="text-xs text-muted">Policy <b className="text-ink bt-num">{vendor.policyScore}</b></span>
                              : <StatusBadge status={vendor.category === 'pending' ? (vendor.evaluationState || 'pending') : vendor.category}
                                label={vendor.category === 'pending' && !vendor.evaluationState ? 'Not evaluated' : undefined} className="!px-2" />}
                          </span>
                          <span className="mt-0.5 block truncate text-[11px] text-muted" data-testid="leaderboard-version">
                            {vendor.quoteReference || vendor.id}{(vendor.versions || 0) > 1 && ` · v${vendor.version}/${vendor.versions}`}
                            {vendor.source === 'negotiation' && ' · negotiated revision'}
                            {vendor.category === 'superseded' && vendor.supersededBy && ` · superseded by ${vendor.supersededBy.slice(0, 12)}`}
                          </span>
                        </span>
                      </button>
                    </div>
                  );
                })}
            </div>
            {id && !rfp?.award && <div className="border-t border-hairline p-3">
              <SubmissionIntake tenderId={id} awarded={!!rfp?.award} onCreated={bidId => {
                setSelectedVendor(bidId);
                setRefreshKey(key => key + 1);
              }} />
            </div>}
          </Card>

          {/* Right panel: selected supplier evaluation */}
          <Card strong as="section" className="min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline px-5 py-3.5">
              <div className="min-w-0">
                <p className="text-xs font-medium text-muted">{VIEWS.find(view => view.id === viewMode)?.label}</p>
                <h2 className="truncate text-[17px] font-bold text-ink">{selectedRow?.name || 'No supplier selected'}</h2>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {/* The tender's current mandatory budget overrides a stored "eligible" status. */}
                {detailsCurrent?.evaluation?.status && <StatusBadge status={detailsCurrent.budget_block
                  ? (detailsCurrent.budget_block.level === 'hold' ? 'held' : 'needs_clarification') : detailsCurrent.evaluation.status} />}
                {selectedRow && !selectedRow.active && <Badge tone="outline">{selectedRow.category === 'superseded' ? 'Superseded version' : human(selectedRow.category)}</Badge>}
                <Button size="sm" variant="ghost" icon={docOpen ? <PanelRightClose className="h-4 w-4" /> : <PanelRightOpen className="h-4 w-4" />}
                  onClick={() => setDocOpen(!docOpen)} disabled={!selectedVendor}>{docOpen ? 'Hide quotation' : isSpreadsheet(detailsCurrent?.attachments?.[detailsCurrent.attachments.length - 1]?.file_name) ? 'Quotation spreadsheet' : isMessage(detailsCurrent?.attachments?.[detailsCurrent.attachments.length - 1]) ? 'Supplier message' : 'Quotation PDF'}</Button>
              </div>
            </div>
            <div className="p-5">
              {viewMode === 'vendor-validation' && <VendorValidationView {...viewProps} actionBusy={actionBusy} actionError={actionError} onEvaluate={() => void evaluateSelected(selectedVendor)} />}
              {viewMode === 'compliance-checklist' && <RfiView {...viewProps} approval={stageApproval(2, 'Approve RFI')} />}
              {viewMode === 'technical-agent' && <TechnicalView {...viewProps} approval={stageApproval(3, 'Approve Technical Evaluation')} />}
              {viewMode === 'pricing-agent' && <FinancialView {...viewProps} tenderAmount={rfp.amount} actionBusy={actionBusy} agentMode={agentMode}
                onFinalize={() => selectedVendor && void runAction(() => apiService.finalizePricing(selectedVendor, reviewerName))}
                approval={stageApproval(4, 'Approve Financial Proposal')} />}
              {viewMode === 'legal-compliance' && <FinalReviewView {...viewProps} approval={stageApproval(5, 'Proceed to Award Decision')} />}
            </div>
          </Card>

          {docOpen && wide && (
            <Card as="aside" className="sticky top-[72px] flex h-[calc(100vh-96px)] flex-col overflow-hidden">
              <div className="flex items-center justify-between gap-2 border-b border-hairline px-4 py-3">
                <div className="min-w-0">
                  <h2 className="bt-h3">Quotation document</h2>
                  <p className="truncate text-xs text-muted">{detailsCurrent?.attachments?.[detailsCurrent.attachments.length - 1]?.file_name || '—'}</p>
                </div>
                <Button size="sm" variant="ghost" onClick={() => setDocOpen(false)}>Hide</Button>
              </div>
              {documentPanel}
            </Card>
          )}
        </div>
      )}

      <Modal open={docOpen && !wide && viewMode !== 'award-decision'} onClose={() => setDocOpen(false)} side width="max-w-3xl"
        title="Quotation document" description={detailsCurrent?.attachments?.[detailsCurrent.attachments.length - 1]?.file_name}>
        <div className="-mx-6 -my-5 h-[calc(100vh-90px)]">{documentPanel}</div>
      </Modal>
      {actionError && viewMode === 'award-decision' && <Notice tone="error" className="mt-4">{actionError}</Notice>}
    </Page>
  );
};

export default RFPDetail;
