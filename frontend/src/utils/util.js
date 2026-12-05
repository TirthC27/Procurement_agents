// One backend address for the whole app. Configure VITE_SERVER_URL; development defaults to the local Flask server.
const local = import.meta.env.DEV ? 'http://127.0.0.1:8000' : '';
export const SERVER_URL = (import.meta.env.VITE_SERVER_URL || local).replace(/\/$/, '');
export const PDF_SERVER_URL = (import.meta.env.VITE_PDF_SERVER_URL || SERVER_URL).replace(/\/$/, '');
