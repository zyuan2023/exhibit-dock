import { useCallback, useEffect, useMemo, useState } from 'react';
import { CircleAlert, CircleCheck, Download, FolderOutput, FolderTree, ShieldAlert } from 'lucide-react';
import { Button, EmptyState, LoadingRegion, StatusPill, Tabs } from '@ux-kit/react';
import { api } from '../api';
import type { DocSummary, ExportRow, Matter } from '../api';
import { ErrorNote, PageHeader, TableSkeleton } from '../components/Page';
import { when } from '../format';

const LAYOUT = [
  ['01_MASTER_NATIVES_DO_NOT_TOUCH', 'The exact originals: each email as .eml and each attachment as sent. Read-only.'],
  ['02_BATES_READY_PDFs', 'One full-page, searchable PDF per document, named YYYY-MM-DD_Sender_Description. Attachments follow their email.'],
  ['03_DO_NOT_PRODUCE_PRIVILEGED', 'Privileged documents and their originals, held back.'],
  ['Exhibit_Index.xlsx', 'Filename, Date, Document Type, Relevance / Privilege Flag. Detail, review notes and checks on further sheets.'],
  ['HASHES.sha256 and COLLECTION_LOG.json', 'A fingerprint of every file, and every search that was run.'],
];

function Checks({ row }: { row: ExportRow }) {
  return (
    <ul className="ed-checks">
      {row.summary.checks.map((check) => (
        <li key={check.name}>
          {check.passed ? <CircleCheck aria-hidden="true" className="ed-ok" /> : <CircleAlert aria-hidden="true" className="ed-warn" />}
          <div>
            <strong>{check.name}</strong> <StatusPill family={check.passed ? 'positive' : 'attention'} label={check.passed ? 'Pass' : 'Needs attention'} />
            <div className="ed-muted ed-small">{check.detail}</div>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Files({ row }: { row: ExportRow }) {
  return (
    <div className="ux-table-wrap">
      <table className="ux-table">
        <thead>
          <tr>
            <th scope="col">Filename</th>
            <th scope="col">Date</th>
            <th scope="col">Document type</th>
            <th scope="col">Relevance / privilege flag</th>
          </tr>
        </thead>
        <tbody>
          {row.summary.files.map((file) => (
            <tr key={`${file.folder}/${file.name}`}>
              <td className="ed-file">
                {file.folder.startsWith('03') ? <span className="ed-muted">03_DO_NOT_PRODUCE_PRIVILEGED/</span> : null}
                {file.name}
              </td>
              <td className="ed-nowrap">{file.date}</td>
              <td>{file.type}</td>
              <td>{file.flag}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ExportCard({ matterId, row, latest }: { matterId: string; row: ExportRow; latest: boolean }) {
  const [tab, setTab] = useState('checks');
  const failing = row.summary.checks.filter((c) => !c.passed).length;
  return (
    <section className="ux-card ed-section">
      <div className="ed-export-head">
        <div>
          <h2>{row.folder}</h2>
          <p className="ed-muted">
            Built {when(row.built_ms)}. {row.summary.documents} documents to produce ({row.summary.redaction} flagged for redaction),{' '}
            {row.summary.privileged} held back as privileged.
          </p>
        </div>
        <div className="ed-export-downloads">
          <a className={`ux-btn${latest ? ' ux-btn--primary' : ''}`} href={api.downloadUrl(matterId, row.id)}>
            <Download aria-hidden="true" />
            Download handoff .zip
          </a>
          {row.summary.privileged_folder ? (
            <a className="ux-btn" href={api.privilegedUrl(matterId, row.id)}>
              <ShieldAlert aria-hidden="true" />
              Privileged set (separate .zip)
            </a>
          ) : null}
        </div>
      </div>
      {row.summary.privileged_folder ? (
        <p className="ed-muted">
          The handoff holds nothing of the privileged documents. Send the privileged set to counsel on its own, never to a
          production team.
        </p>
      ) : null}
      <Tabs
        label="Handoff folder detail"
        selected={tab}
        onSelect={setTab}
        items={[
          { id: 'checks', label: failing ? `Checks (${failing} need attention)` : 'Checks', panel: <Checks row={row} /> },
          { id: 'files', label: `Index (${row.summary.files.length} files)`, panel: <Files row={row} /> },
        ]}
      />
    </section>
  );
}

export function ExportScreen({ matter }: { matter: Matter }) {
  const [rows, setRows] = useState<ExportRow[] | null>(null);
  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [rowsError, setRowsError] = useState('');
  const [docsError, setDocsError] = useState('');
  const [error, setError] = useState('');
  const [building, setBuilding] = useState(false);
  // An in-page confirmation before building with undecided documents (never a browser dialog).
  const [confirming, setConfirming] = useState(false);

  const reload = useCallback(() => {
    setRowsError('');
    setDocsError('');
    api.exports(matter.id).then(setRows, (e: Error) => setRowsError(e.message));
    api.documents(matter.id).then(setDocs, (e: Error) => setDocsError(e.message));
  }, [matter.id]);
  useEffect(reload, [reload]);

  const counts = useMemo(() => {
    const by = (value: string) => (docs ?? []).filter((d) => d.decision === value).length;
    return {
      produce: by('produce'),
      redact: by('redact'),
      privileged: by('privileged'),
      open: by('unreviewed') + by('unsure'),
    };
  }, [docs]);

  async function build() {
    setConfirming(false);
    setBuilding(true);
    setError('');
    try {
      await api.buildExport(matter.id);
      reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBuilding(false);
    }
  }

  function requestBuild() {
    if (counts.open > 0) setConfirming(true);
    else void build();
  }

  return (
    <div className="ed-page">
      <PageHeader
        title="Handoff folder"
        lede="Builds the folder counsel receives. No Bates numbers are applied: the firm stamps its own prefix after its privilege review. Every page keeps a clear bottom margin for that."
        actions={
          <Button
            variant="primary"
            icon={<FolderOutput aria-hidden="true" />}
            pending={building}
            onClick={requestBuild}
            disabled={!docs || confirming}
          >
            Build handoff folder
          </Button>
        }
      />
      <ErrorNote message={docsError ? `The documents could not be loaded, so the folder cannot be built yet: ${docsError}` : ''} />
      <ErrorNote message={rowsError ? `The handoff folders could not be loaded: ${rowsError}` : ''} />
      <ErrorNote message={error} />
      {confirming ? (
        <section className="ed-confirm" role="group" aria-labelledby="ed-confirm-title">
          <CircleAlert aria-hidden="true" />
          <div className="ed-confirm__body">
            <strong id="ed-confirm-title">
              {counts.open === 1 ? '1 undecided document will be left out.' : `${counts.open} undecided documents will be left out.`}
            </strong>
            <p>
              Documents not yet reviewed, or marked Unsure, go into neither the handoff nor the privileged set. Decide them in Review
              first, or build without them.
            </p>
            <div className="ed-actions">
              <Button variant="primary" onClick={() => void build()}>
                Build without them
              </Button>
              <Button onClick={() => setConfirming(false)}>Cancel</Button>
            </div>
          </div>
        </section>
      ) : null}
      <div className="ed-stats">
        {[
          ['To produce', counts.produce + counts.redact],
          ['Flagged for redaction', counts.redact],
          ['Held back as privileged', counts.privileged],
          ['Still undecided', counts.open],
        ].map(([label, value]) => (
          <div key={label as string} className="ux-card ed-stat">
            <span className="ux-kicker">{label}</span>
            <LoadingRegion busy={docs === null && !docsError} label={`Loading ${label}`} skeleton={<span className="ux-skeleton ux-skeleton--title" />}>
              <span className="ed-stat__value">{docs ? value : '-'}</span>
            </LoadingRegion>
          </div>
        ))}
      </div>

      <LoadingRegion busy={rows === null && !rowsError} label="Loading handoff folders" skeleton={<TableSkeleton columns={4} rows={3} />}>
        {rows && rows.length === 0 ? (
          <section className="ux-card ed-section">
            <EmptyState
              icon={<FolderTree aria-hidden="true" />}
              title="No handoff folder yet"
              body="Mark documents in Review, then build. The folder will hold:"
            />
            <dl className="ed-layout">
              {LAYOUT.map(([name, text]) => (
                <div key={name}>
                  <dt>
                    <code>{name}</code>
                  </dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
          </section>
        ) : (
          (rows ?? []).map((row, index) => <ExportCard key={row.id} matterId={matter.id} row={row} latest={index === 0} />)
        )}
      </LoadingRegion>
    </div>
  );
}
