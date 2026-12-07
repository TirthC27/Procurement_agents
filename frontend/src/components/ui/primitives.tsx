import { ButtonHTMLAttributes, forwardRef, HTMLAttributes, InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes, useId } from 'react';
import { Link, LinkProps } from 'react-router-dom';
import { Loader2 } from 'lucide-react';

export const cx = (...parts: Array<string | number | false | null | undefined>) => parts.filter(Boolean).join(' ');

export type ButtonVariant = 'primary' | 'dark' | 'secondary' | 'ghost' | 'danger';
const variantClass: Record<ButtonVariant, string> = {
  primary: 'bt-btn-primary',
  dark: 'bt-btn-dark',
  secondary: 'bt-btn-secondary',
  ghost: 'bt-btn-ghost',
  danger: 'bt-btn-danger',
};
export const buttonClass = (variant: ButtonVariant = 'secondary', size: 'sm' | 'md' = 'md', extra?: string) =>
  cx('bt-btn', size === 'sm' && 'bt-btn-sm', variantClass[variant], extra);

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: 'sm' | 'md';
  icon?: ReactNode;
  loading?: boolean;
};

/** Standard button. `loading` shows a spinner and disables the button; it never implies progress. */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', size = 'md', icon, loading, className, children, disabled, type = 'button', ...rest }, ref) {
  return (
    <button ref={ref} type={type} className={buttonClass(variant, size, className)} disabled={disabled || loading} {...rest}>
      {loading ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
});

export function ButtonLink({ variant = 'secondary', size = 'md', icon, className, children, ...rest }: LinkProps & {
  variant?: ButtonVariant; size?: 'sm' | 'md'; icon?: ReactNode;
}) {
  return <Link className={buttonClass(variant, size, className)} {...rest}>{icon}{children}</Link>;
}

/** Icon-only button with an accessible label and native tooltip. */
export function IconButton({ label, children, className, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button type="button" aria-label={label} title={label}
      className={cx('inline-flex h-9 w-9 items-center justify-center rounded-btn text-ink transition-colors hover:bg-subtle disabled:opacity-45', className)}
      {...rest}>
      {children}
    </button>
  );
}

/** `strong` uses the 1.5px dark border reserved for main panels; the default is a quiet hairline card. */
export function Card({ children, className, strong, as: Tag = 'div', ...rest }: HTMLAttributes<HTMLElement> & {
  strong?: boolean; as?: 'div' | 'section' | 'article' | 'aside';
}) {
  return <Tag className={cx(strong ? 'bt-panel' : 'bt-card', className)} {...rest}>{children}</Tag>;
}

export function CardHeader({ title, description, actions, icon, className }: {
  title: ReactNode; description?: ReactNode; actions?: ReactNode; icon?: ReactNode; className?: string;
}) {
  return (
    <div className={cx('flex flex-wrap items-start justify-between gap-3', className)}>
      <div className="flex min-w-0 items-start gap-3">
        {icon && <span className="mt-0.5 text-ink">{icon}</span>}
        <div className="min-w-0">
          <h2 className="bt-h3">{title}</h2>
          {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
        </div>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageHeader({ title, description, actions, eyebrow, meta }: {
  title: ReactNode; description?: ReactNode; actions?: ReactNode; eyebrow?: ReactNode; meta?: ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0 max-w-3xl">
        {eyebrow && <div className="bt-eyebrow mb-1.5">{eyebrow}</div>}
        <h1 className="bt-h1">{title}</h1>
        {description && <p className="mt-1.5 text-[15px] text-muted">{description}</p>}
        {meta && <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px] text-muted">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

/** A content container with the standard page margins. */
export function Page({ children, wide, className }: { children: ReactNode; wide?: boolean; className?: string }) {
  return <div className={cx('mx-auto w-full px-4 py-6 sm:px-6 lg:px-8 lg:py-8', wide ? 'max-w-[1680px]' : 'max-w-[1240px]', className)}>{children}</div>;
}

export function Field({ label, hint, error, required, children, htmlFor, className }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; required?: boolean; children: ReactNode; htmlFor?: string; className?: string;
}) {
  return (
    <div className={className}>
      <label className="bt-label" htmlFor={htmlFor}>{label}{required && <span className="ml-0.5 text-danger" aria-hidden>*</span>}</label>
      {children}
      {error ? <p role="alert" className="mt-1.5 text-xs font-medium text-danger">{error}</p> : hint && <p className="bt-hint">{hint}</p>}
    </div>
  );
}

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input({ className, ...rest }, ref) {
  return <input ref={ref} className={cx('bt-input', className)} {...rest} />;
});
export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Select({ className, children, ...rest }, ref) {
  return <select ref={ref} className={cx('bt-input pr-8', className)} {...rest}>{children}</select>;
});
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(function Textarea({ className, ...rest }, ref) {
  return <textarea ref={ref} className={cx('bt-input min-h-[96px]', className)} {...rest} />;
});

/** Label + description + control row used on settings screens. */
export function SettingRow({ label, description, control }: { label: ReactNode; description?: ReactNode; control: ReactNode }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-3 border-b border-hairline py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
      <div id={id} className="min-w-0">
        <p className="text-sm font-semibold text-ink">{label}</p>
        {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
      </div>
      <div aria-labelledby={id} className="flex-shrink-0">{control}</div>
    </div>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (value: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className={cx('relative inline-flex h-6 w-11 flex-shrink-0 items-center rounded-full border-[1.5px] border-line transition-colors disabled:opacity-45',
        checked ? 'bg-accent' : 'bg-subtle')}>
      <span className={cx('inline-block h-4 w-4 rounded-full border-[1.5px] border-line bg-surface transition-transform', checked ? 'translate-x-[22px]' : 'translate-x-[3px]')} />
    </button>
  );
}

/** Horizontally scrollable table frame. */
export function TableFrame({ children, className }: { children: ReactNode; className?: string }) {
  // `relative` keeps absolutely positioned descendants (e.g. sr-only labels) inside the scroll container.
  return <div className={cx('relative overflow-x-auto', className)}>{children}</div>;
}

export function KeyValue({ label, value, className }: { label: ReactNode; value: ReactNode; className?: string }) {
  return (
    <div className={cx('min-w-0', className)}>
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5 truncate text-sm font-semibold text-ink bt-num">{value}</dd>
    </div>
  );
}
