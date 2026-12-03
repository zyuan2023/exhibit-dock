import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Briefcase, Plus } from 'lucide-react';
import { Button, Card, Dialog, EmptyState, LoadingRegion, SelectField, Skeleton, TextField } from '@ux-kit/react';
import { api } from '../api';
import type { Matter } from '../api';
import { ErrorNote, PageHeader } from '../components/Page';
import { when } from '../format';
import { href } from '../router';
import { ZONES } from '../zones';

function CardsSkeleton() {
  return (
    <div className="ed-cards">
      {[0, 1, 2].map((i) => (
        <div key={i} className="ux-card ed-matter-card">
          <Skeleton variant="title" />
          <Skeleton width="60%" />
        </div>
      ))}
    </div>
  );
}

export function Matters() {
  const [matters, setMatters] = useState<Matter[] | null>(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [zone, setZone] = useState(Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Los_Angeles');
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState('');

  useEffect(() => {
    api.matters().then(setMatters, (e: Error) => setError(e.message));
  }, []);

  async function create(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setFormError('');
    try {
      const matter = await api.createMatter(name.trim(), { time_zone: zone });
      window.location.hash = href(matter.id, 'brief');
    } catch (e) {
      setFormError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="ed-page">
      <PageHeader
        title="Matters"
        lede="One matter per dispute. Each keeps its own brief, mailboxes, review decisions and handoff folders."
        actions={
          <Button variant="primary" icon={<Plus aria-hidden="true" />} onClick={() => setOpen(true)}>
            New matter
          </Button>
        }
      />
      <ErrorNote message={error} />
      <LoadingRegion busy={matters === null && !error} label="Loading matters" skeleton={<CardsSkeleton />}>
        {matters && matters.length === 0 ? (
          <EmptyState
            icon={<Briefcase aria-hidden="true" />}
            title="No matters yet"
            body="Start a matter, describe what counsel needs in the brief, then connect the mailboxes to collect from."
            action={
              <Button variant="primary" onClick={() => setOpen(true)}>
                New matter
              </Button>
            }
          />
        ) : (
          <div className="ed-cards">
            {(matters ?? []).map((matter) => (
              <Card
                key={matter.id}
                className="ed-matter-card"
                title={matter.name}
                onClick={() => {
                  window.location.hash = href(matter.id, 'review');
                }}
              >
                <p className="ed-muted">Started {when(matter.created_ms)}</p>
                <p className="ed-muted">Times shown in {matter.brief.time_zone}</p>
              </Card>
            ))}
          </div>
        )}
      </LoadingRegion>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="New matter"
        actions={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" type="submit" form="new-matter" pending={saving} disabled={!name.trim()}>
              Create matter
            </Button>
          </>
        }
      >
        <form id="new-matter" className="ed-form" onSubmit={create}>
          <TextField label="Matter name" required value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          <SelectField
            label="Time zone for every date and file name"
            hint="Pick where the events happened. Every PDF also shows UTC."
            value={zone}
            onChange={(e) => setZone(e.target.value)}
          >
            {(ZONES.includes(zone) ? ZONES : [zone, ...ZONES]).map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </SelectField>
          <ErrorNote message={formError} />
        </form>
      </Dialog>
    </div>
  );
}
