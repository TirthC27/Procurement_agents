import { useState } from 'react';
import { Scale } from 'lucide-react';
import { accessHeaders, API_ROOT, formatPaise } from '../../../services/http';
import { Badge, Button, Disclosure, Input, Notice, Select, parseRupeeInput } from '../../ui';

/** Mandatory budget state from the backend (GET /tenders/<id> procurement.budget). */
export type BudgetState = {
  status: 'none' | 'confirmed' | 'unresolved' | 'conflict';
  reason: string | null;
  ceiling: { amount_inr: number; includes_gst: boolean } | null;
  entered: { amount_inr: number; includes_gst: boolean; resolution_note?: string } | null;
  extracted: { amount_inr: number | null; amounts: number[]; includes_gst: boolean | null; bases_conflict: boolean;
    evidence: { page: number; quote: string; amount_inr: number; includes_gst: boolean | null }[] } | null;
  estimated_value_inr?: number | null;
};

const rupees = (value?: number | null) => formatPaise(value == null ? null : Math.round(value * 100));
const basis = (includes?: boolean | null) => includes == null ? 'GST basis not stated' : includes ? 'including GST' : 'excluding GST';
const TONE = { none: 'outline', confirmed: 'green', unresolved: 'yellow', conflict: 'red' } as const;
const LABEL = { none: 'No mandatory ceiling', confirmed: 'Ceiling enforced', unresolved: 'Needs confirmation', conflict: 'Conflict' } as const;

/**
 * Mandatory budget ceiling: the buyer-entered value, ceilings stated in the tender PDF with their evidence, and the
 * actions to confirm or correct them. Quotations stay ineligible while the ceiling is unresolved or in conflict.
 */
export function BudgetPanel({ tenderId, budget, awarded, actor, onChange }: {
  tenderId: string; budget?: BudgetState; awarded: boolean; actor: string; onChange: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [amount, setAmount] = useState('');
  const [gst, setGst] = useState<'' | 'incl' | 'excl'>('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (!budget) return null;
  const extracted = budget.extracted;

  async function save(ceiling: { amount_inr: number; includes_gst: boolean; resolution_note?: string } | null) {
    setBusy(true); setError('');
    try {
      const response = await fetch(`${API_ROOT}/tenders/${encodeURIComponent(tenderId)}/budget-ceiling`, {
        method: 'PUT', headers: accessHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ budget_ceiling: ceiling, actor }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
      setEditing(false); onChange();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The budget could not be saved.');
    } finally { setBusy(false); }
  }

  function submitEdit() {
    const value = parseRupeeInput(amount);
    if (value == null || Number.isNaN(value) || value <= 0) return setError('Enter the ceiling in rupees.');
    if (!gst) return setError('State whether the ceiling includes GST.');
    void save({ amount_inr: value, includes_gst: gst === 'incl', ...(note.trim() ? { resolution_note: note.trim() } : {}) });
  }

  const summary = budget.ceiling ? `${rupees(budget.ceiling.amount_inr)} ${basis(budget.ceiling.includes_gst)}` : LABEL[budget.status];
  return (
    <Disclosure title="Mandatory budget" icon={<Scale className="h-4 w-4" />} summary={summary}
      defaultOpen={budget.status === 'unresolved' || budget.status === 'conflict'} className="mt-4" >
      <div className="space-y-3 text-[13px]" data-testid="budget-panel">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={TONE[budget.status]}>{LABEL[budget.status]}</Badge>
          {budget.reason && <span className="text-muted">{budget.reason}</span>}
        </div>
        <dl className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div><dt className="text-xs text-muted">Estimated value (not enforced)</dt><dd className="font-semibold bt-num">{rupees(budget.estimated_value_inr)}</dd></div>
          <div><dt className="text-xs text-muted">Entered ceiling</dt><dd className="font-semibold bt-num">{budget.entered ? `${rupees(budget.entered.amount_inr)} ${basis(budget.entered.includes_gst)}` : '—'}</dd></div>
          <div><dt className="text-xs text-muted">Stated in the tender document</dt><dd className="font-semibold bt-num">
            {extracted ? (extracted.amounts.map(rupees).join(' / ') + ` ${basis(extracted.includes_gst)}`) : '—'}</dd></div>
        </dl>
        {extracted?.evidence.map((item, index) => <p key={index} className="text-xs text-muted">Page {item.page} · “{item.quote}”</p>)}
        {budget.entered?.resolution_note && <p className="text-xs text-muted">Resolution note · {budget.entered.resolution_note}</p>}
        {error && <Notice tone="error">{error}</Notice>}
        {!awarded && !editing && <div className="flex flex-wrap gap-2">
          {extracted?.amount_inr != null && extracted.includes_gst != null && budget.status === 'unresolved' &&
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void save({ amount_inr: extracted.amount_inr as number, includes_gst: extracted.includes_gst as boolean })}>
              Confirm {rupees(extracted.amount_inr)} {basis(extracted.includes_gst)}</Button>}
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => {
            setAmount(budget.entered ? String(budget.entered.amount_inr) : extracted?.amount_inr != null ? String(extracted.amount_inr) : '');
            setGst(budget.entered ? (budget.entered.includes_gst ? 'incl' : 'excl') : extracted?.includes_gst == null ? '' : extracted.includes_gst ? 'incl' : 'excl');
            setNote(budget.entered?.resolution_note || ''); setEditing(true);
          }}>{budget.entered ? 'Edit ceiling' : 'Enter ceiling'}</Button>
          {budget.entered && <Button size="sm" variant="ghost" disabled={busy} onClick={() => void save(null)}>Remove entered ceiling</Button>}
        </div>}
        {editing && <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_160px]">
          <Input aria-label="Ceiling amount" className="bt-num" value={amount} onChange={e => setAmount(e.target.value)} placeholder="₹ 15,000" />
          <Select aria-label="Ceiling GST basis" value={gst} onChange={e => setGst(e.target.value as '' | 'incl' | 'excl')}>
            <option value="">GST basis</option><option value="incl">Including GST</option><option value="excl">Excluding GST</option>
          </Select>
          {extracted && <Input aria-label="Resolution note" className="sm:col-span-2" value={note} onChange={e => setNote(e.target.value)}
            placeholder="Resolution note, required if this differs from the tender document (e.g. corrigendum reference)" />}
          <div className="flex gap-2 sm:col-span-2">
            <Button size="sm" variant="primary" disabled={busy} onClick={submitEdit}>Save ceiling</Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
          </div>
        </div>}
      </div>
    </Disclosure>
  );
}
