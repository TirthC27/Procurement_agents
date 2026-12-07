/**
 * Browser relay for the live negotiation's `check_offer` tool.
 *
 * Vapi delivers client-side tool calls and transcripts to the browser as Daily `app-message` events. For each
 * check_offer call the relay asks the backend financial engine for the authoritative reply and has the assistant
 * speak it verbatim (`say`); the model never computes a counteroffer. Each final AI-buyer transcript turn is also
 * checked: a rupee figure the backend did not authorise triggers a spoken correction.
 */
import { accessHeaders, API_ROOT } from '../../../services/http';

type AppMessageCall = { sendAppMessage: (data: unknown, to?: string) => unknown };
export type LiveCheck = { at: string; kind: 'offer' | 'buyer'; text: string; ok: boolean };

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${API_ROOT}${path}`, {
    method: 'POST', body: JSON.stringify(body),
    headers: accessHeaders({ 'Content-Type': 'application/json' }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error((data as { error?: string }).error || `HTTP ${response.status}`);
  return data as T;
}

function parse(data: unknown): any {
  if (typeof data !== 'string') return data && typeof data === 'object' ? data : null;
  try { return JSON.parse(data); } catch { return null; }
}

const say = (call: AppMessageCall, message: string) =>
  call.sendAppMessage(JSON.stringify({ type: 'say', message, interruptionsEnabled: false, interruptAssistantEnabled: false }), '*');

const context = (call: AppMessageCall, content: string) =>
  call.sendAppMessage(JSON.stringify({ type: 'add-message', message: { role: 'system', content }, triggerResponseEnabled: false }), '*');

export function createLiveRelay(call: AppMessageCall, runId: string, onCheck: (check: LiveCheck) => void) {
  const encoded = encodeURIComponent(runId);
  return async (event?: { data?: unknown }) => {
    const message = parse(event?.data);
    if (!message || typeof message !== 'object') return;
    if (message.type === 'tool-calls') {
      for (const toolCall of message.toolCallList || []) {
        if (toolCall?.function?.name !== 'check_offer') continue;
        const raw = toolCall.function.arguments;
        const args = typeof raw === 'string' ? parse(raw) || {} : raw || {};
        try {
          const result = await post<{ say: string; status: string }>(`/voice-api/calls/${encoded}/check-offer`, { tool_call_id: toolCall.id, arguments: args });
          context(call, `Backend offer check (${result.status}). The reply below is being spoken for you; do not add figures: ${result.say}`);
          say(call, result.say);
          onCheck({ at: new Date().toISOString(), kind: 'offer', text: result.say, ok: result.status !== 'clarify' });
        } catch (error) {
          say(call, 'Please hold on. I need to confirm the price details before we continue.');
          onCheck({ at: new Date().toISOString(), kind: 'offer', text: error instanceof Error ? error.message : 'Offer check failed.', ok: false });
        }
      }
    }
    if (message.type === 'transcript' && message.role === 'assistant' && message.transcriptType === 'final' && message.transcript) {
      try {
        const result = await post<{ valid: boolean; correction: string | null }>(`/voice-api/calls/${encoded}/buyer-utterance`, { text: message.transcript });
        if (!result.valid && result.correction) {
          say(call, result.correction);
          onCheck({ at: new Date().toISOString(), kind: 'buyer', text: result.correction, ok: false });
        }
      } catch { /* the post-call analysis still records every buyer statement as non-binding */ }
    }
  };
}
