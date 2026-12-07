import { ReactNode, useEffect } from 'react';
import { ArrowLeft, Save } from 'lucide-react';
import { Button, Card, CardHeader, Field, Input, Notice, Select, Textarea } from '../ui';

/** Field values shared by the Create Tender and Update Tender forms. */
export type TenderBasicValues = {
  title: string;
  estimatedValue: string;
  earnestMoneyDeposit: string;
  closingDate: string;
  description: string;
  /** Optional binding maximum, distinct from the estimated value. '' = no mandatory ceiling. */
  budgetCeiling: string;
  budgetIncludesGst: '' | 'incl' | 'excl';
};

export type BudgetCeiling = { amount_inr: number; includes_gst: boolean } | null;

/** Builds the API ceiling from the form, or an error message. A blank amount means no mandatory ceiling. */
export function ceilingFromForm(values: TenderBasicValues, parse: (text: string) => number | null): { ceiling: BudgetCeiling } | { error: string } {
  const amount = parse(values.budgetCeiling);
  if (amount == null) return { ceiling: null };
  if (Number.isNaN(amount) || amount <= 0) return { error: 'Enter the mandatory budget ceiling in rupees, or leave it blank.' };
  if (!values.budgetIncludesGst) return { error: 'State whether the mandatory budget ceiling includes GST.' };
  return { ceiling: { amount_inr: amount, includes_gst: values.budgetIncludesGst === 'incl' } };
}

/** Section 1: basic tender information. Purely presentational; the parent owns state and validation. */
export function TenderBasicSection({ values, onChange, titlePlaceholder }: {
  values: TenderBasicValues;
  onChange: (field: keyof TenderBasicValues, value: string) => void;
  titlePlaceholder: string;
}) {
  return (
    <Card strong as="section" className="p-6">
      <CardHeader title="Basic information" description="Fields marked * are required." />
      <div className="mt-5 grid grid-cols-1 gap-5 sm:grid-cols-2">
        <Field label="Tender Title" required htmlFor="tender-title" className="sm:col-span-2">
          <Input id="tender-title" type="text" value={values.title} onChange={e => onChange('title', e.target.value)}
            placeholder={titlePlaceholder} required />
        </Field>
        <Field label="Estimated Value" required htmlFor="tender-estimated-value" hint="In rupees.">
          <Input id="tender-estimated-value" type="text" inputMode="decimal" className="bt-num" value={values.estimatedValue}
            onChange={e => onChange('estimatedValue', e.target.value)} placeholder="₹ 45,00,000" required />
        </Field>
        <Field label="Earnest Money Deposit (EMD)" required htmlFor="tender-emd" hint="In rupees.">
          <Input id="tender-emd" type="text" inputMode="decimal" className="bt-num" value={values.earnestMoneyDeposit}
            onChange={e => onChange('earnestMoneyDeposit', e.target.value)} placeholder="₹ 50,000" required />
        </Field>
        <Field label="Mandatory budget ceiling" htmlFor="tender-budget-ceiling"
          hint="Optional. Only if the tender sets a binding maximum; the estimated value is never enforced.">
          <div className="flex gap-2">
            <Input id="tender-budget-ceiling" type="text" inputMode="decimal" className="bt-num min-w-0 flex-1" value={values.budgetCeiling}
              onChange={e => onChange('budgetCeiling', e.target.value)} placeholder="₹ 15,000" />
            <Select aria-label="Budget ceiling GST basis" className="w-[150px]" value={values.budgetIncludesGst}
              onChange={e => onChange('budgetIncludesGst', e.target.value)}>
              <option value="">GST basis</option>
              <option value="incl">Including GST</option>
              <option value="excl">Excluding GST</option>
            </Select>
          </div>
        </Field>
        <Field label="Closing Date" required htmlFor="tender-closing-date">
          <Input id="tender-closing-date" type="date" value={values.closingDate} onChange={e => onChange('closingDate', e.target.value)} required />
        </Field>
        <Field label="Description" htmlFor="tender-description" className="sm:col-span-2">
          <Textarea id="tender-description" value={values.description} onChange={e => onChange('description', e.target.value)}
            placeholder="Enter detailed description of the tender requirements..." rows={4} />
        </Field>
      </div>
    </Card>
  );
}

/** Sticky action bar at the bottom of the form so Cancel and the submit action stay visible while scrolling. */
export function TenderFormActions({ onCancel, submitLabel, note }: { onCancel: () => void; submitLabel: string; note?: ReactNode }) {
  return (
    <div className="sticky bottom-4 z-10 flex flex-wrap items-center justify-between gap-3 rounded-card border-[1.5px] border-line bg-surface px-5 py-3">
      <p className="text-[13px] text-muted">{note}</p>
      <div className="flex items-center gap-2">
        <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
        <Button type="submit" variant="primary" icon={<Save className="h-4 w-4" />}>{submitLabel}</Button>
      </div>
    </div>
  );
}

export function BackToTenders({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted transition-colors hover:text-ink">
      <ArrowLeft className="h-4 w-4" aria-hidden /> Tenders
    </button>
  );
}

export type TenderToastState = { message: string; type: 'success' | 'error' | 'info' };

/**
 * Floating result message. Same timing as the previous SimpleToast (closes after 3 seconds), rendered with
 * Notice so errors carry role="alert" and success/info carry role="status".
 */
export function TenderToast({ toast, onClose }: { toast: TenderToastState; onClose: () => void }) {
  useEffect(() => {
    const timer = setTimeout(() => onClose(), 3000);
    return () => clearTimeout(timer);
  }, [onClose]);
  const tone = toast.type === 'success' ? 'success' : toast.type === 'error' ? 'error' : 'info';
  return (
    <div className="fixed bottom-24 right-4 z-50 w-[calc(100%-2rem)] max-w-sm">
      <Notice tone={tone} onDismiss={onClose} className="shadow-pop">{toast.message}</Notice>
    </div>
  );
}
