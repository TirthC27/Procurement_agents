import { useEffect, useState } from 'react';
import { Activity, Download, FileText, FlaskConical, Layers, RotateCcw } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { Badge, Button, Card, CardHeader, Disclosure, LoadingState, Notice, Page, PageHeader, StatusBadge, Tabs, cx } from '../ui';
import { ApprovalPanel } from './ApprovalPanel';
import { BenchmarkPanel } from './BenchmarkPanel';
import { DecisionSummary, ExtractedQuotes, MatchingSummary, OriginalPreview, Outbox, QuoteEvidence } from './RunResults';
import { JsonBlock, TraceView } from './TraceTimeline';
import {
  API, demoRequest, downloadDecision, formatNames, languageNames, running,
  type Benchmark, type Input, type Metadata, type Run, type Scenario,
} from './demoShared';

export { TraceView } from './TraceTimeline';
export type { Trace } from './demoShared';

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
  return (
    <fieldset disabled={disabled} className="min-w-0 space-y-3 rounded-xl border border-hairline bg-surface p-4 disabled:opacity-70">
      <legend className="px-1 text-[13px] font-semibold text-ink">Quote {index + 1}</legend>
      <div className="grid grid-cols-2 gap-2">
        <label className="min-w-0">
          <span className="bt-label">Format</span>
          <select aria-label={`Quote ${index + 1} format`} className="bt-input pr-8" value={input.format}
            onChange={event => update({ format: event.target.value as Input['format'], language: input.language, text: '' })}>
            {Object.entries(formatNames).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
          </select>
        </label>
        <label className="min-w-0">
          <span className="bt-label">Supplier language</span>
          <select aria-label={`Quote ${index + 1} supplier language`} className="bt-input pr-8" value={input.language}
            onChange={event => update({ ...input, language: event.target.value as Input['language'] })}>
            {Object.entries(languageNames).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
          </select>
        </label>
      </div>
      {input.format === 'text'
        ? <textarea aria-label={`Quote ${index + 1} text`} value={input.text || ''} rows={5} maxLength={9000}
            className="bt-input min-h-[120px] leading-relaxed"
            onChange={event => update({ ...input, text: event.target.value })} />
        : <>
            <input type="file" aria-label={`Replace quote ${index + 1} file`}
              className="block w-full text-[13px] text-muted file:mr-3 file:cursor-pointer file:rounded-btn file:border-[1.5px] file:border-line file:bg-surface file:px-3 file:py-1.5 file:text-[13px] file:font-semibold file:text-ink hover:file:bg-subtle"
              accept={input.format === 'pdf' ? 'application/pdf' : input.format === 'spreadsheet' ? '.xlsx,.xls,.csv' : 'image/png,image/jpeg'}
              onChange={event => { const file = event.target.files?.[0]; if (file) update({ ...input, file }); }} />
            <OriginalPreview kind={input.format} url={preview} file={input.file} name={input.file?.name || input.asset || 'Quotation'} />
          </>}
    </fieldset>
  );
}

function ScenarioCard({ scenario, active, disabled, onChoose }: {
  scenario: Scenario; active: boolean; disabled: boolean; onChoose: () => void;
}) {
  const formats = Array.from(new Set(scenario.inputs.map(input => formatNames[input.format])));
  const languages = Array.from(new Set(scenario.inputs.map(input => languageNames[input.language])));
  return (
    <li className={cx('relative rounded-xl border px-4 py-3 transition-colors',
      active ? 'border-[1.5px] border-line bg-mint' : 'border-hairline bg-surface hover:border-[#B9C0B6] hover:bg-canvas',
      disabled && 'opacity-60')}>
      <button type="button" disabled={disabled} aria-pressed={active} onClick={onChoose}
        className="text-left text-sm font-semibold text-ink after:absolute after:inset-0 after:rounded-xl after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-line disabled:cursor-not-allowed">
        {scenario.name}
      </button>
      <p className="mt-1 text-[13px] leading-snug text-muted">{scenario.description}</p>
      <p className="mt-2 text-xs text-muted">
        {scenario.inputs.length} {scenario.inputs.length === 1 ? 'quote' : 'quotes'} · {formats.join(', ')} · {languages.join(', ')}
      </p>
    </li>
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
  const [tab, setTab] = useState('scenarios');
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
  const ready = decision?.status === 'ready_for_approval';
  const validInputs = Boolean(submission) || (inputs.length > 0 && inputs.every(input =>
    input.format === 'text' ? Boolean(input.text?.trim()) : Boolean(input.file || input.asset)));
  // A run opened from a tender (?run=) leads with the approval decision; a live run shows it within its results.
  const reviewingLinkedRun = Boolean(existingRun && runId === existingRun);
  const approval = run && decision?.recommendation && <ApprovalPanel run={run} ready={ready} reviewer={reviewer} setReviewer={setReviewer}
    confirmed={confirmed} setConfirmed={setConfirmed} reviewing={reviewing} review={action => void review(action)} />;
  const currentStage = run && running(run.state) && run.trace.length > 0 ? run.trace[run.trace.length - 1].stage : undefined;

  const results = run && <section aria-label="Scenario results" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="bt-h2">Results</h2>
      <div className="flex items-center gap-2 text-xs text-muted">
        <span className="font-mono">{run._id}</span>
        <StatusBadge status={run.state} />
      </div>
    </div>
    {running(run.state) && <Notice tone="ai" title="Evaluation in progress">
      {currentStage ? `Current stage: ${currentStage}` : 'Waiting for the first processing event.'}
    </Notice>}
    {run.error && <p role="alert" className="rounded-xl bg-danger-surface px-3.5 py-2.5 text-[13px] text-danger">{run.error}</p>}
    {decision && <>
      {!reviewingLinkedRun && approval}
      <DecisionSummary run={run} />
      {decision.quotes.length > 0 && <ExtractedQuotes quotes={decision.quotes} />}
      <div className="grid items-start gap-4 xl:grid-cols-2">
        <MatchingSummary quotes={decision.quotes} />
        <Outbox run={run} />
      </div>
      {decision.quotes.length > 0 && <div className="space-y-2">
        <h3 className="bt-h3">Evidence</h3>
        {decision.quotes.map(quote => <QuoteEvidence key={quote.input_id} run={run} quote={quote} />)}
      </div>}
    </>}
    <TraceView trace={run.trace} />
    {decision && <Disclosure title="Structured decision JSON" summary="Raw data">
      <Button size="sm" className="mb-3" icon={<Download className="h-4 w-4" />} onClick={() => downloadDecision(run)}>Download JSON</Button>
      <JsonBlock value={{ decision, outbox: run.outbox, review: run.review, receipt: run.receipt }} />
    </Disclosure>}
  </section>;

  return (
    <Page wide>
      <PageHeader title="AI Lab"
        description="Run supplier-quote scenarios through live models, inspect every model call, and review a simulated purchase order."
        meta={meta && <>
          <Badge tone="outline" dot={false}>Synthetic suppliers, WhatsApp and purchase orders</Badge>
          <Badge tone={meta.providers.sie ? 'green' : 'yellow'}>{meta.providers.sie ? 'SIE key configured' : 'SIE key missing'}</Badge>
          <Badge tone={meta.providers.groq ? 'green' : 'yellow'}>{meta.providers.groq ? 'Groq key configured' : 'Groq key missing'}</Badge>
          <span>{meta.dataset.suppliers} suppliers · {meta.dataset.products} products · {meta.dataset.tenders} tenders · {meta.dataset.historical_quotes} historical quotes</span>
        </>} />

      {error && <p role="alert" className="mb-4 rounded-xl bg-danger-surface px-3.5 py-2.5 text-[13px] text-danger">{error}</p>}

      <Tabs className="mb-6" ariaLabel="AI Lab views" value={tab} onChange={setTab} items={[
        { id: 'scenarios', label: 'Scenarios', icon: <Layers className="h-4 w-4" /> },
        { id: 'benchmarks', label: 'Benchmarks', icon: <FlaskConical className="h-4 w-4" />,
          badge: benchmark && running(benchmark.state) ? <Badge tone="lilac">Running</Badge> : undefined },
      ]} />

      {tab === 'benchmarks' && <BenchmarkPanel run={benchmark} busy={benchPoll} start={() => void startBenchmark()} />}

      {tab === 'scenarios' && <div className="space-y-6">
        {reviewingLinkedRun && <>
          {run?.submission && <Notice>Reviewing evaluation {existingRun} of submission {run.submission} for tender {run.linked_tender}.</Notice>}
          {!run && !error && <LoadingState label="Loading evaluation…" />}
          {approval}
        </>}

        <div className="grid items-start gap-6 lg:grid-cols-[320px_minmax(0,1fr)]">
          <Card className="p-4">
            <CardHeader title="Scenario library" description="Each scenario loads sample inputs you can edit." />
            {!meta && !error && <LoadingState className="py-6" />}
            <ul className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-1">
              {meta?.scenarios.map(scenario => <ScenarioCard key={scenario.id} scenario={scenario} active={selected?.id === scenario.id}
                disabled={busy || reviewing} onChoose={() => choose(scenario)} />)}
            </ul>
          </Card>

          {selected && <Card strong className="min-w-0 p-5 sm:p-6">
            <CardHeader icon={<FileText className="h-4 w-4" />} title={selected.name}
              description={meta?.tenders.find(tender => tender.id === selected.tender)?.title}
              actions={<Button size="sm" variant="ghost" icon={<RotateCcw className="h-4 w-4" />} onClick={() => choose(selected)} disabled={busy || reviewing}>Reset scenario</Button>} />
            {linkedTender && <Notice className="mt-4">Linked tender {linkedTender}{submission && ` · Submission ${submission}`}. Quotes are evaluated against this tender's own line items and documents.</Notice>}
            {!submission && <div className={cx('mt-4 grid gap-3', inputs.length > 1 && 'xl:grid-cols-3')}>
              {inputs.map((input, index) => <InputEditor key={`${editorVersion}-${index}-${input.format}`} input={input} index={index} disabled={busy || reviewing}
                update={updated => setInputs(current => current.map((item, i) => index === i ? updated : item))} />)}
            </div>}
            <div className="mt-5 flex flex-wrap items-center gap-3">
              <Button variant="primary" loading={busy} icon={<Activity className="h-4 w-4" />} disabled={!validInputs || busy || reviewing} onClick={() => void execute()}>
                {busy ? 'Processing live models…' : 'Run live scenario'}
              </Button>
              <span className="text-xs text-muted">Calls live models.</span>
            </div>
          </Card>}
        </div>

        {results}
      </div>}
    </Page>
  );
}
