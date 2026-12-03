import { useEffect, useState } from 'react';
import { ShieldCheck } from 'lucide-react';
import { LoadingRegion, PanelSkeleton } from '@ux-kit/react';
import { api } from '../api';
import type { AuditRow, AuditVerify, Matter } from '../api';
import { ErrorNote, PageHeader } from '../components/Page';
import { actionLabel, plural, when } from '../format';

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
    case 'redactions_saved':
      return `${d.document}: ${d.boxes} boxes`;
    case 'production_built':
      return `${d.volume}: ${d.range}, ${d.documents} documents, ${d.pages} pages`;
    case 'production_requested':
    case 'production_downloaded':
      return String(d.volume ?? '');
    case 'production_refused':
      return String(d.reason ?? '');
    default:
      return typeof d.name === 'string' ? d.name : '';
  }
}

/** Whether every entry still links to the one before it (each carries the previous entry's hash). */
function AuditChain({ chain }: { chain: AuditVerify | null }) {
  if (!chain) return null;
  if (!chain.ok) {
    return (
      <ErrorNote
        message={`The audit trail was altered at entry ${chain.first_bad_seq ?? '?'}. Entries from there on cannot be trusted; do not produce until this is explained.`}
      />
    );
  }
  return (
    <p className="ed-notice" role="status">
      <ShieldCheck aria-hidden="true" />
      <span>{plural(chain.entries, 'entry')}, chain intact.</span>
    </p>
  );
}

/** The append-only record of what happened in this matter (Audit & Lineage). */
export function Activity({ matter }: { matter: Matter }) {
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [error, setError] = useState('');
  const [chain, setChain] = useState<AuditVerify | null>(null);
  const [chainError, setChainError] = useState('');
  useEffect(() => {
    api.activity(matter.id).then(setRows, (e: Error) => setError(e.message));
    api.verifyAudit(matter.id).then(setChain, (e: Error) => setChainError(`The audit trail could not be checked: ${e.message}`));
  }, [matter.id]);

  return (
    <div className="ed-page">
      <PageHeader title="Activity" lede="Everything done in this matter, newest first. Entries are never edited or removed." />
      <AuditChain chain={chain} />
      <ErrorNote message={chainError} />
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
