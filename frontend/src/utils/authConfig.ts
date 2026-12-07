/**
 * Sign-in mode. The default is server-side authentication: the backend checks the demo credentials
 * (DEMO_LOGIN_EMAIL / DEMO_LOGIN_PASSWORD) and issues a signed token, so no password is shipped in this bundle.
 * VITE_AUTH_MODE=demo restores the old client-only gate for offline UI work against an unauthenticated local backend.
 */
export const useBackendAuth = import.meta.env.VITE_AUTH_MODE !== 'demo';
export const demoEmail = import.meta.env.VITE_DEMO_EMAIL || 'admin@demo.com';
export const demoPassword = useBackendAuth ? '' : (import.meta.env.VITE_DEMO_PASSWORD || 'demo123');
export const demoToken = 'demo-token-123';
