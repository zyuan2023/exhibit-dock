import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { ArrowLeft, CircleAlert, Paperclip, Mail, Save, Trash2 } from 'lucide-react';
import { Button, LoadingRegion, PanelSkeleton, SelectField } from '@ux-kit/react';
import { api } from '../api';
import type { AppConfig, DocDetail, DocPart, Matter, RedactionBox } from '../api';
import { ErrorNote, PageHeader } from '../components/Page';
import { decisionMeta, plural } from '../format';
import { bigEnough, pdfToPercent, pixelsToPdf, sameBoxes } from '../production';
import { href, redactHref } from '../router';

/** A box in the editor: the saved shape plus a local key for selection. */
type EditBox = RedactionBox & { key: number };

interface Drag {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

let nextKey = 1;
const withKeys = (boxes: RedactionBox[]): EditBox[] => boxes.map((b) => ({ ...b, key: nextKey++ }));
const stripKeys = (boxes: EditBox[]): RedactionBox[] => boxes.map(({ key: _key, ...box }) => box);

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return Boolean(el && (el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA' || el.isContentEditable));
}

/** Draw, label and save redaction boxes on every page of a document and its attachments. */
export function RedactScreen({ matter, config, docId }: { matter: Matter; config: AppConfig | null; docId: string }) {
  const reasons = config?.redaction_reasons ?? [];
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [parts, setParts] = useState<DocPart[] | null>(null);
  const [saved, setSaved] = useState<RedactionBox[]>([]);
  const [boxes, setBoxes] = useState<EditBox[]>([]);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);
  const [current, setCurrent] = useState({ part: 0, page: 0 });
  const [selected, setSelected] = useState<number | null>(null);
  const [reason, setReason] = useState('');
  const [drag, setDrag] = useState<Drag | null>(null);
  const [imageError, setImageError] = useState(false);
  // Where the person tried to go with unsaved boxes (an in-page question, never a browser dialog).
  const [leaving, setLeaving] = useState<string | null>(null);
  const overlay = useRef<HTMLDivElement>(null);
  const allowLeave = useRef(false);

  useEffect(() => {
    setLoadError('');
    api.document(matter.id, docId).then(setDoc, (e: Error) => setLoadError(e.message));
    api.parts(matter.id, docId).then(setParts, (e: Error) => setLoadError(e.message));
    api.redactions(matter.id, docId).then(
      (r) => {
        setSaved(r.boxes);
        setBoxes(withKeys(r.boxes));
      },
      (e: Error) => setLoadError(e.message),
    );
  }, [matter.id, docId]);

  useEffect(() => {
    if (!reason && reasons.length) setReason(reasons[0]);
  }, [reason, reasons]);

  const dirty = !sameBoxes(stripKeys(boxes), saved);
  const pageSize = parts?.[current.part]?.pages[current.page];
  const onPage = boxes.filter((b) => b.part === current.part && b.page === current.page);
  const countOn = useCallback((part: number, page: number) => boxes.filter((b) => b.part === part && b.page === page).length, [boxes]);

  // Unsaved boxes: a link or Back/Forward away from the editor asks in the page first.
  useEffect(() => {
    if (!dirty) return;
    const here = redactHref(matter.id, docId);
    const onClick = (e: MouseEvent) => {
      const link = (e.target as HTMLElement | null)?.closest?.('a[href^="#"]') as HTMLAnchorElement | null;
      if (!link || allowLeave.current) return;
      const target = link.getAttribute('href') ?? '';
      if (target === here) return;
      e.preventDefault();
      setLeaving(target);
    };
    const onHash = () => {
      if (allowLeave.current || window.location.hash === here) return;
      const target = window.location.hash;
      window.history.pushState(window.history.state, '', here);
      setLeaving(target);
    };
    document.addEventListener('click', onClick, true);
    window.addEventListener('hashchange', onHash);
    return () => {
      document.removeEventListener('click', onClick, true);
      window.removeEventListener('hashchange', onHash);
    };
  }, [dirty, matter.id, docId]);

  const remove = useCallback((key: number) => {
    setBoxes((all) => all.filter((b) => b.key !== key));
    setSelected(null);
    setNotice('');
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key === 'Delete' || e.key === 'Backspace') && selected !== null && !isTyping(e.target)) {
        e.preventDefault();
        remove(selected);
      }
      if (e.key === 'Escape' && selected !== null) setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected, remove]);

  function point(e: ReactPointerEvent) {
    const rect = overlay.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top, width: rect.width, height: rect.height };
  }

  function onPointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    if (e.button !== 0 || e.target !== overlay.current || !reason) return;
    const p = point(e);
    overlay.current?.setPointerCapture?.(e.pointerId);
    setDrag({ x0: p.x, y0: p.y, x1: p.x, y1: p.y });
    setSelected(null);
  }

  function onPointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    if (!drag) return;
    const p = point(e);
    setDrag({ ...drag, x1: p.x, y1: p.y });
  }

  function onPointerUp(e: ReactPointerEvent<HTMLDivElement>) {
    if (!drag || !pageSize) return;
    const p = point(e);
    const pdf = pixelsToPdf({ left: drag.x0, top: drag.y0, right: p.x, bottom: p.y }, { width: p.width, height: p.height }, pageSize);
    setDrag(null);
    if (!bigEnough(pdf)) return;
    const box: EditBox = { ...pdf, part: current.part, page: current.page, reason, key: nextKey++ };
    setBoxes((all) => [...all, box]);
    setSelected(box.key);
    setNotice('');
  }

  async function save(then?: string) {
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const result = await api.saveRedactions(matter.id, docId, stripKeys(boxes));
      setSaved(result.boxes);
      setBoxes(withKeys(result.boxes));
      setSelected(null);
      setNotice(`Saved ${plural(result.boxes.length, 'redaction box')}.`);
      if (then) leave(then);
    } catch (e) {
      setError((e as Error).message);
      setLeaving(null);
    } finally {
      setSaving(false);
    }
  }

  function leave(target: string) {
    allowLeave.current = true;
    setLeaving(null);
    window.location.hash = target;
  }

  const dragStyle = useMemo(() => {
    if (!drag) return null;
    return {
      left: Math.min(drag.x0, drag.x1),
      top: Math.min(drag.y0, drag.y1),
      width: Math.abs(drag.x1 - drag.x0),
      height: Math.abs(drag.y1 - drag.y0),
    };
  }, [drag]);

  const back = href(matter.id, 'review');
  const meta = doc ? decisionMeta(doc.decision) : null;

  return (
    <div className="ed-page ed-page--wide">
      <PageHeader
        title="Redact"
        lede={
          doc ? (
            <>
              <strong>{doc.subject || '(no subject)'}</strong> <span className="ed-file">{doc.file_name}</span>
            </>
          ) : (
            'Drag a rectangle over what must not be produced, give it a reason, then save.'
          )
        }
        actions={
          <>
            <a className="ux-btn" href={back}>
              <ArrowLeft aria-hidden="true" />
              Back to Review
            </a>
            <Button variant="primary" icon={<Save aria-hidden="true" />} pending={saving} disabled={!dirty || !parts} onClick={() => void save()}>
              Save redactions
            </Button>
          </>
        }
      />
      <ErrorNote message={loadError} />
      {leaving !== null ? (
        <section className="ed-confirm" role="group" aria-labelledby="ed-leave-title">
          <CircleAlert aria-hidden="true" />
          <div className="ed-confirm__body">
            <strong id="ed-leave-title">The redaction boxes have unsaved changes.</strong>
            <p>Save them before leaving, or leave and lose the changes.</p>
            <div className="ed-actions">
              <Button variant="primary" pending={saving} onClick={() => void save(leaving)}>
                Save and leave
              </Button>
              <Button onClick={() => leave(leaving)}>Leave without saving</Button>
              <Button variant="ghost" onClick={() => setLeaving(null)}>
                Keep editing
              </Button>
            </div>
          </div>
        </section>
      ) : dirty ? (
        <p className="ed-muted ed-small" role="status">
          Unsaved changes: save before leaving this page.
        </p>
      ) : null}
      <ErrorNote message={error} />
      {notice ? (
        <p className="ed-notice" role="status">
          {notice}
        </p>
      ) : null}
      {doc && meta && doc.decision !== 'redact' && doc.decision !== 'produce' ? (
        <p className="ed-muted">
          This document is decided {meta.label}. Boxes are burned in only when it is produced (Produce or Needs redaction).
        </p>
      ) : null}
      {config && !reasons.length ? <ErrorNote message="No redaction reasons are configured, so boxes cannot be labelled." /> : null}

      <LoadingRegion busy={parts === null && !loadError} label="Loading the pages" skeleton={<PanelSkeleton />}>
        {parts ? (
          <div className="ed-redact">
            <nav className="ed-filters ed-redact__pages" aria-label="Parts and pages">
              {parts.map((part) => (
                <div key={part.index} className="ed-redact__part">
                  <span className="ed-redact__part-name" title={part.filename}>
                    {part.kind === 'email' ? <Mail aria-hidden="true" /> : <Paperclip aria-hidden="true" />}
                    {part.kind === 'email' ? 'Email' : part.filename}
                  </span>
                  {part.pages.map((_, page) => {
                    const count = countOn(part.index, page);
                    const here = current.part === part.index && current.page === page;
                    return (
                      <button
                        key={page}
                        type="button"
                        className="ed-redact__page"
                        aria-current={here ? 'page' : undefined}
                        onClick={() => {
                          setCurrent({ part: part.index, page });
                          setSelected(null);
                          setImageError(false);
                        }}
                      >
                        <span>Page {page + 1}</span>
                        {count ? <span className="ed-count">{plural(count, 'box')}</span> : null}
                      </button>
                    );
                  })}
                </div>
              ))}
            </nav>

            <section className="ed-redact__canvas" aria-label={`Page ${current.page + 1}`}>
              {pageSize ? (
                <div className="ed-redact__sheet" style={{ aspectRatio: `${pageSize.width} / ${pageSize.height}` }}>
                  {imageError ? (
                    <ErrorNote message="This page could not be shown. Choose it again, or reload." />
                  ) : (
                    <img
                      key={`${current.part}-${current.page}`}
                      src={api.pageImageUrl(matter.id, docId, current.part, current.page)}
                      alt={`Page ${current.page + 1} of ${parts[current.part]?.filename ?? 'the document'}`}
                      draggable={false}
                      onError={() => setImageError(true)}
                    />
                  )}
                  <div
                    ref={overlay}
                    className="ed-redact__overlay"
                    data-testid="redact-overlay"
                    onPointerDown={onPointerDown}
                    onPointerMove={onPointerMove}
                    onPointerUp={onPointerUp}
                    onPointerCancel={() => setDrag(null)}
                  >
                    {onPage.map((box, i) => {
                      const pos = pdfToPercent(box, pageSize);
                      return (
                        <button
                          key={box.key}
                          type="button"
                          className="ed-redact__box"
                          data-selected={selected === box.key || undefined}
                          aria-pressed={selected === box.key}
                          aria-label={`Box ${i + 1}: ${box.reason}`}
                          title={box.reason}
                          style={{ left: `${pos.left}%`, top: `${pos.top}%`, width: `${pos.width}%`, height: `${pos.height}%` }}
                          onPointerDown={(e) => e.stopPropagation()}
                          onClick={() => setSelected(box.key)}
                        />
                      );
                    })}
                    {dragStyle ? <div className="ed-redact__box ed-redact__box--drawing" style={dragStyle} /> : null}
                  </div>
                </div>
              ) : (
                <p className="ed-muted">This document has no pages to show.</p>
              )}
            </section>

            <aside className="ed-filters ed-redact__boxes" aria-label="Boxes on this page">
              <SelectField label="Reason for new boxes" value={reason} onChange={(e) => setReason(e.target.value)} disabled={!reasons.length}>
                {reasons.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </SelectField>
              <p className="ed-muted ed-small">Drag on the page to draw a box. Select a box and press Delete to remove it.</p>
              {onPage.length === 0 ? (
                <p className="ed-muted ed-small">No boxes on this page.</p>
              ) : (
                <ol className="ed-redact__list">
                  {onPage.map((box, i) => (
                    <li key={box.key} data-selected={selected === box.key || undefined}>
                      <button type="button" className="ed-link-button" onClick={() => setSelected(box.key)} aria-pressed={selected === box.key}>
                        Box {i + 1}
                      </button>
                      <SelectField
                        label={`Reason for box ${i + 1}`}
                        value={box.reason}
                        onChange={(e) => {
                          const value = e.target.value;
                          setBoxes((all) => all.map((b) => (b.key === box.key ? { ...b, reason: value } : b)));
                        }}
                      >
                        {(reasons.includes(box.reason) ? reasons : [box.reason, ...reasons]).map((r) => (
                          <option key={r} value={r}>
                            {r}
                          </option>
                        ))}
                      </SelectField>
                      <Button size="sm" variant="ghost" icon={<Trash2 aria-hidden="true" />} onClick={() => remove(box.key)}>
                        Delete box {i + 1}
                      </Button>
                    </li>
                  ))}
                </ol>
              )}
            </aside>
          </div>
        ) : null}
      </LoadingRegion>
    </div>
  );
}
