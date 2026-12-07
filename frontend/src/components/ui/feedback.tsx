import { ReactNode, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, ChevronDown, AlertCircle, CloudOff, Info, Loader2, X } from 'lucide-react';
import { cx } from './primitives';

/* ---------------------------------------------------------------- Status */

export type Tone = 'neutral' | 'green' | 'accent' | 'yellow' | 'lilac' | 'red' | 'outline';
const toneClass: Record<Tone, string> = {
  neutral: 'bg-subtle text-[#4A524B]',
  green: 'bg-mint text-[#245A2B]',
  accent: 'bg-accent text-ink border border-line',
  yellow: 'bg-butter text-butter-ink',
  lilac: 'bg-lilac text-lilac-ink',
  red: 'bg-danger-surface text-danger',
  outline: 'border border-hairline bg-surface text-muted',
};
const dotClass: Record<Tone, string> = {
  neutral: 'bg-[#9AA19A]', green: 'bg-[#3E9B4B]', accent: 'bg-line', yellow: 'bg-[#C2A51C]',
  lilac: 'bg-[#7D67B0]', red: 'bg-danger', outline: 'bg-[#B9C0B6]',
};

export function Badge({ tone = 'neutral', children, dot = true, className, title }: {
  tone?: Tone; children: ReactNode; dot?: boolean; className?: string; title?: string;
}) {
  return (
    <span title={title} className={cx('inline-flex max-w-full items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold', toneClass[tone], className)}>
      {dot && <span className={cx('h-1.5 w-1.5 flex-shrink-0 rounded-full', dotClass[tone])} aria-hidden />}
      <span className="truncate">{children}</span>
    </span>
  );
}

/**
 * Shared procurement states. Supplier compliance problems (held, failed) are red; provider outages are
 * neutral because they are temporary system issues, not supplier issues; AI work in progress is lilac.
 */
const STATUS: Record<string, { tone: Tone; label: string }> = {
  eligible: { tone: 'green', label: 'Eligible' },
  awarded: { tone: 'accent', label: 'Awarded' },
  held: { tone: 'red', label: 'Held' },
  failed: { tone: 'red', label: 'Evaluation failed' },
  clarification: { tone: 'yellow', label: 'Awaiting clarification' },
  needs_clarification: { tone: 'yellow', label: 'Awaiting clarification' },
  provider_pending: { tone: 'neutral', label: 'Provider unavailable' },
  pending: { tone: 'lilac', label: 'Evaluation in progress' },
  queued: { tone: 'lilac', label: 'Queued' },
  running: { tone: 'lilac', label: 'Evaluating' },
  completed: { tone: 'green', label: 'Evaluated' },
  superseded: { tone: 'outline', label: 'Superseded' },
  no_quotation: { tone: 'outline', label: 'No quotation' },
  draft: { tone: 'neutral', label: 'Draft' },
  live: { tone: 'green', label: 'Active' },
  ready: { tone: 'green', label: 'Indexed' },
  indexing: { tone: 'lilac', label: 'Indexing' },
  not_indexed: { tone: 'outline', label: 'Not indexed' },
  rejected: { tone: 'red', label: 'Rejected' },
  approved: { tone: 'green', label: 'Approved' },
  awaiting_review: { tone: 'yellow', label: 'Awaiting review' },
};

export const statusTone = (status?: string | null): Tone => (status && STATUS[status]?.tone) || 'neutral';
export const humanize = (value?: string | null) => (value || '').replace(/_/g, ' ').replace(/^\w/, c => c.toUpperCase());

export function StatusBadge({ status, label, className, title }: { status?: string | null; label?: ReactNode; className?: string; title?: string }) {
  const known = status ? STATUS[status] : undefined;
  return <Badge tone={known?.tone || 'neutral'} className={className} title={title}>{label ?? known?.label ?? (humanize(status) || 'Unknown')}</Badge>;
}

/* ---------------------------------------------------------------- Notices */

export type NoticeTone = 'info' | 'success' | 'warning' | 'error' | 'provider' | 'ai';
const noticeStyle: Record<NoticeTone, { box: string; icon: ReactNode }> = {
  info: { box: 'bg-subtle text-ink', icon: <Info className="h-4 w-4" /> },
  success: { box: 'bg-mint text-[#1F4D25]', icon: <Check className="h-4 w-4" /> },
  warning: { box: 'bg-butter text-butter-ink', icon: <AlertTriangle className="h-4 w-4" /> },
  error: { box: 'bg-danger-surface text-danger', icon: <AlertCircle className="h-4 w-4" /> },
  provider: { box: 'bg-subtle text-[#3E4740] border border-dashed border-[#B9C0B6]', icon: <CloudOff className="h-4 w-4" /> },
  ai: { box: 'bg-lilac text-lilac-ink', icon: <Info className="h-4 w-4" /> },
};

/** Inline message. Use `error` only for genuine errors and `provider` for temporary model-provider failures. */
export function Notice({ tone = 'info', title, children, action, className, onDismiss, ...rest }: {
  tone?: NoticeTone; title?: ReactNode; children?: ReactNode; action?: ReactNode; className?: string; onDismiss?: () => void;
  'data-testid'?: string;
}) {
  const style = noticeStyle[tone];
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={cx('flex items-start gap-2.5 rounded-xl px-3.5 py-2.5 text-[13px]', style.box, className)} {...rest}>
      <span className="mt-0.5 flex-shrink-0">{style.icon}</span>
      <div className="min-w-0 flex-1">
        {title && <p className="font-semibold">{title}</p>}
        {children && <div className={cx(title && 'mt-0.5', 'break-words')}>{children}</div>}
      </div>
      {action && <div className="flex-shrink-0">{action}</div>}
      {onDismiss && <button type="button" aria-label="Dismiss" onClick={onDismiss} className="flex-shrink-0 rounded p-0.5 hover:bg-black/5"><X className="h-4 w-4" /></button>}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cx('h-5 w-5 animate-spin text-muted', className)} aria-hidden />;
}

export function LoadingState({ label = 'Loading…', className }: { label?: ReactNode; className?: string }) {
  return (
    <div role="status" className={cx('flex items-center justify-center gap-2.5 py-12 text-sm text-muted', className)}>
      <Spinner /> <span>{label}</span>
    </div>
  );
}

export function EmptyState({ icon, title, description, action, className }: {
  icon?: ReactNode; title: ReactNode; description?: ReactNode; action?: ReactNode; className?: string;
}) {
  return (
    <div className={cx('flex flex-col items-center justify-center px-6 py-12 text-center', className)}>
      {icon && <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl border border-hairline bg-subtle text-muted">{icon}</div>}
      <p className="text-[15px] font-bold text-ink">{title}</p>
      {description && <p className="mt-1 max-w-sm text-[13px] text-muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({ title = 'Something went wrong', message, action }: { title?: ReactNode; message?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-danger-surface text-danger"><AlertCircle className="h-5 w-5" /></div>
      <p className="text-[15px] font-bold text-ink">{title}</p>
      {message && <p className="mt-1 max-w-md text-[13px] text-muted">{message}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

/* ---------------------------------------------------------------- Disclosure */

/** Progressive disclosure for technical detail (model traces, raw data, calculations). */
export function Disclosure({ title, summary, children, defaultOpen = false, className, icon, open: controlled, onToggle }: {
  title: ReactNode; summary?: ReactNode; children: ReactNode; defaultOpen?: boolean; className?: string; icon?: ReactNode;
  open?: boolean; onToggle?: (open: boolean) => void;
}) {
  const [inner, setInner] = useState(defaultOpen);
  const open = controlled ?? inner;
  const toggle = () => { setInner(!open); onToggle?.(!open); };
  return (
    <div className={cx('rounded-xl border border-hairline bg-surface', className)}>
      <button type="button" aria-expanded={open} onClick={toggle}
        className="flex w-full items-center justify-between gap-3 rounded-xl px-4 py-3 text-left transition-colors hover:bg-canvas">
        <span className="flex min-w-0 items-center gap-2.5">
          {icon && <span className="flex-shrink-0 text-muted">{icon}</span>}
          <span className="truncate text-sm font-semibold text-ink">{title}</span>
        </span>
        <span className="flex flex-shrink-0 items-center gap-2 text-[13px] text-muted">
          {summary}
          <ChevronDown className={cx('h-4 w-4 transition-transform', open && 'rotate-180')} />
        </span>
      </button>
      {open && <div className="border-t border-hairline px-4 py-3">{children}</div>}
    </div>
  );
}

/* ---------------------------------------------------------------- Tabs */

export type TabItem = { id: string; label: ReactNode; icon?: ReactNode; badge?: ReactNode; disabled?: boolean };

/**
 * Underline tabs for switching views within a page. Rendered as pressed buttons (not role="tab") so
 * existing regression scripts that select views with getByRole('button', { name }) keep working.
 */
export function Tabs({ items, value, onChange, className, ariaLabel }: {
  items: TabItem[]; value: string; onChange: (id: string) => void; className?: string; ariaLabel?: string;
}) {
  return (
    <div role="group" aria-label={ariaLabel} className={cx('flex gap-1 overflow-x-auto border-b border-hairline', className)}>
      {items.map(item => {
        const active = item.id === value;
        return (
          <button key={item.id} type="button" aria-pressed={active} disabled={item.disabled} onClick={() => onChange(item.id)}
            className={cx('-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-semibold transition-colors disabled:opacity-45',
              active ? 'border-line text-ink' : 'border-transparent text-muted hover:text-ink')}>
            {item.icon}{item.label}{item.badge}
          </button>
        );
      })}
    </div>
  );
}

/** Segmented control for mutually exclusive modes. */
export function Segmented({ items, value, onChange, className, ariaLabel }: {
  items: TabItem[]; value: string; onChange: (id: string) => void; className?: string; ariaLabel?: string;
}) {
  return (
    <div role="group" aria-label={ariaLabel} className={cx('inline-flex max-w-full overflow-x-auto rounded-xl border-[1.5px] border-line bg-surface p-1', className)}>
      {items.map(item => {
        const active = item.id === value;
        return (
          <button key={item.id} type="button" aria-pressed={active} disabled={item.disabled} onClick={() => onChange(item.id)}
            className={cx('inline-flex items-center gap-2 whitespace-nowrap rounded-lg px-3.5 py-1.5 text-sm font-semibold transition-colors disabled:opacity-45',
              active ? 'bg-accent text-ink' : 'text-muted hover:text-ink')}>
            {item.icon}{item.label}{item.badge}
          </button>
        );
      })}
    </div>
  );
}

/* ---------------------------------------------------------------- Modal and drawer */

export function Modal({ open, onClose, title, description, children, footer, side = false, width = 'max-w-lg' }: {
  open: boolean; onClose: () => void; title: ReactNode; description?: ReactNode; children: ReactNode; footer?: ReactNode;
  side?: boolean; width?: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  // Callers pass inline `onClose` arrows, so keep the latest one in a ref. Depending on it would re-run the effect on
  // every parent render and re-focus the panel, which steals focus from fields and closes an open native <select>.
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') closeRef.current(); };
    window.addEventListener('keydown', onKey);
    // Focus the dialog once when it opens; never pull focus from a control inside it.
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus();
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-[60] flex">
      <div className="absolute inset-0 bg-ink/30" onClick={onClose} aria-hidden />
      <div ref={panel} tabIndex={-1} role="dialog" aria-modal="true"
        className={cx('relative flex max-h-full w-full flex-col bg-surface shadow-pop outline-none',
          side ? cx('ml-auto h-full border-l-[1.5px] border-line', width) : cx('m-auto max-h-[90vh] rounded-card border-[1.5px] border-line', width))}>
        <div className="flex items-start justify-between gap-4 border-b border-hairline px-6 py-4">
          <div className="min-w-0">
            <h2 className="text-lg font-bold text-ink">{title}</h2>
            {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
          </div>
          <button type="button" aria-label="Close dialog" onClick={onClose} className="rounded-btn p-1.5 text-muted hover:bg-subtle hover:text-ink"><X className="h-5 w-5" /></button>
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
        {footer && <div className="flex flex-wrap items-center justify-end gap-2 border-t border-hairline px-6 py-4">{footer}</div>}
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- Stepper */

export type Step = { id: string; label: ReactNode; state: 'done' | 'current' | 'upcoming'; onClick?: () => void; hint?: string };

/** Horizontal progress stepper. Steps are navigational only; they never change backend state. */
export function Stepper({ steps, className }: { steps: Step[]; className?: string }) {
  return (
    <ol className={cx('flex items-center gap-1 overflow-x-auto', className)}>
      {steps.map((step, index) => (
        <li key={step.id} className="flex flex-shrink-0 items-center gap-1">
          <span title={step.hint}
            className={cx('inline-flex items-center gap-2 rounded-full py-1 pl-1 pr-3 text-[13px] font-semibold',
              step.state === 'current' ? 'bg-accent text-ink' : step.state === 'done' ? 'text-ink' : 'text-muted')}>
            <span className={cx('flex h-6 w-6 items-center justify-center rounded-full border-[1.5px] text-xs',
              step.state === 'upcoming' ? 'border-[#B9C0B6] bg-surface text-muted' : 'border-line bg-surface text-ink')}>
              {step.state === 'done' ? <Check className="h-3.5 w-3.5" strokeWidth={2.5} /> : index + 1}
            </span>
            {step.label}
          </span>
          {index < steps.length - 1 && <span className={cx('h-[1.5px] w-5 sm:w-8', step.state === 'done' ? 'bg-line' : 'bg-hairline')} aria-hidden />}
        </li>
      ))}
    </ol>
  );
}

/* ---------------------------------------------------------------- Metric */

export function Metric({ label, value, hint, icon, tone, onClick }: {
  label: ReactNode; value: ReactNode; hint?: ReactNode; icon?: ReactNode; tone?: 'mint' | 'butter' | 'lilac' | 'plain'; onClick?: () => void;
}) {
  const bg = tone === 'mint' ? 'bg-mint' : tone === 'butter' ? 'bg-butter' : tone === 'lilac' ? 'bg-lilac' : 'bg-surface';
  const body = (
    <>
      {icon && <span className="flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-full border-[1.5px] border-line bg-surface text-ink">{icon}</span>}
      <span className="min-w-0">
        <span className="block text-[26px] font-[750] leading-none text-ink bt-num">{value}</span>
        <span className="mt-1.5 block text-[13px] font-semibold text-ink">{label}</span>
        {hint && <span className="block text-xs text-muted">{hint}</span>}
      </span>
    </>
  );
  const className = cx('flex w-full items-center gap-4 rounded-card border-[1.5px] border-line px-5 py-4 text-left', bg);
  return onClick
    ? <button type="button" onClick={onClick} className={cx(className, 'transition-colors hover:border-ink hover:bg-canvas')}>{body}</button>
    : <div className={className}>{body}</div>;
}
