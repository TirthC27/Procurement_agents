/**
 * Live microphone streaming to the backend for Deepgram turn detection (Flux for English, Nova-3 for Hindi/Hinglish).
 *
 * The browser sends 16 kHz PCM16 in ~80 ms frames (Deepgram's recommended chunk size) over one WebSocket to the backend,
 * which relays it to Deepgram and answers with turn events. The browser never receives a Deepgram key, and the final
 * transcript of a turn is held on the server: the browser only gets an opaque `stream_turn` token to submit.
 *
 * A capture clock maps stream audio time to `performance.now()`, so the UI can measure the real response latency from
 * the supplier's last word (Deepgram word timestamp) to the first buyer audio.
 */
import { CAPTURE_RATE } from './voiceAudio';
import { authUrl } from '../../../services/http';

export type StreamEvent = {
  type: 'ready' | 'start' | 'speech' | 'update' | 'eager' | 'resumed' | 'end' | 'reconnecting' | 'reconnected' | 'error' | 'closed';
  turn?: number; transcript?: string; stream_turn?: string; eot_ms?: number | null; last_word_s?: number | null;
  first_word_s?: number | null; audio_s?: number | null; supplier?: boolean; trigger?: string | null; draft?: boolean;
  message?: string; fatal?: boolean; model?: string; language?: string; turn_detection?: string; novel?: string[];
  during_playback?: boolean; confidence?: number | null; connect_ms?: number;
};

const CHUNK = Math.round(CAPTURE_RATE * 0.08); // 80 ms

export class ListenSocket {
  private ws: WebSocket | null = null;
  private pending = new Int16Array(CHUNK);
  private filled = 0;
  private sent = 0;                        // samples sent on this socket
  private connectionOffset = 0;            // samples sent before the current Deepgram connection (server reconnects)
  private clock: Array<[number, number]> = []; // [sample index at frame end, performance.now()]
  private closing = false;
  ready: StreamEvent | null = null;

  constructor(private url: string, private onEvent: (event: StreamEvent) => void) {}

  get open() { return !!this.ws && this.ws.readyState === WebSocket.OPEN && !!this.ready; }

  /** Resolves with the server's `ready` event; rejects on a fatal error, a close or a timeout. */
  connect(timeoutMs = 10000): Promise<StreamEvent> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.url);
      ws.binaryType = 'arraybuffer';
      this.ws = ws;
      let settled = false;
      const timer = window.setTimeout(() => { if (!settled) { settled = true; reject(new Error('The speech stream did not start in time.')); ws.close(); } }, timeoutMs);
      ws.onmessage = message => {
        if (typeof message.data !== 'string') return;
        let event: StreamEvent;
        try { event = JSON.parse(message.data); } catch { return; }
        if (event.type === 'ready' && !settled) { settled = true; window.clearTimeout(timer); this.ready = event; resolve(event); return; }
        if (event.type === 'error' && event.fatal && !settled) { settled = true; window.clearTimeout(timer); reject(new Error(event.message || 'Streaming failed.')); return; }
        if (event.type === 'reconnected') this.connectionOffset = this.sent;
        this.onEvent(event);
      };
      ws.onerror = () => { if (!settled) { settled = true; window.clearTimeout(timer); reject(new Error('The speech stream could not connect.')); } };
      ws.onclose = () => {
        if (!settled) { settled = true; window.clearTimeout(timer); reject(new Error('The speech stream closed.')); return; }
        if (!this.closing) this.onEvent({ type: 'closed', message: 'The speech stream closed unexpectedly.' });
      };
    });
  }

  /** One microphone frame (Float32, 16 kHz) captured at `at` (performance.now()). */
  push(frame: Float32Array, at: number) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    for (let index = 0; index < frame.length; index += 1) {
      const value = Math.max(-1, Math.min(1, frame[index]));
      this.pending[this.filled++] = value < 0 ? value * 0x8000 : value * 0x7fff;
      if (this.filled === CHUNK) {
        this.ws.send(this.pending.buffer.slice(0));
        this.filled = 0;
      }
    }
    this.sent += frame.length;
    this.clock.push([this.sent, at]);
    if (this.clock.length > 4000) this.clock.splice(0, 1000); // ~2 min of 32 ms frames
  }

  /** performance.now() at which the audio at `seconds` (Deepgram time on the current connection) was captured. */
  timeOf(seconds: number | null | undefined): number | null {
    if (seconds == null || !this.clock.length) return null;
    const sample = this.connectionOffset + seconds * CAPTURE_RATE;
    for (let index = 0; index < this.clock.length; index += 1) {
      const [end, at] = this.clock[index];
      if (end >= sample) return at - ((end - sample) / CAPTURE_RATE) * 1000;
    }
    const [end, at] = this.clock[this.clock.length - 1];
    return at - ((end - sample) / CAPTURE_RATE) * 1000;
  }

  control(message: object) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(message));
  }

  close() {
    this.closing = true;
    this.control({ type: 'close' });
    const ws = this.ws;
    this.ws = null;
    window.setTimeout(() => { try { ws?.close(); } catch { /* already closed */ } }, 300);
  }
}

export function streamUrl(apiRoot: string, sessionId: string, accessToken?: string) {
  const base = (apiRoot || window.location.origin).replace(/^http/, 'ws');
  const query = accessToken ? `?access=${encodeURIComponent(accessToken)}` : '';
  // https -> wss. Browsers cannot set headers on a WebSocket, so the sign-in token travels as access_token.
  return authUrl(`${base}/voice-api/negotiations/${sessionId}/stream${query}`);
}
