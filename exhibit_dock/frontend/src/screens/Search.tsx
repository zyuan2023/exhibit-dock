import { useMemo, useState } from 'react';
import type { FormEvent } from 'react';
import { Bot, EyeOff, ScanSearch } from 'lucide-react';
import { Button, Card, EmptyState, LoadingRegion, SelectField, StatusPill, TextField } from '@ux-kit/react';
import { api } from '../api';
import type { AppConfig, Decision, Matter, ProposedDoc, SearchDoc, SearchHit, SearchRequest } from '../api';
import { AiPanel } from '../components/AiPanel';
import { ErrorNote, PageHeader, TableSkeleton } from '../components/Page';
import { DECISIONS, decisionMeta, plural } from '../format';
import { redactHref } from '../router';

const SHOWN_HITS = 5;

function where(doc: SearchDoc, hit: SearchHit): string {
  const part = doc.parts.find((p) => p.index === hit.part);
  const name = !part || part.kind === 'email' ? 'Email' : part.filename;
  return `${name}, page ${hit.page + 1}`;
}

function Hits({ doc }: { doc: SearchDoc }) {
  const [all, setAll] = useState(false);
  const shown = all ? doc.hits : doc.hits.slice(0, SHOWN_HITS);
  return (
    <>
      <ul className="ed-hits">
        {shown.map((hit, i) => (
          <li key={i}>
            <span className="ed-hit-where">
              {hit.label} · {where(doc, hit)}
            </span>
            <span className="ed-snippet">
              {hit.before}
              <mark>{hit.text}</mark>
              {hit.after}
            </span>
          </li>
        ))}
      </ul>
      {doc.hits.length > SHOWN_HITS ? (
        <Button size="sm" variant="ghost" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${doc.hits.length}`}
        </Button>
      ) : null}
    </>
  );
}

function Redactor({ matter, config, request }: { matter: Matter; config: AppConfig | null; request: SearchRequest }) {
  const reasons = config?.bulk_redaction_reasons ?? [];
  const numeric = new Set((config?.search_detectors ?? []).filter((d) => d.numeric).map((d) => d.kind));
  const [reason, setReason] = useState(reasons[0] ?? '');
  const [keepDigits, setKeepDigits] = useState(true);
  const [proposed, setProposed] = useState<ProposedDoc[] | null>(null);
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const hasNumeric = request.detectors.some((k) => numeric.has(k));
  const chosen = (proposed ?? []).filter((d) => !skip.has(d.id));
  const boxes = chosen.reduce((n, d) => n + d.boxes.length, 0);

  const preview = async () => {
    setBusy(true);
    setError('');
    setDone('');
    setConfirming(false);
    try {
      const found = await api.proposeRedactions(matter.id, { ...request, reason, keep_last_digits: hasNumeric && keepDigits });
      setProposed(found.documents);
      setSkip(new Set());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    setBusy(true);
    setError('');
    try {
      const result = await api.applyRedactions(matter.id, {
        ...request,
        reason,
        documents: chosen.map((d) => ({ id: d.id, boxes: d.boxes })),
      });
      setDone(`Added ${plural(result.boxes, 'box')} to ${plural(result.documents, 'document')}. Check each one in Redact before producing.`);
      setProposed(null);
      setConfirming(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="Redact what this search found" aria-label="Redact what this search found">
      <p className="ed-muted">
        Boxes go over exactly the words or numbers found, only in documents marked Produce or Needs redaction, and nothing
        is saved until you apply them. Non-responsive redactions are not offered here: many courts refuse relevance redactions
        without an agreement or order, so draw those by hand if counsel approves. Redacting is a legal judgment: confirm each
        reason with counsel.
      </p>
      <div className="ed-redact-form">
        <SelectField label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} disabled={!reasons.length}>
          {reasons.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </SelectField>
        {hasNumeric ? (
          <label className="ed-check">
            <input type="checkbox" checked={keepDigits} onChange={(e) => setKeepDigits(e.target.checked)} />
            <span>Leave the last four digits of numbers visible (as Fed. R. Civ. P. 5.2 asks in court filings)</span>
          </label>
        ) : null}
        <Button icon={<EyeOff aria-hidden="true" />} onClick={preview} pending={busy && !confirming} disabled={!reason}>
          Preview boxes
        </Button>
      </div>
      <ErrorNote message={error} />
      {done ? (
        <p className="ed-ok-note" role="status">
          {done}
        </p>
      ) : null}
      {proposed && proposed.length === 0 ? <p className="ed-muted">Nothing to redact: no document marked for production has a hit.</p> : null}
      {proposed && proposed.length ? (
        <>
          <ul className="ed-proposals">
            {proposed.map((d) => (
              <li key={d.id}>
                <label className="ed-check">
                  <input
                    type="checkbox"
                    checked={!skip.has(d.id)}
                    onChange={() => {
                      const next = new Set(skip);
                      if (next.has(d.id)) next.delete(d.id);
                      else next.add(d.id);
                      setSkip(next);
                      setConfirming(false);
                    }}
                  />
                  <span className="ed-file">{d.file_name}</span>
                  <span className="ed-count">{plural(d.boxes.length, 'box')}</span>
                </label>
                <span className="ed-covered">covers: {[...new Set(d.boxes.map((b) => b.text))].slice(0, 6).join(' · ')}</span>
                <a href={redactHref(matter.id, d.id)}>Open in Redact</a>
              </li>
            ))}
          </ul>
          {confirming ? (
            <div className="ed-confirm" role="group" aria-label="Confirm redactions">
              <p>
                Add {plural(boxes, 'box')} to {plural(chosen.length, 'document')} with the reason “{reason}”? They are added to each
                document's boxes and burned in when you build a production.
              </p>
              <Button variant="primary" onClick={apply} pending={busy}>
                Add {plural(boxes, 'box')}
              </Button>
              <Button variant="ghost" onClick={() => setConfirming(false)} disabled={busy}>
                Cancel
              </Button>
            </div>
          ) : (
            <Button variant="primary" onClick={() => setConfirming(true)} disabled={!chosen.length}>
              Apply to {plural(chosen.length, 'document')}
            </Button>
          )}
        </>
      ) : null}
    </Card>
  );
}

export function SearchScreen({ matter, config }: { matter: Matter; config: AppConfig | null }) {
  const detectors = config?.search_detectors ?? [];
  const [query, setQuery] = useState('');
  const [kinds, setKinds] = useState<Set<string>>(new Set());
  const [decisions, setDecisions] = useState<Set<Decision>>(new Set());
  const [results, setResults] = useState<{ searched: number; documents: SearchDoc[] } | null>(null);
  const [request, setRequest] = useState<SearchRequest | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [aiOpen, setAiOpen] = useState(false);
  const hits = useMemo(() => (results?.documents ?? []).reduce((n, d) => n + d.hits.length, 0), [results]);

  const toggle = <T,>(set: Set<T>, value: T, update: (next: Set<T>) => void) => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    update(next);
  };

  const run = async (e?: FormEvent, override?: { query: string; detectors: string[] }) => {
    e?.preventDefault();
    const next: SearchRequest = {
      query: (override?.query ?? query).trim(),
      detectors: override ? override.detectors : [...kinds],
      decisions: [...decisions],
    };
    if (override) {
      setQuery(override.query);
      setKinds(new Set(override.detectors));
    }
    setBusy(true);
    setError('');
    try {
      setResults(await api.search(matter.id, next));
      setRequest(next);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ed-page">
      <PageHeader
        title="Search"
        lede="Search every email and attachment, page by page, by words or by what the text looks like (amounts, account numbers, dates). The first search of a matter reads every document, so it takes a moment."
        actions={
          <Button icon={<Bot aria-hidden="true" />} onClick={() => setAiOpen(true)}>
            Ask AI
          </Button>
        }
      />
      <AiPanel
        matter={matter}
        open={aiOpen}
        onClose={() => setAiOpen(false)}
        results={results?.documents ?? []}
        onPlan={(q, d) => void run(undefined, { query: q, detectors: d })}
      />
      <ErrorNote message={error} />
      <div className="ed-filter-layout">
        <form className="ed-filters" aria-label="Search" onSubmit={run}>
          <TextField
            label="Words"
            placeholder={'"term sheet" pric* -draft'}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            hint={'Quotes for a phrase, * for word endings, - to exclude, OR between alternatives.'}
          />
          <fieldset>
            <legend>Find by pattern</legend>
            {detectors.map((d) => (
              <label key={d.kind} className="ed-check">
                <input type="checkbox" checked={kinds.has(d.kind)} onChange={() => toggle(kinds, d.kind, setKinds)} />
                <span>{d.label}</span>
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend>Decision</legend>
            {DECISIONS.map((d) => (
              <label key={d.value} className="ed-check">
                <input type="checkbox" checked={decisions.has(d.value)} onChange={() => toggle(decisions, d.value, setDecisions)} />
                <span>{d.label}</span>
              </label>
            ))}
          </fieldset>
          <Button type="submit" variant="primary" icon={<ScanSearch aria-hidden="true" />} pending={busy} disabled={!query.trim() && !kinds.size}>
            Search
          </Button>
        </form>

        <section className="ed-filter-main" aria-label="Results">
          <LoadingRegion busy={busy && !results} label="Searching" skeleton={<TableSkeleton columns={3} rows={5} />}>
            {!results ? (
              <EmptyState icon={<ScanSearch aria-hidden="true" />} title="Search the documents" body="Type words, pick a pattern, or both, then search." />
            ) : results.documents.length === 0 ? (
              <EmptyState icon={<ScanSearch aria-hidden="true" />} title="Nothing found" body={`Searched ${plural(results.searched, 'document')}.`} />
            ) : (
              <>
                <p className="ed-muted" role="status">
                  {plural(hits, 'hit')} in {plural(results.documents.length, 'document')} (of {results.searched} searched).
                </p>
                <ul className="ed-results">
                  {results.documents.map((doc) => {
                    const meta = decisionMeta(doc.decision);
                    return (
                      <li key={doc.id} className="ux-card">
                        <div className="ed-result-head">
                          <a href={redactHref(matter.id, doc.id)}>{doc.subject || '(no subject)'}</a>
                          <StatusPill family={meta.family} label={meta.label} />
                        </div>
                        <span className="ed-file">{doc.file_name}</span>
                        <Hits doc={doc} />
                      </li>
                    );
                  })}
                </ul>
                {request ? <Redactor matter={matter} config={config} request={request} /> : null}
              </>
            )}
          </LoadingRegion>
        </section>
      </div>
    </div>
  );
}
