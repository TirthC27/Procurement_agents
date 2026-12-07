/** Display helpers shared by redesigned pages. They never invent values: unknown input renders as an em dash. */
export const DASH = '—';

const rupeeFormat = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
/** Formats a whole-rupee amount (tender estimates are stored in rupees). */
export const formatRupees = (value?: number | null) => (value == null || Number.isNaN(value) ? DASH : rupeeFormat.format(value));

export const formatDay = (value?: string | null) => {
  if (!value) return DASH;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? DASH : date.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
};

/**
 * Calendar days from today until the date of `value` in the viewer's time zone (0 = today, negative when past),
 * or null when unknown. Counting calendar dates, not elapsed 24-hour periods, means a deadline later today is 0
 * and one at 05:30 tomorrow is 1. Date.UTC on the local calendar fields avoids daylight-saving offsets.
 */
export const daysUntil = (value?: string | null, now: Date = new Date()) => {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.round((day(date) - day(now)) / 86_400_000);
};

const SCALES: Record<string, number> = { thousand: 1_000, lakh: 100_000, lakhs: 100_000, lac: 100_000, crore: 10_000_000, crores: 10_000_000 };
/**
 * Parses a rupee amount typed into a form: "15000", "₹45,00,000", "Rs. 12,744.50", "1.5 lakh", "2 crore".
 * Returns null for a blank field (no value, not zero) and NaN for text that is not an amount, so invalid input is
 * rejected instead of being saved as a partial number (parseFloat("1.5 lakh") would give 1.5).
 */
export const parseRupeeInput = (text: string): number | null => {
  const cleaned = text.trim().replace(/^(?:₹|rs\.?|inr)\s*/i, '').replace(/\/-$/, '').trim();
  if (!cleaned) return null;
  const match = cleaned.match(/^(\d[\d,]*(?:\.\d+)?)\s*([a-z]+)?$/i);
  if (!match) return NaN;
  const groups = match[1].split('.')[0].split(',');
  if (groups.length > 1 && (groups.slice(1).some(part => part.length !== 2 && part.length !== 3) || groups[groups.length - 1].length !== 3)) return NaN;
  const scale = match[2] ? SCALES[match[2].toLowerCase()] : 1;
  if (!scale) return NaN;
  const value = Number(match[1].replace(/,/g, '')) * scale;
  // Amounts are stored in rupees; keep at most two decimals (paise).
  return Number.isFinite(value) ? Math.round(value * 100) / 100 : NaN;
};

/** Tender stage as stored by the backend (draft | live | awarded) mapped to UI language. */
export const tenderStageLabel = (stage?: string) => stage === 'live' ? 'Active' : stage === 'awarded' ? 'Awarded' : stage === 'draft' ? 'Draft' : (stage || DASH);
export const tenderStageStatus = (stage?: string) => stage === 'awarded' ? 'awarded' : stage === 'live' ? 'live' : 'draft';
