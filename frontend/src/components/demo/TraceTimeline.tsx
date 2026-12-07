import { Activity, ChevronRight } from 'lucide-react';
import { Badge, Card, Disclosure, cx, type Tone } from '../ui';
import type { Trace } from './demoShared';

export function JsonBlock({ value, className }: { value: unknown; className?: string }) {
  return (
    <pre className={cx('max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-hairline bg-subtle p-3 font-mono text-xs text-ink', className)}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

const traceStatus: Record<string, { tone: Tone; text: string }> = {
  completed: { tone: 'green', text: 'Succeeded' },
  error: { tone: 'red', text: 'Failed' },
  failed: { tone: 'red', text: 'Failed' },
  cached: { tone: 'outline', text: 'Cached' },
  running: { tone: 'lilac', text: 'Running' },
  retrying: { tone: 'lilac', text: 'Retrying' },
  queued: { tone: 'lilac', text: 'Queued' },
};

/** Entries that are still "running" are hidden once a later entry for the same stage and model exists. */
function visibleStages(trace: Trace[]) {
  return trace.filter((entry, index) => entry.status !== 'running' ||
    !trace.slice(index + 1).some(later => later.stage === entry.stage && later.model === entry.model));
}

function TraceEntry({ entry, last }: { entry: Trace; last: boolean }) {
  const status = traceStatus[entry.status] || { tone: 'neutral' as Tone, text: entry.status };
  const fallback = entry.stage.includes('fallback');
  const failed = status.tone === 'red';
  const requestId = entry.request_id || entry.cached_request_id;
  const hasDetail = Boolean(entry.error || requestId || entry.served_by || entry.usage || entry.estimated_cost_usd != null ||
    entry.output !== undefined || entry.reused);
  return (
    <li className="relative pl-7">
      {!last && <span className="absolute left-[9px] top-6 h-[calc(100%-8px)] w-px bg-hairline" aria-hidden />}
      <span className={cx('absolute left-1 top-[7px] h-[11px] w-[11px] rounded-full border-[1.5px] border-line',
        failed ? 'bg-danger' : status.tone === 'green' ? 'bg-accent' : status.tone === 'lilac' ? 'bg-lilac' : 'bg-surface')} aria-hidden />
      <details className="group pb-3">
        <summary className={cx('flex cursor-pointer list-none flex-wrap items-center gap-x-2 gap-y-1 rounded-lg py-0.5 text-sm [&::-webkit-details-marker]:hidden',
          !hasDetail && 'cursor-default')}>
          <ChevronRight className={cx('h-3.5 w-3.5 flex-shrink-0 text-muted transition-transform group-open:rotate-90', !hasDetail && 'invisible')} aria-hidden />
          <span className="font-semibold text-ink">{entry.stage}</span>
          <Badge tone={status.tone}>{status.text}</Badge>
          {fallback && <Badge tone="yellow">Fallback</Badge>}
          <span className="ml-auto text-xs text-muted bt-num">{entry.duration_ms == null ? '—' : `${entry.duration_ms} ms`}</span>
        </summary>
        <div className="ml-5 mt-1 text-xs text-muted">
          <span>{entry.provider || '—'}</span>
          {entry.model && <span className="break-all font-mono"> · {entry.model}</span>}
        </div>
        {hasDetail && <div className="ml-5 mt-2 space-y-2">
          {entry.error && <p className="text-[13px] text-danger">{entry.error}</p>}
          {entry.reused && <p className="text-xs text-muted">Reused {entry.reused}{entry.cached_at ? ` (${entry.cached_at})` : ''}.</p>}
          {(requestId || entry.served_by) && <p className="break-all font-mono text-xs text-muted">
            {requestId && <>Request {requestId}</>}{requestId && entry.served_by && ' · '}{entry.served_by && <>Served by {entry.served_by}</>}
          </p>}
          {entry.estimated_cost_usd != null && <p className="text-xs text-muted">Estimated list-price cost ${entry.estimated_cost_usd.toFixed(6)} USD</p>}
          {entry.usage && <JsonBlock value={entry.usage} />}
          {entry.output !== undefined && <JsonBlock value={entry.output} />}
        </div>}
      </details>
    </li>
  );
}

/** Collapsible timeline of model calls. Shows only fields present in the recorded trace. */
export function TraceView({ trace, defaultOpen = true }: { trace: Trace[]; defaultOpen?: boolean }) {
  const stages = visibleStages(trace);
  const failures = stages.filter(entry => entry.status === 'error' || entry.status === 'failed').length;
  const cached = stages.filter(entry => entry.status === 'cached').length;
  const summary = [`${stages.length} ${stages.length === 1 ? 'event' : 'events'}`, cached ? `${cached} cached` : '', failures ? `${failures} failed` : '']
    .filter(Boolean).join(' · ');
  return (
    <Card className="p-0">
      <Disclosure className="border-0" defaultOpen={defaultOpen} icon={<Activity className="h-4 w-4" />}
        title="AI execution traces" summary={summary}>
        {!stages.length && <p className="text-[13px] text-muted">Waiting for the first processing event.</p>}
        {stages.length > 0 && <ol className="max-h-[480px] overflow-auto pr-1 pt-1">
          {stages.map((entry, index) => <TraceEntry key={`${entry.at}-${index}`} entry={entry} last={index === stages.length - 1} />)}
        </ol>}
      </Disclosure>
    </Card>
  );
}
