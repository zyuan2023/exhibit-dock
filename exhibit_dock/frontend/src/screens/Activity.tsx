import { useEffect, useState } from 'react';
import { LoadingRegion, PanelSkeleton } from '@ux-kit/react';
import { api } from '../api';
import type { AuditRow, Matter } from '../api';
import { ErrorNote, PageHeader } from '../components/Page';
import { actionLabel, when } from '../format';

function describe(row: AuditRow): string {
  const d = row.detail as Record<string, unknown>;
  switch (row.action) {
    case 'account_connected':
    case 'account_disconnected':
      return `${d.custodian ? `${d.custodian}, ` : ''}${d.address ?? ''}`;
    case 'collected': {
      const result = d.result as { added?: number } | undefined;
      return `${d.custodian}: ${result?.added ?? 0} new messages`;
    }
    case 'decision':
      return `${d.document}: ${String(d.decision).replace('_', ' ')}`;
    case 'export_built':
      return `${d.folder}: ${d.documents} to produce, ${d.privileged} privileged`;
    case 'export_downloaded':
      return String(d.folder ?? '');
    default:
      return typeof d.name === 'string' ? d.name : '';
  }
}

/** The append-only record of what happened in this matter (Audit & Lineage). */
export function Activity({ matter }: { matter: Matter }) {
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    api.activity(matter.id).then(setRows, (e: Error) => setError(e.message));
  }, [matter.id]);

  return (
    <div className="ed-page">
      <PageHeader title="Activity" lede="Everything done in this matter, newest first. Entries are never edited or removed." />
      <ErrorNote message={error} />
      <LoadingRegion busy={rows === null && !error} label="Loading activity" skeleton={<PanelSkeleton />}>
        <ol className="ed-audit">
          {(rows ?? []).map((row) => (
            <li key={row.seq}>
              <span className="ed-mono ed-muted">{when(row.at_ms)}</span>
              <span className="ed-audit__action">{actionLabel(row.action)}</span>
              <span>{describe(row)}</span>
            </li>
          ))}
        </ol>
      </LoadingRegion>
    </div>
  );
}
