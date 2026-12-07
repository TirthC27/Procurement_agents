import { useEffect, useRef, useState } from 'react';
import type { DailyCall } from '@daily-co/daily-js';
import { ArrowRight, FileAudio, Mic, PhoneCall, PhoneOff, RotateCw, ShieldCheck, Sparkles, Square, Upload } from 'lucide-react';
import { ValidatedNegotiation } from './procure/ValidatedNegotiation';
import { useAuth } from '../../contexts/AuthContext';
import { accessHeaders, API_ROOT } from '../../services/http';
import { Badge, Button, ButtonLink, Card, CardHeader, Field, Input, Notice, Page, PageHeader, Segmented, Select, Tone } from '../ui';
import { NegotiationResults } from './procure/NegotiationResults';
import { createLiveRelay, type LiveCheck } from './procure/liveNegotiation';
import { callSeconds, languageNames, type Config, type Language, type Mode, type VoiceRun } from './procure/types';

const API = API_ROOT;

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

const initials = (name?: string) => (name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map(part => part[0]?.toUpperCase()).join('');

export default function VendorCallingPage() {
  const linkedTender = new URLSearchParams(window.location.search).get('tender');
  const { user } = useAuth();
  const [config, setConfig] = useState<Config>();
  const [mode, setMode] = useState<Mode>(linkedTender ? 'validated' : 'note');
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
  const [liveChecks, setLiveChecks] = useState<LiveCheck[]>([]);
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
        setLiveChecks([]);
        // Every check_offer tool call is answered by the backend financial engine and spoken verbatim.
        const relay = createLiveRelay(next, result.run_id, check => setLiveChecks(current => [...current, check].slice(-8)));
        next.on('app-message', event => { void relay(event); });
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
  const supplierName = config?.suppliers.find(item => item.id === supplier)?.name;
  const tenderTitle = linkedTender ? config?.linked_tender?.title : context?.title;
  const callRun = run?.voice.mode === 'vapi-web-call' ? run : undefined;
  const duration = callSeconds(callRun?.voice.call);

  // Connection status is derived only from state the page already tracks; nothing is simulated.
  const callStatus: { tone: Tone; text: string } = callActive ? { tone: 'green', text: 'Connected' }
    : mode === 'call' && busy ? { tone: 'lilac', text: awaitingCall ? 'Checking the recording…' : 'Connecting…' }
    : awaitingCall ? { tone: 'yellow', text: 'Call ended · recording not yet processed' }
    : callRun && isProcessing ? { tone: 'lilac', text: 'Processing recording' }
    : callRun?.state === 'completed' ? { tone: 'green', text: 'Call processed' }
    : callRun?.state === 'failed' ? { tone: 'red', text: 'Call processing failed' }
    : config && !config.vapi_available ? { tone: 'outline', text: 'Calling unavailable' }
    : { tone: 'outline', text: 'Not connected' };

  return <Page>
    <PageHeader
      eyebrow="Procure OS"
      title="Supplier Negotiation"
      description="Negotiate price with a supplier by voice. Talk to the AI buyer live, or upload or record a supplier voice note. Every spoken offer is checked against the tender and procurement policy, and independently re-verified from the supplier's audio, before it can change a quotation."
      meta={<>
        <span className="inline-flex items-center gap-1.5">Tender <span className="font-semibold text-ink">{linkedTender ? `${linkedTender}${tenderTitle ? ` · ${tenderTitle}` : ''}` : (tenderTitle || '—')}</span></span>
        <span className="inline-flex items-center gap-1.5">Supplier <span className="font-semibold text-ink">{supplierName || '—'}</span></span>
        {linkedTender && <Badge tone="accent">Linked tender</Badge>}
      </>}
      actions={linkedTender && <ButtonLink to={`/tender-manager/${encodeURIComponent(linkedTender)}`} icon={<ArrowRight className="h-4 w-4" />}>Open tender comparison</ButtonLink>}
    />

    <Segmented className="mb-5" ariaLabel="Negotiation mode" value={mode} onChange={id => setMode(id as Mode)} items={[
      { id: 'validated', icon: <ShieldCheck className="h-4 w-4" />, label: <>Validated Live Negotiation</>, disabled: locked },
      { id: 'note', icon: <Mic className="h-4 w-4" />, label: <>Voice Note<span className="sr-only"> Mode</span></>, disabled: locked },
      { id: 'call', icon: <PhoneCall className="h-4 w-4" />, label: <>Live Vendor Calling<span className="sr-only"> Mode</span></>, disabled: locked },
    ]} />

    <div className="grid gap-5 lg:grid-cols-[minmax(300px,360px)_minmax(0,1fr)]">
      <Card as="section" className="h-fit p-5 sm:p-6">
        <CardHeader title="Negotiation setup" description="Who is negotiating, on which tender, in which language." />
        <div className="mt-5 space-y-4">
          <Field label="Synthetic supplier" htmlFor="po-supplier">
            <Select id="po-supplier" value={supplier} disabled={locked || (mode === 'note' && !!sample)} onChange={e => setSupplier(e.target.value)}>
              {config?.suppliers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </Select>
          </Field>
          {linkedTender ? <Field label="Tender" htmlFor="po-tender" hint="Linked from Tender Manager. Clauses are retrieved before calls and checked again after transcription.">
            <Input id="po-tender" disabled value={`${linkedTender} · ${config?.linked_tender?.title || ''}`} />
          </Field>
          : <Field label="Tender" htmlFor="po-tender">
            <Select id="po-tender" value={tender} disabled={locked || (mode === 'note' && !!sample)} onChange={e => setTender(e.target.value)}>
              {config?.tenders.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
            </Select>
          </Field>}
          <Field label="Supplier language" htmlFor="po-language">
            <Select id="po-language" value={language} disabled={locked || (mode === 'note' && !!sample)} onChange={e => setLanguage(e.target.value as Language)}>
              {Object.entries(languageNames).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
            </Select>
          </Field>
          {context && <div className="bt-well px-4 py-3">
            <p className="text-xs font-semibold text-muted">Tender scope</p>
            <p className="mt-1 text-[13px] text-ink">{context.items.length
              ? context.items.map(item => `${item.quantity} × ${item.name}`).join(', ')
              : (config?.linked_tender?.items_reason || 'No catalogue line items are recorded; they are derived from the indexed tender document during evaluation.')}</p>
          </div>}
          <label className="flex items-start gap-3 rounded-xl border-[1.5px] border-line px-4 py-3 text-[13px]">
            <input type="checkbox" className="mt-0.5 h-4 w-4 flex-shrink-0 accent-[#26372D]" checked={consent} disabled={locked}
              onChange={e => setConsent(e.target.checked)} />
            <span><span className="block font-semibold text-ink">Recording consent</span>
              <span className="text-muted">This is synthetic audio or all participants consent to recording and analysis.</span></span>
          </label>
        </div>
      </Card>

      <Card strong as="section" className="p-5 sm:p-7">
        {mode === 'validated' ? <ValidatedNegotiation supplier={supplier} supplierName={supplierName} language={language}
          linkedTender={linkedTender} consent={consent} />
        : mode === 'note' ? <>
          <CardHeader icon={<FileAudio className="h-[18px] w-[18px]" />} title="Supplier voice note"
            description="Choose one audio source. The supplier’s spoken prices and terms are extracted from it." />
          <div className="mt-6 grid gap-4 md:grid-cols-3">
            <div className="bt-well p-4">
              <Field label="Synthetic recording" htmlFor="po-sample" hint="Pre-recorded sample supplier calls.">
                <Select id="po-sample" value={sample} disabled={locked} onChange={e => selectSample(e.target.value)}>
                  <option value="">Choose a sample</option>
                  {Object.entries(config?.samples || {}).map(([name, item]) => <option value={name} key={name}>{languageNames[item.language]}</option>)}
                </Select>
              </Field>
            </div>
            <div className="bt-well p-4">
              <Field label={<span className="inline-flex items-center gap-1.5"><Upload className="h-3.5 w-3.5" /> Upload audio</span>} htmlFor="po-upload" hint="WAV, MP3, WebM or M4A.">
                <input id="po-upload" type="file" accept="audio/*,.webm,.m4a" disabled={locked}
                  className="block w-full text-[13px] text-muted file:mr-3 file:cursor-pointer file:rounded-btn file:border-[1.5px] file:border-line file:bg-surface file:px-3 file:py-1.5 file:text-[13px] file:font-semibold file:text-ink hover:file:bg-subtle disabled:opacity-45"
                  onChange={e => { if (e.target.files?.[0]) { setSample(''); setAudio(e.target.files[0]); } }} />
              </Field>
            </div>
            <div className="bt-well p-4">
              <p className="bt-label">Record voice note</p>
              {recording ? <Button variant="danger" className="w-full" onClick={() => recorder.current?.stop()} icon={<Square size={14} />}>Stop recording</Button>
                : <Button variant="secondary" className="w-full" disabled={locked || !consent} onClick={() => void startMic()} icon={<Mic size={16} />}>Record voice note</Button>}
              <p className="bt-hint">{recording ? 'Recording from your microphone. Stops automatically after 2 minutes.' : 'Uses your microphone. Needs recording consent.'}</p>
            </div>
          </div>

          <div className="mt-6 rounded-xl border border-hairline p-4 sm:p-5">
            {recording ? <p className="flex items-center gap-2 text-sm font-semibold text-ink"><span className="h-2.5 w-2.5 rounded-full bg-danger" aria-hidden /> Recording in progress</p>
              : (url || sample) ? <>
                <p className="text-[13px] font-semibold text-ink">Selected audio · <span className="font-normal text-muted">{audio ? audio.name : `Synthetic sample · ${config?.samples[sample] ? languageNames[config.samples[sample].language] : sample}`}</span></p>
                <audio className="mt-3 w-full" controls src={url || `${API}/voice-api/samples/${sample}`} />
              </>
              : <p className="py-3 text-center text-[13px] text-muted">No audio selected yet.</p>}
          </div>

          <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
            <p className="text-[13px] text-muted">{!consent ? 'Confirm recording consent to continue.' : !(audio || sample) ? 'Select, upload or record audio to continue.' : 'Ready to transcribe and evaluate.'}</p>
            <Button variant="primary" icon={<Sparkles className="h-4 w-4" />} loading={busy && !recording} disabled={locked || !consent || !(audio || sample)} onClick={() => void start()}>Transcribe and evaluate</Button>
          </div>
        </> : <>
          <CardHeader icon={<PhoneCall className="h-[18px] w-[18px]" />} title="Live vendor call"
            description="Role-play the selected synthetic supplier in a Vapi browser call. Groq negotiates live. SIE Whisper processes the speaker recordings after the call ends." />
          {config && config.vapi_configured && !config.vapi_ungated_allowed && <Notice className="mt-4" tone="warning" title="Disabled: no pre-speech validation">
            In this Vapi setup the hosted model speaks before BidTrust can check a price, so autonomous negotiation here is disabled. Use <b>Validated Live Negotiation</b>, where every reply passes the financial engine and SIE Qwen3Guard before it is spoken.</Notice>}
          {config && !config.vapi_configured && <Notice className="mt-4" tone="provider">Vapi browser calls need a configured private key and the local app.</Notice>}

          <div className="mt-6 flex flex-col items-center rounded-xl border border-hairline px-4 py-8 text-center">
            <span className="flex h-16 w-16 items-center justify-center rounded-full border-[1.5px] border-line bg-mint text-lg font-bold text-ink">{initials(supplierName)}</span>
            <p className="mt-3 text-lg font-bold text-ink">{supplierName || '—'}</p>
            <p className="text-[13px] text-muted">{supplier} · {languageNames[language]}</p>
            <div className="mt-3"><Badge tone={callStatus.tone}>{callStatus.text}</Badge></div>
            {duration != null && <p className="mt-2 text-[13px] text-muted bt-num">Call duration {duration.toFixed(1)} s</p>}
            <div className="mt-5 w-full max-w-sm" hidden={!callActive}>
              <p className="mb-1.5 text-xs font-semibold text-muted">AI buyer audio</p>
              <audio ref={callAudio} controls hidden={!callActive} aria-label="Live buyer audio" className="w-full" />
            </div>
            <div className="mt-6 flex flex-wrap justify-center gap-2">
              {!callActive && !awaitingCall && <Button variant="primary" icon={<PhoneCall className="h-4 w-4" />} loading={busy} disabled={locked || !consent || !config?.vapi_available} onClick={() => void start()}>Start browser call</Button>}
              {callActive && <Button variant="danger" icon={<PhoneOff className="h-4 w-4" />} onClick={() => void closeCall()}>End browser call</Button>}
              {!callActive && (awaitingCall || (run?.state === 'failed' && Boolean(run.voice.call))) &&
                <Button variant="secondary" icon={<RotateCw className="h-4 w-4" />} disabled={busy || isProcessing} onClick={() => void processCall()}>Process completed recording</Button>}
            </div>
            {!consent && !callActive && !awaitingCall && <p className="mt-3 text-[13px] text-muted">Confirm recording consent to start a call.</p>}
            {liveChecks.length > 0 && <ul className="mt-4 w-full max-w-md space-y-1.5 text-left text-[13px]" aria-label="Live price checks">
              {liveChecks.map((check, index) => <li key={index} className={check.ok ? 'text-ink' : 'text-butter-ink'}>
                <span className="font-semibold">{check.kind === 'offer' ? 'Backend price check' : 'Buyer figure corrected'}</span> · {check.text}</li>)}
            </ul>}
            <p className="mt-4 max-w-md text-xs text-muted">Your browser asks for microphone access when the call starts. During the call, an audio control for the buyer’s voice appears here.</p>
          </div>
        </>}

        <div className="mt-5 space-y-2 empty:hidden">
          {notice && <Notice tone="info">{notice}</Notice>}
          {(error || run?.error) && <Notice tone="error">{error || run?.error}</Notice>}
          {isProcessing && <Notice tone="ai">Processing audio and procurement checks…</Notice>}
        </div>
      </Card>
    </div>

    {run && <div className="mt-8"><NegotiationResults key={run._id} run={run} review={review} /></div>}
  </Page>;
}
