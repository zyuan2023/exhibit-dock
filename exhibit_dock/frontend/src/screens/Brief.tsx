import { useMemo, useState } from 'react';
import type { FormEvent } from 'react';
import { Save } from 'lucide-react';
import { Button, SelectField, TextareaField, TextField } from '@ux-kit/react';
import { api } from '../api';
import type { Brief, Matter } from '../api';
import { ErrorNote, PageHeader } from '../components/Page';
import { aliasesToText, issuesToText, list, parseAliases, parseIssues, skippedMessage } from '../briefText';
import { ZONES } from '../zones';

export function BriefScreen({ matter, onSaved }: { matter: Matter; onSaved: (m: Matter) => void }) {
  const b = matter.brief;
  const [name, setName] = useState(matter.name);
  const [form, setForm] = useState({
    time_zone: b.time_zone,
    date_from: b.date_from,
    date_to: b.date_to,
    people: b.people.join(', '),
    domains: b.domains.join(', '),
    keywords: b.keywords.join(', '),
    issues: issuesToText(b.issues),
    privileged_domains: b.privileged_domains.join(', '),
    privileged_words: b.privileged_words.join(', '),
    sensitive_words: b.sensitive_words.join(', '),
    aliases: aliasesToText(b.aliases),
    extra_query: b.extra_query,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const issues = useMemo(() => parseIssues(form.issues), [form.issues]);
  const aliases = useMemo(() => parseAliases(form.aliases), [form.aliases]);
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => {
    setSaved(false);
    setForm({ ...form, [key]: e.target.value });
  };

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError('');
    try {
      const brief: Brief = {
        time_zone: form.time_zone,
        date_from: form.date_from,
        date_to: form.date_to,
        people: list(form.people),
        domains: list(form.domains),
        keywords: list(form.keywords),
        issues: issues.value,
        privileged_domains: list(form.privileged_domains),
        privileged_words: list(form.privileged_words),
        sensitive_words: list(form.sensitive_words),
        extra_query: form.extra_query,
        aliases: aliases.value,
      };
      onSaved(await api.saveMatter(matter.id, name, brief));
      setSaved(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="ed-page">
      <PageHeader
        title="Brief"
        lede="Say who and what matters. The brief becomes the Gmail searches below, and the hints shown in Review. Hints never decide anything; you do."
      />
      <form className="ed-brief" onSubmit={save}>
        <section className="ux-card ed-section">
          <h2>Matter</h2>
          <div className="ed-grid-2">
            <TextField label="Matter name" required value={name} onChange={(e) => setName(e.target.value)} />
            <SelectField label="Time zone" hint="Used for dates in file names and on every page." value={form.time_zone} onChange={set('time_zone')}>
              {(ZONES.includes(form.time_zone) ? ZONES : [form.time_zone, ...ZONES]).map((z) => (
                <option key={z}>{z}</option>
              ))}
            </SelectField>
            <TextField label="From date" type="date" value={form.date_from} onChange={set('date_from')} />
            <TextField label="To date" type="date" value={form.date_to} onChange={set('date_to')} />
          </div>
        </section>

        <section className="ux-card ed-section">
          <h2>What to collect</h2>
          <div className="ed-grid-2">
            <TextareaField label="People" hint="Email addresses, separated by commas." value={form.people} onChange={set('people')} rows={3} />
            <TextareaField label="Organizations" hint="Email domains, such as example.com." value={form.domains} onChange={set('domains')} rows={3} />
            <TextareaField label="Keywords" hint="Words or phrases, separated by commas." value={form.keywords} onChange={set('keywords')} rows={3} />
            <TextareaField
              label="Issues"
              hint="One per line: Issue name: term, term"
              value={form.issues}
              onChange={set('issues')}
              error={skippedMessage(issues.skipped, '"Issue name: term, term"') || undefined}
              rows={3}
            />
          </div>
          <TextField
            label="Extra Gmail search (optional)"
            hint="Gmail search syntax, run as its own search."
            value={form.extra_query}
            onChange={set('extra_query')}
          />
        </section>

        <section className="ux-card ed-section">
          <h2>Hold back and flag</h2>
          <div className="ed-grid-2">
            <TextareaField
              label="Lawyers' email domains"
              hint="Mail to or from these is flagged as possibly privileged."
              value={form.privileged_domains}
              onChange={set('privileged_domains')}
              rows={2}
            />
            <TextareaField label="Privilege words" value={form.privileged_words} onChange={set('privileged_words')} rows={2} />
            <TextareaField
              label="Sensitive words"
              hint="Third-party or financial details counsel may redact."
              value={form.sensitive_words}
              onChange={set('sensitive_words')}
              rows={2}
            />
            <TextareaField
              label="Short names for file names"
              hint="One per line: address = ShortName"
              value={form.aliases}
              onChange={set('aliases')}
              error={skippedMessage(aliases.skipped, '"address = ShortName"') || undefined}
              rows={2}
            />
          </div>
        </section>

        <ErrorNote message={error} />
        <div className="ed-actions">
          <Button variant="primary" type="submit" pending={saving} icon={<Save aria-hidden="true" />}>
            Save brief
          </Button>
          {saved ? <span className="ed-muted" role="status">Saved.</span> : null}
        </div>
      </form>

      <section className="ux-card ed-section">
        <h2>Searches that will run</h2>
        <p className="ed-muted">Each mailbox runs these, read-only, with spam and trash included. Each run is logged with its result count.</p>
        <ul className="ed-queries">
          {(matter.queries ?? []).map((q) => (
            <li key={q}>
              <code>{q}</code>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
