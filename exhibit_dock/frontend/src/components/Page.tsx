import type { ReactNode } from 'react';
import { CircleAlert } from 'lucide-react';

export function PageHeader({ title, lede, actions }: { title: string; lede?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="ed-page-head">
      <div>
        <h1>{title}</h1>
        {lede ? <p className="ed-lede">{lede}</p> : null}
      </div>
      {actions ? <div className="ed-page-head__actions">{actions}</div> : null}
    </header>
  );
}

/** A persistent, in-place error (never a popup). */
export function ErrorNote({ message }: { message: string }) {
  if (!message) return null;
  return (
    <div role="alert" className="ed-alert">
      <CircleAlert aria-hidden="true" />
      <span>{message}</span>
    </div>
  );
}

export function TableSkeleton({ columns, rows = 5 }: { columns: number; rows?: number }) {
  return (
    <div className="ux-table-wrap">
      <table className="ux-table">
        <thead>
          <tr>
            {Array.from({ length: columns }, (_, i) => (
              <th key={i}>
                <span className="ux-skeleton ux-skeleton--short" aria-hidden="true" />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: rows }, (_, r) => (
            <tr key={r}>
              {Array.from({ length: columns }, (_, c) => (
                <td key={c}>
                  <span className="ux-skeleton" aria-hidden="true" />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
