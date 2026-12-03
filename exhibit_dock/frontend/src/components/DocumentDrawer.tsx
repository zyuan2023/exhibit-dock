import { useEffect, useState } from 'react';
import { ExternalLink, FileText, Paperclip, SquareDashed } from 'lucide-react';
import { Button, Dialog, PanelSkeleton, TextareaField, TextField } from '@ux-kit/react';
import { api } from '../api';
import type { Decision, DocDetail, DocSummary } from '../api';
import { DECISIONS, HINT_LABELS, bytes, plural } from '../format';
import { redactHref } from '../router';
import { ErrorNote } from './Page';

const CHOICES = DECISIONS.filter((d) => d.value !== 'unreviewed');

export function DocumentDrawer({
  matterId,
  docId,
  onClose,
  onSaved,
  onRenamed,
}: {
  matterId: string;
  docId: string | null;
  onClose: () => void;
  onSaved: (doc: DocSummary) => void;
  onRenamed: () => void;
}) {
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [decision, setDecision] = useState<Decision>('unreviewed');
  const [title, setTitle] = useState('');
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    setDoc(null);
    setError('');
    if (!docId) return;
    // A slow answer for an earlier document must not replace a later selection.
    let current = true;
    api.document(matterId, docId).then(
      (d) => {
        if (!current) return;
        setDoc(d);
        setDecision(d.decision);
        setTitle(d.title);
        setNote(d.note);
      },
      (e: Error) => {
        if (current) setError(e.message);
      },
    );
    return () => {
      current = false;
    };
  }, [matterId, docId]);

  async function save() {
    if (!doc) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.decide(matterId, doc.id, decision, title, note);
      setDoc(updated);
      onSaved(updated);
      if (updated.file_name !== doc.file_name) onRenamed();
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open={docId !== null}
      onClose={onClose}
      variant="drawer"
      title={doc ? doc.subject || '(no subject)' : 'Document'}
      actions={
        <>
          <Button onClick={onClose}>Close</Button>
          <Button variant="primary" onClick={() => void save()} pending={saving} disabled={!doc || decision === 'unreviewed'}>
            Save decision
          </Button>
        </>
      }
    >
      <ErrorNote message={error} />
      {!doc ? (
        <div aria-busy={!error}>
          <span className="ux-sr-only">Loading the document</span>
          <div aria-hidden="true">
            <PanelSkeleton />
          </div>
        </div>
      ) : (
        <div className="ed-drawer">
          <p className="ed-file">{doc.file_name}</p>
          <p className="ed-muted ed-small">
            {doc.type}. Held by {doc.custodians.join(' and ')}.{' '}
            <a href={api.previewUrl(matterId, doc.id)} target="_blank" rel="noreferrer" className="ed-inline-link">
              <ExternalLink aria-hidden="true" />
              Open the Bates-ready PDF
            </a>
          </p>
          {doc.new_since_decision ? (
            <p className="ed-confirm" role="status">
              {plural(doc.new_since_decision, 'new message')} arrived since the decision. Review the thread and decide it again.
            </p>
          ) : null}
          <div className="ed-redact-cta" data-emphasis={decision === 'redact' || undefined}>
            <span className="ed-small">
              {doc.redactions
                ? `${plural(doc.redactions, 'redaction box')} drawn.`
                : decision === 'redact'
                  ? 'Needs redaction: draw the boxes before it can be produced.'
                  : 'No redactions drawn.'}
            </span>
            <a className={`ux-btn ux-btn--sm${decision === 'redact' ? ' ux-btn--primary' : ''}`} href={redactHref(matterId, doc.id)}>
              <SquareDashed aria-hidden="true" />
              {doc.redactions ? 'Edit redactions' : 'Redact'}
            </a>
          </div>

          <fieldset className="ed-decision">
            <legend>Decision</legend>
            {CHOICES.map((choice) => (
              <label key={choice.value} className="ed-choice" data-selected={decision === choice.value || undefined}>
                <input type="radio" name="decision" value={choice.value} checked={decision === choice.value} onChange={() => setDecision(choice.value)} />
                <span>
                  <strong>{choice.label}</strong>
                  <span className="ed-muted ed-small">{choice.help}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <TextField
            label="Short description for the file name (optional)"
            hint="Replaces the subject-based part of the name, such as GTM Deck Pushback."
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <TextareaField
            label="Note for counsel (optional)"
            hint="Goes in the index's review notes, never on the PDF."
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={2}
          />

          {doc.hints.length ? (
            <section>
              <h3>Why it was flagged</h3>
              <ul className="ed-hints">
                {doc.hints.map((hint, i) => (
                  <li key={i}>
                    <span className="ed-hint-label">
                      {HINT_LABELS[hint.kind]}: {hint.label}
                    </span>
                    <blockquote className="ed-quote">
                      {hint.quote}
                      <span className="ed-muted ed-small"> (message {hint.message_index + 1})</span>
                    </blockquote>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          <section>
            <h3>Messages</h3>
            {doc.items.map((item, i) => (
              <article key={item.message_id || i} className="ed-message">
                <dl className="ed-headers">
                  <dt>From</dt>
                  <dd>{item.from}</dd>
                  <dt>To</dt>
                  <dd>{item.to}</dd>
                  {item.cc ? (
                    <>
                      <dt>Cc</dt>
                      <dd>{item.cc}</dd>
                    </>
                  ) : null}
                  <dt>Date (as sent)</dt>
                  <dd>{item.date_header || '(none)'}</dd>
                  <dt>Received by Gmail</dt>
                  <dd className="ed-mono">{item.received}</dd>
                  {item.date_drift ? (
                    <>
                      <dt>Check</dt>
                      <dd>The sender's date and Gmail's receipt time differ by more than 10 minutes.</dd>
                    </>
                  ) : null}
                </dl>
                <pre className="ed-body">{item.body || '(empty body)'}</pre>
                {item.attachments.length ? (
                  <ul className="ed-attachments">
                    {item.attachments.map((a) => (
                      <li key={a.sha256}>
                        <Paperclip aria-hidden="true" />
                        {a.filename} <span className="ed-muted ed-small">({a.type}, {bytes(a.size)})</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                <p className="ed-muted ed-small ed-hash">
                  <FileText aria-hidden="true" />
                  Native SHA-256 <code>{item.sha256}</code>
                </p>
              </article>
            ))}
          </section>
        </div>
      )}
    </Dialog>
  );
}
