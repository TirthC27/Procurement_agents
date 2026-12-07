import { useState, useEffect } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowRight, Clock, FileText, Inbox, Mail, Phone, User } from 'lucide-react';
import { DocumentViewerModal } from '../modals/DocumentViewerModal';
import apiService from '../../services/api';
import { formatPaise } from '../../services/http';
import { useAuth } from '../../contexts/AuthContext';
import { Badge, Button, Card, EmptyState, LoadingState, Notice, Page, PageHeader, StatusBadge } from '../ui';

interface VendorSubmission {
  id: string;
  vendorName: string;
  bidAmount: string;
  contactName: string;
  email: string;
  phone: string;
  documentsCount: number;
  currentStage: string;
  submissionDateTime: string;
  cardStatusLabel: 'In Evaluation' | 'Pending' | 'Completed' | 'Under Review' | 'Rejected';
  evalScore?: number;
  stageNumber?: number;
  /** Eligibility under the tender's current policy and budget (backend category). */
  category?: string;
  policyScore?: number | null;
  policyRank?: number | null;
  agentState?: string;
  agentReasons?: string[];
  pricingFinalized?: boolean;
  revision?: boolean;
}

interface KanbanStage {
  id: string;
  name: string;
  status: 'Completed' | 'In Progress' | 'Pending';
  order: number;
  description: string;
}

interface TenderDetail {
  tender_number: string;
  title: string;
  organization_name: string;
  bidding_closing_date: string;
  current_stage: string;
  submissionCount: number;
  status: 'Active' | 'Closed' | 'Draft';
  stages: KanbanStage[];
  submissions: VendorSubmission[];
}

/** Card labels keep their original wording; the shared badge vocabulary only supplies the tone. */
const cardStatus: Record<VendorSubmission['cardStatusLabel'], string> = {
  Completed: 'awarded', 'In Evaluation': 'completed', 'Under Review': 'clarification', Pending: 'pending', Rejected: 'failed',
};
const tenderStatus: Record<TenderDetail['status'], string> = { Active: 'live', Draft: 'draft', Closed: 'superseded' };

export const TenderDetailKanban = () => {
  const navigate = useNavigate();
  const { tenderId } = useParams();
  const [showDocumentModal, setShowDocumentModal] = useState(false);
  const [submissions, setSubmissions] = useState<VendorSubmission[]>([]);
  const [tenderData, setTenderData] = useState<TenderDetail | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const [moveError, setMoveError] = useState('');
  const { user } = useAuth();

  const mapKanban = (kanbanData: Record<string, any[]>) => {
    const mapped: VendorSubmission[] = [];
    Object.entries(kanbanData).forEach(([stageNum, rows]) => {
      const stage = parseInt(stageNum);
      let stageId = 'rfi';
      if (stage === 3) stageId = 'technical';
      if (stage === 4) stageId = 'financial';
      if (stage >= 5) stageId = 'review';
      (Array.isArray(rows) ? rows : []).forEach((sub: any) => mapped.push({
        id: sub.bid_id,
        vendorName: sub.bidder_name || 'Unknown Vendor',
        // The evaluated GST-inclusive quotation total. `bid_amount` is an intake placeholder (0), not a quotation amount;
        // an unevaluated submission shows an em dash rather than an invented ₹0.
        bidAmount: formatPaise(sub.quotation_total_paise ?? null),
        contactName: sub.bidder_contact || 'N/A',
        email: sub.bidder_email || 'N/A',
        phone: sub.bidder_phone || 'N/A',
        documentsCount: sub.attachments?.length || 0,
        currentStage: stageId,
        submissionDateTime: sub.submission_date ? new Date(sub.submission_date).toLocaleString() : 'N/A',
        cardStatusLabel: sub.award ? 'Completed' : sub.evaluation_state === 'completed' ? 'In Evaluation'
          : sub.evaluation_state === 'failed' ? 'Rejected' : 'Pending',
        evalScore: sub.eval_score ?? undefined,
        stageNumber: sub.current_stage ?? stage,
        category: sub.category,
        policyScore: sub.policy_score ?? null,
        policyRank: sub.policy_rank ?? null,
        agentState: sub.agent?.state,
        agentReasons: sub.agent?.reasons || [],
        pricingFinalized: sub.pricing_finalized,
        revision: !!sub.revision_of,
      }));
    });
    return mapped;
  };

  const [mode, setMode] = useState<'agent' | 'manual'>('manual');
  const [agentState, setAgentState] = useState<string | undefined>();
  const agentMode = mode === 'agent';

  const load = async () => {
    if (!tenderId) return;
    const [tender, board] = await Promise.all([
      apiService.getTenderById(tenderId), apiService.getTenderStageBoard(tenderId)]);
    setMode(board.procurement_mode === 'agent' ? 'agent' : 'manual');
    setAgentState(tender.award ? 'awarded' : board.agent?.state);
    const mappedSubmissions = mapKanban(board.columns);
    setSubmissions(mappedSubmissions);
    setTenderData({
      tender_number: tender.tender_id,
      title: tender.title,
      organization_name: tender.organization_name || 'Synthetic buyer organisation (demo)',
      bidding_closing_date: tender.end_date ? new Date(tender.end_date).toLocaleDateString() : 'N/A',
      current_stage: tender.award ? `Awarded to ${tender.award.supplier_name}` : 'Active',
      submissionCount: mappedSubmissions.length,
      status: tender.stage === 'live' ? 'Active' : tender.stage === 'draft' ? 'Draft' : 'Closed',
      stages: [
        { id: 'rfi', name: 'RFI', status: 'Pending', order: 1, description: 'Request for Information' },
        { id: 'technical', name: 'Technical', status: 'Pending', order: 2, description: 'Technical Evaluation' },
        { id: 'financial', name: 'Financial', status: 'Pending', order: 3, description: 'Financial Evaluation' },
        { id: 'review', name: 'Review / Legal', status: 'Pending', order: 4, description: 'Legal Review and award' },
      ],
      submissions: mappedSubmissions,
    });
  };

  useEffect(() => {
    setIsLoading(true);
    load().catch(error => setMoveError(error instanceof Error ? error.message : 'The tender could not be loaded.'))
      .finally(() => setIsLoading(false));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenderId]);

  // Agent Mode: cards follow the backend stages; re-read them periodically (read-only).
  useEffect(() => {
    if (!agentMode || agentState === 'awarded') return;
    const timer = window.setInterval(() => { void load().catch(() => undefined); }, 5000);
    return () => window.clearInterval(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentMode, agentState, tenderId]);

  const advance = async (submissionId: string) => {
    setMoveError('');
    try {
      await apiService.updateSubmissionStage(submissionId, user?.fullName || 'Demo reviewer');
      await load();
    } catch (error) {
      setMoveError(error instanceof Error ? error.message : 'The stage could not be updated.');
    }
  };

  if (isLoading) {
    return <Page wide><LoadingState label="Loading…" /></Page>;
  }

  if (!tenderData) {
    return (
      <Page wide>
        {moveError && <Notice tone="error" className="mb-4">{moveError}</Notice>}
        <Card strong><EmptyState icon={<Inbox className="h-5 w-5" />} title="Tender not found" /></Card>
      </Page>
    );
  }

  const getSubmissionsForStage = (stageId: string) => {
    return submissions.filter(sub => sub.currentStage === stageId);
  };

  const handleDragStart = (e: React.DragEvent, submissionId: string) => {
    if (agentMode) { e.preventDefault(); return; }
    e.dataTransfer.setData('submissionId', submissionId);
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
  };

  const handleDrop = (e: React.DragEvent, targetStageId: string) => {
    e.preventDefault();
    if (agentMode) return;
    const submissionId = e.dataTransfer.getData('submissionId');
    const order = ['rfi', 'technical', 'financial', 'review'];
    const current = submissions.find(sub => sub.id === submissionId);
    if (!current || order.indexOf(targetStageId) !== order.indexOf(current.currentStage) + 1) {
      setMoveError('Submissions move one evaluation stage at a time. Awards happen in the Award Decision workflow.');
      return;
    }
    void advance(submissionId);
  };

  const handleCardClick = () => {
    navigate(`/tender-manager/${tenderId}`);
  };

  const openRFPDocument = () => {
    setShowDocumentModal(true);
  };

  return (
    <Page wide>
      <PageHeader
        eyebrow="Submission stage board"
        title={tenderData.title}
        meta={<>
          <StatusBadge status={tenderStatus[tenderData.status]} label={tenderData.status} />
          <span>ID <span className="font-semibold text-ink">{tenderData.tender_number}</span></span>
          <span>{tenderData.organization_name}</span>
          <span>Closes <span className="font-semibold text-ink">{tenderData.bidding_closing_date}</span></span>
          <span><span className="font-semibold text-ink bt-num">{tenderData.submissionCount}</span> Submissions</span>
        </>}
        actions={<Button icon={<FileText className="h-4 w-4" />} onClick={openRFPDocument}>View RFP Document</Button>}
      />

      {moveError && <Notice tone="error" className="mb-4" onDismiss={() => setMoveError('')}>{moveError}</Notice>}
      {agentMode ? (
        <Notice tone="ai" className="mb-4" title={agentState === 'awaiting_final_approval' ? 'Agent Mode · Awaiting Final Human Approval' : 'Agent Mode'} data-testid="board-agent-mode">
          Cards follow the stages the BidTrust agent has recorded in the backend. Dragging and stage buttons are disabled;
          held quotations stay in place. The award needs a human reviewer in Tender Manager.
        </Notice>
      ) : (
        <p className="mb-4 text-[13px] text-muted">Drag a card to the next column or use Move to Next Stage. Submissions move one stage at a time; open a card to review it in Tender Manager.</p>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
        {tenderData.stages.map((stage) => {
          const stageSubmissions = getSubmissionsForStage(stage.id);
          return (
            <section
              key={stage.id}
              aria-label={`${stage.name} stage`}
              className="bt-panel flex min-w-0 flex-col overflow-hidden"
              onDragOver={handleDragOver}
              onDrop={(e) => handleDrop(e, stage.id)}
            >
              <header className="flex items-start justify-between gap-3 border-b border-hairline px-4 py-3">
                <div className="min-w-0">
                  <h2 className="bt-h3"><span className="mr-1.5 text-muted bt-num">{stage.order}.</span>{stage.name}</h2>
                  <p className="text-xs text-muted">{stage.description}</p>
                </div>
                <Badge tone="neutral" dot={false} className="bt-num" title={`${stageSubmissions.length} submission${stageSubmissions.length !== 1 ? 's' : ''}`}>
                  {stageSubmissions.length}
                </Badge>
              </header>

              <div className="max-h-[650px] min-h-[160px] flex-1 space-y-2.5 overflow-y-auto bg-subtle p-3">
                {stageSubmissions.length === 0 ? (
                  <p className="py-8 text-center text-xs font-medium text-muted">No submissions</p>
                ) : (
                  stageSubmissions.map((submission) => {
                    const stageNumber = submission.stageNumber ?? 0;
                    return (
                      <article
                        key={submission.id}
                        draggable={!agentMode}
                        onDragStart={(e) => handleDragStart(e, submission.id)}
                        onClick={handleCardClick}
                        data-category={submission.category}
                        className={`${agentMode ? 'cursor-pointer' : 'cursor-move'} rounded-xl border border-hairline bg-surface p-3 transition-colors hover:border-line ${submission.category === 'superseded' ? 'opacity-70' : ''}`}
                      >
                        <div className="flex flex-wrap items-start justify-between gap-x-2 gap-y-1">
                          <h3 className="min-w-[8rem] flex-1 text-[13px] font-bold leading-snug text-ink">{submission.vendorName}</h3>
                          <StatusBadge status={cardStatus[submission.cardStatusLabel]} label={submission.cardStatusLabel} />
                        </div>
                        <p className="mt-1 text-sm font-bold text-ink bt-num">{submission.bidAmount}</p>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5">
                          {submission.category && <StatusBadge status={submission.category} className="!px-2" />}
                          {submission.revision && <Badge tone="lilac" dot={false}>Negotiated</Badge>}
                          {submission.policyScore != null && <span className="text-xs text-muted">Policy <b className="text-ink bt-num">{submission.policyScore}</b> · rank {submission.policyRank}</span>}
                        </div>
                        {agentMode && submission.agentState === 'held' && submission.agentReasons?.length ? (
                          <p className="mt-1 text-[11px] text-butter-ink">Held: {submission.agentReasons.slice(0, 2).join(' · ')}</p>) : null}

                        <dl className="mt-2 space-y-1 text-xs text-muted">
                          <div className="flex min-w-0 items-center gap-1.5"><User className="h-3.5 w-3.5 flex-shrink-0" aria-hidden /><dt className="sr-only">Contact</dt><dd className="truncate text-ink">{submission.contactName}</dd></div>
                          <div className="flex min-w-0 items-center gap-1.5"><Mail className="h-3.5 w-3.5 flex-shrink-0" aria-hidden /><dt className="sr-only">Email</dt><dd className="truncate">{submission.email}</dd></div>
                          <div className="flex min-w-0 items-center gap-1.5"><Phone className="h-3.5 w-3.5 flex-shrink-0" aria-hidden /><dt className="sr-only">Phone</dt><dd className="truncate">{submission.phone}</dd></div>
                        </dl>

                        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-hairline pt-2 text-xs text-muted">
                          <span className="inline-flex items-center gap-1"><FileText className="h-3.5 w-3.5" aria-hidden />{submission.documentsCount} Files</span>
                          {submission.evalScore !== undefined && <span>Eval Score <span className="font-bold text-ink bt-num">{submission.evalScore}</span></span>}
                        </div>
                        <p className="mt-1 flex items-center gap-1 text-[11px] text-muted"><Clock className="h-3 w-3" aria-hidden />{submission.submissionDateTime}</p>

                        {agentMode ? (
                          <p className="mt-2.5 rounded-lg bg-subtle px-2 py-1.5 text-center text-xs font-semibold text-muted" data-testid="agent-card-status">
                            {stageNumber >= 6 ? 'Awarded by human approval' : stageNumber === 5 ? 'Awaiting final human approval'
                              : submission.agentState === 'held' ? 'Held by agent' : submission.agentState === 'provider_pending' ? 'Waiting for provider'
                              : submission.category === 'superseded' ? 'Superseded version' : 'Agent-controlled stage'}
                          </p>
                        ) : (
                        <Button
                          size="sm"
                          variant={stageNumber >= 5 ? 'secondary' : 'primary'}
                          className="mt-2.5 w-full justify-center"
                          onClick={(e) => {
                            e.stopPropagation();
                            void advance(submission.id);
                          }}
                          disabled={stageNumber >= 5}
                        >
                          {stageNumber >= 6 ? 'Awarded' : stageNumber === 5 ? 'Award via Award Decision' : 'Move to Next Stage'}
                          {stageNumber < 5 && <ArrowRight className="h-3.5 w-3.5" />}
                        </Button>
                        )}
                      </article>
                    );
                  })
                )}
              </div>
            </section>
          );
        })}
      </div>

      <DocumentViewerModal
        isOpen={showDocumentModal}
        tender={tenderData}
        onClose={() => setShowDocumentModal(false)}
      />
    </Page>
  );
};
