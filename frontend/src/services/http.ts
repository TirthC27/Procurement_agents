/** One backend address and request helper for every BidTrust screen. */
export const API_ROOT = (import.meta.env.VITE_SERVER_URL || (import.meta.env.DEV ? 'http://127.0.0.1:8000' : '')).replace(/\/$/, '');
if (!API_ROOT && !import.meta.env.DEV) {
  console.error('VITE_SERVER_URL is not set: API requests go to this site\'s own origin. Set it to the backend URL and rebuild.');
}

const accessToken = import.meta.env.VITE_INFERENCE_ACCESS_TOKEN as string | undefined;
const TOKEN_KEY = 'kmrl_token';
export const UNAUTHORIZED_EVENT = 'bidtrust:unauthorized';

/** Bearer token issued by the backend sign-in (POST /api/auth/login). */
export function authToken(): string | null {
  try { return localStorage.getItem(TOKEN_KEY); } catch { return null; }
}

/** Adds the sign-in token and the optional inference access header required by protected deployments. */
export function accessHeaders(headers: Record<string, string> = {}): Record<string, string> {
  const result = { ...headers };
  const token = authToken();
  if (token && !result.Authorization) result.Authorization = `Bearer ${token}`;
  if (accessToken) result['X-BidTrust-Access'] = accessToken;
  return result;
}

/** Adds the sign-in token to a backend URL that the browser loads without our headers (iframe, link, WebSocket). */
export function authUrl(url: string): string {
  const token = authToken();
  if (!token || !url) return url;
  const [base, hash] = url.split('#', 2);
  const joined = `${base}${base.includes('?') ? '&' : '?'}access_token=${encodeURIComponent(token)}`;
  return hash === undefined ? joined : `${joined}#${hash}`;
}

/** Tells the app that the backend rejected the session (expired or revoked token). */
export function reportUnauthorized(status: number) {
  if (status === 401) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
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
    reportUnauthorized(response.status);
    const message = data && typeof data === 'object' && 'error' in data ? String((data as { error: unknown }).error) : '';
    throw new Error(message || `Request failed (HTTP ${response.status}).`);
  }
  return data as T;
}

const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
export const formatPaise = (paise: number | null | undefined) => paise == null ? '—' : rupees.format(paise / 100);
export const formatDate = (value?: string | null) => value ? new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—';
