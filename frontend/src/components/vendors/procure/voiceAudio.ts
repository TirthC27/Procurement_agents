/**
 * Browser audio for the validated negotiation.
 *
 * Capture: an AudioWorklet taps the microphone at 16 kHz (the browser resamples with proper filtering) and hands 32 ms
 * frames to an echo-aware voice activity detector. ScriptProcessor is only a fallback for browsers without worklets.
 *
 * Playback: Deepgram audio arrives from the backend as raw 16-bit PCM at 24 kHz and is scheduled chunk by chunk with
 * the Web Audio API, so speech starts with the first chunk and can be stopped instantly on a supplier barge-in. All
 * playback goes through one analyser, which gives the detector the buyer's own output level (echo reference).
 */
export const CAPTURE_RATE = 16000;
const FRAME = 512; // 32 ms at 16 kHz

const WORKLET = `class BidTrustTap extends AudioWorkletProcessor {
  constructor() { super(); this.buffer = new Float32Array(${FRAME}); this.filled = 0; }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) for (let i = 0; i < channel.length; i += 1) {
      this.buffer[this.filled++] = channel[i];
      if (this.filled === this.buffer.length) { this.port.postMessage(this.buffer.slice(0)); this.filled = 0; }
    }
    return true;
  }
}
registerProcessor('bidtrust-tap', BidTrustTap);`;

export const rmsOf = (samples: Float32Array) => {
  let sum = 0;
  for (let index = 0; index < samples.length; index += 1) sum += samples[index] * samples[index];
  return Math.sqrt(sum / Math.max(1, samples.length));
};
export const dbfs = (value: number) => (value > 0 ? Math.round(20 * Math.log10(value) * 10) / 10 : -120);

/** Box low-pass + decimation; only used when the AudioContext refuses 16 kHz. */
function downsample(input: Float32Array, rate: number) {
  if (rate === CAPTURE_RATE) return input;
  const ratio = rate / CAPTURE_RATE;
  const output = new Float32Array(Math.floor(input.length / ratio));
  for (let index = 0; index < output.length; index += 1) {
    const start = Math.floor(index * ratio), end = Math.min(input.length, Math.floor((index + 1) * ratio));
    let sum = 0;
    for (let position = start; position < end; position += 1) sum += input[position];
    output[index] = sum / Math.max(1, end - start);
  }
  return output;
}

export type Capture = { context: AudioContext; close: () => void; method: 'AudioWorklet' | 'ScriptProcessor' };

export async function openCapture(stream: MediaStream, onFrame: (frame: Float32Array) => void): Promise<Capture> {
  let context: AudioContext;
  try { context = new AudioContext({ sampleRate: CAPTURE_RATE }); } catch { context = new AudioContext(); }
  const source = context.createMediaStreamSource(stream);
  const sink = context.createGain();
  sink.gain.value = 0; // keeps the tap in the rendered graph without monitoring the microphone
  sink.connect(context.destination);
  const rate = context.sampleRate;
  if (context.audioWorklet) {
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
    try {
      await context.audioWorklet.addModule(url);
      const node = new AudioWorkletNode(context, 'bidtrust-tap');
      node.port.onmessage = event => onFrame(downsample(event.data as Float32Array, rate));
      source.connect(node);
      node.connect(sink);
      return { context, method: 'AudioWorklet', close: () => { node.port.onmessage = null; source.disconnect(); void context.close().catch(() => undefined); } };
    } finally { URL.revokeObjectURL(url); }
  }
  const processor = context.createScriptProcessor(2048, 1, 1);
  processor.onaudioprocess = event => onFrame(downsample(event.inputBuffer.getChannelData(0), rate));
  source.connect(processor);
  processor.connect(sink);
  return { context, method: 'ScriptProcessor', close: () => { processor.onaudioprocess = null; source.disconnect(); void context.close().catch(() => undefined); } };
}

export type Segment = {
  chunks: Float32Array[]; startedAt: string; endedAt: string; durationMs: number; voicedMs: number; endpointMs: number;
  peak: number; clippedPct: number; duringBuyer: boolean; bargeIn: boolean;
};

/**
 * Echo-aware energy VAD with an adaptive noise floor and adaptive endpointing.
 *  - Threshold: 3.5x the running noise floor (>= -40 dBFS). While the buyer is audible the threshold also exceeds the
 *    expected echo (learned mic/playback coupling x current playback level), so loudspeaker echo is not speech while
 *    headphone users can still interrupt easily.
 *  - Onset: 160 ms of voiced frames (400 ms while the buyer speaks, so a breath or cough does not cut the buyer off).
 *  - Endpoint: 750 ms of silence for short answers, growing to 1.3 s for long statements (mid-sentence pauses in
 *    "one hundred ... and fifty"). 1 s of pre-roll and the silent tail are kept, so first and last words survive.
 *  - Segments with < 250 ms of voiced audio are dropped before upload.
 */
export class Vad {
  noise = 0.004;
  echoGain = 0.3;
  private voiced = 0;
  private utterance: Float32Array[] | null = null;
  private preroll: Float32Array[] = [];
  private silence = 0;
  private voicedInUtterance = 0;
  private peak = 0;
  private clipped = 0;
  private samples = 0;
  private startMs = 0;
  private startIso = '';
  private duringBuyer = false;
  private bargeIn = false;
  active = true;

  constructor(private handlers: { onStart: (duringBuyer: boolean) => void; onSegment: (segment: Segment) => void;
    onDrop: (segment: Segment) => void; onLevel: (db: number) => void }) {}

  get speaking() { return this.utterance !== null; }

  reset() { this.utterance = null; this.voiced = 0; this.silence = 0; this.preroll = []; }

  push(frame: Float32Array, now: number, buyerLevel: number | null) {
    if (!this.active) return;
    const rms = rmsOf(frame);
    const frameMs = (frame.length / CAPTURE_RATE) * 1000;
    this.handlers.onLevel(dbfs(rms));
    const buyerAudible = buyerLevel !== null;
    if (buyerAudible && !this.utterance && buyerLevel > 0.01) {
      // Echo coupling (mic level / buyer output level). Double talk must not teach the detector that the supplier's
      // voice is echo, so the estimate falls quickly towards low ratios and rises only slowly, and only for ratios
      // that are plausible for acoustic echo (< 1: echo is quieter than the source).
      const ratio = rms / buyerLevel;
      if (ratio < this.echoGain) this.echoGain = this.echoGain * 0.7 + ratio * 0.3;
      else if (ratio < 1) this.echoGain = this.echoGain * 0.99 + ratio * 0.01;
      this.echoGain = Math.min(0.8, Math.max(0.02, this.echoGain));
    }
    const base = Math.max(0.010, this.noise * 3.5);
    const threshold = buyerAudible ? Math.max(base * 2, this.echoGain * (buyerLevel || 0) * 2.5) : base;
    if (this.utterance) {
      this.utterance.push(frame);
      for (let index = 0; index < frame.length; index += 1) {
        const value = Math.abs(frame[index]);
        if (value > this.peak) this.peak = value;
        if (value >= 0.99) this.clipped += 1;
      }
      this.samples += frame.length;
      if (rms < threshold) this.silence += frameMs; else { this.silence = 0; this.voicedInUtterance += frameMs; }
      const elapsed = now - this.startMs;
      const endpoint = elapsed < 1200 ? 750 : Math.min(1300, 800 + elapsed * 0.1);
      if (this.silence >= endpoint || elapsed > 25000) {
        const segment: Segment = {
          chunks: this.utterance, startedAt: this.startIso, endedAt: new Date().toISOString(), durationMs: Math.round(elapsed),
          voicedMs: Math.round(this.voicedInUtterance), endpointMs: Math.round(endpoint), peak: this.peak,
          clippedPct: this.samples ? Math.round((this.clipped / this.samples) * 10000) / 100 : 0,
          duringBuyer: this.duringBuyer, bargeIn: this.bargeIn,
        };
        this.utterance = null;
        this.silence = 0;
        if (segment.voicedMs < 250) this.handlers.onDrop(segment); else this.handlers.onSegment(segment);
      }
      return;
    }
    this.preroll.push(frame);
    while (this.preroll.length > 31) this.preroll.shift(); // ~1 s
    if (rms >= threshold) this.voiced += frameMs;
    else { this.voiced = 0; if (!buyerAudible) this.noise = this.noise * 0.95 + rms * 0.05; }
    if (this.voiced >= (buyerAudible ? 400 : 160)) {
      this.voiced = 0;
      this.utterance = [...this.preroll];
      this.preroll = [];
      this.voicedInUtterance = 0;
      this.peak = 0; this.clipped = 0; this.samples = 0;
      this.startMs = now;
      this.startIso = new Date().toISOString();
      this.duringBuyer = buyerAudible;
      this.bargeIn = buyerAudible;
      this.handlers.onStart(buyerAudible);
    }
  }
}

export function wav(chunks: Float32Array[], rate = CAPTURE_RATE) {
  const length = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const buffer = new ArrayBuffer(44 + length * 2);
  const view = new DataView(buffer);
  const text = (offset: number, value: string) => [...value].forEach((char, index) => view.setUint8(offset + index, char.charCodeAt(0)));
  text(0, 'RIFF'); view.setUint32(4, 36 + length * 2, true); text(8, 'WAVE'); text(12, 'fmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, 'data');
  view.setUint32(40, length * 2, true);
  let offset = 44;
  for (const chunk of chunks) for (const sample of chunk) {
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true); offset += 2;
  }
  return new Blob([buffer], { type: 'audio/wav' });
}

export type Playback = {
  completed: boolean; cancelled: boolean; playedMs: number; audioMs: number; firstByteMs: number | null;
  startLatencyMs: number | null; startedAt: string | null; endedAt: string | null; model: string | null; voice: string | null;
  requestId: string | null; cached: boolean; provider: string | null;
  /** Times the playback queue ran dry mid-reply and had to re-buffer (0 on a clean reply). */
  stalls: number;
};

// Adaptive jitter buffer for streamed speech.
//  - Audio is scheduled in blocks of at least MIN_BLOCK_S, never sample-chunk by sample-chunk.
//  - Start (and restart after a stall) only once the queued audio covers the rest of the reply at the measured arrival
//    rate: queued >= remaining * (1 - rate) + margin. When synthesis streams faster than real time (Deepgram normally
//    delivers ~2x), this is just PREBUFFER_S. When the connection is slow (measured as low as 0.3x), it waits longer
//    and then speaks the reply in one piece, instead of breaking every word apart.
//  - The remaining length is estimated from the reply text (expectedMs) and never assumed shorter than what has
//    already arrived.
const PREBUFFER_S = 0.3;
const MIN_BLOCK_S = 0.1;
const MARGIN_S = 0.25;
const STARVING_S = 0.02;
const RATE_WINDOW_S = 0.5; // arrival rate needs this much wall time before it is trusted
const TAIL_S = 1.0;        // assumed audio still to come once the length estimate is exceeded
const MAX_WAIT_S = 30;
/** Rough spoken length of a reply for the buffer estimate (Aura-2 English: 65-73 ms per character, measured on
 *  9.56 s / 146 chars and 8.28 s / 113 chars). */
export const expectedSpeechMs = (text: string) => Math.round(text.length * 70);

export class ProviderError extends Error {
  constructor(message: string, public kind: string, public status: number) { super(message); }
}

/** Streams raw PCM16 (mono) from the backend and plays it gaplessly. One reply at a time; stop() is immediate. */
export class PcmPlayer {
  readonly context: AudioContext;
  private gain: GainNode;
  private analyser: AnalyserNode;
  private sources: AudioBufferSourceNode[] = [];
  private controller: AbortController | null = null;
  private startTime = 0;
  private endTime = 0;
  private wake: (() => void) | null = null;
  private stopped = false;
  private generation = 0;
  playing = false;

  constructor() {
    this.context = new AudioContext();
    this.gain = this.context.createGain();
    this.analyser = this.context.createAnalyser();
    this.analyser.fftSize = 512;
    this.gain.connect(this.analyser);
    this.analyser.connect(this.context.destination);
    // Test hook (automated browser tests only, opt-in via localStorage): exposes the rendered buyer audio as a
    // MediaStream so a harness can measure that real samples played and simulate loudspeaker echo.
    try {
      if (window.localStorage.getItem('bt_test_hooks') === '1') {
        const tap = this.context.createMediaStreamDestination();
        this.gain.connect(tap);
        (window as unknown as { __bidtrustPlayback?: MediaStream }).__bidtrustPlayback = tap.stream;
      }
    } catch { /* storage unavailable */ }
  }

  /** RMS of what the buyer is currently playing, or null when silent (echo reference for the VAD). */
  level(): number | null {
    if (!this.playing || this.context.currentTime < this.startTime) return null;
    const data = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(data);
    return rmsOf(data);
  }

  async play(url: string, headers: Record<string, string>, onStart: () => void, expectedMs = 0): Promise<Playback> {
    this.stop();
    this.generation += 1;
    const generation = this.generation;
    const isStopped = () => this.stopped || generation !== this.generation;
    this.stopped = false;
    this.stoppedAt = null;
    if (this.context.state === 'suspended') await this.context.resume();
    const controller = new AbortController();
    this.controller = controller;
    const requested = performance.now();
    const result: Playback = { completed: false, cancelled: false, playedMs: 0, audioMs: 0, firstByteMs: null, startLatencyMs: null,
      startedAt: null, endedAt: null, model: null, voice: null, requestId: null, cached: false, provider: null, stalls: 0 };
    let response: Response;
    try {
      response = await fetch(url, { headers, signal: controller.signal });
    } catch (failure) {
      if (controller.signal.aborted) return { ...result, cancelled: true };
      throw new ProviderError(failure instanceof Error ? failure.message : 'Speech request failed.', 'network', 0);
    }
    if (!response.ok || !response.body) {
      const body = await response.json().catch(() => ({}));
      throw new ProviderError(body.error || `Speech request failed (HTTP ${response.status}).`, body.kind || 'http', response.status);
    }
    const rate = Number(response.headers.get('X-Sample-Rate') || 24000);
    result.provider = response.headers.get('X-TTS-Provider');
    result.model = response.headers.get('X-TTS-Model');
    result.voice = response.headers.get('X-TTS-Voice');
    result.requestId = response.headers.get('X-TTS-Request-Id');
    result.cached = response.headers.get('X-TTS-Cached') === '1';
    const reader = response.body.getReader();
    let carry: Uint8Array | null = null;
    let first = true;
    let stoppedAt: number | null = null;
    let pending: Float32Array[] = [];
    let pendingLength = 0;
    let rebuffering = false;
    let gapS = 0; // silence inserted by stalls, excluded from audioMs
    let receivedS = 0; // audio seconds received so far
    let firstArrival = 0;
    const expectedS = expectedMs / 1000;
    // Seconds of audio that must be queued before (re)starting, so the rest of the reply arrives before it is needed.
    // Playing queued Q plus remaining R takes Q + R seconds; R arrives in R / rate seconds. No stall when
    // Q >= R * (1 / rate - 1).
    const startNeed = () => {
      const elapsed = (performance.now() - firstArrival) / 1000;
      const arrival = elapsed >= RATE_WINDOW_S ? receivedS / elapsed : 0; // audio seconds per second; 0 = unknown yet
      if (arrival >= 1.15 || (!expectedS && arrival)) return PREBUFFER_S;
      if (!arrival) return Math.max(PREBUFFER_S, Math.min(expectedS || PREBUFFER_S, RATE_WINDOW_S)); // measure first
      const remaining = Math.max(0, expectedS * 1.15 - receivedS) || TAIL_S; // the estimate can be short
      return Math.max(PREBUFFER_S, Math.min(MAX_WAIT_S, remaining * (1 / arrival - 1) + MARGIN_S));
    };
    // Schedules the queued samples as one buffer once enough audio is waiting (always when `force`, at stream end).
    const flush = (force: boolean) => {
      if (!pendingLength) return;
      const ahead = this.endTime - this.context.currentTime;
      if (!first && !rebuffering && ahead < STARVING_S) { rebuffering = true; result.stalls += 1; }
      const need = (first || rebuffering ? startNeed() : MIN_BLOCK_S) * rate;
      if (!force && pendingLength < need) return;
      const buffer = this.context.createBuffer(1, pendingLength, rate);
      const channel = buffer.getChannelData(0);
      let offset = 0;
      for (const part of pending) { channel.set(part, offset); offset += part.length; }
      pending = [];
      pendingLength = 0;
      const source = this.context.createBufferSource();
      source.buffer = buffer;
      source.connect(this.gain);
      if (first) {
        this.startTime = this.context.currentTime + 0.05;
        this.endTime = this.startTime;
        result.startedAt = new Date(Date.now() + 50).toISOString();
        result.startLatencyMs = Math.round(performance.now() - requested) + 50;
        first = false;
        onStart();
      }
      const at = Math.max(this.endTime, this.context.currentTime + STARVING_S);
      gapS += at - this.endTime;
      rebuffering = false;
      source.start(at);
      this.endTime = at + buffer.duration;
      this.sources.push(source);
      result.audioMs = Math.round((this.endTime - this.startTime - gapS) * 1000);
    };
    this.playing = true;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (isStopped()) break;
        if (done) { flush(true); break; }
        let bytes = value;
        if (carry) { const merged = new Uint8Array(carry.length + bytes.length); merged.set(carry); merged.set(bytes, carry.length); bytes = merged; carry = null; }
        const usable = bytes.length - (bytes.length % 2);
        if (usable < bytes.length) carry = bytes.slice(usable);
        if (!usable) continue;
        if (result.firstByteMs === null) { result.firstByteMs = Math.round(performance.now() - requested); firstArrival = performance.now(); }
        const pcm = new Int16Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + usable));
        const samples = new Float32Array(pcm.length);
        for (let index = 0; index < pcm.length; index += 1) samples[index] = pcm[index] / 32768;
        pending.push(samples);
        pendingLength += samples.length;
        receivedS += samples.length / rate;
        flush(false);
      }
      if (!isStopped()) {
        await new Promise<void>(resolve => {
          this.wake = resolve;
          const remaining = Math.max(0, this.endTime - this.context.currentTime);
          window.setTimeout(resolve, remaining * 1000 + 30);
        });
      }
    } catch (failure) {
      if (!controller.signal.aborted) throw failure;
    } finally {
      const cancelled = isStopped();
      stoppedAt = cancelled ? (this.stoppedAt ?? this.context.currentTime) : this.context.currentTime;
      result.playedMs = first ? 0 : Math.round(Math.max(0, Math.min(this.endTime, stoppedAt) - this.startTime - gapS) * 1000);
      result.cancelled = cancelled;
      result.completed = !cancelled && !first;
      result.endedAt = new Date().toISOString();
      if (generation === this.generation) {
        this.wake = null;
        this.playing = false;
        this.sources = [];
        if (this.controller === controller) this.controller = null;
      }
    }
    return result;
  }

  private stoppedAt: number | null = null;

  /** Lower the buyer's volume while a possible interruption is being confirmed (restored with duck(false)). */
  duck(on: boolean) {
    this.gain.gain.cancelScheduledValues(this.context.currentTime);
    this.gain.gain.setTargetAtTime(on ? 0.25 : 1, this.context.currentTime, 0.04);
  }

  /** Stop the current reply now (barge-in, newer turn, end of call). Remaining audio is never played later. */
  stop() {
    this.gain.gain.cancelScheduledValues(this.context.currentTime);
    this.gain.gain.setValueAtTime(1, this.context.currentTime);
    this.stoppedAt = this.context.currentTime;
    this.stopped = true;
    this.controller?.abort();
    for (const source of this.sources) { try { source.stop(); } catch { /* already stopped */ } }
    this.sources = [];
    this.playing = false;
    this.wake?.();
  }

  close() { this.stop(); void this.context.close().catch(() => undefined); }
}
