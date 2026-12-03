import { useCallback, useEffect, useState } from 'react';
import { Download, Inbox, Mail, Unplug } from 'lucide-react';
import { Button, EmptyState, LoadingRegion, SelectField, StatusPill, TextField } from '@ux-kit/react';
import { api, isGoogleSignInUrl } from '../api';
import { openOutside } from '../desktop';
import type { Account, AppConfig, CollectResult, Matter, Run } from '../api';
import { ErrorNote, PageHeader, TableSkeleton } from '../components/Page';
import { plural, when } from '../format';

const CONNECT_MESSAGES: Record<string, string> = {
  ok: 'The Gmail account is connected, read-only. Collect when ready.',
  declined: 'Google sign-in was cancelled or refused. Nothing was connected.',
  failed: 'Google did not complete the connection. Try again.',
  expired: 'That sign-in link expired. Start the connection again.',
};

function collectedMessage(account: Account, result: CollectResult): string {
  const added = `Collected ${plural(result.added, 'new message')} from ${account.custodian}.`;
  const failed = result.failed ?? 0;
  if (!failed) return added;
  return `${added} ${plural(failed, 'message')} could not be read; ${failed === 1 ? 'it' : 'they'} will be tried again next time.`;
}

export function Sources({
  matter,
  config,
  configError,
  connect,
}: {
  matter: Matter;
  config: AppConfig | null;
  configError: string;
  connect: string | null;
}) {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState('');
  // The Google round trip's outcome (`?connect=`), read once: the query is removed from the
  // address so a reload, a bookmark or coming back to this tab does not show it again.
  const [notice] = useState(() => (connect ? CONNECT_MESSAGES[connect] ?? '' : ''));
  const [noticeOk] = useState(connect === 'ok');
  const [collected, setCollected] = useState<{ text: string; ok: boolean } | null>(null);
  const [custodian, setCustodian] = useState('');
  const [demoBox, setDemoBox] = useState('avery');
  const [demoName, setDemoName] = useState('');
  const [synthBox, setSynthBox] = useState('');
  const [synthSize, setSynthSize] = useState('');
  const [synthSeed, setSynthSeed] = useState('7');
  const synthCustodians = config?.synthetic_custodians ?? [];
  const synthSizes = config?.synthetic_sizes ?? [];
  const seedValue = Number(synthSeed);
  const seedOk = synthSeed.trim() !== '' && Number.isInteger(seedValue) && seedValue >= 0;
  const [busy, setBusy] = useState('');

  const reload = useCallback(() => {
    api.accounts(matter.id).then(setAccounts, (e: Error) => setError(e.message));
    api.runs(matter.id).then(setRuns, (e: Error) => setError(e.message));
  }, [matter.id]);
  useEffect(reload, [reload]);

  useEffect(() => {
    const [path, search] = window.location.hash.split('?');
    if (search === undefined) return;
    const query = new URLSearchParams(search);
    if (!query.has('connect')) return;
    query.delete('connect');
    const rest = query.toString();
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}${path}${rest ? `?${rest}` : ''}`);
  }, []);

  async function act(key: string, work: () => Promise<unknown>) {
    setBusy(key);
    setError('');
    setCollected(null);
    try {
      await work();
      reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy('');
    }
  }

  async function connectGoogle() {
    setBusy('google');
    setError('');
    try {
      const { url } = await api.startGoogle(matter.id, custodian.trim());
      if (!isGoogleSignInUrl(url)) {
        throw new Error("The server gave a sign-in address that is not Google's, so it was not opened. Nothing was connected.");
      }
      openOutside(url);
    } catch (e) {
      setError((e as Error).message);
      setBusy('');
    }
  }

  async function collect(account: Account) {
    await act(`collect-${account.id}`, async () => {
      const result = await api.collect(matter.id, account.id);
      setCollected({ text: collectedMessage(account, result), ok: !result.failed });
    });
  }

  return (
    <div className="ed-page">
      <PageHeader
        title="Mailboxes"
        lede="Connect each person's mailbox read-only, then collect. Every message is saved exactly as Gmail returns it and fingerprinted (SHA-256) on arrival."
      />
      {notice ? (
        <p className={noticeOk ? 'ed-notice' : 'ed-alert'} role="status">
          {notice}
        </p>
      ) : null}
      <ErrorNote message={configError ? `The tool's settings could not be loaded, so Gmail cannot be connected: ${configError}` : ''} />
      <ErrorNote message={error} />
      {collected ? (
        <p className={collected.ok ? 'ed-notice' : 'ed-alert'} role="status">
          {collected.text}
        </p>
      ) : null}

      <div className="ed-source-grid">
        <section className="ux-card ed-section">
          <h2>Connect a Gmail account</h2>
          {config?.shared && !config.google_ready ? (
            <p className="ed-muted">
              Gmail connection is not set up on this server yet. The person who runs it adds a Google OAuth client (Web application) with
              the redirect address <code>{config.redirect_uri}</code>.
            </p>
          ) : config && !config.google_ready ? (
            <div className="ed-setup">
              <p>Google sign-in is not set up on this computer yet. One time:</p>
              <ol>
                <li>In Google Cloud, create an OAuth client of type Desktop app, and enable the Gmail API.</li>
                <li>Leave the consent screen in Testing and add each mailbox owner as a test user.</li>
                <li>
                  Start the tool with <code>EXHIBIT_DOCK_GOOGLE_CLIENT_ID</code> and <code>EXHIBIT_DOCK_GOOGLE_CLIENT_SECRET</code>{' '}
                  set.
                </li>
              </ol>
              <p className="ed-muted">
                Redirect address: <code>{config.redirect_uri}</code>
              </p>
            </div>
          ) : (
            <form
              className="ed-form"
              onSubmit={(e) => {
                e.preventDefault();
                void connectGoogle();
              }}
            >
              <TextField
                label="Whose mailbox is this?"
                hint="Shown as the custodian in the index."
                required
                value={custodian}
                onChange={(e) => setCustodian(e.target.value)}
              />
              <p className="ed-muted">Google asks for read-only access. The tool can never send, change or delete mail.</p>
              <div>
                <Button variant="primary" type="submit" pending={busy === 'google'} disabled={!custodian.trim() || !config} icon={<Mail aria-hidden="true" />}>
                  Connect with Google
                </Button>
              </div>
            </form>
          )}
        </section>

        <section className="ux-card ed-section">
          <h2>Try the demo mailbox</h2>
          <p className="ed-muted">A made-up mailbox to try the whole flow without a Google account.</p>
          <form
            className="ed-form"
            onSubmit={(e) => {
              e.preventDefault();
              void act('demo', () => api.addDemo(matter.id, demoBox, demoName.trim()));
            }}
          >
            <div className="ed-grid-2">
              <SelectField label="Demo mailbox" value={demoBox} onChange={(e) => setDemoBox(e.target.value)}>
                {(config?.demo_custodians ?? ['avery', 'blake']).map((box) => (
                  <option key={box} value={box}>
                    {box[0].toUpperCase() + box.slice(1)}
                  </option>
                ))}
              </SelectField>
              <TextField label="Custodian name (optional)" value={demoName} onChange={(e) => setDemoName(e.target.value)} />
            </div>
            <div>
              <Button type="submit" pending={busy === 'demo'}>
                Add demo mailbox
              </Button>
            </div>
          </form>
        </section>

        {synthCustodians.length && synthSizes.length ? (
          <section className="ux-card ed-section">
            <h2>Synthetic mailbox</h2>
            <p className="ed-muted">Generated test data of invented people. The same seed gives the same messages, byte for byte.</p>
            <form
              className="ed-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (!seedOk) return;
                void act('synthetic', () => api.addSynthetic(matter.id, synthBox || synthCustodians[0], seedValue, synthSize || synthSizes[0]));
              }}
            >
              <div className="ed-grid-2">
                <SelectField label="Custodian" value={synthBox || synthCustodians[0]} onChange={(e) => setSynthBox(e.target.value)}>
                  {synthCustodians.map((box) => (
                    <option key={box} value={box}>
                      {box[0].toUpperCase() + box.slice(1)}
                    </option>
                  ))}
                </SelectField>
                <SelectField label="Size" value={synthSize || synthSizes[0]} onChange={(e) => setSynthSize(e.target.value)}>
                  {synthSizes.map((size) => (
                    <option key={size} value={size}>
                      {size[0].toUpperCase() + size.slice(1)}
                    </option>
                  ))}
                </SelectField>
              </div>
              <TextField
                label="Seed"
                type="number"
                min={0}
                step={1}
                required
                value={synthSeed}
                error={seedOk ? undefined : 'The seed is a whole number, 0 or more.'}
                onChange={(e) => setSynthSeed(e.target.value)}
              />
              <div>
                <Button type="submit" pending={busy === 'synthetic'} disabled={!seedOk}>
                  Add synthetic mailbox
                </Button>
              </div>
            </form>
          </section>
        ) : null}
      </div>

      <section className="ed-section-flat">
        <h2>Connected mailboxes</h2>
        <LoadingRegion busy={accounts === null} label="Loading mailboxes" skeleton={<TableSkeleton columns={4} rows={2} />}>
          {accounts && accounts.length === 0 ? (
            <EmptyState icon={<Inbox aria-hidden="true" />} title="No mailboxes yet" body="Connect a Gmail account or add the demo mailbox above." />
          ) : (
            <div className="ux-table-wrap">
              <table className="ux-table">
                <thead>
                  <tr>
                    <th scope="col">Custodian</th>
                    <th scope="col">Address</th>
                    <th scope="col">Status</th>
                    <th scope="col">
                      <span className="ux-sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {(accounts ?? []).map((account) => (
                    <tr key={account.id}>
                      <td>{account.custodian}</td>
                      <td>
                        {account.address}
                        {account.kind === 'demo' ? <span className="ed-muted"> (demo)</span> : null}
                        {account.kind === 'synthetic' ? <span className="ed-muted"> (synthetic)</span> : null}
                      </td>
                      <td>
                        <StatusPill family={account.connected ? 'positive' : 'neutral'} label={account.connected ? 'Connected' : 'Disconnected'} />
                      </td>
                      <td className="ed-row-actions">
                        <Button
                          size="sm"
                          variant="primary"
                          disabled={!account.connected}
                          pending={busy === `collect-${account.id}`}
                          icon={<Download aria-hidden="true" />}
                          onClick={() => void collect(account)}
                        >
                          Collect
                        </Button>
                        {account.connected ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            pending={busy === `disc-${account.id}`}
                            icon={<Unplug aria-hidden="true" />}
                            onClick={() => void act(`disc-${account.id}`, () => api.disconnect(matter.id, account.id))}
                          >
                            Disconnect
                          </Button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </LoadingRegion>
      </section>

      <section className="ed-section-flat">
        <h2>Collection log</h2>
        <p className="ed-muted">Every search, when it ran and what it found. It ships in the handoff folder so the collection can be repeated.</p>
        <LoadingRegion busy={runs === null} label="Loading the collection log" skeleton={<TableSkeleton columns={5} rows={3} />}>
          {runs && runs.length === 0 ? (
            <p className="ed-muted">Nothing collected yet.</p>
          ) : (
            <div className="ux-table-wrap">
              <table className="ux-table">
                <thead>
                  <tr>
                    <th scope="col">When</th>
                    <th scope="col">Custodian</th>
                    <th scope="col">Search</th>
                    <th scope="col" className="ux-num">
                      Found
                    </th>
                    <th scope="col" className="ux-num">
                      New
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {(runs ?? []).map((run) => (
                    <tr key={run.id}>
                      <td className="ed-nowrap">{when(run.started_ms)}</td>
                      <td>{run.custodian}</td>
                      <td>
                        <code className="ed-query">{run.query}</code>
                        {run.error ? <div className="ed-error-text">{run.error}</div> : null}
                        {run.failed ? (
                          <div className="ed-error-text">
                            {plural(run.failed, 'message')} could not be read; {run.failed === 1 ? 'it' : 'they'} will be tried again next time.
                          </div>
                        ) : null}
                      </td>
                      <td className="ux-num">{run.found}</td>
                      <td className="ux-num">{run.added}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </LoadingRegion>
      </section>
    </div>
  );
}
