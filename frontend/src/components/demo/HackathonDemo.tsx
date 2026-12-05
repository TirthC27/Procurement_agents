import { useEffect, useState } from 'react';
import { Activity, ArrowRight, CheckCircle2, Download, FileText, FlaskConical, RotateCcw } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { evidenceRequest, tenderApi, TenderDocument, TenderFinding } from '../../services/tenderEvidence';
import { accessHeaders, API_ROOT } from '../../services/http';

type QuoteFormat = 'pdf' | 'image' | 'text';
type Language = 'en' | 'hi' | 'hinglish';
type Input = { format: QuoteFormat; language: Language; asset?: string; text?: string; file?: File };
type Scenario = { id: string; name: string; description: string; tender: string; inputs: Input[] };
type Metadata = {
  scenarios: Scenario[];
  tenders: Array<{ id: string; title: string }>;
  dataset: Record<string, number>;
  providers: { sie: boolean; groq: boolean };
};
export type Trace = {
  at: string; stage: string; provider: string; model: string | null; status: string;
  duration_ms?: number; output?: unknown; error?: string; usage?: Record<string, number>;
  estimated_cost_usd?: number | null;
  request_id?: string; served_by?: string;
};
type Candidate = { sku: string; name: string; rerank_score: number; embedding_cosine: number; reason: string };
type Match = { query: string; normalized_query?: string; selected: string | null; reason: string; candidates: Candidate[] };
type Flag = { code: string; level: string; message: string; evidence: unknown };
type Quote = {
  input_id: string; status: string; supplier: { name: string; on_time_pct: number } | null;
  extracted: { reference: string | null; delivery_days: number | null; payment_days: number | null };
  net_paise: number | null; gross_paise: number | null; gst_paise: number | null; score?: number; rank?: number;
  matches: Match[]; flags: Flag[]; source_text: string; score_components?: Record<string, number>;
  tender_evidence?: { findings: TenderFinding[] };
  checks?: Array<{ rule: string; passed: boolean | null; observed: unknown; required: unknown }>;
};
type Notice = {
  id: string; language: Language; text: string; status: string; channel: string;
  guard: { verdict: string; model: string; error?: string };
  decision: { input_id: string; outcome: string };
};
type Recommendation = {
  supplier: string; quote_reference: string; total_paise: number; gst_paise: number;
  historical_net_savings_paise: number | null; historical_net_baseline_paise: number | null;
  least_eligible_total_paise: number; delivery_days: number; payment_days: number; state: string;
  items: Array<{ sku: string; quantity: number; unit: string; gross_paise: number }>;
};
type Run = {
  _id: string; scenario: string; state: string; trace: Trace[]; outbox: Notice[]; error?: string;
  linked_tender?: string;
  sources: Array<{ id: string; name: string; format: QuoteFormat; text?: string }>;
  decision?: {
    status: string; recommendation: Recommendation | null; quotes: Quote[];
    explanation: { text: string; model: string; provider?: string } | null;
    failed_inputs: Array<{ input_id: string; error: string }>;
  };
  review?: { reviewer: string; action: string };
  receipt?: { id: string; total_paise: number; at: string; simulated: boolean };
  submission?: string | null;
  award?: { award_id: string; tender_id: string; submission_id: string; supplier_name: string; amount_paise: number };
};
type Metrics = {
  status: string; tested: number; total: number; accuracy?: number | null; incorrect_matches?: number;
  abstention_rate?: number | null; median_ms?: number | null; p95_ms?: number | null; batch_ms?: number | null;
  recall_at_4?: number | null; retrieval_mrr?: number | null; rows: unknown[];
};
type Benchmark = {
  _id: string; state: string; trace: Trace[]; error?: string; finished_at?: string;
  results: Partial<Record<'exact_alias' | 'groq_only' | 'sie_original' | 'sie_rerank', Metrics>> & {
    extraction?: { status: string; field_accuracy: number | null; tested_fields: number; total_fields: number; rows: unknown[] };
    proposed_reasoning?: { explanation?: string; error?: string };
  };
};

const API = `${API_ROOT}/demo-api`;
const card = 'rounded-xl border border-slate-200 bg-white shadow-sm';
const button = 'inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50';
const primary = `${button} bg-teal-700 text-white hover:bg-teal-800`;
const outline = `${button} border border-slate-300 bg-white text-slate-700 hover:bg-slate-50`;
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const inr = (paise: number | null | undefined) => paise == null ? '—' : money.format(paise / 100);
const label = (status: string) => status.replace(/_/g, ' ');
const running = (state: string | undefined) => state === 'queued' || state === 'running';
const formatNames = { text: 'WhatsApp text', pdf: 'PDF quotation', image: 'Photo or scan' };
const languageNames = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };

async function demoRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { ...options, headers: accessHeaders((options?.headers || {}) as Record<string, string>) });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.error || `Demo request failed (HTTP ${response.status}).`);
  }
  return response.json();
}

function Tag({ text, warning = false }: { text: string; warning?: boolean }) {
  return <span className={`inline-flex rounded-md px-2 py-1 text-xs font-semibold capitalize ${warning ? 'bg-amber-100 text-amber-900' : 'bg-teal-50 text-teal-800'}`}>{label(text)}</span>;
}

function JsonBlock({ value }: { value: unknown }) {
  return <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-800">{JSON.stringify(value, null, 2)}</pre>;
}

function downloadDecision(run: Run) {
  const data = { run_id: run._id, simulated: true, decision: run.decision, outbox: run.outbox, review: run.review, receipt: run.receipt };
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `bidtrust-${run._id}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function OriginalPreview({ kind, url, text, name }: { kind: QuoteFormat; url?: string; text?: string; name: string }) {
  if (kind === 'text') {
    return <pre className="whitespace-pre-wrap break-words rounded-lg bg-teal-50 p-3 text-sm leading-relaxed text-slate-800">{text}</pre>;
  }
  if (!url) return null;
  return kind === 'image'
    ? <img src={url} alt={name} className="max-h-64 w-full rounded-lg border border-slate-200 bg-slate-50 object-contain" />
    : <iframe src={url} title={name} className="h-48 w-full rounded-lg border border-slate-200 bg-slate-50" />;
}

function InputEditor({ input, index, update, disabled }: {
  input: Input; index: number; update: (input: Input) => void; disabled: boolean;
}) {
  const [localPreview, setLocalPreview] = useState<string>();
  useEffect(() => {
    if (!input.file) {
      setLocalPreview(undefined);
      return;
    }
    const url = URL.createObjectURL(input.file);
    setLocalPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [input.file]);
  const preview = localPreview || (input.asset ? `${API}/assets/${input.asset}` : undefined);
  const selectClass = 'min-w-0 rounded-md border border-slate-300 bg-white p-2 text-sm text-slate-700';
  return (
    <fieldset disabled={disabled} className="space-y-3 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-sm font-semibold text-slate-700">Quote {index + 1}</legend>
      <div className="grid grid-cols-2 gap-2">
        <select aria-label={`Quote ${index + 1} format`} className={selectClass} value={input.format}
          onChange={event => update({ format: event.target.value as QuoteFormat, language: input.language, text: '' })}>
          {Object.entries(formatNames).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
        </select>
        <select aria-label={`Quote ${index + 1} supplier language`} className={selectClass} value={input.language}
          onChange={event => update({ ...input, language: event.target.value as Language })}>
          {Object.entries(languageNames).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
        </select>
      </div>
      {input.format === 'text'
        ? <textarea aria-label={`Quote ${index + 1} text`} value={input.text || ''} rows={5} maxLength={9000}
            className="w-full rounded-lg border border-slate-300 bg-white p-3 text-sm leading-relaxed"
            onChange={event => update({ ...input, text: event.target.value })} />
        : <>
            <input type="file" aria-label={`Replace quote ${index + 1} file`} className="block w-full text-sm text-slate-600 file:mr-3 file:rounded-md file:border-0 file:bg-teal-50 file:px-3 file:py-2 file:font-medium file:text-teal-800"
              accept={input.format === 'pdf' ? 'application/pdf' : 'image/png,image/jpeg'}
              onChange={event => { const file = event.target.files?.[0]; if (file) update({ ...input, file }); }} />
            <OriginalPreview kind={input.format} url={preview} name={input.file?.name || input.asset || 'Quotation'} />
          </>}
    </fieldset>
  );
}

export function TraceView({ trace }: { trace: Trace[] }) {
  const stages = trace.filter((entry, index) => entry.status !== 'running' ||
    !trace.slice(index + 1).some(later => later.stage === entry.stage && later.model === entry.model));
  return (
    <section className={`${card} p-4 sm:p-5`}>
      <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold"><Activity size={18} className="text-teal-700" /> Inference trace</h2>
      {!stages.length && <p className="text-sm text-slate-600">Waiting for the first processing event.</p>}
      <div className="max-h-[440px] space-y-2 overflow-auto pr-1">
        {stages.map((entry, index) => (
          <details key={`${entry.at}-${index}`} className="rounded-lg border border-slate-200 p-3">
            <summary className="cursor-pointer text-sm">
              <span className="font-semibold text-slate-900">{entry.stage}</span>
              <span className="ml-2 text-xs text-slate-600">{entry.provider}{entry.duration_ms == null ? '' : ` · ${entry.duration_ms} ms wall time`}</span>
              <span className="ml-2"><Tag text={entry.status} warning={entry.status === 'error'} /></span>
              {entry.model && <span className="mt-1 block break-all pl-4 font-mono text-[11px] text-slate-600">{entry.model}</span>}
            </summary>
            <div className="mt-3 space-y-2">
              {entry.error && <p className="text-sm text-red-700">{entry.error}</p>}
              {(entry.request_id || entry.served_by) && <p className="break-all font-mono text-xs text-slate-500">{[entry.request_id, entry.served_by].filter(Boolean).join(' · ')}</p>}
              {entry.usage && <JsonBlock value={entry.usage} />}
              {entry.estimated_cost_usd != null && <p className="text-xs text-slate-600">Estimated list-price cost ${entry.estimated_cost_usd.toFixed(6)} USD</p>}
              {entry.output !== undefined && <JsonBlock value={entry.output} />}
            </div>
          </details>
        ))}
      </div>
    </section>
  );
}

function Comparison({ quotes }: { quotes: Quote[] }) {
  const ordered = [...quotes].sort((a, b) => (a.rank ?? Infinity) - (b.rank ?? Infinity));
  return (
    <section className={`${card} overflow-hidden`}>
      <h2 className="p-4 text-lg font-semibold">Supplier comparison</h2>
      <div className="overflow-x-auto">
        <table className="min-w-[740px] w-full text-left text-sm">
          <thead className="border-y border-slate-200 bg-slate-50 text-xs text-slate-700">
            <tr>{['Supplier', 'Net', 'GST', 'Total', 'Delivery', 'Payment', 'On time', 'Rank / status'].map(title => <th className="p-3" key={title}>{title}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {ordered.map(quote => (
              <tr key={quote.input_id}>
                <td className="p-3 font-semibold">{quote.supplier?.name || quote.input_id}<div className="text-xs font-normal text-slate-500">{quote.extracted.reference}</div></td>
                <td className="p-3 tabular-nums">{inr(quote.net_paise)}</td>
                <td className="p-3 tabular-nums">{inr(quote.gst_paise)}</td>
                <td className="p-3 tabular-nums">{inr(quote.gross_paise)}</td>
                <td className="p-3">{quote.extracted.delivery_days ?? '—'}</td>
                <td className="p-3">{quote.extracted.payment_days ?? '—'}</td>
                <td className="p-3">{quote.supplier ? `${quote.supplier.on_time_pct}%` : '—'}</td>
                <td className="p-3"><Tag text={quote.rank ? `#${quote.rank} · ${quote.score}/100` : quote.status} warning={!quote.rank} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="p-3 text-xs text-slate-600">Delivery and payment in days. Weights are 65 price, 20 on-time history, 10 delivery, and 5 payment. Only policy-eligible quotes are ranked.</p>
    </section>
  );
}

function QuoteEvidence({ run, quote }: { run: Run; quote: Quote }) {
  const source = run.sources.find(item => item.id === quote.input_id);
  const [documents, setDocuments] = useState<TenderDocument[]>([]);
  useEffect(() => {
    if (run.linked_tender) void evidenceRequest<{documents: TenderDocument[]}>(
      `/tenders/${encodeURIComponent(run.linked_tender)}/intelligence`,
    ).then(result => setDocuments(result.documents)).catch(() => undefined);
  }, [run.linked_tender]);
  return (
    <details className={`${card} p-4`}>
      <summary className="cursor-pointer font-semibold">{quote.input_id} evidence · {quote.extracted.reference || 'Unconfirmed reference'}</summary>
      <div className="mt-4 space-y-3">
        <div className="grid gap-3 lg:grid-cols-2">
          <div>
            <h3 className="mb-2 text-sm font-semibold">Original input</h3>
            {source && <OriginalPreview kind={source.format} name={source.name} text={source.text}
              url={`${API}/runs/${run._id}/original/${source.id}`} />}
            {source?.format !== 'text' && <details className="mt-2 text-sm"><summary className="cursor-pointer">Extracted source text</summary>
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs">{quote.source_text}</pre></details>}
          </div>
          <div><h3 className="mb-2 text-sm font-semibold">Grounded structured fields</h3><JsonBlock value={quote.extracted} /></div>
        </div>
        {quote.matches.map((match, index) => (
          <div key={index} className="rounded-lg border border-slate-200 p-3 text-sm">
            <p className="font-semibold">{match.query} <ArrowRight className="mx-1 inline" size={14} /> {match.selected || 'Abstained'}</p>
            {match.normalized_query && match.normalized_query !== match.query &&
              <p className="mt-1 text-xs text-slate-600">Normalized for retrieval: {match.normalized_query}</p>}
            <p className="my-2 text-slate-600">{match.reason} Scores are model scores, not calibrated probabilities.</p>
            <div className="space-y-1">
              {match.candidates.map(candidate => (
                <div key={candidate.sku} className="rounded-md bg-slate-50 p-2">
                  <p className="font-medium">{candidate.sku} · {candidate.name}</p>
                  <p className="text-xs text-slate-600">Cosine {candidate.embedding_cosine.toFixed(3)} · rerank {candidate.rerank_score.toFixed(4)} · {candidate.reason}</p>
                </div>
              ))}
            </div>
          </div>
        ))}
        {quote.tender_evidence?.findings.map((finding, index) => <div className="rounded border p-2 text-sm" key={index}>
          <p className="font-semibold">{finding.topic} · {finding.status}</p>
          <p>{finding.finding}</p>
          {finding.evidence.map((ref, position) => {
            const file = documents.find(item => item.document_id === ref.document_id);
            return <p key={position}>{file && <a className="text-teal-800 underline" target="_blank" rel="noreferrer"
              href={`${tenderApi}${file.url}#page=${ref.page}`}>Page {ref.page}</a>} · {ref.quote}</p>;
          })}
        </div>)}
        {quote.flags.map((flag, index) => (
          <details key={`${flag.code}-${index}`} className="rounded-lg border border-amber-200 bg-amber-50 p-2 text-sm">
            <summary className="cursor-pointer"><span className="font-semibold capitalize">{flag.level}.</span> {flag.message}</summary>
            <div className="mt-2"><JsonBlock value={flag.evidence} /></div>
          </details>
        ))}
        {quote.checks && <details className="rounded-lg border border-slate-200 p-3 text-sm">
          <summary className="cursor-pointer font-semibold">Policy checks</summary>
          <div className="mt-2 divide-y divide-slate-100">
            {quote.checks.map(check => <div key={check.rule} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>{check.rule} · observed {JSON.stringify(check.observed)} · required {JSON.stringify(check.required)}</span>
              <Tag text={check.passed == null ? 'unknown' : check.passed ? 'passed' : 'failed'} warning={!check.passed} />
            </div>)}
          </div>
        </details>}
      </div>
    </details>
  );
}

function BenchmarkView({ run, busy, start }: { run: Benchmark | null; busy: boolean; start: () => void }) {
  const dimensions = [
    ['exact_alias', 'A · Exact and alias'],
    ['groq_only', 'B · Groq only'],
    ['sie_original', 'C · Original SIE'],
    ['sie_rerank', 'D · Optimized SIE'],
  ] as const;
  const caseCount = run?.results.exact_alias?.total ?? 40;
  const percentage = (value?: number | null) => value == null ? '—' : `${(value * 100).toFixed(1)}%`;
  const duration = (value?: number | null) => value == null ? '—' : `${value.toFixed(1)} ms`;
  const usage = run?.trace.reduce((totals, entry) => {
    const tokens = entry.usage?.total_tokens ?? (entry.usage?.input_tokens ?? 0) + (entry.usage?.output_tokens ?? 0);
    if (tokens) totals[entry.provider] = (totals[entry.provider] || 0) + tokens;
    return totals;
  }, {} as Record<string, number>);
  const modelCalls = run?.trace.filter(entry => entry.status === 'completed' && entry.model) ?? [];
  const priced = modelCalls.filter(entry => entry.estimated_cost_usd != null);
  const estimatedCost = priced.reduce((total, entry) => total + (entry.estimated_cost_usd ?? 0), 0);
  return (
    <section className={`${card} p-4 sm:p-5`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><h2 className="text-lg font-semibold">Matching benchmark</h2>
          <p className="text-sm text-slate-600">{caseCount === 40 ? 'Four matchers on the same 40 frozen held-out queries.' : 'Historical run on the original 16 queries. Run the benchmark to measure the current matchers.'}</p></div>
        <button className={outline} onClick={start} disabled={busy}><FlaskConical size={16} /> {busy ? 'Measuring…' : 'Run live benchmark'}</button>
      </div>
      {!run && <p className="mt-3 text-sm text-slate-600">Results will appear after a benchmark runs.</p>}
      {run && <div className="mt-4 space-y-3">
        <Tag text={run.state} warning={run.state === 'failed'} />
        {run.error && <p role="alert" className="text-sm text-red-700">{run.error}</p>}
        <div className="overflow-x-auto">
          <table className="min-w-[820px] w-full text-left text-sm">
            <thead className="bg-slate-50"><tr>
              {['Method', 'Tested', 'Accuracy', 'Wrong matches', 'Abstain', 'Recall@4', 'MRR', 'Median', 'p95'].map(title => <th className="p-2" key={title}>{title}</th>)}
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {dimensions.map(([method, title]) => {
                const metric = run.results[method];
                return <tr key={method}>
                  <td className="p-2 font-semibold">{title}</td>
                  <td className="p-2">{metric ? `${metric.tested}/${metric.total}` : '—'}</td>
                  <td className="p-2">{percentage(metric?.accuracy)}</td>
                  <td className="p-2">{metric?.incorrect_matches ?? '—'}</td>
                  <td className="p-2">{percentage(metric?.abstention_rate)}</td>
                  <td className="p-2">{percentage(metric?.recall_at_4)}</td>
                  <td className="p-2">{metric?.retrieval_mrr?.toFixed(3) ?? '—'}</td>
                  <td className="p-2">{duration(metric?.median_ms)}{metric?.batch_ms != null && ' (batch avg.)'}</td>
                  <td className="p-2">{metric?.batch_ms == null ? duration(metric?.p95_ms) : '—'}</td>
                </tr>;
              })}
            </tbody>
          </table>
        </div>
        {run.results.extraction && <p className="text-sm text-slate-700">
          Extraction accuracy {run.results.extraction.field_accuracy == null ? 'unavailable' : `${(100 * run.results.extraction.field_accuracy).toFixed(1)}%`}
          {' · '}{run.results.extraction.tested_fields}/{run.results.extraction.total_fields} fields tested.
        </p>}
        {run.results.proposed_reasoning?.explanation && <p className="text-sm text-slate-700">{run.results.proposed_reasoning.explanation}</p>}
        {usage && Object.keys(usage).length > 0 && <p className="text-sm text-slate-700">Provider-reported tokens · {Object.entries(usage).map(([name, tokens]) => `${name}: ${tokens.toLocaleString()}`).join(' · ')}</p>}
        <p className="text-xs text-slate-600">{priced.length
          ? `Estimated list-price cost: $${estimatedCost.toFixed(4)} USD across ${priced.length}/${modelCalls.length} completed model calls. Provider billing may differ.`
          : 'Cost is unavailable until the provider returns usage counters for a model with a known list price.'}</p>
        <details className="text-sm"><summary className="cursor-pointer font-medium">Individual benchmark results</summary><JsonBlock value={run.results} /></details>
        {running(run.state) && run.trace.length > 0 && <p className="text-xs text-slate-600">{run.trace[run.trace.length - 1].stage}</p>}
      </div>}
    </section>
  );
}

export function HackathonDemo() {
  const linked = new URLSearchParams(window.location.search);
  const linkedTender = linked.get('tender');
  const submission = linked.get('bid');
  const existingRun = linked.get('run');
  const { user } = useAuth();
  const [meta, setMeta] = useState<Metadata>();
  const [selected, setSelected] = useState<Scenario>();
  const [inputs, setInputs] = useState<Input[]>([]);
  const [editorVersion, setEditorVersion] = useState(0);
  const [run, setRun] = useState<Run>();
  const [runId, setRunId] = useState<string | undefined>(existingRun || undefined);
  const [benchmark, setBenchmark] = useState<Benchmark | null>(null);
  const [benchPoll, setBenchPoll] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [reviewer, setReviewer] = useState(user?.fullName || 'Demo reviewer');
  const [error, setError] = useState('');
  const busy = submitting || Boolean(runId && (!run || running(run.state)));

  function choose(scenario: Scenario) {
    setSelected(scenario);
    setInputs(scenario.inputs.map(input => ({ ...input })));
    setEditorVersion(version => version + 1);
    setRun(undefined);
    setRunId(undefined);
    setConfirmed(false);
    setError('');
  }

  useEffect(() => {
    let active = true;
    demoRequest<Metadata>('/scenarios').then(value => {
      if (!active) return;
      setMeta(value);
      if (value.scenarios[0]) {
        if (existingRun) {
          setSelected(value.scenarios[0]);
          setInputs(value.scenarios[0].inputs.map(input => ({ ...input })));
        } else choose(value.scenarios[0]);
      }
    }).catch(failure => { if (active) setError(failure.message); });
    demoRequest<Benchmark | null>('/benchmarks/latest').then(value => {
      if (!active) return;
      setBenchmark(value);
      setBenchPoll(running(value?.state));
    }).catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!runId) return;
    let active = true;
    let next: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await demoRequest<Run>(`/runs/${runId}`);
        if (!active) return;
        setRun(response);
        if (running(response.state)) next = setTimeout(poll, 900);
      } catch (failure) {
        if (!active) return;
        setError(failure instanceof Error ? failure.message : 'Could not read demo progress.');
        next = setTimeout(poll, 2500);
      }
    }
    void poll();
    return () => { active = false; clearTimeout(next); };
  }, [runId]);

  useEffect(() => {
    if (!benchPoll) return;
    let active = true;
    const timer = setInterval(() => {
      demoRequest<Benchmark | null>('/benchmarks/latest').then(value => {
        if (!active) return;
        setBenchmark(value);
        if (!running(value?.state)) setBenchPoll(false);
      }).catch(failure => { if (active) setError(failure.message); });
    }, 1500);
    return () => { active = false; clearInterval(timer); };
  }, [benchPoll]);

  async function execute() {
    if (!selected) return;
    setError('');
    setRun(undefined);
    setRunId(undefined);
    setConfirmed(false);
    setSubmitting(true);
    try {
      const form = new FormData();
      form.set('payload', JSON.stringify({ scenario: selected.id, linked_tender: linkedTender, submission,
        inputs: inputs.map(({ format, language, asset, text }) => ({ format, language, asset, text })) }));
      inputs.forEach((input, index) => { if (input.file) form.set(`file_${index}`, input.file); });
      const response = await demoRequest<{ run_id: string }>('/runs', { method: 'POST', body: form });
      setRunId(response.run_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not start the scenario.');
    } finally { setSubmitting(false); }
  }

  async function review(action: 'approve' | 'reject') {
    if (!runId) return;
    setReviewing(true);
    setError('');
    try {
      setRun(await demoRequest<Run>(`/runs/${runId}/review`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, confirmed, reviewer }) }));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Review could not be saved.');
      const updated = await demoRequest<Run>(`/runs/${runId}`).catch(() => undefined);
      if (updated) setRun(updated);
    } finally { setReviewing(false); }
  }

  async function startBenchmark() {
    setError('');
    setBenchPoll(true);
    try {
      await demoRequest('/benchmarks', { method: 'POST' });
    } catch (failure) {
      setBenchPoll(false);
      setError(failure instanceof Error ? failure.message : 'Benchmark could not start.');
    }
  }

  const decision = run?.decision;
  const proposal = decision?.recommendation;
  const ready = decision?.status === 'ready_for_approval';
  const validInputs = Boolean(submission) || (inputs.length > 0 && inputs.every(input =>
    input.format === 'text' ? Boolean(input.text?.trim()) : Boolean(input.file || input.asset)));

  return (
    <main className="mx-auto max-w-7xl px-4 py-5 text-slate-900 sm:px-6 sm:py-8">
      <header className="mb-5 rounded-xl bg-[#123739] p-5 text-white sm:p-6">
        <p className="mb-1 text-sm font-semibold text-teal-200">BidTrust AI · Infer-a-Thon</p>
        <h1 className="text-2xl font-semibold sm:text-3xl">Hackathon Demo</h1>
        <p className="mt-2 max-w-3xl text-sm text-teal-50">Evaluate supplier quotes with Superlinked SIE, resolve catalogue references, and review a simulated purchase order.</p>
        {meta && <div className="mt-4 flex flex-wrap gap-2">
          <Tag text="Synthetic suppliers, WhatsApp, and purchase orders" />
          <Tag text={meta.providers.sie ? 'SIE key configured' : 'SIE key missing'} warning={!meta.providers.sie} />
          <Tag text={meta.providers.groq ? 'Groq key configured' : 'Groq key missing'} warning={!meta.providers.groq} />
        </div>}
      </header>
      {error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      <div className="grid items-start gap-4 lg:grid-cols-[235px_minmax(0,1fr)]">
        <aside className={`${card} p-3`}>
          <h2 className="px-2 pb-2 text-sm font-semibold">Judging scenarios</h2>
          <div className="space-y-1">
            {meta?.scenarios.map(scenario => <button key={scenario.id} disabled={busy || reviewing}
              aria-pressed={selected?.id === scenario.id} onClick={() => choose(scenario)}
              className={`block w-full rounded-lg px-3 py-2.5 text-left text-sm transition disabled:opacity-50 ${selected?.id === scenario.id ? 'bg-teal-100 font-semibold text-teal-900' : 'text-slate-700 hover:bg-slate-100'}`}>
              {scenario.name}
            </button>)}
          </div>
          {meta && <p className="px-2 pt-3 text-xs leading-relaxed text-slate-600">{meta.dataset.suppliers} suppliers · {meta.dataset.products} products<br />{meta.dataset.tenders} tenders · {meta.dataset.historical_quotes} historical quotes</p>}
        </aside>
        <div className="min-w-0 space-y-4">
          {selected && <section className={`${card} p-4 sm:p-5`}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div><h2 className="flex items-center gap-2 text-lg font-semibold"><FileText size={18} className="text-teal-700" /> {selected.name}</h2>
                <p className="mt-1 text-sm text-slate-600">{selected.description}</p>
                <p className="mt-1 text-xs font-medium text-slate-700">{meta?.tenders.find(tender => tender.id === selected.tender)?.title}</p></div>
              <button className={outline} onClick={() => choose(selected)} disabled={busy || reviewing}><RotateCcw size={15} /> Reset scenario</button>
            </div>
            {linkedTender && <p className="mt-2 text-sm text-teal-800">Linked tender {linkedTender}{submission && ` · Submission ${submission}`}. Quotes are evaluated against this tender's own line items and documents.</p>}
            {existingRun && run?.submission && <p className="mt-2 text-sm text-teal-800">Reviewing evaluation {existingRun} of submission {run.submission} for tender {run.linked_tender}.</p>}
            {!submission && <div className={`my-4 grid gap-3 ${inputs.length > 1 ? 'xl:grid-cols-3' : ''}`}>
              {inputs.map((input, index) => <InputEditor key={`${editorVersion}-${index}-${input.format}`} input={input} index={index} disabled={busy || reviewing}
                update={updated => setInputs(current => current.map((item, i) => index === i ? updated : item))} />)}
            </div>}
            <button className={primary} disabled={!validInputs || busy || reviewing} onClick={() => void execute()}>
              <Activity size={17} /> {busy ? 'Processing live models…' : 'Run live scenario'}
            </button>
          </section>}
          {run && <TraceView trace={run.trace} />}
          {run?.error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{run.error}</p>}
          {decision && run && <>
            <section className={`${card} p-4 sm:p-5`}>
              <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-lg font-semibold">Procurement decision</h2>
                <Tag text={decision.status} warning={!['ready_for_approval', 'approved'].includes(decision.status)} /></div>
              {decision.explanation && <p className="mt-2 text-sm text-slate-700">{decision.explanation.text}<span className="ml-2 text-xs text-slate-500">{decision.explanation.provider || 'Groq'} explanation</span></p>}
              {decision.failed_inputs.map(item => <p key={item.input_id} className="mt-2 text-sm text-red-700">{item.input_id}: {item.error}</p>)}
              {proposal && <div className="mt-4 rounded-lg border border-teal-200 bg-teal-50 p-4">
                <h3 className="font-semibold">Simulated purchase order · {proposal.supplier}</h3>
                <p className="mt-1 text-sm">Quote {proposal.quote_reference} · {proposal.delivery_days} days delivery · net {proposal.payment_days} days</p>
                <p className="mt-2 text-xl font-semibold tabular-nums">{inr(proposal.total_paise)} <span className="text-sm font-normal">including {inr(proposal.gst_paise)} GST</span></p>
                <p className="mt-1 text-sm">Historical net baseline {inr(proposal.historical_net_baseline_paise)} · difference {inr(proposal.historical_net_savings_paise)} in net savings</p>
                <ul className="mt-2 space-y-1 text-sm">{proposal.items.map((item, index) =>
                  <li key={`${item.sku}-${index}`}>{item.sku} · {item.quantity} {item.unit} · {inr(item.gross_paise)}</li>)}</ul>
                {ready && <div className="mt-4 space-y-3 border-t border-teal-200 pt-3">
                  <label className="block text-sm font-medium">Reviewer
                    <input value={reviewer} maxLength={80} onChange={event => setReviewer(event.target.value)} className="ml-2 rounded-md border border-teal-300 bg-white px-2 py-1" />
                  </label>
                  <label className="flex items-center gap-2 text-sm">
                    <input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
                    I reviewed the quote, policy checks, and evidence.
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <button className={primary} disabled={!confirmed || !reviewer.trim() || reviewing} onClick={() => void review('approve')}>Approve simulated order</button>
                    <button className={outline} disabled={!confirmed || !reviewer.trim() || reviewing} onClick={() => void review('reject')}>Reject recommendation</button>
                  </div>
                </div>}
                {run.receipt && <p className="mt-3 flex items-center gap-2 text-sm font-semibold text-teal-900"><CheckCircle2 size={18} />
                  Simulated receipt {run.receipt.id} · {inr(run.receipt.total_paise)} · approved by {run.review?.reviewer}</p>}
                {run.award && <p className="mt-1 text-sm text-teal-900">Final tender award {run.award.award_id} · tender {run.award.tender_id} · submission {run.award.submission_id} · {run.award.supplier_name} · {inr(run.award.amount_paise)}</p>}
                {run.review?.action === 'reject' && <p className="mt-3 text-sm font-semibold">Rejected by {run.review.reviewer}. No order issued.</p>}
              </div>}
              <details className="mt-3 text-sm"><summary className="cursor-pointer font-semibold">Structured decision JSON</summary>
                <button className={`${outline} my-2`} onClick={() => downloadDecision(run)}><Download size={15} /> Download JSON</button>
                <JsonBlock value={{ decision, outbox: run.outbox, review: run.review, receipt: run.receipt }} /></details>
            </section>
            {decision.quotes.length > 0 && <Comparison quotes={decision.quotes} />}
            {decision.quotes.map(quote => <QuoteEvidence key={quote.input_id} run={run} quote={quote} />)}
            <section className={`${card} p-4 sm:p-5`}>
              <h2 className="text-lg font-semibold">Simulated WhatsApp outbox</h2>
              {!run.outbox.length && <p className="mt-2 text-sm text-slate-600">No supplier notice was dispatched.</p>}
              <div className="mt-3 space-y-3">{run.outbox.map(notice => <article key={notice.id} className="rounded-lg border border-slate-200 p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2"><Tag text={notice.status} warning={notice.status !== 'dispatched'} />
                  <span className="font-medium">{notice.decision.input_id} · {languageNames[notice.language]} · {label(notice.decision.outcome)}</span></div>
                <p className="my-2">{notice.text}</p>
                <p className="text-xs text-slate-600">Guard verdict {notice.guard.verdict} · {notice.guard.model}</p>
                {notice.guard.error && <p className="text-xs text-red-700">{notice.guard.error}</p>}
              </article>)}</div>
            </section>
          </>}
          <BenchmarkView run={benchmark} busy={benchPoll} start={() => void startBenchmark()} />
        </div>
      </div>
    </main>
  );
}
