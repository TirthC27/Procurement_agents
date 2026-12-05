import { useEffect, useRef, useState } from 'react';
import type { DailyCall } from '@daily-co/daily-js';
import { Mic, PhoneCall, ReceiptText, Square } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { TraceView, type Trace } from '../demo/HackathonDemo';
import { evidenceRequest, TenderDocument, tenderApi, TenderFinding } from '../../services/tenderEvidence';
import { accessHeaders, API_ROOT } from '../../services/http';

type Language = 'en' | 'hi' | 'hinglish';
type Mode = 'note' | 'call';
type Config = {
  suppliers: { id: string; name: string }[];
  tenders: { id: string; title: string; items: { name: string; quantity: number }[] }[];
  samples: Record<string, { supplier: string; tender: string; language: Language }>;
  vapi_available: boolean;
  linked_tender: { id: string; title: string; items: { name: string; quantity: number }[]; items_reason: string | null } | null;
};
type Offer = { unit_price_inr: number; offer_type: string; speaker: string; evidence: string; binding: boolean;
  tax_included: boolean | null; condition: string | null };
type Price = {
  product: string | null; opening_inr: number | null; negotiated_inr: number | null;
  potential_savings_paise: number | null; opening_evidence: string | null; negotiated_evidence: string | null;
  potential_savings_gross_paise?: number | null; reduction_pct?: number | null; opening_source?: string | null;
  submitted_unit_net_inr?: number; negotiated_offer_type?: string | null; offers?: Offer[]; gst_pct?: number | null;
};
type Revision = { status: string; submission_id?: string; run_id?: string; revision_number?: number; original_submission?: string;
  original_reference?: string; revised_reference?: string; evaluation_status?: string; original_gross_paise?: number;
  revised_gross_paise?: number; savings_net_paise?: number; savings_gross_paise?: number; reduction_pct?: number; reason?: string };
type Transcript = { text: string; language?: string };
type VoiceRun = {
  _id: string; state: string; trace: Trace[]; error?: string;
  linked_tender?: string;
  voice: {
    mode: 'voice-note' | 'vapi-web-call';
    supplier_transcript?: Transcript; buyer_transcript?: Transcript; buyer_track_warning?: string;
    live_model?: string; live_transcriber?: string; processing_ms?: number;
    call?: { status: string; cost_usd?: number; vapi_transcript?: string; started_at?: string; ended_at?: string };
    commitments?: string[];
    submission?: string | null; submission_reference?: string | null;
    revision?: Revision; revision_note?: Revision;
    summary?: { prices: Price[]; potential_savings_paise: number | null; delivery_days: number | null; payment_days: number | null;
      potential_savings_gross_paise?: number | null; opening_gross_paise?: number | null; revised_gross_paise?: number | null;
      reduction_pct?: number | null };
  };
  decision?: {
    status: string; recommendation: { supplier: string; total_paise: number; items: {sku: string; quantity: number; unit: string}[] } | null;
    quotes: { input_id: string; matches: { query: string; selected: string | null; reason: string }[];
      tender_evidence?: { findings: TenderFinding[] };
      flags: { code: string; level: string; message: string; evidence: unknown }[];
      checks: { rule: string; passed: boolean | null; observed: unknown; required: unknown }[] }[];
  };
  outbox: { id: string; status: string; text: string; guard: { verdict: string; model: string } }[];
  receipt?: { id: string; total_paise: number };
};

const API = API_ROOT;
const card = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5';
const button = 'inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50';
const primary = `${button} bg-teal-700 text-white hover:bg-teal-800`;
const secondary = `${button} border border-slate-300 bg-white text-slate-800 hover:bg-slate-50`;
const field = 'mt-1 block w-full rounded-md border border-slate-300 bg-white p-2 text-sm';
const languageNames: Record<Language, string> = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const rupees = (amount: number | null | undefined) => amount == null ? '—' : currency.format(amount);
const paise = (amount: number | null | undefined) => rupees(amount == null ? null : amount / 100);
const label = (status: string) => status.replace(/_/g, ' ');

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { ...init, headers: accessHeaders((init?.headers || {}) as Record<string, string>) });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `Request failed (HTTP ${response.status}).`);
  }
  return response.json();
}

function post<T>(path: string, data?: object) {
  return api<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: data && JSON.stringify(data) });
}

function VoiceResults({ run, review }: { run: VoiceRun; review: (action: 'approve' | 'reject') => Promise<void> }) {
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [documents, setDocuments] = useState<TenderDocument[]>([]);
  useEffect(() => {
    if (run.linked_tender) void evidenceRequest<{ documents: TenderDocument[] }>(
      `/tenders/${encodeURIComponent(run.linked_tender)}/intelligence`,
    ).then(result => setDocuments(result.documents)).catch(() => undefined);
  }, [run.linked_tender]);
  const summary = run.voice.summary;
  const proposal = run.decision?.recommendation;
  const credits = run.trace.reduce((total, step) =>
    total + (step.status === 'completed' ? Number(step.usage?.credits_charged || 0) : 0), 0);
  const estimates = run.trace.flatMap(step => step.estimated_cost_usd == null ? [] : [step.estimated_cost_usd]);
  const verdict = run.decision?.status;
  return <>
    <section className={card}>
      <h2 className="text-lg font-semibold">Transcript</h2>
      {run.voice.supplier_transcript && <div className="mt-3">
        <h3 className="text-sm font-semibold">Supplier · SIE Whisper {run.voice.mode === 'vapi-web-call' ? 'post-call' : ''}</h3>
        <p className="mt-1 whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-sm">{run.voice.supplier_transcript.text}</p>
      </div>}
      {run.voice.buyer_transcript && <div className="mt-3">
        <h3 className="text-sm font-semibold">AI buyer · SIE Whisper post-call</h3>
        <p className="mt-1 whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-sm">{run.voice.buyer_transcript.text}</p>
      </div>}
      {run.voice.buyer_track_warning && <p className="mt-2 text-sm text-amber-800">{run.voice.buyer_track_warning}</p>}
      {run.voice.call?.vapi_transcript && <details className="mt-3 text-sm">
        <summary className="cursor-pointer font-semibold">Vapi live transcript · turn order</summary>
        <p className="mt-2 whitespace-pre-wrap rounded-lg bg-slate-50 p-3">{run.voice.call.vapi_transcript}</p>
      </details>}
      {!run.voice.supplier_transcript && <p className="mt-2 text-sm text-slate-600">The SIE transcript will appear after the audio is processed.</p>}
    </section>
    {summary && <section className={card}>
      <h2 className="text-lg font-semibold">Negotiation summary</h2>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[480px] text-left text-sm">
          <thead className="bg-slate-50"><tr>{['Product', 'Opening / unit', 'Final / unit', 'Savings before GST', 'Savings incl. GST'].map(x => <th className="p-2" key={x}>{x}</th>)}</tr></thead>
          <tbody>{summary.prices.map((price, index) => <tr className="border-b border-slate-100" key={index}>
            <td className="p-2">{price.product || 'Unclear'}{(price.opening_evidence || price.negotiated_evidence) && <details>
              <summary className="cursor-pointer text-xs text-teal-800">Spoken evidence</summary>
              <p className="max-w-xs text-xs text-slate-600">{price.opening_evidence}</p>
              <p className="max-w-xs text-xs text-slate-600">{price.negotiated_evidence}</p>
            </details>}</td>
            <td className="p-2">{rupees(price.submitted_unit_net_inr ?? price.opening_inr)}
              {price.opening_source && <span className="block text-xs text-slate-500">{price.opening_source}</span>}</td>
            <td className="p-2">{rupees(price.negotiated_inr)}
              {price.negotiated_offer_type && <span className="block text-xs text-slate-500">{label(price.negotiated_offer_type)} supplier offer</span>}</td>
            <td className="p-2">{paise(price.potential_savings_paise)}</td>
            <td className="p-2">{paise(price.potential_savings_gross_paise)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="mt-3 text-sm" data-testid="savings-line">Potential savings before GST {paise(summary.potential_savings_paise)} · including GST {paise(summary.potential_savings_gross_paise)}
        {summary.reduction_pct != null && ` · ${summary.reduction_pct}% lower`}
        {summary.opening_gross_paise != null && ` · gross ${paise(summary.opening_gross_paise)} → ${paise(summary.revised_gross_paise)}`}
        {' '}· Delivery {summary.delivery_days ?? '—'} days · Payment {summary.payment_days ?? '—'} days</p>
      {summary.potential_savings_paise == null && <p className="mt-1 text-xs text-slate-600">Savings appear when a supplier-established revised price, the quantity, GST rate and both tax bases are supported by the recording or the linked quotation.</p>}
      {summary.prices.some(price => price.offers?.length) && <details className="mt-3 text-sm" open>
        <summary className="cursor-pointer font-semibold">Price offers in the conversation</summary>
        <ul className="mt-1 space-y-1">{summary.prices.flatMap(price => price.offers || []).map((offer, index) =>
          <li key={index} className="text-xs" data-testid="voice-offer">{rupees(offer.unit_price_inr)} · {label(offer.offer_type)} · {offer.speaker}
            {offer.tax_included != null && ` · ${offer.tax_included ? 'incl.' : 'excl.'} GST`} · {offer.binding ? 'binding supplier offer' : 'not a commitment'}
            <span className="text-slate-500"> · “{offer.evidence}”</span></li>)}</ul>
      </details>}
      <h3 className="mt-3 text-sm font-semibold">Extracted supplier commitments</h3>
      {run.voice.commitments?.length ? <ul className="ml-4 mt-1 list-disc space-y-1 text-sm">{run.voice.commitments.map((item, index) => <li key={index}>{item}</li>)}</ul>
        : <p className="mt-1 text-sm text-slate-600">No verbatim commitment extracted.</p>}
    </section>}
    {run.linked_tender && run.state === 'completed' && <section className={card} data-testid="tender-link">
      <h2 className="text-lg font-semibold">Tender submission link</h2>
      {run.voice.submission ? <p className="mt-2 text-sm">Negotiated against submission {run.voice.submission}
        {run.voice.submission_reference && ` (${run.voice.submission_reference})`} on tender {run.linked_tender}. The original quotation is preserved.</p>
        : <p className="mt-2 text-sm">This supplier has no submission on tender {run.linked_tender}; no revised quotation was created.</p>}
      {run.voice.revision && <div className="mt-2 rounded-lg bg-teal-50 p-3 text-sm" data-testid="revision-created">
        <p className="font-semibold">Revised quotation {run.voice.revision.revised_reference} · submission {run.voice.revision.submission_id}</p>
        <p>Evaluation {label(run.voice.revision.evaluation_status || 'pending')} · {paise(run.voice.revision.original_gross_paise)} → {paise(run.voice.revision.revised_gross_paise)}
          {run.voice.revision.savings_net_paise != null && ` · saves ${paise(run.voice.revision.savings_net_paise)} before GST and ${paise(run.voice.revision.savings_gross_paise)} including GST (${run.voice.revision.reduction_pct}%)`}</p>
        <a className="text-teal-800 underline" href={`/tender-manager/${encodeURIComponent(run.linked_tender)}`}>Open the tender comparison</a>
      </div>}
      {run.voice.revision_note && <p className="mt-2 text-sm text-amber-800" data-testid="revision-not-created">No revised quotation: {run.voice.revision_note.reason}</p>}
    </section>}
    {verdict && <section className={card}>
      <h2 className="text-lg font-semibold">Procurement decision · {label(verdict)}</h2>
      {run.decision?.quotes.flatMap(quote => quote.matches).map((match, index) =>
        <p key={index} className="mt-2 text-sm">{match.query} → <strong>{match.selected || 'Clarification needed'}</strong> · {match.reason}</p>)}
      <h3 className="mt-3 text-sm font-semibold">Risk and compliance</h3>
      {run.decision?.quotes.flatMap(quote => quote.tender_evidence?.findings || []).map((finding, index) =>
        <div key={index} className="mt-2 rounded border p-2 text-sm">
          <p className="font-medium">{finding.topic} · {finding.status}</p>
          <p>{finding.finding}</p>
          {finding.evidence.map((source, position) => {
            const doc = documents.find(item => item.document_id === source.document_id);
            return <p key={position}>{doc && <a className="text-teal-800 underline" target="_blank" rel="noreferrer"
              href={`${tenderApi}${doc.url}#page=${source.page}`}>Page {source.page}</a>} · {source.quote}</p>;
          })}
        </div>)}
      {run.decision?.quotes.flatMap(quote => quote.flags).map((flag, index) => <details key={index} className="mt-2 rounded-lg bg-amber-50 p-2 text-sm">
        <summary className="cursor-pointer">{label(flag.level)} · {flag.message}</summary>
        <pre className="mt-1 whitespace-pre-wrap break-words text-xs">{JSON.stringify(flag.evidence, null, 2)}</pre>
      </details>)}
      {run.decision?.quotes.flatMap(quote => quote.checks).map((check, index) => <p className="mt-1 text-sm" key={index}>
        {check.passed == null ? 'Unverified' : check.passed ? 'Passed' : 'Failed'} · {check.rule}
      </p>)}
      {proposal && <div className="mt-4 rounded-lg bg-teal-50 p-3">
        <h3 className="font-semibold">Simulated quotation · {proposal.supplier} · {paise(proposal.total_paise)}</h3>
        {proposal.items.map((item, index) => <p className="text-sm" key={index}>{item.sku} · {item.quantity} {item.unit}</p>)}
        {verdict === 'ready_for_approval' && run.voice.revision && <p className="mt-2 text-sm text-teal-900">
          This negotiation is linked to the tender. Approve the revised quotation in the tender's Award Decision, not here.</p>}
        {verdict === 'ready_for_approval' && !run.voice.revision && <>
          <label className="my-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> I reviewed the supplier's evidence and approve or reject only a simulated purchase order.</label>
          <div className="flex flex-wrap gap-2">
            {(['approve', 'reject'] as const).map(action => <button className={action === 'approve' ? primary : secondary}
              disabled={!confirmed || busy} key={action} onClick={() => {
                setBusy(true);
                void review(action).finally(() => setBusy(false));
              }}>{action === 'approve' ? 'Approve simulated order' : 'Reject recommendation'}</button>)}
          </div>
        </>}
        {run.receipt && <p className="mt-2 flex items-center gap-2 text-sm font-semibold"><ReceiptText size={16} /> Simulated receipt {run.receipt.id} · {paise(run.receipt.total_paise)}</p>}
      </div>}
      {!proposal && <p className="mt-3 text-sm">Approval stays unavailable until the evidence and policy checks pass.</p>}
      <h3 className="mt-4 text-sm font-semibold">Guarded simulated notices</h3>
      {run.outbox.map(item => <div className="mt-2 rounded-lg border border-slate-200 p-2 text-sm" key={item.id}>
        <p className="font-medium">{label(item.status)} · guard {item.guard.verdict}</p><p>{item.text}</p>
      </div>)}
      <details className="mt-4 text-sm"><summary className="cursor-pointer font-semibold">Structured quotation and decision JSON</summary>
        <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify({ summary, decision: run.decision, receipt: run.receipt }, null, 2)}</pre>
      </details>
    </section>}
    <section className={card}>
      <h2 className="text-lg font-semibold">Processing and cost</h2>
      <div className="mt-2 space-y-1 text-sm">
        {run.voice.processing_ms != null && <p>Post-call or voice-note processing · {(run.voice.processing_ms / 1000).toFixed(2)} s wall time</p>}
        {run.voice.call?.started_at && run.voice.call.ended_at && <p>Live call duration · {((Date.parse(run.voice.call.ended_at) - Date.parse(run.voice.call.started_at)) / 1000).toFixed(1)} s</p>}
        {run.voice.live_model && <p>Live call · Groq {run.voice.live_model} · {run.voice.live_transcriber}</p>}
        {run.voice.call?.cost_usd != null && <p>Vapi-reported call cost · US${run.voice.call.cost_usd.toFixed(5)}</p>}
        {credits > 0 && <p>SIE provider-reported credits · {credits.toLocaleString()}</p>}
        {estimates.length > 0 && <p>List-price estimate for {estimates.length} metered steps · US${estimates.reduce((a, b) => a + b, 0).toFixed(6)}</p>}
      </div>
    </section>
    <TraceView trace={run.trace} />
  </>;
}

export default function VendorCallingPage() {
  const linkedTender = new URLSearchParams(window.location.search).get('tender');
  const { user } = useAuth();
  const [config, setConfig] = useState<Config>();
  const [mode, setMode] = useState<Mode>('note');
  const [supplier, setSupplier] = useState('SUP-01');
  const [tender, setTender] = useState('DEMO-RFQ-01');
  const [language, setLanguage] = useState<Language>('en');
  const [sample, setSample] = useState('');
  const [audio, setAudio] = useState<File>();
  const [url, setUrl] = useState('');
  const [consent, setConsent] = useState(false);
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [runId, setRunId] = useState('');
  const [callActive, setCallActive] = useState(false);
  const [run, setRun] = useState<VoiceRun>();
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const recorder = useRef<MediaRecorder>();
  const capture = useRef<MediaStream>();
  const recordingTimer = useRef<number>();
  const browserCall = useRef<DailyCall>();
  const callAudio = useRef<HTMLAudioElement>(null);
  const callCheck = useRef<AbortController>();
  const isProcessing = Boolean(runId && (!run || ['queued', 'running', 'creating'].includes(run.state)));

  useEffect(() => {
    let disposed = false;
    api<Config>(`/voice-api/config${linkedTender ? `?tender=${encodeURIComponent(linkedTender)}` : ''}`).then(value => { if (!disposed) setConfig(value); })
      .catch(failure => { if (!disposed) setError(failure.message); });
    return () => {
      disposed = true;
      if (recorder.current) recorder.current.onstop = null;
      capture.current?.getTracks().forEach(track => track.stop());
      void browserCall.current?.destroy();
      callCheck.current?.abort();
      window.clearTimeout(recordingTimer.current);
    };
  }, []);

  useEffect(() => {
    if (!audio) { setUrl(''); return; }
    const objectUrl = URL.createObjectURL(audio);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [audio]);

  useEffect(() => {
    if (!runId) return;
    let disposed = false;
    let timer = 0;
    async function poll() {
      try {
        const value = await api<VoiceRun>(`/demo-api/runs/${runId}`);
        if (!disposed) setRun(value);
      } catch (failure) {
        if (!disposed) setError(failure instanceof Error ? failure.message : 'Could not read the run.');
      } finally {
        if (!disposed) timer = window.setTimeout(poll, 1400);
      }
    }
    void poll();
    return () => { disposed = true; window.clearTimeout(timer); };
  }, [runId]);

  function selectSample(name: string) {
    setSample(name);
    setAudio(undefined);
    const defaults = config?.samples[name];
    if (!defaults) return;
    setSupplier(defaults.supplier);
    if (!linkedTender) setTender(defaults.tender);
    setLanguage(defaults.language);
  }

  async function startMic() {
    setError('');
    setBusy(true);
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
        throw new Error('Microphone recording requires a browser with MediaRecorder and a secure origin.');
      }
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      capture.current = stream;
      const mime = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4'].find(type => MediaRecorder.isTypeSupported(type));
      const next = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      const chunks: Blob[] = [];
      next.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      next.onstop = () => {
        stream.getTracks().forEach(track => track.stop());
        capture.current = undefined;
        window.clearTimeout(recordingTimer.current);
        const type = next.mimeType || chunks[0]?.type || 'audio/webm';
        const suffix = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm';
        setSample('');
        setAudio(new File(chunks, `supplier-note.${suffix}`, { type }));
        setRecording(false);
      };
      recorder.current = next;
      next.start();
      setRecording(true);
      recordingTimer.current = window.setTimeout(() => { if (next.state === 'recording') next.stop(); }, 120000);
    } catch (failure) {
      capture.current?.getTracks().forEach(track => track.stop());
      setError(failure instanceof Error ? failure.message : 'Microphone unavailable.');
    } finally { setBusy(false); }
  }

  async function start() {
    setBusy(true);
    setError('');
    setNotice('');
    setRun(undefined);
    setRunId('');
    try {
      if (mode === 'call') {
        const { default: Daily } = await import('@daily-co/daily-js');
        const microphone = await navigator.mediaDevices.getUserMedia({ audio: true });
        microphone.getTracks().forEach(track => track.stop());
        const next = Daily.createCallObject({ audioSource: true, videoSource: false, startAudioOff: false, startVideoOff: true });
        browserCall.current = next;
        next.on('track-started', event => {
          if (!event || event.participant?.local || event.track.kind !== 'audio') return;
          const track = event.track;
          const element = callAudio.current;
          if (track && element && (element.srcObject as MediaStream | null)?.getAudioTracks()[0] !== track) {
            element.srcObject = new MediaStream([track]);
            void element.play().catch(() => setNotice('Use the call audio controls to play the buyer’s voice.'));
          }
          next.sendAppMessage('playable');
        });
        next.on('left-meeting', () => {
          if (browserCall.current === next) void closeCall();
        });
        const result = await post<{ run_id: string; join_url: string }>('/voice-api/calls', {
          supplier, tender, language, consent, linked_tender: linkedTender,
        });
        setRunId(result.run_id);
        await next.join({ url: result.join_url });
        setCallActive(true);
      } else {
        const form = new FormData();
        Object.entries({ supplier, tender, language, sample, consent: String(consent) }).forEach(([key, value]) => form.set(key, value));
        if (linkedTender) form.set('linked_tender', linkedTender);
        if (audio) form.set('audio', audio);
        const result = await api<{ run_id: string }>('/voice-api/notes', { method: 'POST', body: form });
        setRunId(result.run_id);
      }
    } catch (failure) {
      if (mode === 'call') await closeCall();
      setError(failure instanceof Error ? failure.message : 'Could not start voice processing.');
    } finally { setBusy(false); }
  }

  async function closeCall() {
    const active = browserCall.current;
    browserCall.current = undefined;
    if (callAudio.current) callAudio.current.srcObject = null;
    setCallActive(false);
    if (active) {
      try {
        if (active.meetingState() === 'joined-meeting') await active.leave();
      } finally {
        await active.destroy();
      }
    }
  }

  async function processCall() {
    setBusy(true);
    setError('');
    const check = new AbortController();
    callCheck.current = check;
    try {
      for (let attempt = 0; attempt < 12 && !check.signal.aborted; attempt += 1) {
        const result = await api<{ state: string; call_status?: string }>(`/voice-api/calls/${runId}/process`, {
          method: 'POST', signal: check.signal,
        });
        if (result.state !== 'awaiting_call') {
          setNotice('The completed recording is queued for SIE post-call analysis.');
          return;
        }
        setNotice('Waiting for Vapi to finalize the browser call…');
        await new Promise(resolve => window.setTimeout(resolve, 3000));
      }
      if (!check.signal.aborted) setNotice('Vapi is still finalizing the call. Try processing the recording again.');
    } catch (failure) {
      if (!check.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not process the call.');
    } finally {
      if (!check.signal.aborted) setBusy(false);
    }
  }

  async function review(action: 'approve' | 'reject') {
    setError('');
    try {
      setRun(await post<VoiceRun>(`/demo-api/runs/${runId}/review`, { action, confirmed: true, reviewer: user?.fullName || 'Demo reviewer' }));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not save approval.');
    }
  }

  const awaitingCall = mode === 'call' && run?.state === 'awaiting_call';
  const locked = busy || recording || isProcessing || callActive || awaitingCall;
  const context = linkedTender ? config?.linked_tender : config?.tenders.find(item => item.id === tender);
  return <main className="mx-auto max-w-6xl space-y-4 px-4 py-6 text-slate-900 sm:px-6">
    <header className="rounded-xl bg-[#123739] p-5 text-white sm:p-6">
      <h1 className="text-2xl font-semibold">Vendor voice intelligence</h1>
      {linkedTender && <p className="text-sm text-teal-800">Linked tender {linkedTender}. Clauses are retrieved before calls and checked again after transcription.</p>}
      <p className="mt-2 max-w-3xl text-sm text-teal-50">Evaluate synthetic supplier speech through SIE Whisper, catalogue matching, procurement policy, and human approval.</p>
    </header>
    <section className={card}>
      <div className="flex flex-wrap gap-2">
        <button className={mode === 'note' ? primary : secondary} aria-pressed={mode === 'note'} disabled={locked}
          onClick={() => setMode('note')}><Mic size={16} /> Voice Note Mode</button>
        <button className={mode === 'call' ? primary : secondary} aria-pressed={mode === 'call'} disabled={locked}
          onClick={() => setMode('call')}><PhoneCall size={16} /> Live Vendor Calling Mode</button>
      </div>
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <label className="text-sm font-medium">Synthetic supplier<select className={field} value={supplier} disabled={locked || (mode === 'note' && !!sample)} onChange={e => setSupplier(e.target.value)}>
          {config?.suppliers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        {linkedTender ? <label className="text-sm font-medium">Tender<input className={field} disabled value={`${linkedTender} · ${config?.linked_tender?.title || ''}`} /></label>
        : <label className="text-sm font-medium">Tender<select className={field} value={tender} disabled={locked || (mode === 'note' && !!sample)} onChange={e => setTender(e.target.value)}>
          {config?.tenders.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select></label>}
        <label className="text-sm font-medium">Supplier language<select className={field} value={language} disabled={locked || (mode === 'note' && !!sample)} onChange={e => setLanguage(e.target.value as Language)}>
          {Object.entries(languageNames).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
        </select></label>
      </div>
      {context && <p className="mt-2 text-sm text-slate-600">Tender scope · {context.items.length
        ? context.items.map(item => `${item.quantity} × ${item.name}`).join(', ')
        : (config?.linked_tender?.items_reason || 'No catalogue line items are recorded; they are derived from the indexed tender document during evaluation.')}</p>}
      <label className="mt-4 flex items-center gap-2 text-sm"><input type="checkbox" checked={consent} disabled={locked}
        onChange={e => setConsent(e.target.checked)} /> This is synthetic audio or all participants consent to recording and analysis.</label>
      {mode === 'note' ? <div className="mt-4 space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm">Synthetic recording<select className={field} value={sample} disabled={locked} onChange={e => selectSample(e.target.value)}>
            <option value="">Choose a sample</option>
            {Object.entries(config?.samples || {}).map(([name, item]) => <option value={name} key={name}>{languageNames[item.language]}</option>)}
          </select></label>
          <label className="text-sm">Upload audio<input type="file" accept="audio/*,.webm,.m4a" disabled={locked} className={field}
            onChange={e => { if (e.target.files?.[0]) { setSample(''); setAudio(e.target.files[0]); } }} /></label>
          {recording ? <button className={secondary} onClick={() => recorder.current?.stop()}><Square size={14} /> Stop recording</button>
            : <button className={secondary} disabled={locked || !consent} onClick={() => void startMic()}><Mic size={16} /> Record voice note</button>}
        </div>
        {(url || sample) && <audio controls src={url || `${API}/voice-api/samples/${sample}`} />}
        <button className={primary} disabled={locked || !consent || !(audio || sample)} onClick={() => void start()}>Transcribe and evaluate</button>
      </div> : <div className="mt-4 space-y-3">
        <p className="text-sm text-slate-600">Role-play the selected synthetic supplier in a Vapi browser call. Groq negotiates live. SIE Whisper processes the speaker recordings after the call ends.</p>
        {config && !config.vapi_available && <p className="text-sm text-amber-800">Vapi browser calls need a configured private key and the local app.</p>}
        <div className="flex flex-wrap gap-2">
          {!callActive && !awaitingCall && <button className={primary} disabled={locked || !consent || !config?.vapi_available} onClick={() => void start()}>Start browser call</button>}
          {callActive && <button className={primary} onClick={() => void closeCall()}>End browser call</button>}
          {!callActive && (awaitingCall || (run?.state === 'failed' && Boolean(run.voice.call))) &&
            <button className={secondary} disabled={busy || isProcessing} onClick={() => void processCall()}>Process completed recording</button>}
        </div>
        <audio ref={callAudio} controls hidden={!callActive} aria-label="Live buyer audio" />
      </div>}
      {notice && <p role="status" className="mt-3 text-sm text-slate-700">{notice}</p>}
      {(error || run?.error) && <p role="alert" className="mt-3 text-sm text-red-800">{error || run?.error}</p>}
      {isProcessing && <p role="status" className="mt-3 text-sm font-medium">Processing audio and procurement checks…</p>}
    </section>
    {run && <VoiceResults key={run._id} run={run} review={review} />}
  </main>;
}
