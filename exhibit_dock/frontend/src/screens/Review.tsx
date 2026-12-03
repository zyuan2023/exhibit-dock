import { useCallback, useEffect, useMemo, useState } from 'react';
import { CalendarClock, FileSearch, MailPlus, Paperclip, ShieldAlert, SquareDashed, Users } from 'lucide-react';
import { EmptyState, LoadingRegion, StatusPill, TextField } from '@ux-kit/react';
import { api } from '../api';
import type { Decision, DocSummary, Matter } from '../api';
import { DocumentDrawer } from '../components/DocumentDrawer';
import { ErrorNote, PageHeader, TableSkeleton } from '../components/Page';
import { DECISIONS, HINT_LABELS, decisionMeta, plural } from '../format';

type Flag = 'privileged' | 'sensitive' | 'issue' | 'drift';
const FLAGS: { value: Flag; label: string }[] = [
  { value: 'privileged', label: HINT_LABELS.privileged },
  { value: 'sensitive', label: HINT_LABELS.sensitive },
  { value: 'issue', label: 'Tagged with an issue' },
  { value: 'drift', label: 'Sent and received times differ' },
];

function hasFlag(doc: DocSummary, flag: Flag): boolean {
  return flag === 'drift' ? doc.date_drift : doc.hint_kinds.includes(flag);
}

export function Review({ matter }: { matter: Matter }) {
  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [error, setError] = useState('');
  const [decisions, setDecisions] = useState<Set<Decision>>(new Set());
  const [flags, setFlags] = useState<Set<Flag>>(new Set());
  const [custodian, setCustodian] = useState('');
  const [text, setText] = useState('');
  const [openId, setOpenId] = useState<string | null>(null);

  const reload = useCallback(() => {
    api.documents(matter.id).then(setDocs, (e: Error) => setError(e.message));
  }, [matter.id]);
  useEffect(reload, [reload]);

  const custodians = useMemo(() => [...new Set((docs ?? []).flatMap((d) => d.custodians))].sort(), [docs]);
  const shown = useMemo(() => {
    const needle = text.trim().toLowerCase();
    return (docs ?? []).filter(
      (d) =>
        (decisions.size === 0 || decisions.has(d.decision)) &&
        [...flags].every((f) => hasFlag(d, f)) &&
        (!custodian || d.custodians.includes(custodian)) &&
        (!needle || `${d.subject} ${d.sender} ${d.file_name}`.toLowerCase().includes(needle)),
    );
  }, [docs, decisions, flags, custodian, text]);

  const toggle = <T,>(set: Set<T>, value: T, update: (s: Set<T>) => void) => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    update(next);
  };
  const count = (pred: (d: DocSummary) => boolean) => (docs ?? []).filter(pred).length;
  const open = (docs ?? []).filter((d) => d.decision === 'unreviewed' || d.decision === 'unsure').length;

  return (
    <div className="ed-page">
      <PageHeader
        title="Review"
        lede={
          docs
            ? `${docs.length} documents, oldest first. ${open} still need a decision. A thread is one document, with every message in it.`
            : 'Documents, oldest first.'
        }
      />
      <ErrorNote message={error} />
      <div className="ed-filter-layout">
        <aside className="ed-filters" aria-label="Filters">
          <TextField label="Search" placeholder="Subject, sender or file name" value={text} onChange={(e) => setText(e.target.value)} />
          <fieldset>
            <legend>Decision</legend>
            {DECISIONS.map((d) => (
              <label key={d.value} className="ed-check">
                <input type="checkbox" checked={decisions.has(d.value)} onChange={() => toggle(decisions, d.value, setDecisions)} />
                <span>{d.label}</span>
                <span className="ed-count">{count((x) => x.decision === d.value)}</span>
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend>Flags</legend>
            {FLAGS.map((f) => (
              <label key={f.value} className="ed-check">
                <input type="checkbox" checked={flags.has(f.value)} onChange={() => toggle(flags, f.value, setFlags)} />
                <span>{f.label}</span>
                <span className="ed-count">{count((x) => hasFlag(x, f.value))}</span>
              </label>
            ))}
          </fieldset>
          {custodians.length > 1 ? (
            <fieldset>
              <legend>Custodian</legend>
              <label className="ed-check">
                <input type="radio" name="custodian" checked={!custodian} onChange={() => setCustodian('')} />
                <span>Everyone</span>
              </label>
              {custodians.map((c) => (
                <label key={c} className="ed-check">
                  <input type="radio" name="custodian" checked={custodian === c} onChange={() => setCustodian(c)} />
                  <span>{c}</span>
                </label>
              ))}
            </fieldset>
          ) : null}
        </aside>

        <section className="ed-filter-main" aria-label="Documents">
          <LoadingRegion busy={docs === null && !error} label="Loading documents" skeleton={<TableSkeleton columns={5} rows={6} />}>
            {docs && docs.length === 0 ? (
              <EmptyState
                icon={<FileSearch aria-hidden="true" />}
                title="Nothing collected yet"
                body="Connect a mailbox and collect; the documents appear here in time order."
                action={
                  <a className="ux-btn ux-btn--primary" href={`#/matters/${matter.id}/sources`}>
                    Go to mailboxes
                  </a>
                }
              />
            ) : shown.length === 0 && docs ? (
              <EmptyState icon={<FileSearch aria-hidden="true" />} title="No documents match these filters" body="Clear a filter to see more." />
            ) : (
              <div className="ux-table-wrap">
                <table className="ux-table ed-review-table">
                  <thead>
                    <tr>
                      <th scope="col">Date</th>
                      <th scope="col">Document</th>
                      <th scope="col">Flags</th>
                      <th scope="col">Decision</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((doc) => {
                      const meta = decisionMeta(doc.decision);
                      return (
                        <tr key={doc.id}>
                          <td className="ed-nowrap ed-mono">
                            <span className="ed-when">
                              <span>{doc.first_at.split(' ')[0]}</span>
                              <span className="ed-muted">{doc.first_at.split(' ').slice(1, 3).join(' ')}</span>
                            </span>
                          </td>
                          <td>
                            <button type="button" className="ed-link-button" onClick={() => setOpenId(doc.id)}>
                              {doc.subject || '(no subject)'}
                            </button>
                            <div className="ed-muted ed-small">
                              {doc.sender}
                              {doc.messages > 1 ? `, ${doc.messages} messages` : ''}
                            </div>
                            <div className="ed-file ed-small">{doc.file_name}</div>
                          </td>
                          <td>
                            <div className="ed-flags">
                              {doc.hint_kinds.includes('privileged') ? (
                                <span className="ed-flag" title={HINT_LABELS.privileged}>
                                  <ShieldAlert aria-hidden="true" />
                                  Possibly privileged
                                </span>
                              ) : null}
                              {doc.hint_kinds.includes('sensitive') ? <span className="ed-flag">May need redaction</span> : null}
                              {doc.issues.map((issue) => (
                                <span key={issue} className="ed-flag">
                                  {issue}
                                </span>
                              ))}
                              {doc.attachments ? (
                                <span className="ed-flag" title="Attachments">
                                  <Paperclip aria-hidden="true" />
                                  {doc.attachments}
                                </span>
                              ) : null}
                              {doc.custodians.length > 1 ? (
                                <span className="ed-flag" title={`Held by ${doc.custodians.join(' and ')}`}>
                                  <Users aria-hidden="true" />
                                  {doc.custodians.length}
                                </span>
                              ) : null}
                              {doc.date_drift ? (
                                <span className="ed-flag" title="The sender's date and Gmail's receipt time differ by more than 10 minutes">
                                  <CalendarClock aria-hidden="true" />
                                  Times differ
                                </span>
                              ) : null}
                            </div>
                          </td>
                          <td>
                            <div className="ed-flags">
                              <StatusPill family={meta.family} label={meta.label} />
                              {doc.redactions ? (
                                <span className="ed-flag" title="Redaction boxes drawn">
                                  <SquareDashed aria-hidden="true" />
                                  {plural(doc.redactions, 'redaction')}
                                </span>
                              ) : null}
                              {doc.new_since_decision ? (
                                <span className="ed-flag ed-flag--attention" title="The decision was made before these messages arrived">
                                  <MailPlus aria-hidden="true" />
                                  {plural(doc.new_since_decision, 'new message')} since the decision
                                </span>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </LoadingRegion>
        </section>
      </div>
      <DocumentDrawer
        matterId={matter.id}
        docId={openId}
        onClose={() => setOpenId(null)}
        onSaved={(updated) => setDocs((all) => (all ?? []).map((d) => (d.id === updated.id ? updated : d)))}
        onRenamed={reload}
      />
    </div>
  );
}
