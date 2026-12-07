import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Gauge, Mic, PhoneOff, ShieldCheck } from 'lucide-react';
import { accessHeaders, API_ROOT, formatPaise } from '../../../services/http';
import { Badge, Button, CardHeader, Disclosure, Notice } from '../../ui';
import type { Language } from './types';
import { CAPTURE_RATE, dbfs, expectedSpeechMs, openCapture, PcmPlayer, ProviderError, rmsOf, Vad, wav, type Capture, type Playback, type Segment } from './voiceAudio';
import { ListenSocket, streamUrl, type StreamEvent } from './voiceStream';

/**
 * Validated live negotiation with the BidTrust conversational agent.
 *
 * Supplier microphone -> AudioWorklet capture (16 kHz) -> 80 ms PCM frames over a WebSocket -> backend -> Deepgram Flux
 * (English) or Nova-3 (Hindi, Hinglish), which detects the supplier's turns. At each end of turn the backend holds the
 * transcript and gives the browser a token; the browser submits it -> Superlinked conversational agent -> financial,
 * provenance, policy and authority checks -> pronunciation normalization -> SIE Qwen3Guard -> approved reply. The browser
 * then streams that exact approved reply as Deepgram Aura-2 audio from the backend (it never sends text to be spoken).
 * If streaming is unavailable, the echo-aware VAD uploads one utterance at a time instead (Deepgram Nova-3, then SIE).
 *
 * Turn synchronization: supplier turns are numbered; a reply is spoken only if no newer supplier speech started after its
 * turn ended, otherwise it is cancelled unspoken and the server is told. Interruptions: the local VAD lowers the buyer's
 * volume at once, and Deepgram's confirmation of supplier words (not the buyer's own words leaking back) stops it; the
 * server records how much of the reply was actually heard.
 */
type Check = { status: string; issues?: string[] };
type Approved = {
  response_id: string; approved: boolean; fail_closed: boolean; text: string; speech?: string; sha256: string | null;
  speech_sha256?: string | null; state_version: number; action?: string; checks?: Record<string, Check>;
  blocked_candidate?: { reason: string[] }; agent?: { model?: string; provider?: string; repair?: string | null; fallback?: string | null } | null;
};
type Entry = { role: 'buyer' | 'supplier' | 'system'; text: string; at: string; meta?: string; ok?: boolean; responseId?: string;
  checks?: Record<string, Check>; blocked?: string[]; delivery?: string };
type Session = any;
type Phase = 'idle' | 'starting' | 'listening' | 'hearing' | 'processing' | 'speaking' | 'interrupted' | 'reconnecting' | 'verifying' | 'ended';
type Diag = { contextRate?: number; settings?: MediaTrackSettings; device?: string; capture?: string; level: number;
  lastSegmentMs?: number; lastVoicedMs?: number; lastPeak?: number; lastClipped?: number; dropped: number; ignored: number;
  lastIgnored?: string; echoGain?: number };
type Turn = { turnId?: string; seq: number; endpointMs: number; roundTripMs?: number; server?: Record<string, any>;
  stt?: string; agent?: string; firstAudioMs?: number | null; playback?: string; cancelled?: string; ttsModel?: string | null;
  ttsVoice?: string | null; ttsCached?: boolean; providerError?: string; latencyMs?: number | null; transport?: string; draft?: boolean };
type Timing = { speechEndAt: number | null; eotMs: number | null; transport: 'stream' | 'upload' };
type VoiceConfig = { stt: { provider: string; model: string; fallback?: string | null; streaming?: boolean }; agent: { architecture: string; primary: string | null; fallback: string | null };
  guard: { provider: string; model: string }; tts: { provider: string; model: string | null; voice_id: string | null; configured: boolean } };

const CHECK_LABEL: Record<string, string> = { grounding: 'Context', financial: 'Financial', policy: 'Tender policy', authority: 'Authority', guard: 'SIE Guard' };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_ROOT}${path}`, { ...init, headers: accessHeaders((init?.headers || {}) as Record<string, string>) });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(body.error || `HTTP ${response.status}`), { body, status: response.status });
  return body as T;
}
const json = (body: unknown) => ({ method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } });

async function digest(text: string) {
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(hash)].map(value => value.toString(16).padStart(2, '0')).join('');
}
const inr = (value?: string | number | null) => (value == null ? '—' : `₹${Number(value).toLocaleString('en-IN')}`);
const short = (model?: string | null) => (model ? model.split('/').pop() : '—');

function CheckChips({ checks }: { checks?: Record<string, Check> }) {
  if (!checks) return null;
  return (
    <span className="mt-1 flex flex-wrap gap-1" data-testid="check-chips">
      {Object.entries(CHECK_LABEL).map(([key, label]) => {
        const status = checks[key]?.status || 'not_run';
        const ok = ['verified', 'safe'].includes(status);
        const na = status === 'not_applicable';
        const text = ok ? '✓' : na ? 'N/A' : status === 'not_run' ? 'not run' : '✗';
        return <span key={key} data-check={key} data-status={status} title={(checks[key]?.issues || []).join(' ') || status}
          className={`rounded-full border px-2 py-0.5 text-[11px] ${ok ? 'border-[#B9DCC0] bg-[#EEF8F0] text-[#245A2B]' : na ? 'border-hairline text-muted' : 'border-[#F2C2C2] bg-[#FDF1F1] text-danger'}`}>
          {label} {text}</span>;
      })}
    </span>
  );
}

export function ValidatedNegotiation({ supplier, supplierName, language, linkedTender, consent }: {
  supplier: string; supplierName?: string; language: Language; linkedTender: string | null; consent: boolean;
}) {
  const [session, setSession] = useState<Session>();
  const [entries, setEntries] = useState<Entry[]>([]);
  const [phase, setPhaseState] = useState<Phase>('idle');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [turn, setTurn] = useState<Turn>();
  const [last, setLast] = useState<{ interpretation?: any; check?: any }>({});
  const [diag, setDiag] = useState<Diag>({ level: -120, dropped: 0, ignored: 0 });
  const [micCheck, setMicCheck] = useState<{ text: string; ok: boolean; level?: number } | null>(null);
  const [voiceConfig, setVoiceConfig] = useState<VoiceConfig>();
  const stream = useRef<MediaStream>();
  const capture = useRef<Capture>();
  const player = useRef<PcmPlayer>();
  const vad = useRef<Vad>();
  const queue = useRef<Promise<void>>(Promise.resolve());
  const version = useRef(0);
  const sessionId = useRef<string>();
  const active = useRef(false);
  const captureSeq = useRef(0);          // number of supplier utterances that have started
  const speakingId = useRef<string | null>(null);
  const echoTailUntil = useRef(0);
  const levelTick = useRef(0);
  const phaseRef = useRef<Phase>('idle');
  const listen = useRef<ListenSocket>();
  const streaming = useRef(false);        // Deepgram streaming turns (false = VAD upload fallback)
  const supplierActive = useRef(false);   // a Deepgram turn with confirmed supplier words is in progress
  const duckTimer = useRef<number>();
  const [live, setLive] = useState('');   // live partial transcript of the current supplier turn
  const [transport, setTransport] = useState<string>('');
  const ttsProvider = useRef('Deepgram');
  const bargeInSource = useRef<string>();

  function setPhase(next: Phase) { phaseRef.current = next; setPhaseState(next); }

  useEffect(() => {
    return () => { active.current = false; teardown(); window.speechSynthesis?.cancel(); };
  }, []);

  useEffect(() => {
    request<VoiceConfig>(`/voice-api/negotiations/voice-config?language=${language}`).then(setVoiceConfig).catch(() => undefined);
  }, [language]);

  useEffect(() => {
    if (!session?._id || !['verifying', 'ended'].includes(phase)) return;
    if (session.verification?.state === 'completed') { if (phase === 'verifying') setPhase('ended'); return; }
    const timer = window.setInterval(async () => {
      const value = await request<Session>(`/voice-api/negotiations/${session._id}`).catch(() => null);
      if (value) setSession(value);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [session?._id, session?.verification?.state, phase]);

  function teardown() {
    listen.current?.close();
    listen.current = undefined;
    streaming.current = false;
    supplierActive.current = false;
    window.clearTimeout(duckTimer.current);
    player.current?.close();
    player.current = undefined;
    capture.current?.close();
    capture.current = undefined;
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = undefined;
  }

  function add(entry: Entry) { setEntries(current => [...current, entry]); }
  function annotate(responseId: string, patch: Partial<Entry>) {
    setEntries(current => current.map(entry => (entry.responseId === responseId ? { ...entry, ...patch } : entry)));
  }

  function report(response: Approved, body: object) {
    return request(`/voice-api/negotiations/${sessionId.current}/spoken`, json({
      response_id: response.response_id, sha256: response.sha256, text: response.text,
      speech: response.speech ?? response.text, speech_sha256: response.speech_sha256 ?? response.sha256, ...body,
    })).catch(() => undefined);
  }


  async function speak(response: Approved, seq: number, timing?: Timing) {
    if (!response.approved || !response.text) {
      add({ role: 'buyer', text: 'No speech: the reply could not be validated.', at: new Date().toISOString(), ok: false, checks: response.checks });
      return;
    }
    const speechText = response.speech ?? response.text;
    // Defence in depth: only text whose hash equals the approved hashes is shown and spoken.
    if ((response.sha256 && await digest(response.text) !== response.sha256)
        || (response.speech_sha256 && await digest(speechText) !== response.speech_sha256)) {
      add({ role: 'buyer', text: 'Blocked: the reply text did not match its approved hash.', at: new Date().toISOString(), ok: false });
      return;
    }
    add({ role: 'buyer', text: response.text, at: new Date().toISOString(), ok: !response.fail_closed, responseId: response.response_id,
      checks: response.checks, blocked: response.blocked_candidate?.reason,
      meta: response.fail_closed ? 'fixed pre-validated fallback' : response.agent?.fallback ? 'deterministic engine' : response.agent?.model ? `agent · ${short(response.agent.model)}` : undefined });
    const supplierTalking = streaming.current ? supplierActive.current : !!vad.current?.speaking;
    // The closing message ends the call: later supplier words cannot change it, so it is still spoken (a supplier
    // talking over it still interrupts it).
    const closing = (response.action || '').startsWith('close');
    if (!closing && (captureSeq.current > seq || supplierTalking)) {
      // Supplier speech started after this turn: the reply is obsolete and is never spoken.
      annotate(response.response_id, { delivery: 'not spoken: newer supplier speech' });
      setTurn(current => (current ? { ...current, cancelled: 'cancelled before playback (newer supplier speech)' } : current));
      await report(response, { phase: 'cancelled', cancel_reason: 'newer supplier speech', interrupted: false, transport: timing?.transport });
      return;
    }
    let playback: Playback | null = null;
    let providerError = '';
    let latency: number | null = null;
    const provider = ttsProvider.current;
    speakingId.current = response.response_id;
    const url = `${API_ROOT}/voice-api/negotiations/${sessionId.current}/speech/${response.response_id}?sha256=${response.speech_sha256 ?? response.sha256}`;
    try {
      if (!player.current) throw new ProviderError('Audio output is not available.', 'browser', 0);
      playback = await player.current.play(url, accessHeaders(), () => {
        setPhase('speaking');
        listen.current?.control({ type: 'playback', state: 'started', response_id: response.response_id });
        // Supplier's last word (Deepgram word timestamp mapped to the capture clock) -> first buyer audio scheduled.
        latency = timing?.speechEndAt != null ? Math.round(performance.now() + 50 - timing.speechEndAt) : null;
        setTurn(current => (current ? { ...current, latencyMs: latency } : current));
        void report(response, { phase: 'started', started_at: new Date().toISOString(), provider, response_latency_ms: latency,
          eot_ms: timing?.eotMs, transport: timing?.transport });
      }, expectedSpeechMs(response.speech ?? response.text));
    } catch (failure) {
      listen.current?.control({ type: 'playback', state: 'ended', response_id: response.response_id });
      providerError = failure instanceof Error ? failure.message : 'Speech failed.';
      const stale = failure instanceof ProviderError && failure.status === 409;
      if (stale) {
        speakingId.current = null;
        annotate(response.response_id, { delivery: `not spoken: ${providerError}` });
        await report(response, { phase: 'cancelled', cancel_reason: providerError });
        return;
      }
      // No substitute speaker: the configured voice is the only voice. The error is shown and the approved reply stays
      // readable in the transcript.
      speakingId.current = null;
      setError(`${provider} could not speak this reply: ${providerError} `
        + 'No other voice is used. Read the reply in the transcript, or fix the speech settings in backend/.env and restart the backend.');
      annotate(response.response_id, { delivery: `not spoken: ${provider} error (see the message above)` });
      setTurn(current => (current ? { ...current, providerError, playback: 'not spoken' } : current));
      await report(response, { phase: 'cancelled', cancel_reason: `${provider} error: ${providerError}`, provider });
      request<VoiceConfig>(`/voice-api/negotiations/voice-config?language=${language}`).then(setVoiceConfig).catch(() => undefined);
      if (active.current) setPhase(supplierActive.current || vad.current?.speaking ? 'hearing' : 'listening');
      return;
    }
    listen.current?.control({ type: 'playback', state: 'ended', response_id: response.response_id });
    speakingId.current = null;
    window.clearTimeout(duckTimer.current);
    echoTailUntil.current = performance.now() + 600;
    if (seq === 0) request<VoiceConfig>(`/voice-api/negotiations/voice-config?language=${language}`).then(setVoiceConfig).catch(() => undefined);
    if (playback) {
      const interrupted = playback.cancelled && playback.playedMs > 0;
      const rebuffered = playback.stalls ? ` · audio stream slower than speech, paused ${playback.stalls}× to buffer` : '';
      annotate(response.response_id, { delivery: playback.cancelled ? (playback.playedMs > 0 ? `interrupted after ${(playback.playedMs / 1000).toFixed(1)} s of ${(playback.audioMs / 1000).toFixed(1)} s${rebuffered}` : 'stopped before audio') : (rebuffered.slice(3) || undefined) });
      setTurn(current => (current ? { ...current, firstAudioMs: playback?.firstByteMs ?? null, ttsModel: playback?.model, ttsVoice: playback?.voice,
        ttsCached: playback?.cached, playback: playback?.cancelled ? 'interrupted' : 'completed', providerError: providerError || undefined,
        cancelled: playback?.cancelled ? `interrupted after ${playback.playedMs} ms` : current.cancelled } : current));
      await report(response, { phase: playback.cancelled && !playback.startedAt ? 'cancelled' : 'ended', interrupted, started_at: playback.startedAt,
        ended_at: playback.endedAt, played_ms: playback.playedMs, audio_ms: playback.audioMs, first_audio_ms: playback.firstByteMs,
        provider: playback.provider || provider, model: playback.model, voice: playback.voice, response_latency_ms: latency,
        eot_ms: timing?.eotMs, transport: timing?.transport, barge_in_source: interrupted ? bargeInSource.current : undefined,
        tts_request_id: playback.requestId, speech_api: `Web Audio (${playback.provider || provider} PCM stream)` });
      if (interrupted) { setPhase('interrupted'); window.setTimeout(() => { if (phaseRef.current === 'interrupted') setPhase(supplierActive.current || vad.current?.speaking ? 'hearing' : 'listening'); }, 600); return; }
    }
    if (active.current) setPhase(supplierActive.current || vad.current?.speaking ? 'hearing' : 'listening');
  }

  type TurnResult = { ignored?: boolean; reason?: string; transcript: string; response: Approved | null; turn_id?: string;
    timings: Record<string, any>; session: Session; interpretation?: any; transcript_check?: any; stt?: any; echo_removed?: string[] };

  /** Submit one supplier turn: a Deepgram stream turn token, or (fallback) an uploaded VAD segment. */
  async function sendTurn(input: { segment?: Segment; stream?: StreamEvent }, seq: number, timing: Timing, attempt = 0): Promise<void> {
    if (!active.current) return;
    const { segment, stream: ended } = input;
    let init: RequestInit;
    if (ended) {
      init = json({ expected_version: version.current, stream_turn: ended.stream_turn, client_turn_id: `c${seq}`, transport: 'stream',
        eot_ms: ended.eot_ms, stream_turn_index: ended.turn, speech_end_at: timing.speechEndAt != null ? new Date(Date.now() - (performance.now() - timing.speechEndAt)).toISOString() : undefined,
        context_rate: capture.current?.context.sampleRate || CAPTURE_RATE });
    } else if (segment) {
      const form = new FormData();
      form.set('audio', wav(segment.chunks), 'turn.wav');
      form.set('expected_version', String(version.current));
      Object.entries({ endpoint_ms: segment.endpointMs, speech_ms: segment.durationMs, barge_in: segment.bargeIn, voiced_ms: segment.voicedMs,
        rms_dbfs: dbfs(segment.peak), peak_dbfs: dbfs(segment.peak), clipped_pct: segment.clippedPct, during_buyer_speech: segment.duringBuyer,
        context_rate: capture.current?.context.sampleRate || CAPTURE_RATE, client_turn_id: `c${seq}`, capture_started_at: segment.startedAt,
        capture_ended_at: segment.endedAt, transport: 'upload' }).forEach(([key, value]) => form.set(key, String(value)));
      init = { method: 'POST', body: form };
    } else return;
    if (!supplierActive.current && !vad.current?.speaking && !speakingId.current) setPhase('processing');
    const sent = performance.now();
    try {
      const result = await request<TurnResult>(`/voice-api/negotiations/${sessionId.current}/turns`, init);
      const roundTrip = Math.round(performance.now() - sent);
      if (result.ignored) {
        setDiag(current => ({ ...current, ignored: current.ignored + 1, lastIgnored: `${result.reason}${result.transcript ? ` — “${result.transcript.slice(0, 60)}”` : ''}` }));
        if (active.current && phaseRef.current === 'processing') setPhase('listening');
        return;
      }
      version.current = result.session.version;
      setSession(result.session);
      setLast({ interpretation: result.interpretation, check: result.transcript_check });
      const sttLabel = result.stt ? `${result.stt.provider} ${result.stt.model}${result.stt.streaming ? ' (streaming)' : ''}${result.stt.fallback_from ? ` (fallback after ${result.stt.fallback_from.provider} error)` : ''}` : undefined;
      setTurn({ turnId: result.turn_id, seq, endpointMs: timing.eotMs ?? segment?.endpointMs ?? 0, roundTripMs: roundTrip, server: result.timings,
        stt: sttLabel, transport: timing.transport, draft: !!result.timings?.speculative?.used,
        agent: result.interpretation ? `${result.interpretation.source}${result.interpretation.model ? ` · ${result.interpretation.model}` : ''}` : undefined });
      const sttMeta = ended ? `Deepgram ${result.stt?.model || ''} · end of turn ${ended.eot_ms ?? '—'} ms${result.timings?.speculative?.used ? ' · early draft used' : ''}`
        : `${result.stt?.provider || 'STT'} · ${Math.round(result.timings.transcription_ms || 0)} ms`;
      add({ role: 'supplier', text: result.transcript, at: new Date().toISOString(), ok: result.transcript_check?.valid !== false,
        meta: result.transcript_check?.valid === false ? `not used: ${result.transcript_check.reason}`
          : `${sttMeta}${result.echo_removed?.length ? ` · removed buyer echo: “${result.echo_removed.join(' ').slice(0, 60)}”` : ''}` });
      if (result.response) await speak(result.response, seq, timing);
      if (result.session.pending === 'closed' || (result.response?.action || '').startsWith('close')) await finish();
    } catch (failure: any) {
      if (failure instanceof TypeError && attempt < 1 && active.current) {
        // Network drop: retry the same turn once (same expected version, so it can never be applied twice).
        setPhase('reconnecting');
        await new Promise(resolve => window.setTimeout(resolve, 1200));
        return sendTurn(input, seq, timing, attempt + 1);
      }
      if (failure?.body?.response) await speak(failure.body.response, seq, timing);
      if (failure?.body?.version != null) version.current = failure.body.version;
      setError(failure instanceof Error ? failure.message : 'The turn could not be processed.');
      if (failure?.body?.status && failure.body.status !== 'active') { active.current = false; setPhase('ended'); }
      else if (active.current) setPhase('listening');
    }
  }

  /** Stop the buyer now because the supplier is speaking (Deepgram-confirmed words, or the acoustic fallback). */
  function bargeIn(source: string) {
    window.clearTimeout(duckTimer.current);
    if (player.current?.playing) {
      bargeInSource.current = source;
      player.current.stop();
    }
  }

  function onStream(event: StreamEvent) {
    if (!active.current) return;
    if (event.type === 'speech') {
      // New supplier speech: any reply still waiting for an earlier turn is now obsolete.
      captureSeq.current += 1;
      supplierActive.current = true;
      bargeIn(event.during_playback ? 'deepgram_confirmed_words' : 'deepgram_turn');
      setLive(event.transcript || '');
      if (phaseRef.current !== 'speaking') setPhase('hearing');
    } else if (event.type === 'update' || event.type === 'start' || event.type === 'eager') {
      if (supplierActive.current) setLive(event.transcript || '');
    } else if (event.type === 'end') {
      supplierActive.current = false;
      setLive('');
      if (!event.stream_turn) {
        // Only the buyer's own words came back through the microphone: keep talking; nothing is submitted.
        setDiag(current => ({ ...current, ignored: current.ignored + 1, lastIgnored: `buyer echo during playback — “${(event.transcript || '').slice(0, 60)}”` }));
        return;
      }
      const seq = captureSeq.current;
      const timing: Timing = { speechEndAt: listen.current?.timeOf(event.last_word_s) ?? null, eotMs: event.eot_ms ?? null, transport: 'stream' };
      queue.current = queue.current.then(() => sendTurn({ stream: event }, seq, timing));
      if (phaseRef.current === 'hearing') setPhase('processing');
    } else if (event.type === 'reconnecting') {
      setNotice('Speech recognition reconnecting…');
    } else if (event.type === 'reconnected') {
      setNotice('');
    } else if (event.type === 'error' || event.type === 'closed') {
      if (event.type === 'closed' || event.fatal) {
        // Streaming is gone: continue with the per-utterance upload path rather than ending the call.
        streaming.current = false;
        supplierActive.current = false;
        listen.current = undefined;
        setTransport('upload (streaming dropped)');
        setNotice(`Live streaming stopped (${event.message || 'connection closed'}). Continuing with per-utterance transcription.`);
      }
    }
  }

  function onFrame(frame: Float32Array) {
    if (!active.current || !vad.current) return;
    const now = performance.now();
    if (streaming.current) listen.current?.push(frame, now);
    const playing = player.current?.level() ?? null;
    const level = playing ?? (now < echoTailUntil.current ? 0.02 : null);
    vad.current.push(frame, now, level);
    levelTick.current += 1;
    if (levelTick.current % 8 === 0) setDiag(current => ({ ...current, echoGain: Math.round((vad.current?.echoGain || 0) * 100) / 100 }));
  }

  const constraints: MediaStreamConstraints = { audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } };

  async function checkMicrophone() {
    setMicCheck({ text: 'Listening for 3 seconds — say a sentence such as “one hundred and fifty rupees per metre”…', ok: true });
    try {
      const media = await navigator.mediaDevices.getUserMedia(constraints);
      const track = media.getAudioTracks()[0];
      const settings = track?.getSettings();
      let audio: AudioContext;
      try { audio = new AudioContext({ sampleRate: CAPTURE_RATE }); } catch { audio = new AudioContext(); }
      const source = audio.createMediaStreamSource(media);
      const analyser = audio.createAnalyser();
      analyser.fftSize = 2048;
      source.connect(analyser);
      const data = new Float32Array(analyser.fftSize);
      let peak = 0, floor = 1, clipped = 0, frames = 0, voicedFrames = 0;
      const until = performance.now() + 3000;
      while (performance.now() < until) {
        analyser.getFloatTimeDomainData(data);
        const level = rmsOf(data);
        frames += 1;
        if (level > 0.02) voicedFrames += 1;
        for (const sample of data) if (Math.abs(sample) >= 0.99) clipped += 1;
        peak = Math.max(peak, level); floor = Math.min(floor, level);
        setMicCheck({ text: 'Listening…', ok: true, level: dbfs(level) });
        await new Promise(resolve => window.setTimeout(resolve, 60));
      }
      media.getTracks().forEach(item => item.stop());
      void audio.close();
      setDiag(current => ({ ...current, settings, contextRate: audio.sampleRate, device: track?.label }));
      const clippedPct = (clipped / (frames * data.length)) * 100;
      const verdict = !voicedFrames ? 'No speech detected. Check that the right input device is selected and not muted.'
        : clippedPct > 0.5 ? `The signal is clipping (${clippedPct.toFixed(1)}% of samples at full scale). Move the microphone away or lower the input gain.`
        : peak < 0.03 ? 'Speech is very quiet. Move closer to the microphone or raise the input level.'
        : floor > 0.02 ? 'Background noise is high. Use a quieter room or headphones with a microphone.'
        : 'Microphone OK.';
      setMicCheck({ ok: verdict === 'Microphone OK.', text: `${verdict} Device: ${track?.label || 'unknown'}. Speech peak ${dbfs(peak)} dBFS, noise floor ${dbfs(floor)} dBFS · `
        + `${settings?.sampleRate || '?'} Hz device, capture ${audio.sampleRate} Hz · echo cancellation ${settings?.echoCancellation ? 'on' : 'off'}, `
        + `noise suppression ${settings?.noiseSuppression ? 'on' : 'off'}, auto gain ${settings?.autoGainControl ? 'on' : 'off'}. Headphones give the most reliable interruptions.` });
    } catch (failure) {
      setMicCheck({ ok: false, text: failure instanceof Error ? `Microphone unavailable: ${failure.message}. Allow microphone access for this site in the browser address bar.` : 'Microphone unavailable.' });
    }
  }

  async function start() {
    setError(''); setNotice(''); setEntries([]); setTurn(undefined); setLast({}); setPhase('starting'); setLive('');
    setDiag({ level: -120, dropped: 0, ignored: 0 });
    captureSeq.current = 0;
    supplierActive.current = false;
    try {
      const media = await navigator.mediaDevices.getUserMedia(constraints);
      stream.current = media;
      player.current = new PcmPlayer(); // created inside the click, so the browser allows audio output
      await player.current.context.resume();
      const result = await request<{ session: Session; response: Approved }>('/voice-api/negotiations', json({
        tender_id: linkedTender, supplier_id: supplier, language, consent: true }));
      sessionId.current = result.session._id;
      version.current = result.session.version;
      ttsProvider.current = result.session.tts?.provider || 'Deepgram';
      setSession(result.session);
      vad.current = new Vad({
        onStart: duringBuyer => {
          if (streaming.current) {
            // Deepgram decides whether this is the supplier. Meanwhile the buyer's volume drops at once, so an
            // interruption feels immediate; it comes back if Deepgram hears no supplier words.
            if (duringBuyer && player.current?.playing) {
              player.current.duck(true);
              window.clearTimeout(duckTimer.current);
              duckTimer.current = window.setTimeout(() => player.current?.duck(false), 2500);
            }
            return;
          }
          captureSeq.current += 1;
          if (duringBuyer && player.current?.playing) { bargeInSource.current = 'vad'; player.current.stop(); } // barge-in
          setPhase('hearing');
        },
        onSegment: segment => {
          setDiag(current => ({ ...current, lastSegmentMs: segment.durationMs, lastVoicedMs: segment.voicedMs, lastPeak: dbfs(segment.peak), lastClipped: segment.clippedPct }));
          if (streaming.current) {
            if (!supplierActive.current) { window.clearTimeout(duckTimer.current); player.current?.duck(false); }
            return;
          }
          const seq = captureSeq.current;
          const timing: Timing = { speechEndAt: performance.now() - segment.endpointMs, eotMs: segment.endpointMs, transport: 'upload' };
          queue.current = queue.current.then(() => sendTurn({ segment }, seq, timing));
        },
        onDrop: segment => {
          setDiag(current => ({ ...current, dropped: current.dropped + 1, lastSegmentMs: segment.durationMs, lastVoicedMs: segment.voicedMs }));
          if (streaming.current && !supplierActive.current) { window.clearTimeout(duckTimer.current); player.current?.duck(false); }
          if (!streaming.current && phaseRef.current === 'hearing') setPhase(speakingId.current ? 'speaking' : 'listening');
        },
        onLevel: level => { if (levelTick.current % 4 === 0) setDiag(current => (current.level === level ? current : { ...current, level })); },
      });
      capture.current = await openCapture(media, onFrame);
      const track = media.getAudioTracks()[0];
      setDiag(current => ({ ...current, settings: track?.getSettings(), contextRate: capture.current?.context.sampleRate, device: track?.label, capture: capture.current?.method }));
      if (result.session.stt?.streaming) {
        const socket = new ListenSocket(streamUrl(API_ROOT, result.session._id, accessHeaders()['X-BidTrust-Access']), onStream);
        try {
          const ready = await socket.connect();
          listen.current = socket;
          streaming.current = true;
          setTransport(`Deepgram streaming · ${ready.model} · ${ready.turn_detection}`);
        } catch (failure) {
          setTransport('upload (streaming unavailable)');
          setNotice(`Live streaming is unavailable (${failure instanceof Error ? failure.message : 'error'}). Using per-utterance transcription instead.`);
        }
      } else setTransport('upload');
      active.current = true;
      setPhase('listening');
      await speak(result.response, 0);
    } catch (failure) {
      teardown();
      active.current = false;
      setPhase('idle');
      setError(failure instanceof Error ? failure.message : 'Could not start the negotiation.');
    }
  }

  async function finish() {
    if (!sessionId.current || !active.current) return;
    active.current = false;
    if (vad.current) vad.current.active = false;
    player.current?.stop();
    window.speechSynthesis?.cancel();
    setPhase('verifying');
    teardown();
    try {
      // The server verifies the stored supplier-turn audio independently; buyer audio is never uploaded.
      const result = await request<{ session: Session }>(`/voice-api/negotiations/${sessionId.current}/end`, { method: 'POST' });
      setSession(result.session);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not end the negotiation.');
      setPhase('ended');
    }
  }

  const line = session?.lines?.[0];
  const offer = line?.offer;
  const counters: any[] = session?.counteroffers || [];
  const latestCounter = counters[counters.length - 1];
  const rejected = counters.filter(row => ['rejected', 'countered'].includes(row.status));
  const verification = session?.verification;
  const unitWord = line?.unit === 'm' ? 'metre' : line?.unit;
  const running = ['starting', 'speaking', 'listening', 'hearing', 'processing', 'interrupted', 'reconnecting'].includes(phase);
  const label: Record<Phase, string> = { idle: 'Not started', starting: 'Starting…', listening: 'Listening', hearing: 'Supplier speaking',
    processing: 'Processing speech · thinking', speaking: 'Buyer speaking', interrupted: 'Interrupted', reconnecting: 'Reconnecting…',
    verifying: 'Verification in progress', ended: 'Completed' };
  const offerText = offer ? (offer.unit_price_inr ? `${inr(offer.unit_price_inr)} per ${unitWord}` : offer.total_inr ? `${inr(offer.total_inr)} total` : `${inr(offer.amount_inr)} (basis unclear)`)
    + (offer.includes_gst != null ? ` · ${offer.includes_gst ? 'incl.' : 'excl.'} GST` : ' · GST basis unknown') : '—';
  const offerSource = offer ? (offer.origin === 'buyer_counteroffer_accepted' ? `supplier accepted the buyer’s counteroffer (turn ${offer.turn})` : `supplier, turn ${offer.turn}: “${(offer.source_text || offer.evidence || '').slice(0, 80)}”`) : '';
  const interp = last.interpretation;
  const tts: any = voiceConfig?.tts || session?.tts;
  const server = turn?.server || {};
  const totalMs = turn ? (turn.latencyMs ?? turn.endpointMs + (turn.roundTripMs || 0) + (turn.firstAudioMs || 0)) : null;

  return (
    <div data-testid="validated-negotiation">
      <CardHeader icon={<ShieldCheck className="h-[18px] w-[18px]" />} title="Live voice negotiation"
        description="Speak as the supplier. The BidTrust agent listens with Deepgram live transcription, negotiates and answers in a natural Deepgram voice. Every reply passes the financial engine, tender policy, provenance and authority checks and SIE Qwen3Guard before it is spoken; you can interrupt it at any time." />
      {!linkedTender && <Notice className="mt-4" tone="warning">Open Procure OS from a tender (Award Decision › Negotiate) so the negotiation is linked to the supplier's quotation.</Notice>}
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Badge tone={running ? 'lilac' : phase === 'ended' ? 'green' : 'outline'} dot={['listening', 'hearing', 'speaking'].includes(phase)}>
          <span data-testid="call-status" data-phase={phase}>{label[phase]}</span></Badge>
        {session && <Badge tone="outline" dot={false}>{session.aliases?.supplier} · {line?.alias} · {line?.display_spec}</Badge>}
        <span className="ml-auto flex gap-2">
          {!running && phase !== 'verifying' && <Button variant="secondary" icon={<Gauge className="h-4 w-4" />} onClick={() => void checkMicrophone()}
            data-testid="check-microphone">Check microphone</Button>}
          {!running && phase !== 'verifying' && <Button variant="primary" icon={<Mic className="h-4 w-4" />} disabled={!consent || !linkedTender}
            onClick={() => void start()} data-testid="start-validated">Start negotiation</Button>}
          {running && <Button variant="danger" icon={<PhoneOff className="h-4 w-4" />} onClick={() => void finish()} data-testid="end-validated">End negotiation</Button>}
        </span>
      </div>
      {micCheck && <div className={`mt-2 flex items-center gap-3 text-xs ${micCheck.ok ? 'text-muted' : 'text-danger'}`} data-testid="microphone-check">
        {micCheck.level != null && <span className="h-1.5 w-24 flex-shrink-0 overflow-hidden rounded-full bg-hairline" aria-label="Input level">
          <span className="block h-full bg-[#26372D]" style={{ width: `${Math.max(0, Math.min(100, (micCheck.level + 70) * 1.6))}%` }} /></span>}
        <span>{micCheck.text}</span></div>}
      {voiceConfig?.tts && (voiceConfig.tts as any).configured_voice_status && !['in use'].includes((voiceConfig.tts as any).configured_voice_status) && (
        <Notice className="mt-3" tone="error" title="The configured voice cannot be used" data-testid="voice-refused">
          Voice {(voiceConfig.tts as any).configured_voice_id || '(none)'}: {(voiceConfig.tts as any).configured_voice_status}. No other voice is substituted; replies are shown on screen only until the speech settings in backend/.env are fixed and the backend is restarted.
        </Notice>)}
      {live && <p className="mt-3 text-xs text-muted" data-testid="live-transcript">Hearing: “{live}”</p>}
      {error && <Notice className="mt-3" tone="error" onDismiss={() => setError('')}>{error}</Notice>}
      {notice && <Notice className="mt-3" tone="warning" onDismiss={() => setNotice('')}>{notice}</Notice>}
      {entries.length > 0 && (
        <ol className="mt-4 max-h-[460px] space-y-2 overflow-y-auto pr-1" data-testid="negotiation-transcript">
          {entries.map((entry, index) => (
            <li key={index} className={`rounded-xl border px-3 py-2 text-[13px] ${entry.role === 'buyer' ? 'border-line bg-mint/40' : 'border-hairline bg-surface'}`}
              data-role={entry.role} data-delivery={entry.delivery || 'full'}>
              <span className="font-semibold text-ink">{entry.role === 'buyer' ? 'BidTrust buyer' : supplierName || 'Supplier'}: </span>{entry.text}
              {entry.meta && <span className={`ml-2 text-xs ${entry.ok === false ? 'text-danger' : 'text-muted'}`}>{entry.meta}</span>}
              {entry.delivery && <span className="ml-2 text-xs text-butter-ink" data-testid="delivery-note">{entry.delivery}</span>}
              {entry.role === 'buyer' && <CheckChips checks={entry.checks} />}
              {entry.blocked && <span className="mt-1 block text-xs text-danger" data-testid="blocked-candidate">A first reply was blocked before speech: {entry.blocked.join(' ')}</span>}
            </li>
          ))}
        </ol>
      )}
      {session && (
        <div className="mt-4 grid gap-2 text-[13px] sm:grid-cols-2" data-testid="negotiation-state">
          <div className="bt-well px-3 py-2"><p className="text-xs font-semibold text-muted">Commercial terms (verified on the server)</p>
            <p data-testid="supplier-offer">Current supplier offer: <b>{offerText}</b>{offer?.final && ' · declared final'}
              {offerSource && <span className="block text-xs text-muted">Source: {offerSource}</span>}</p>
            <p>Gross for {line?.quantity} {line?.unit}: <span className="bt-num">{offer?.amounts?.gross_paise != null ? formatPaise(offer.amounts.gross_paise) : '—'}</span>
              {session.comparison?.status === 'less_favourable' && <span className="ml-1 text-danger">· higher than the written quotation ({formatPaise(session.comparison.original_gross_paise)})</span>}</p>
            <p data-testid="buyer-counteroffer">Current buyer counteroffer: {latestCounter ? <><b>{inr(latestCounter.unit_inr)} per {unitWord}</b> {latestCounter.includes_gst ? 'incl.' : 'excl.'} GST · <span data-status={latestCounter.status}>{(latestCounter.status || latestCounter.outcome || 'pending').replace(/_/g, ' ')}</span></> : '—'}</p>
            {rejected.length > 0 && <p className="text-xs text-muted" data-testid="rejected-counteroffers">Rejected by the supplier: {rejected.map(row => `${inr(row.unit_inr)} (turn ${row.supplier_response?.turn ?? '?'})`).join(', ')}</p>}
            <p>GST: {session.facts?.tax_basis ? `${session.facts.tax_basis.includes_gst ? 'included' : 'extra'} (supplier, turn ${session.facts.tax_basis.turn})` : '—'} ·
              Delivery: {session.delivery ? `${session.delivery.count} ${session.delivery.unit}(s) · ${session.delivery.check?.status}` : '—'} ·
              Payment: {session.payment?.days != null ? `${session.payment.days} days` : '—'}</p>
            <p className="text-xs text-muted">Tender terms: delivery ≤ {session.requirements?.max_delivery_days} days · payment {session.requirements?.payment?.days ?? '—'} days {session.requirements?.payment?.condition || ''}</p>
          </div>
          <div className="bt-well px-3 py-2"><p className="text-xs font-semibold text-muted">Negotiation outcome</p>
            <p data-testid="negotiation-outcome">{session.supplier_confirmed ? <span className="inline-flex items-center gap-1 text-[#245A2B]"><CheckCircle2 className="h-3.5 w-3.5" /> Supplier confirmed the summary</span>
              : session.outcome === 'non_compliant' ? `Not eligible: ${(session.non_compliance || []).join(', ')}` : session.outcome === 'unresolved' ? 'Unresolved: details could not be confirmed'
              : session.outcome === 'no_agreement' ? 'No agreement: the written quotation stays on record' : 'In progress'}</p>
            {verification && <p>Post-call check: {verification.state}{verification.provenance && verification.provenance.supported != null && ` · independent supplier-only transcript ${verification.provenance.supported ? 'supports' : 'does not support'} every confirmed field`}</p>}
            {verification?.checks && <p className="text-xs text-muted" data-testid="post-call-checks">{Object.entries(verification.checks).map(([key, value]) => `${key.replace(/_/g, ' ')}: ${String(value).replace(/_/g, ' ')}`).join(' · ')}</p>}
            {verification?.revision && <p data-testid="revision-status">Quotation revision: <b>{verification.revision.status.replace(/_/g, ' ')}</b>{verification.revision.reason && ` · ${verification.revision.reason}`}</p>}
            {verification?.final_offer?.gross_paise != null && <p className="bt-num">Final gross {formatPaise(verification.final_offer.gross_paise)}
              {verification.final_offer.savings_gross_paise != null && ` · saves ${formatPaise(verification.final_offer.savings_gross_paise)} gross (${verification.final_offer.reduction_pct}% before GST)`}
              {verification.final_offer.increase_gross_paise != null && ` · ${formatPaise(verification.final_offer.increase_gross_paise)} more than the written quotation (no savings)`}</p>}
            <p className="text-xs text-muted">Nothing here awards the tender or issues a purchase order. Final approval stays with a human reviewer.</p>
          </div>
        </div>
      )}
      {(session || micCheck || voiceConfig) && (
        <Disclosure className="mt-3" title="Technical diagnostics" summary={<span className="text-xs">models, voice, microphone, latency</span>}>
          <div className="grid gap-x-6 gap-y-1 text-xs text-muted sm:grid-cols-2" data-testid="negotiation-diagnostics">
            <p data-testid="diag-stt">Transcription: {session?.stt ? `${session.stt.provider} ${session.stt.model}` : voiceConfig ? `${voiceConfig.stt.provider} ${voiceConfig.stt.model}` : '—'}
              {(session?.stt?.fallback || voiceConfig?.stt.fallback) && ` (fallback ${session?.stt?.fallback || voiceConfig?.stt.fallback})`}</p>
            <p data-testid="diag-transport">Turn detection: {transport || session?.stt?.turn_detection || '—'}</p>
            <p data-testid="diag-agent">Conversational agent: {session?.reasoning?.enabled ? `${session.reasoning.primary} → fallback ${session.reasoning.fallback} → deterministic engine` : voiceConfig?.agent.primary || 'deterministic only'}</p>
            <p data-testid="diag-tts">Voice: {tts ? `${tts.provider}${tts.model ? ` · ${tts.model}` : ''}` : '—'}{turn?.ttsModel
              ? ` · last reply: ${turn.ttsModel} · voice ${turn.ttsVoice || '?'}` : tts?.voice_id ? ` · voice ${tts.voice_id}` : ''}
              {tts?.configured_voice_status && tts.configured_voice_status !== 'in use' && <span className="text-danger"> · configured voice unavailable: {tts.configured_voice_status}</span>}</p>
            <p>Guard: {voiceConfig ? `${voiceConfig.guard.provider} ${voiceConfig.guard.model}` : 'Superlinked SIE Qwen3Guard'} · independent post-call check: {session?.stt?.independent_verification || 'SIE Whisper'}</p>
            <p>Microphone: {diag.device || '—'} · {diag.capture || '—'} · level <span className="bt-num">{diag.level} dBFS</span> · device {diag.settings?.sampleRate || '?'} Hz, capture {diag.contextRate || '?'} Hz</p>
            <p>Echo cancellation {String(diag.settings?.echoCancellation ?? '?')} · noise suppression {String(diag.settings?.noiseSuppression ?? '?')} · auto gain {String(diag.settings?.autoGainControl ?? '?')} · echo coupling {diag.echoGain ?? '—'}</p>
            <p>Last segment {diag.lastSegmentMs ?? '—'} ms ({diag.lastVoicedMs ?? '—'} ms voiced, peak {diag.lastPeak ?? '—'} dBFS, clipped {diag.lastClipped ?? '—'}%) · dropped {diag.dropped} · ignored by server {diag.ignored}</p>
            <p>Last ignored: {diag.lastIgnored || '—'}</p>
            <p data-testid="diag-turn">Turn {turn?.turnId || '—'} · {turn?.agent || interp?.source || '—'} · cancellation: {turn?.cancelled || 'none'}</p>
            <p data-testid="turn-latency">Model processing: transcription {Math.round(Number(server.transcription_ms || 0))} ms · reasoning {Math.round(Number(server.reasoning_ms || 0))} ms · checks {server.financial_validation_ms ?? '—'} ms · Guard {Math.round(Number(server.guard_ms || 0))} ms · server {Math.round(Number(server.server_total_ms || 0))} ms</p>
            <p data-testid="playback-latency">Browser: end of turn {turn?.endpointMs ?? '—'} ms ({turn?.transport || '—'}) · turn request {turn?.roundTripMs ?? '—'} ms{turn?.draft ? ' (early draft from EagerEndOfTurn)' : ''} · TTS first audio {turn?.firstAudioMs ?? '—'} ms{turn?.ttsCached ? ' (cached phrase)' : ''} · playback {turn?.playback || '—'}</p>
            <p data-testid="total-latency">Total response latency (supplier's last word → buyer audio starts): {totalMs != null && (turn?.latencyMs != null || turn?.firstAudioMs != null) ? `${(totalMs / 1000).toFixed(2)} s` : '—'}</p>
            <p>Detected intent: {session?.turns?.[session.turns.length - 1]?.grounding?.intent || '—'} · counteroffer response: {session?.turns?.[session.turns.length - 1]?.grounding?.counter_response || '—'} · transcript check: {last.check ? (last.check.valid ? 'valid' : last.check.reason) : '—'}</p>
            <p>Grounding: {(session?.turns?.[session.turns.length - 1]?.grounding?.rejected || []).concat(session?.turns?.[session.turns.length - 1]?.grounding?.conflicts || []).join(' ') || 'no rejected proposals'}</p>
            {turn?.providerError && <p className="text-danger">Provider error: {turn.providerError}</p>}
          </div>
        </Disclosure>
      )}
    </div>
  );
}
