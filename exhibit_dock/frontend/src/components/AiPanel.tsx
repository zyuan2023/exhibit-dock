import { useEffect, useState } from 'react';
import { Bot, ShieldAlert } from 'lucide-react';
import { Button, Dialog, LoadingRegion, SelectField, StatusPill, TextareaField, TextField } from '@ux-kit/react';
import { api } from '../api';
import { AI_PLACES } from '../api';
import type { AIConsent, AIPlace, AIPlan, AIReview, AISettings, Matter, SearchDoc } from '../api';
import { plural } from '../format';
import { ErrorNote } from './Page';

const LEVELS: { level: 0 | 1 | 2; label: string; help: string }[] = [
  { level: 0, label: 'Off', help: 'Nothing is sent to an AI.' },
  { level: 1, label: 'Questions only', help: 'Your question is sent; no email is.' },
  { level: 2, label: 'May read documents I pick', help: 'The text of the documents you pick is sent.' },
];

const ASSESSMENT: Record<AIReview['assessment'], { label: string; family: 'positive' | 'neutral' | 'attention' }> = {
  relevant: { label: 'AI: relevant', family: 'positive' },
  not_relevant: { label: 'AI: not relevant', family: 'neutral' },
  unsure: { label: 'AI: unsure', family: 'attention' },
};

const quote = (phrase: string) => `"${phrase.replace(/"/g, '')}"`;

/** What the person confirms, which depends on where the model runs. */
const ACKNOWLEDGE: Record<AIPlace, string> = {
  this_computer: 'I have read this. The server runs the model on this computer and does not forward requests elsewhere.',
  local_network: "I have read this. That computer is mine or my firm's, and I may share this matter's material with whoever runs it.",
  internet: 'I have read this, and I may share this matter\'s material with this provider.',
};

export const farther = (a: AIPlace, b: AIPlace) => AI_PLACES.indexOf(a) > AI_PLACES.indexOf(b);

function Setup({ settings, onSaved }: { settings: AISettings; onSaved: (s: AISettings) => void }) {
  const [provider, setProvider] = useState(settings.provider ?? 'anthropic');
  const [model, setModel] = useState(settings.model ?? settings.default_models.anthropic ?? '');
  const [baseUrl, setBaseUrl] = useState(settings.base_url ?? '');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const compatible = provider === 'openai_compatible';

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      onSaved(await api.saveAiSettings({ provider, model, base_url: compatible ? baseUrl : '', api_key: key }));
      setKey('');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ed-ai-block" aria-label="AI provider">
      <h3>Your AI provider</h3>
      <p className="ed-muted">
        Bring your own: an Anthropic or OpenAI key, or a model running on this computer through an OpenAI-compatible server
        (Ollama, LM Studio, vLLM). The key stays in this app's data folder and is never shown again.
      </p>
      <SelectField
        label="Provider"
        value={provider}
        onChange={(e) => {
          setProvider(e.target.value);
          setModel(settings.default_models[e.target.value] ?? '');
        }}
      >
        {Object.entries(settings.providers).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </SelectField>
      <TextField label="Model" value={model} onChange={(e) => setModel(e.target.value)} hint="As the provider spells it." required />
      {compatible ? (
        <TextField label="Server address" placeholder="http://127.0.0.1:11434/v1" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} required />
      ) : null}
      <TextField
        label="API key"
        type="password"
        autoComplete="off"
        value={key}
        onChange={(e) => setKey(e.target.value)}
        hint={settings.configured && settings.key_hint ? `Saved key ends ${settings.key_hint}. Leave empty to keep it.` : compatible ? 'Usually not needed for a local server.' : undefined}
      />
      <ErrorNote message={error} />
      <div className="ed-actions">
        <Button variant="primary" onClick={save} pending={busy}>
          Save provider
        </Button>
        {settings.configured ? (
          <Button variant="ghost" onClick={async () => onSaved(await api.clearAiSettings())} disabled={busy}>
            Remove provider and key
          </Button>
        ) : null}
      </div>
    </section>
  );
}

function Consent({ matter, settings, consent, onChange }: { matter: Matter; settings: AISettings; consent: AIConsent; onChange: (c: AIConsent) => void }) {
  const [choice, setChoice] = useState<0 | 1 | 2>(consent.level);
  const [accepted, setAccepted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const where: AIPlace = settings.place ?? 'internet';
  const warning = choice ? settings.warnings[String(choice)]?.[where] ?? '' : '';
  // A consent given for a nearer place does not cover a farther one: agree again.
  const stale = consent.level > 0 && !!consent.place && farther(where, consent.place);
  const changed = choice !== consent.level || stale;

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      onChange(await api.setAiConsent(matter.id, choice, accepted));
      setAccepted(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ed-ai-block" aria-label="AI for this matter">
      <h3>AI for this matter</h3>
      <fieldset className="ed-ai-levels">
        <legend className="ux-sr-only">What the AI may receive</legend>
        {LEVELS.map((l) => (
          <label key={l.level} className="ed-check">
            <input type="radio" name="ai-level" checked={choice === l.level} onChange={() => { setChoice(l.level); setAccepted(false); }} />
            <span>
              <strong>{l.label}</strong> <span className="ed-muted">{l.help}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {stale ? (
        <p className="ed-ai-stale" role="alert">
          AI was turned on here when it ran {settings.place_labels[consent.place as AIPlace]}; it now runs {settings.place_labels[where]}. Read
          the warning and turn it on again.
        </p>
      ) : null}
      {warning && changed ? (
        <div className="ed-ai-warning" role="note">
          <ShieldAlert aria-hidden="true" />
          <div>
            <p>{warning}</p>
            {choice === 2 && where !== 'this_computer' ? (
              <p>
                <strong>The model you set up is not on this computer:</strong> the documents leave it.
              </p>
            ) : null}
            <label className="ed-check">
              <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
              <span>{ACKNOWLEDGE[where]}</span>
            </label>
          </div>
        </div>
      ) : null}
      <ErrorNote message={error} />
      {changed ? (
        <Button variant="primary" onClick={save} pending={busy} disabled={choice > 0 && !accepted}>
          {choice ? 'Turn on' : 'Turn off'}
        </Button>
      ) : null}
    </section>
  );
}

export function AiPanel({
  matter,
  open,
  onClose,
  results,
  onPlan,
}: {
  matter: Matter;
  open: boolean;
  onClose: () => void;
  /** Documents of the last search: the ones the AI may be asked to read. */
  results: SearchDoc[];
  /** Fill the search form with the AI's suggestion (the person runs it). */
  onPlan: (query: string, detectors: string[]) => void;
}) {
  const [settings, setSettings] = useState<AISettings | null>(null);
  const [consent, setConsent] = useState<AIConsent | null>(null);
  const [question, setQuestion] = useState('');
  const [plan, setPlan] = useState<AIPlan | null>(null);
  const [reviews, setReviews] = useState<AIReview[] | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const readable = results.filter((d) => d.decision !== 'privileged').slice(0, 20);

  useEffect(() => {
    if (!open) return;
    setError('');
    Promise.all([api.aiSettings(), api.aiConsent(matter.id)]).then(
      ([s, c]) => {
        setSettings(s);
        setConsent(c);
      },
      (e: Error) => setError(e.message),
    );
  }, [open, matter.id]);

  const ask = async (task: 'plan' | 'review') => {
    setBusy(task);
    setError('');
    try {
      if (task === 'plan') setPlan(await api.aiPlanSearch(matter.id, question));
      else setReviews((await api.aiReview(matter.id, question, readable.map((d) => d.id))).documents);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy('');
    }
  };

  const titleOf = (id: string) => results.find((d) => d.id === id)?.file_name ?? id;

  return (
    <Dialog open={open} onClose={onClose} title="Ask AI" variant="drawer">
      <LoadingRegion busy={!settings && !error} label="Loading AI settings">
        {settings && !settings.available ? (
          <p className="ed-muted">AI assistance is available only in the desktop app.</p>
        ) : settings && consent ? (
          <div className="ed-ai">
            <p className="ed-muted">
              AI only suggests. It never decides, redacts or produces anything, and every quote it gives is checked word for word
              against the document. It is not legal advice.
            </p>
            {!settings.configured ? (
              <Setup settings={settings} onSaved={setSettings} />
            ) : (
              <>
                <p className="ed-ai-provider">
                  <Bot aria-hidden="true" /> {settings.providers[settings.provider ?? ''] ?? settings.provider} · {settings.model}
                </p>
                <p className={`ed-ai-place ed-ai-place--${settings.place ?? 'internet'}`}>
                  The model runs {settings.place_label}.
                  {settings.place === 'this_computer' ? ' Documents it reads do not leave this computer.' : ' Documents it reads leave this computer.'}
                </p>
                {settings.notes.length ? (
                  <ul className="ed-ai-notes" role="alert">
                    {settings.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                ) : null}
                <Consent matter={matter} settings={settings} consent={consent} onChange={setConsent} />
                {consent.level > 0 ? (
                  <section className="ed-ai-block" aria-label="Ask">
                    <TextareaField label="Your question" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={1000} rows={3} />
                    <div className="ed-actions">
                      <Button onClick={() => ask('plan')} pending={busy === 'plan'} disabled={!question.trim() || !!busy}>
                        Turn into a search
                      </Button>
                      {consent.level === 2 ? (
                        <Button onClick={() => ask('review')} pending={busy === 'review'} disabled={!question.trim() || !readable.length || !!busy}>
                          Read the {plural(readable.length, 'document')} found
                        </Button>
                      ) : null}
                    </div>
                    {consent.level === 2 && !readable.length ? <p className="ed-muted">Run a search first: the AI reads up to 20 of its documents (never privileged ones).</p> : null}
                  </section>
                ) : null}
                {plan ? (
                  <section className="ed-ai-block" aria-label="Suggested search">
                    <h3>Suggested search</h3>
                    <p>{plan.explanation}</p>
                    <p className="ed-file">{plan.query || '(no words)'} {plan.detectors.length ? `· patterns: ${plan.detectors.join(', ')}` : ''}</p>
                    {plan.dropped.length ? <p className="ed-muted">Left out (not valid here): {plan.dropped.join('; ')}</p> : null}
                    <Button variant="primary" onClick={() => { onPlan(plan.query, plan.detectors); onClose(); }} disabled={!plan.query && !plan.detectors.length}>
                      Use this search
                    </Button>
                  </section>
                ) : null}
                {reviews ? (
                  <section className="ed-ai-block" aria-label="What the AI read">
                    <h3>What the AI read</h3>
                    <ul className="ed-ai-reviews">
                      {reviews.map((r) => (
                        <li key={r.id}>
                          <div className="ed-result-head">
                            <span className="ed-file">{titleOf(r.id)}</span>
                            <StatusPill family={ASSESSMENT[r.assessment].family} label={ASSESSMENT[r.assessment].label} />
                          </div>
                          <p>{r.reason}</p>
                          {r.quotes.map((q) => (
                            <blockquote key={q}>{q}</blockquote>
                          ))}
                          {r.redaction_phrases.length ? (
                            <div className="ed-ai-phrases">
                              <span className="ed-muted">May need redaction: {r.redaction_phrases.join(' · ')}</span>
                              <Button size="sm" onClick={() => { onPlan(r.redaction_phrases.map(quote).join(' OR '), []); onClose(); }}>
                                Search for these
                              </Button>
                            </div>
                          ) : null}
                          {r.unverified ? <p className="ed-muted">{plural(r.unverified, 'quote')} the AI gave did not match the document and were left out.</p> : null}
                          {r.truncated ? <p className="ed-muted">This document was too long: the AI read only its beginning.</p> : null}
                        </li>
                      ))}
                    </ul>
                  </section>
                ) : null}
              </>
            )}
            {settings.configured ? (
              <details className="ed-ai-change">
                <summary>Change the provider</summary>
                <Setup settings={settings} onSaved={setSettings} />
              </details>
            ) : null}
          </div>
        ) : null}
      </LoadingRegion>
      <ErrorNote message={error} />
    </Dialog>
  );
}
