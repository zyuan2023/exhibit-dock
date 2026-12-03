/**
 * Exhibit Dock's small UI kit: buttons, fields, cards, tabs, dialogs, skeletons, status
 * pills and empty states. Styles are in ../../theme/index.css (the ux-* classes).
 */
import {
  useEffect,
  useId,
  useRef,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type HTMLAttributes,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from 'react';

export function cx(...names: Array<string | false | null | undefined>): string {
  return names.filter(Boolean).join(' ');
}

// -- Button ----------------------------------------------------------------------

export type ButtonVariant = 'secondary' | 'primary' | 'ghost' | 'danger';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: 'md' | 'sm';
  /** Shows the button as working and blocks a second press. */
  pending?: boolean;
  icon?: ReactNode;
}

export function Button({ variant = 'secondary', size = 'md', pending = false, icon, className, children, disabled, type, ...rest }: ButtonProps) {
  return (
    <button
      type={type ?? 'button'}
      className={cx('ux-btn', variant !== 'secondary' && `ux-btn--${variant}`, size === 'sm' && 'ux-btn--sm', className)}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      {...rest}
    >
      {pending ? <span className="ux-spinner" aria-hidden="true" /> : icon}
      {children}
    </button>
  );
}

// -- Card ------------------------------------------------------------------------

export interface CardProps extends Omit<HTMLAttributes<HTMLElement>, 'title'> {
  title?: ReactNode;
}

export function Card({ title, className, children, ...rest }: CardProps) {
  return (
    <section className={cx('ux-card', className)} {...rest}>
      {title ? <h2 className="ux-card__title">{title}</h2> : null}
      {children}
    </section>
  );
}

// -- Dialog ----------------------------------------------------------------------

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  variant?: 'dialog' | 'drawer';
}

export function Dialog({ open, onClose, title, children, actions, variant = 'dialog' }: DialogProps) {
  const titleId = useId();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement as HTMLElement | null;
    const first = box.current?.querySelector<HTMLElement>('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
    (first ?? box.current)?.focus();
    return () => before?.focus?.();
  }, [open]);
  if (!open) return null;
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      onClose();
    }
  };
  return (
    <div className="ux-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={box}
        className={cx('ux-dialog', variant === 'drawer' && 'ux-dialog--drawer')}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <div className="ux-dialog__head">
          <h2 id={titleId}>{title}</h2>
          <button type="button" className="ux-btn ux-btn--ghost ux-btn--sm" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>
        <div className="ux-dialog__body">{children}</div>
        {actions ? <div className="ux-dialog__actions">{actions}</div> : null}
      </div>
    </div>
  );
}

// -- Empty state -----------------------------------------------------------------

export interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  body?: ReactNode;
  action?: ReactNode;
}

export function EmptyState({ icon, title, body, action }: EmptyStateProps) {
  return (
    <div className="ux-empty">
      {icon ? <div className="ux-empty__icon" aria-hidden="true">{icon}</div> : null}
      <p className="ux-empty__title">{title}</p>
      {body ? <div className="ux-empty__body">{body}</div> : null}
      {action ? <div className="ux-empty__action">{action}</div> : null}
    </div>
  );
}

// -- Fields ----------------------------------------------------------------------

interface FieldFrame {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
}

function Frame({ id, label, hint, error, required, className, children }: FieldFrame & { id: string; className?: string; children: ReactNode }) {
  return (
    <div className={cx('ux-field', error ? 'ux-field--error' : false, className)}>
      <label className="ux-field__label" htmlFor={id}>
        {label}
        {required ? (
          <span className="ux-field__req" aria-hidden="true">
            {' '}*
          </span>
        ) : null}
      </label>
      {children}
      {hint ? (
        <p className="ux-field__hint" id={`${id}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="ux-field__error" id={`${id}-error`} role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function described(id: string, hint: ReactNode, error: ReactNode): string | undefined {
  return [hint ? `${id}-hint` : '', error ? `${id}-error` : ''].filter(Boolean).join(' ') || undefined;
}

export type TextFieldProps = FieldFrame & Omit<InputHTMLAttributes<HTMLInputElement>, 'required'>;

export function TextField({ label, hint, error, required, id, className, ...rest }: TextFieldProps) {
  const made = useId();
  const fieldId = id ?? made;
  return (
    <Frame id={fieldId} label={label} hint={hint} error={error} required={required} className={className}>
      <input id={fieldId} className="ux-input" required={required} aria-invalid={error ? true : undefined} aria-describedby={described(fieldId, hint, error)} {...rest} />
    </Frame>
  );
}

export type SelectFieldProps = FieldFrame & Omit<SelectHTMLAttributes<HTMLSelectElement>, 'required'>;

export function SelectField({ label, hint, error, required, id, className, children, ...rest }: SelectFieldProps) {
  const made = useId();
  const fieldId = id ?? made;
  return (
    <Frame id={fieldId} label={label} hint={hint} error={error} required={required} className={className}>
      <select id={fieldId} className="ux-input" required={required} aria-invalid={error ? true : undefined} aria-describedby={described(fieldId, hint, error)} {...rest}>
        {children}
      </select>
    </Frame>
  );
}

export type TextareaFieldProps = FieldFrame & Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'required'>;

export function TextareaField({ label, hint, error, required, id, className, ...rest }: TextareaFieldProps) {
  const made = useId();
  const fieldId = id ?? made;
  return (
    <Frame id={fieldId} label={label} hint={hint} error={error} required={required} className={className}>
      <textarea id={fieldId} className="ux-input ux-input--area" required={required} aria-invalid={error ? true : undefined} aria-describedby={described(fieldId, hint, error)} {...rest} />
    </Frame>
  );
}

// -- Skeletons -------------------------------------------------------------------

export interface SkeletonProps {
  variant?: 'line' | 'title' | 'short' | 'block';
  width?: CSSProperties['width'];
  height?: CSSProperties['height'];
}

export function Skeleton({ variant = 'line', width, height }: SkeletonProps) {
  return <span className={cx('ux-skeleton', variant !== 'line' && `ux-skeleton--${variant}`)} style={{ width, height }} aria-hidden="true" />;
}

export function PanelSkeleton() {
  return (
    <div className="ux-panel-skeleton" aria-hidden="true">
      <Skeleton variant="title" />
      <Skeleton />
      <Skeleton />
      <Skeleton variant="short" />
    </div>
  );
}

export interface LoadingRegionProps {
  busy: boolean;
  /** Read out while busy, e.g. "Loading matters". */
  label: string;
  skeleton?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function LoadingRegion({ busy, label, skeleton, children, className }: LoadingRegionProps) {
  return (
    <div className={className} aria-busy={busy}>
      {busy ? (
        <>
          <span className="ux-sr-only" role="status">
            {label}
          </span>
          {skeleton ?? <PanelSkeleton />}
        </>
      ) : (
        children
      )}
    </div>
  );
}

// -- Status pill -----------------------------------------------------------------

export type StatusFamily = 'neutral' | 'active' | 'positive' | 'attention' | 'waived';

export interface StatusPillProps {
  family: StatusFamily;
  label: string;
  icon?: ReactNode;
}

export function StatusPill({ family, label, icon }: StatusPillProps) {
  return (
    <span className={`ux-pill ux-pill--${family}`}>
      {icon ? <span aria-hidden="true">{icon}</span> : null}
      {label}
    </span>
  );
}

// -- Tabs ------------------------------------------------------------------------

export interface TabItem {
  id: string;
  label: ReactNode;
  panel: ReactNode;
}

export interface TabsProps {
  /** Names the tab list for screen readers. */
  label: string;
  items: TabItem[];
  selected: string;
  onSelect: (id: string) => void;
}

export function Tabs({ label, items, selected, onSelect }: TabsProps) {
  const base = useId();
  const current = items.find((item) => item.id === selected) ?? items[0];
  const onKeyDown = (event: KeyboardEvent) => {
    const at = items.findIndex((item) => item.id === current?.id);
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step || at < 0) return;
    event.preventDefault();
    const next = items[(at + step + items.length) % items.length];
    onSelect(next.id);
    document.getElementById(`${base}-tab-${next.id}`)?.focus();
  };
  return (
    <div className="ux-tabs">
      <div className="ux-tabs__list" role="tablist" aria-label={label} onKeyDown={onKeyDown}>
        {items.map((item) => {
          const on = item.id === current?.id;
          return (
            <button
              key={item.id}
              id={`${base}-tab-${item.id}`}
              type="button"
              role="tab"
              className={cx('ux-tabs__tab', on && 'ux-tabs__tab--on')}
              aria-selected={on}
              aria-controls={`${base}-panel-${item.id}`}
              tabIndex={on ? 0 : -1}
              onClick={() => onSelect(item.id)}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      {current ? (
        <div id={`${base}-panel-${current.id}`} role="tabpanel" aria-labelledby={`${base}-tab-${current.id}`} className="ux-tabs__panel">
          {current.panel}
        </div>
      ) : null}
    </div>
  );
}

// -- Toast -----------------------------------------------------------------------

export interface ToastProps {
  message: ReactNode;
  onClose?: () => void;
}

export function Toast({ message, onClose }: ToastProps) {
  return (
    <div className="ux-toast" role="status">
      <span>{message}</span>
      {onClose ? (
        <button type="button" className="ux-btn ux-btn--ghost ux-btn--sm" onClick={onClose} aria-label="Dismiss">
          ×
        </button>
      ) : null}
    </div>
  );
}
