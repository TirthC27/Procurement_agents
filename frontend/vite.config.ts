import { defineConfig, loadEnv } from 'vite';

// The production bundle calls the backend at VITE_SERVER_URL (fixed at build time). A hosted build without it would
// send API requests to the static host and fail at run time, so Vercel/CI builds stop here instead.
export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_');
  if (command === 'build') {
    const server = (env.VITE_SERVER_URL || '').trim();
    const hosted = Boolean(process.env.VERCEL || process.env.CI);
    if (!server) {
      const message = 'VITE_SERVER_URL is not set; the build will call its own origin for API requests.';
      if (hosted) throw new Error(`${message} Set it to the backend URL, e.g. https://bidtrust-backend.onrender.com.`);
      console.warn(`[bidtrust] ${message}`);
    } else if (hosted && !server.startsWith('https://')) {
      throw new Error('VITE_SERVER_URL must be an https:// URL for hosted builds (secure WebSockets and microphone access).');
    }
  }
  return {};
});
