/** One backend address and request helper for every BidTrust screen. */
export const API_ROOT = (import.meta.env.VITE_SERVER_URL || (import.meta.env.DEV ? 'http://127.0.0.1:8000' : '')).replace(/\/$/, '');

const accessToken = import.meta.env.VITE_INFERENCE_ACCESS_TOKEN as string | undefined;

/** Adds the optional inference access header required by protected deployments. */
export function accessHeaders(headers: Record<string, string> = {}): Record<string, string> {
  return accessToken ? { ...headers, 'X-BidTrust-Access': accessToken } : headers;
}

export async function backend<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const multipart = options.body instanceof FormData;
  const response = await fetch(API_ROOT + path, {
    method: options.method || (options.body === undefined ? 'GET' : 'POST'),
    headers: accessHeaders(options.body !== undefined && !multipart ? { 'Content-Type': 'application/json' } : {}),
    body: options.body === undefined ? undefined : multipart ? options.body as FormData : JSON.stringify(options.body),
  });
  const text = await response.text();
  let data: unknown = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!response.ok) {
    const message = data && typeof data === 'object' && 'error' in data ? String((data as { error: unknown }).error) : '';
    throw new Error(message || `Request failed (HTTP ${response.status}).`);
  }
  return data as T;
}

const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
export const formatPaise = (paise: number | null | undefined) => paise == null ? '—' : rupees.format(paise / 100);
export const formatDate = (value?: string | null) => value ? new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—';
