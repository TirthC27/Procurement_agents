import { useEffect, useState } from 'react';
import { Bot, Network } from 'lucide-react';
import { backend } from '../../../services/http';
import { Badge, Disclosure, Tone } from '../../ui';

/** One specialized agent result as stored on the submission's evaluation (`evaluation.agents`). */
export interface AgentRecord {
  agent: string;
  label: string;
  decision?: string;
  status?: string;
  reused?: boolean;
  reused_from?: string | null;
  started_at?: string;
  finished_at?: string;
  duration_ms?: number;
  models?: string[];
  findings?: string[];
  flags?: { code: string; level: string; message: string }[];
  evidence?: any[];
  output?: Record<string, any>;
  phase_b?: { duration_ms?: number };
  quotation_id?: string;
}

export interface AgentsBlock {
  agents: AgentRecord[];
  execution?: {
    mode: string; max_concurrency: number; wall_ms: number; sum_agent_ms: number; overlap_ms: number; peak_concurrency: number;
    started_at?: string; executed?: string[]; reused?: string[];
    timeline: { agent: string; phase: string; start_ms: number; end_ms: number; reused: boolean }[];
  };
}

const ORDER = ['supplier_validation', 'rfi', 'technical', 'financial'];
const LABEL: Record<string, string> = {
  supplier_validation: 'Supplier Validation', rfi: 'RFI', technical: 'Technical Evaluation', financial: 'Financial Evaluation',
};
const DECISION_TONE: Record<string, Tone> = { passed: 'green', held: 'red', clarification: 'yellow', provider_pending: 'neutral' };
const BAR: Record<string, string> = {
  supplier_validation: 'bg-[#C9B8F0]', rfi: 'bg-[#F4D58D]', technical: 'bg-[#9ED3C2]', financial: 'bg-[#F2A9A0]',
};
const time = (value?: string) => value ? new Date(value).toLocaleTimeString('en-IN', {
  hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hour12: false,
} as Intl.DateTimeFormatOptions) : '—';
const seconds = (ms?: number) => ms == null ? '—' : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;

type LiveState = Record<string, 'waiting' | 'running' | 'completed' | 'cached' | 'error'>;

/** Reads the run trace while an evaluation is in progress. States come only from persisted trace entries. */
function useLiveAgents(runId?: string | null, active?: boolean) {
  const [live, setLive] = useState<LiveState | null>(null);
  useEffect(() => {
    if (!runId || !active) { setLive(null); return; }
    let stop = false;
    const read = async () => {
      try {
        const run = await backend<{ trace?: { agent?: string; status: string }[] }>(`/demo-api/runs/${encodeURIComponent(runId)}`);
        const state: LiveState = Object.fromEntries(ORDER.map(name => [name, 'waiting'])) as LiveState;
        for (const entry of run.trace || []) {
          if (entry.agent && ORDER.includes(entry.agent)) state[entry.agent] = entry.status as LiveState[string];
        }
        if (!stop) setLive(state);
      } catch { /* the panel keeps the last persisted state */ }
    };
    void read();
    const timer = window.setInterval(read, 1500);
    return () => { stop = true; window.clearInterval(timer); };
  }, [runId, active]);
  return live;
}

function Timeline({ execution }: { execution: NonNullable<AgentsBlock['execution']> }) {
  const end = Math.max(1, ...execution.timeline.map(row => row.end_ms));
  return (
    <div className="mt-3" data-testid="agent-timeline">
      <p className="text-xs text-muted">
        Measured timeline · {execution.mode} · wall <b className="bt-num text-ink">{seconds(execution.wall_ms)}</b> ·
        agent time <span className="bt-num">{seconds(execution.sum_agent_ms)}</span> · overlap <span className="bt-num">{seconds(execution.overlap_ms)}</span> ·
        peak <span className="bt-num">{execution.peak_concurrency}</span> at once (limit {execution.max_concurrency})
      </p>
      <div className="mt-2 space-y-1.5">
        {execution.timeline.map((row, index) => {
          const left = (row.start_ms / end) * 100;
          const width = Math.max(0.8, ((row.end_ms - row.start_ms) / end) * 100);
          return (
            <div key={index} className="flex items-center gap-2 text-[11px]">
              <span className="w-40 shrink-0 truncate text-muted">{LABEL[row.agent]}{row.phase === 'dependent' ? ' · after Technical' : ''}</span>
              <div className="relative h-3.5 flex-1 rounded-full bg-canvas">
                <div className={`absolute top-0 h-3.5 rounded-full border border-line ${BAR[row.agent]} ${row.reused ? 'opacity-50' : ''}`}
                  style={{ left: `${left}%`, width: `${width}%` }} title={`${row.start_ms.toFixed(0)}–${row.end_ms.toFixed(0)} ms`} />
              </div>
              <span className="w-20 shrink-0 text-right bt-num text-muted">{seconds(row.end_ms - row.start_ms)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** The four specialized agents for the selected quotation, with real timestamps, reuse and the supervisor summary. */
export function MultiAgentPanel({ block, supplier, evaluationState, runId, defaultOpen }: {
  block?: AgentsBlock | null; supplier?: string; evaluationState?: string | null; runId?: string | null; defaultOpen?: boolean;
}) {
  const running = evaluationState === 'queued' || evaluationState === 'running';
  const live = useLiveAgents(runId, running);
  const rows = Object.fromEntries((block?.agents || []).map(row => [row.agent, row]));
  const execution = block?.execution;
  const summary = running ? 'Evaluation in progress'
    : block ? `${ORDER.filter(name => rows[name]?.decision === 'passed').length}/4 passed · ${execution?.reused?.length || 0} reused`
      : 'No multi-agent result for this quotation';
  return (
    <Disclosure className="mt-3" title={`Specialized agents${supplier ? ` · ${supplier}` : ''}`} icon={<Network className="h-4 w-4" />}
      defaultOpen={defaultOpen} summary={<span data-testid="agents-summary">{summary}</span>}>
      {!block && !running ? (
        <p className="text-[13px] text-muted">This quotation was evaluated before the multi-agent engine, or has no completed evaluation yet.</p>
      ) : (
        <>
          <div className="grid gap-2 md:grid-cols-2" data-testid="agent-cards">
            {ORDER.map(name => {
              const record = rows[name] as AgentRecord | undefined;
              const state = running ? (live?.[name] || 'waiting') : record ? 'completed' : 'waiting';
              const blocking = (record?.flags || []).filter(flag => ['hold', 'clarify', 'provider'].includes(flag.level));
              return (
                <div key={name} className="rounded-xl border border-hairline bg-surface px-3 py-2.5" data-agent={name} data-state={state}
                  data-decision={running ? undefined : record?.decision}>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Bot className="h-3.5 w-3.5 text-muted" />
                    <span className="text-sm font-semibold text-ink">{LABEL[name]} Agent</span>
                    <Badge tone={state === 'running' ? 'lilac' : state === 'error' ? 'red' : 'neutral'} dot={state === 'running'}>{state === 'cached' ? 'reused' : state}</Badge>
                    {!running && record?.decision && <Badge tone={DECISION_TONE[record.decision] || 'neutral'} dot={false}>{record.decision.replace(/_/g, ' ')}</Badge>}
                    {!running && record && <Badge tone="outline" dot={false}>{record.reused ? 'reused result' : 'fresh run'}</Badge>}
                  </div>
                  {!running && record && (
                    <>
                      <p className="mt-1 text-xs text-muted bt-num">
                        {time(record.started_at)} → {time(record.finished_at)} · {seconds(record.duration_ms)}
                        {record.phase_b?.duration_ms != null && <> · dependent phase {seconds(record.phase_b.duration_ms)}</>}
                      </p>
                      {name === 'supplier_validation' && record.output?.identity_match && (
                        <p className="text-xs text-muted">Identity {record.output.identity_match.method} · {record.output.supplier_id || 'unmatched'} ·
                          similarity <span className="bt-num">{Number(record.output.identity_match.score).toFixed(3)}</span> (string similarity, not a probability)</p>
                      )}
                      {name === 'technical' && (record.evidence || []).filter((row: any) => row.kind === 'catalogue_match').slice(0, 2).map((row: any) => (
                        <p key={row.line} className="text-xs text-muted">Line {row.line}: {row.selected || 'no single match'} · cosine <span className="bt-num">{row.embedding_cosine ?? '—'}</span> ·
                          rerank <span className="bt-num">{row.rerank_score != null ? Number(row.rerank_score).toFixed(3) : '—'}</span> (uncalibrated)</p>
                      ))}
                      {name === 'financial' && record.output?.gross_paise != null && (
                        <p className="text-xs text-muted bt-num">Net ₹{(record.output.net_paise / 100).toLocaleString('en-IN', { minimumFractionDigits: 2 })} · GST ₹{(record.output.gst_paise / 100).toLocaleString('en-IN', { minimumFractionDigits: 2 })} ·
                          gross ₹{(record.output.gross_paise / 100).toLocaleString('en-IN', { minimumFractionDigits: 2 })} (financial.py)</p>
                      )}
                      {record.models && record.models.length > 0 && <p className="text-[11px] text-muted">SIE / models: {record.models.join(', ')}</p>}
                      {blocking.length > 0 ? (
                        <ul className="mt-1 list-disc pl-4 text-xs text-butter-ink">{blocking.slice(0, 3).map((flag, index) => <li key={index}>{flag.message}</li>)}</ul>
                      ) : (record.findings || []).length > 0 && <p className="mt-1 text-xs text-ink">{record.findings![0]}</p>}
                    </>
                  )}
                </div>
              );
            })}
          </div>
          {!running && execution && (
            <p className="mt-2 text-xs text-muted" data-testid="supervisor-status">
              Supervisor: ran {(execution.executed || []).map(name => LABEL[name]).join(', ') || 'none'}; reused {(execution.reused || []).map(name => LABEL[name]).join(', ') || 'none'}.
              Stage transitions, pricing and ranking are written only by the supervisor; final approval stays with a human.
            </p>
          )}
          {!running && execution && <Timeline execution={execution} />}
        </>
      )}
    </Disclosure>
  );
}
