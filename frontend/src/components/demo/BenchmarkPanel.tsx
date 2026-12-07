import { FlaskConical } from 'lucide-react';
import { Button, Card, CardHeader, Disclosure, EmptyState, KeyValue, Notice, StatusBadge, TableFrame } from '../ui';
import { JsonBlock, TraceView } from './TraceTimeline';
import { formatTimestamp, running, type Benchmark } from './demoShared';

const dimensions = [
  ['exact_alias', 'A · Exact and alias'],
  ['groq_only', 'B · Groq only'],
  ['sie_original', 'C · Original SIE'],
  ['sie_rerank', 'D · Optimized SIE'],
] as const;
const percentage = (value?: number | null) => value == null ? '—' : `${(value * 100).toFixed(1)}%`;
const duration = (value?: number | null) => value == null ? '—' : `${value.toFixed(1)} ms`;

/** Recorded catalogue-matching benchmark. Benchmarks only run when the user presses the button. */
export function BenchmarkPanel({ run, busy, start }: { run: Benchmark | null; busy: boolean; start: () => void }) {
  const caseCount = run?.results.exact_alias?.total ?? 40;
  const usage = run?.trace.reduce((totals, entry) => {
    const tokens = entry.usage?.total_tokens ?? (entry.usage?.input_tokens ?? 0) + (entry.usage?.output_tokens ?? 0);
    if (tokens) totals[entry.provider] = (totals[entry.provider] || 0) + tokens;
    return totals;
  }, {} as Record<string, number>);
  const modelCalls = run?.trace.filter(entry => entry.status === 'completed' && entry.model) ?? [];
  const priced = modelCalls.filter(entry => entry.estimated_cost_usd != null);
  const estimatedCost = priced.reduce((total, entry) => total + (entry.estimated_cost_usd ?? 0), 0);
  const extraction = run?.results.extraction;
  const batched = run ? dimensions.filter(([method]) => run.results[method]?.batch_ms != null) : [];

  return (
    <div className="space-y-4">
      <Card strong className="p-5 sm:p-6">
        <CardHeader icon={<FlaskConical className="h-4 w-4" />} title="Catalogue matching benchmark"
          description={caseCount === 40
            ? 'Four matchers on the same 40 frozen held-out queries.'
            : 'Historical run on the original 16 queries. Run the benchmark to measure the current matchers.'}
          actions={<Button variant="secondary" onClick={start} disabled={busy} loading={busy} icon={<FlaskConical className="h-4 w-4" />}>
            {busy ? 'Measuring…' : 'Run live benchmark'}
          </Button>} />
        {run && <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px] text-muted">
          <StatusBadge status={run.state} />
          {run.finished_at && <span>Finished {formatTimestamp(run.finished_at)}</span>}
          {running(run.state) && run.trace.length > 0 && <span>Current stage: {run.trace[run.trace.length - 1].stage}</span>}
        </div>}
        {run?.error && <p role="alert" className="mt-3 rounded-xl bg-danger-surface px-3.5 py-2.5 text-[13px] text-danger">{run.error}</p>}
      </Card>

      {!run && <Card><EmptyState icon={<FlaskConical className="h-5 w-5" />} title="No benchmark recorded"
        description="Results will appear after a benchmark runs. Benchmarks call live models and only start when you press Run live benchmark." /></Card>}

      {run && <>
        <Card className="overflow-hidden p-0">
          <CardHeader className="px-5 pt-5" title="Accuracy, retrieval and latency"
            description="Accuracy and abstention measure final matches. Recall@4 and MRR compare retrieval quality. Median and p95 are per-query latency." />
          <TableFrame className="mt-4">
            <table className="bt-table min-w-[860px]">
              <thead><tr>
                {['Method', 'Tested', 'Accuracy', 'Wrong matches', 'Abstain', 'Recall@4', 'MRR', 'Median', 'p95'].map(title => <th key={title}>{title}</th>)}
              </tr></thead>
              <tbody>
                {dimensions.map(([method, title]) => {
                  const metric = run.results[method];
                  return <tr key={method}>
                    <td className="font-semibold text-ink">{title}</td>
                    <td className="bt-num">{metric ? `${metric.tested}/${metric.total}` : '—'}</td>
                    <td className="bt-num font-semibold">{percentage(metric?.accuracy)}</td>
                    <td className="bt-num">{metric?.incorrect_matches ?? '—'}</td>
                    <td className="bt-num">{percentage(metric?.abstention_rate)}</td>
                    <td className="bt-num">{percentage(metric?.recall_at_4)}</td>
                    <td className="bt-num">{metric?.retrieval_mrr?.toFixed(3) ?? '—'}</td>
                    <td className="bt-num">{duration(metric?.median_ms)}{metric?.batch_ms != null && <span className="text-xs text-muted"> (batch avg.)</span>}</td>
                    <td className="bt-num">{metric?.batch_ms == null ? duration(metric?.p95_ms) : '—'}</td>
                  </tr>;
                })}
              </tbody>
            </table>
          </TableFrame>
          {batched.length > 0 && <p className="px-5 py-3 text-xs text-muted">
            {batched.map(([, title]) => title).join(', ')} processed queries as a batch, so the latency shown is the batch average and p95 is not measured.
          </p>}
        </Card>

        <div className="grid gap-4 lg:grid-cols-2">
          <Card className="p-5">
            <CardHeader title="Extraction and cost" />
            <dl className="mt-4 grid grid-cols-2 gap-4">
              <KeyValue label="Extraction field accuracy" value={extraction
                ? (extraction.field_accuracy == null ? 'Unavailable' : `${(100 * extraction.field_accuracy).toFixed(1)}%`) : '—'} />
              <KeyValue label="Fields tested" value={extraction ? `${extraction.tested_fields}/${extraction.total_fields}` : '—'} />
              <KeyValue label="Estimated inference cost" value={priced.length ? `$${estimatedCost.toFixed(4)} USD` : '—'} />
              <KeyValue label="Priced model calls" value={modelCalls.length ? `${priced.length}/${modelCalls.length}` : '—'} />
            </dl>
            {usage && Object.keys(usage).length > 0 && <p className="mt-4 text-[13px] text-muted">
              Provider-reported tokens · {Object.entries(usage).map(([name, tokens]) => `${name}: ${tokens.toLocaleString()}`).join(' · ')}
            </p>}
          </Card>
          <Card className="p-5">
            <CardHeader title="Limitations" />
            <ul className="mt-3 list-disc space-y-1.5 pl-5 text-[13px] text-ink">
              {caseCount !== 40 && <li>This recorded run used the original 16 queries, not the current 40-query set.</li>}
              <li>{priced.length
                ? 'Cost is an estimate from list prices. Provider billing may differ.'
                : 'Cost is unavailable until the provider returns usage counters for a model with a known list price.'}</li>
              <li>Match scores are model scores, not calibrated probabilities.</li>
              {batched.length > 0 && <li>Batched methods report an average latency, so their p95 is not comparable.</li>}
              {extraction?.field_accuracy == null && extraction && <li>Extraction accuracy was not measured in this run.</li>}
            </ul>
          </Card>
        </div>

        {run.results.proposed_reasoning?.explanation && <Notice tone="ai" title="Model commentary on these results">
          {run.results.proposed_reasoning.explanation}
        </Notice>}
        {run.results.proposed_reasoning?.error && <Notice tone="provider" title="Commentary unavailable">{run.results.proposed_reasoning.error}</Notice>}

        {run.trace.length > 0 && <TraceView trace={run.trace} defaultOpen={false} />}
        <Disclosure title="Individual benchmark results" summary="Raw JSON">
          <JsonBlock value={run.results} className="max-h-[520px]" />
        </Disclosure>
      </>}
    </div>
  );
}
