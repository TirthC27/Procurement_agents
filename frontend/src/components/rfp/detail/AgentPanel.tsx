import { ReactNode } from 'react';
import { Activity, Award, Bot, Hand, UserRound } from 'lucide-react';
import { formatPaise } from '../../../services/http';
import { Badge, Button, Disclosure, Notice, Segmented, TableFrame, Tone } from '../../ui';

export type ProcurementMode = 'agent' | 'manual';

/** Persisted event time to the second (several agent actions can share a minute). */
const stamp = (value: string) => new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'medium' });

export interface AgentState {
  state?: string;
  reason?: string | null;
  recommendation?: any;
  ranking?: any[];
  updated_at?: string;
}

export interface ActivityEvent {
  type: string;
  summary: string;
  actor_type: 'agent' | 'human' | 'system' | 'supplier';
  actor: string;
  at: string;
  result?: string | null;
  reasons?: string[];
  evidence?: Record<string, any>;
  bid_id?: string | null;
  supplier_name?: string | null;
}

const EVENT_LABEL: Record<string, string> = {
  submission_received: 'Supplier submission received',
  quotation_received: 'Quotation file received',
  revision_received: 'Negotiated revision received',
  evaluation_completed: 'Evaluation completed',
  evaluation_failed: 'Evaluation failed',
  validation_completed: 'Validation completed',
  rfi_completed: 'RFI completed',
  technical_completed: 'Technical evaluation completed',
  financial_completed: 'Financial evaluation completed',
  pricing_finalized: 'Pricing finalized',
  final_review_completed: 'Final review completed',
  recommendation_updated: 'Recommendation updated',
  awaiting_final_approval: 'Awaiting final human approval',
  quotation_held: 'Quotation held',
  provider_pending: 'Waiting for model provider',
  budget_paused: 'Paused: mandatory budget needs confirmation',
  budget_updated: 'Mandatory budget updated',
  reevaluation_requested: 'Re-evaluation requested',
  preparation_invalidated: 'Stale preparation invalidated',
  evaluation_rechecked: 'Changed quotation re-checked',
  stage_approved: 'Stage approved',
  mode_changed: 'Procurement mode changed',
  final_award_approved: 'Final award approved',
  recommendation_rejected: 'Recommendation rejected',
  agent_paused: 'Agent paused',
  agent_error: 'Agent error',
  agent_result: 'Specialized agent result',
  agents_completed: 'Multi-agent evaluation completed',
};

const ACTOR: Record<ActivityEvent['actor_type'], { label: string; tone: Tone; icon: ReactNode }> = {
  agent: { label: 'Agent', tone: 'lilac', icon: <Bot className="h-3.5 w-3.5" /> },
  human: { label: 'Human', tone: 'accent', icon: <UserRound className="h-3.5 w-3.5" /> },
  system: { label: 'Engine', tone: 'neutral', icon: <Activity className="h-3.5 w-3.5" /> },
  supplier: { label: 'Supplier', tone: 'outline', icon: <Hand className="h-3.5 w-3.5" /> },
};

const RESULT_TONE: Record<string, Tone> = {
  passed: 'green', eligible: 'green', ranked: 'green', approved: 'green', awaiting_human: 'yellow', held: 'red', failed: 'red',
  invalidated: 'yellow', paused: 'yellow', needs_clarification: 'yellow', provider_pending: 'neutral', rejected: 'red',
};

export function ModeSwitch({ mode, disabled, busy, onChange }: {
  mode: ProcurementMode; disabled?: boolean; busy?: boolean; onChange: (mode: ProcurementMode) => void;
}) {
  return (
    <Segmented ariaLabel="Procurement mode" value={mode} onChange={value => !busy && value !== mode && onChange(value as ProcurementMode)}
      items={[
        { id: 'agent', label: 'Agent Mode', icon: <Bot className="h-4 w-4" />, disabled: disabled || busy },
        { id: 'manual', label: 'Manual Mode', icon: <UserRound className="h-4 w-4" />, disabled: disabled || busy },
      ]} />
  );
}

/** Banner for the agent's persisted tender-level state. Display only; the backend drives every transition. */
export function AgentStatus({ mode, agent, awarded, onOpenAward }: {
  mode: ProcurementMode; agent?: AgentState; awarded: boolean; onOpenAward: () => void;
}) {
  if (awarded) return null;
  if (mode === 'manual') {
    return <Notice tone="info" className="mt-3" data-testid="agent-status">
      <b>Manual Mode.</b> Reviewers approve each stage, finalize pricing and open the award approval.
    </Notice>;
  }
  const rec = agent?.recommendation;
  const state = agent?.state;
  if (state === 'awaiting_final_approval' && rec) {
    return (
      <Notice tone="warning" className="mt-3" data-testid="agent-status" title="Awaiting Final Human Approval"
        action={<Button size="sm" variant="dark" icon={<Award className="h-4 w-4" />} onClick={onOpenAward}>Review final approval</Button>}>
        The agent completed every eligible stage. Recommended: <b>{rec.supplier_name}</b> ({rec.reference}) ·{' '}
        <span className="bt-num">{formatPaise(rec.total_paise)}</span> incl. GST · policy score <b className="bt-num">{rec.policy_score}</b>.
        No award, purchase order or payment exists until a human reviewer approves it.
      </Notice>
    );
  }
  const text: Record<string, [string, string]> = {
    paused_budget: ['Agent paused: mandatory budget needs confirmation', agent?.reason || 'Confirm the mandatory budget ceiling to resume.'],
    evaluating: ['Agent working: waiting for evaluations', agent?.reason || 'Quotations are still being evaluated.'],
    preparing: ['Agent working', agent?.reason || 'The agent is preparing the recommendation.'],
    no_eligible_quotation: ['No eligible quotation', agent?.reason || 'No active quotation passes every stage gate.'],
  };
  const [title, body] = text[state || ''] || ['Agent Mode', 'The BidTrust agent advances eligible quotations automatically and stops before the award.'];
  return <Notice tone={state === 'paused_budget' || state === 'no_eligible_quotation' ? 'warning' : 'ai'} className="mt-3"
    data-testid="agent-status" title={title}>{body}</Notice>;
}

function EvidenceFacts({ event }: { event: ActivityEvent }) {
  const evidence = event.evidence || {};
  const facts: ReactNode[] = [];
  const move = evidence.stage_move;
  if (move) facts.push(<span key="move">Stage {move.from} → {move.to}</span>);
  if (evidence.total_paise != null) facts.push(<span key="total" className="bt-num">Total {formatPaise(evidence.total_paise)}
    {evidence.gst_paise != null && <> (GST {formatPaise(evidence.gst_paise)})</>}</span>);
  else if (evidence.gross_paise != null) facts.push(<span key="gross" className="bt-num">Gross {formatPaise(evidence.gross_paise)}
    {evidence.net_paise != null && <> · net {formatPaise(evidence.net_paise)} · GST {formatPaise(evidence.gst_paise)}</>}</span>);
  if (evidence.budget_ceiling) facts.push(<span key="ceiling" className="bt-num">Ceiling ₹{Number(evidence.budget_ceiling.amount_inr).toLocaleString('en-IN')}
    {evidence.budget_ceiling.includes_gst ? ' incl.' : ' excl.'} GST</span>);
  if (evidence.score != null && event.type === 'evaluation_completed') facts.push(<span key="score">Evaluation score {evidence.score}</span>);
  if (evidence.pricing_id) facts.push(<span key="pricing">{evidence.pricing_id} · commits funds: {String(evidence.commits_funds)}</span>);
  if (evidence.receipt_id) facts.push(<span key="po">Simulated PO {evidence.receipt_id}</span>);
  if (evidence.quote_reference || evidence.reference) facts.push(<span key="ref">Quotation {evidence.quote_reference || evidence.reference}</span>);
  if (event.type === 'agent_result' && evidence.duration_ms != null) facts.push(<span key="agent" className="bt-num">
    {new Date(evidence.started_at).toLocaleTimeString('en-IN', { hour12: false })} → {new Date(evidence.finished_at).toLocaleTimeString('en-IN', { hour12: false })} · {Math.round(evidence.duration_ms)} ms · {evidence.reused ? 'reused result' : 'fresh run'}</span>);
  if (event.type === 'agents_completed' && evidence.execution) facts.push(<span key="exec" className="bt-num">
    Wall {Math.round(evidence.execution.wall_ms)} ms · agent time {Math.round(evidence.execution.sum_agent_ms)} ms · overlap {Math.round(evidence.execution.overlap_ms)} ms</span>);
  const checks = evidence.checks || evidence.requirements || evidence.checklist;
  return (
    <>
      {facts.length > 0 && <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted">{facts}</p>}
      {Array.isArray(checks) && checks.length > 0 && (
        <ul className="mt-1.5 grid gap-0.5 text-xs">
          {checks.map((row: any, index: number) => {
            const ok = row.passed ?? row.met;
            return <li key={index} className={ok ? 'text-[#245A2B]' : 'text-danger'}>{ok ? '✓' : '✗'} {row.check || row.requirement}</li>;
          })}
        </ul>
      )}
      {Array.isArray(evidence.ranking) && evidence.ranking.length > 0 && (
        <TableFrame className="mt-2">
          <table className="bt-table text-xs">
            <thead><tr><th>Rank</th><th>Supplier</th><th>Quotation</th><th className="!text-right">Total</th><th className="!text-right">Policy score</th></tr></thead>
            <tbody>{evidence.ranking.map((row: any) => (
              <tr key={row.submission_id}><td className="bt-num">{row.rank}</td><td>{row.supplier_name}</td><td>{row.reference}{row.revision && ' (negotiated)'}</td>
                <td className="text-right bt-num">{formatPaise(row.total_paise)}</td><td className="text-right font-semibold bt-num">{row.policy_score}</td></tr>
            ))}</tbody>
          </table>
        </TableFrame>
      )}
      {Array.isArray(evidence.gates) && (
        <p className="mt-1 text-xs text-muted">Stage gates: {evidence.gates.map((gate: any) => `${gate.label} ${gate.passed ? 'passed' : 'failed'}`).join(' · ')}</p>
      )}
    </>
  );
}

/** Expandable timeline of persisted procurement events. Nothing here is generated in the browser. */
export function AgentActivity({ events, mode, defaultOpen }: { events: ActivityEvent[]; mode: ProcurementMode; defaultOpen?: boolean }) {
  const agentCount = events.filter(event => event.actor_type === 'agent').length;
  const humanCount = events.filter(event => event.actor_type === 'human').length;
  return (
    <Disclosure className="mt-3" title="Agent Activity" icon={<Activity className="h-4 w-4" />} defaultOpen={defaultOpen}
      summary={<span data-testid="agent-activity-summary">{events.length} events · {agentCount} agent · {humanCount} human</span>}>
      {events.length === 0 ? <p className="text-[13px] text-muted">No recorded activity yet{mode === 'agent' ? '; the agent records each action it performs.' : '.'}</p> : (
        <ol className="max-h-[520px] space-y-2.5 overflow-y-auto pr-1" data-testid="agent-activity">
          {[...events].reverse().map((event, index) => {
            const actor = ACTOR[event.actor_type] || ACTOR.system;
            return (
              <li key={`${event.at}-${index}`} className="rounded-xl border border-hairline bg-surface px-3 py-2.5" data-actor={event.actor_type} data-type={event.type}>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={actor.tone} dot={false}><span className="inline-flex items-center gap-1">{actor.icon}{actor.label}</span></Badge>
                  <span className="text-sm font-semibold text-ink">{EVENT_LABEL[event.type] || event.type.replace(/_/g, ' ')}</span>
                  {event.result && <Badge tone={RESULT_TONE[event.result] || 'neutral'} dot={false}>{event.result.replace(/_/g, ' ')}</Badge>}
                  <time dateTime={event.at} className="ml-auto text-xs text-muted bt-num">{stamp(event.at)}</time>
                </div>
                <p className="mt-1 text-[13px] text-ink">{event.supplier_name && <b>{event.supplier_name}: </b>}{event.summary}</p>
                <p className="text-xs text-muted">By {event.actor}</p>
                {event.reasons && event.reasons.length > 0 && (
                  <ul className="mt-1 list-disc pl-5 text-xs text-butter-ink">{event.reasons.slice(0, 6).map((reason, position) => <li key={position}>{reason}</li>)}</ul>
                )}
                <EvidenceFacts event={event} />
              </li>
            );
          })}
        </ol>
      )}
    </Disclosure>
  );
}
