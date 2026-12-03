import { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, CircleAlert, CircleCheck, Download, Stamp } from 'lucide-react';
import { Button, EmptyState, LoadingRegion, StatusPill, TextField } from '@ux-kit/react';
import { api } from '../api';
import type { DocSummary, Matter, ProductionRow, ProductionSettings } from '../api';
import { ErrorNote, PageHeader, TableSkeleton } from '../components/Page';
import { plural, when } from '../format';
import { batesLabel, readiness } from '../production';
import { href, redactHref } from '../router';

function Checks({ row }: { row: ProductionRow }) {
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

function VolumeRow({ matterId, row, latest }: { matterId: string; row: ProductionRow; latest: boolean }) {
  const [open, setOpen] = useState(false);
  const failing = row.summary.checks.filter((c) => !c.passed).length;
  const detailId = `ed-volume-${row.id}`;
  return (
    <>
      <tr>
        <td>
          <span className="ed-mono ed-volume">{row.volume}</span>
          <div className="ed-muted ed-small">{when(row.built_ms)}</div>
        </td>
        <td className="ed-mono ed-nowrap">
          {row.begin_bates} to {row.end_bates}
        </td>
        <td className="ux-num">{row.summary.documents}</td>
        <td className="ux-num">{row.summary.pages}</td>
        <td className="ux-num">{row.summary.redacted_pages}</td>
        <td className="ux-num">{row.summary.natives}</td>
        <td>
          <button type="button" className="ed-link-button ed-expand" aria-expanded={open} aria-controls={detailId} onClick={() => setOpen(!open)}>
            {open ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
            <StatusPill family={failing ? 'attention' : 'positive'} label={failing ? `${failing} need attention` : 'All checks pass'} />
          </button>
        </td>
        <td className="ed-row-actions">
          <a className={`ux-btn ux-btn--sm${latest ? ' ux-btn--primary' : ''}`} href={api.productionDownloadUrl(matterId, row.id)}>
            <Download aria-hidden="true" />
            Download .zip
          </a>
        </td>
      </tr>
      {open ? (
        <tr id={detailId} className="ed-volume-detail">
          <td colSpan={8}>
            <Checks row={row} />
            <p className="ed-small ed-hash">
              <span className="ed-muted">Manifest SHA-256</span> <code>{row.summary.manifest_sha256}</code>
            </p>
            <p className="ed-muted ed-small">
              {plural(row.summary.families, 'family')}
              {row.summary.designation ? `, designated ${row.summary.designation}` : ''}. The same matter state and settings rebuild the
              same files, so this fingerprint can be compared later.
            </p>
          </td>
        </tr>
      ) : null}
    </>
  );
}

function MissingBoxes({ matterId, docs }: { matterId: string; docs: DocSummary[] }) {
  return (
    <section className="ed-confirm" role="group" aria-labelledby="ed-missing-title">
      <CircleAlert aria-hidden="true" />
      <div className="ed-confirm__body">
        <strong id="ed-missing-title">
          {docs.length === 1
            ? '1 document marked Needs redaction has no redaction boxes yet.'
            : `${docs.length} documents marked Needs redaction have no redaction boxes yet.`}
        </strong>
        <p>Draw the boxes on each one, or change its decision in Review, before building.</p>
        <ul className="ed-missing">
          {docs.map((d) => (
            <li key={d.id}>
              <a href={redactHref(matterId, d.id)}>{d.subject || '(no subject)'}</a> <span className="ed-file">{d.file_name}</span>
            </li>
          ))}
        </ul>
        <div>
          <a className="ux-btn" href={href(matterId, 'review')}>
            Go to Review
          </a>
        </div>
      </div>
    </section>
  );
}

export function ProductionScreen({ matter }: { matter: Matter }) {
  const [settings, setSettings] = useState<ProductionSettings | null>(null);
  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [rows, setRows] = useState<ProductionRow[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [building, setBuilding] = useState(false);
  const [built, setBuilt] = useState('');

  const reload = useCallback(() => {
    setLoadError('');
    const fail = (what: string) => (e: Error) => setLoadError(`${what} could not be loaded: ${e.message}`);
    api.documents(matter.id).then(setDocs, fail('The documents'));
    api.productions(matter.id).then(setRows, fail('The volumes'));
    api.nextProduction(matter.id).then(setSettings, fail('The suggested settings'));
  }, [matter.id]);
  useEffect(reload, [reload]);

  const ready = useMemo(() => readiness(docs ?? []), [docs]);
  const preview = settings ? batesLabel(settings.prefix, settings.start, settings.padding) : '';
  const set = (field: keyof ProductionSettings, value: string | number) => setSettings((s) => (s ? { ...s, [field]: value } : s));

  async function build() {
    if (!settings) return;
    setBuilding(true);
    setError('');
    setBuilt('');
    try {
      const row = await api.buildProduction(matter.id, { ...settings, prefix: settings.prefix.trim().toUpperCase() });
      setBuilt(`Built ${row.volume}: ${row.begin_bates} to ${row.end_bates}.`);
      reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBuilding(false);
    }
  }

  const total = ready.produce + ready.redact;
  const canBuild = Boolean(settings && docs && ready.ready) && !building;

  return (
    <div className="ed-page">
      <PageHeader
        title="Production"
        lede="After privilege review, stamps Bates numbers on the documents decided Produce or Needs redaction, burns in their redactions, and writes the DAT and OPT load files. Privileged documents are never included."
      />
      <ErrorNote message={loadError} />

      <section className="ux-card ed-section" aria-labelledby="ed-next-title">
        <h2 id="ed-next-title">Next volume</h2>
        <LoadingRegion busy={docs === null && !loadError} label="Loading what will be produced" skeleton={<span className="ux-skeleton" />}>
          {docs ? (
            <p>
              {total === 0
                ? 'Nothing is decided Produce or Needs redaction yet, so there is nothing to produce.'
                : `${plural(total, 'document')} will be produced (${ready.produce} Produce, ${ready.redact} Needs redaction), each with its attachments.`}{' '}
              {total === 0 ? <a href={href(matter.id, 'review')}>Decide documents in Review.</a> : null}
            </p>
          ) : null}
        </LoadingRegion>
        {docs && ready.missing.length ? <MissingBoxes matterId={matter.id} docs={ready.missing} /> : null}

        <LoadingRegion busy={settings === null && !loadError} label="Loading the suggested settings" skeleton={<TableSkeleton columns={3} rows={2} />}>
          {settings ? (
            <form
              className="ed-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (canBuild) void build();
              }}
            >
              <div className="ed-production-fields">
                <TextField
                  label="Bates prefix"
                  hint="Capital letters, digits, _ or -; up to 12."
                  required
                  maxLength={12}
                  value={settings.prefix}
                  onChange={(e) => set('prefix', e.target.value.toUpperCase())}
                />
                <TextField
                  label="Start number"
                  hint="Continues after the last volume."
                  type="number"
                  min={1}
                  required
                  value={Number.isFinite(settings.start) ? settings.start : ''}
                  onChange={(e) => set('start', e.target.valueAsNumber)}
                />
                <TextField
                  label="Digits"
                  hint="6 to 10."
                  type="number"
                  min={6}
                  max={10}
                  required
                  value={Number.isFinite(settings.padding) ? settings.padding : ''}
                  onChange={(e) => set('padding', e.target.valueAsNumber)}
                />
                <TextField label="Volume name" hint="Names the folder and load files." required maxLength={40} value={settings.volume} onChange={(e) => set('volume', e.target.value)} />
                <TextField
                  label="Designation (optional)"
                  hint="Stamped bottom-left, such as CONFIDENTIAL."
                  maxLength={60}
                  value={settings.designation}
                  onChange={(e) => set('designation', e.target.value)}
                />
              </div>
              <p className="ed-preview">
                First page will be stamped <code data-testid="bates-preview">{preview}</code>
              </p>
              <ErrorNote message={error} />
              {built ? (
                <p className="ed-notice" role="status">
                  {built}
                </p>
              ) : null}
              <div>
                <Button variant="primary" type="submit" icon={<Stamp aria-hidden="true" />} pending={building} disabled={!canBuild}>
                  Build production volume
                </Button>
              </div>
            </form>
          ) : null}
        </LoadingRegion>
      </section>

      <section className="ed-section-flat" aria-labelledby="ed-volumes-title">
        <h2 id="ed-volumes-title">Volumes</h2>
        <LoadingRegion busy={rows === null && !loadError} label="Loading volumes" skeleton={<TableSkeleton columns={6} rows={2} />}>
          {rows && rows.length === 0 ? (
            <EmptyState
              icon={<Stamp aria-hidden="true" />}
              title="No production yet"
              body="Each volume holds stamped images, text, natives of unredacted documents, per-document PDFs, the DAT and OPT load files, a redaction log and a manifest."
            />
          ) : rows ? (
            <div className="ux-table-wrap">
              <table className="ux-table">
                <thead>
                  <tr>
                    <th scope="col">Volume</th>
                    <th scope="col">Bates range</th>
                    <th scope="col" className="ux-num">
                      Documents
                    </th>
                    <th scope="col" className="ux-num">
                      Pages
                    </th>
                    <th scope="col" className="ux-num">
                      Redacted pages
                    </th>
                    <th scope="col" className="ux-num">
                      Natives
                    </th>
                    <th scope="col">Checks</th>
                    <th scope="col">
                      <span className="ux-sr-only">Download</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {[...rows].reverse().map((row, i) => (
                    <VolumeRow key={row.id} matterId={matter.id} row={row} latest={i === 0} />
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </LoadingRegion>
      </section>
    </div>
  );
}
