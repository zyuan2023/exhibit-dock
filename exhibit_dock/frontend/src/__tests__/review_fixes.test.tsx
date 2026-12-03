import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { AppConfig, DocDetail, DocSummary, Matter } from '../api';
import { isGoogleSignInUrl } from '../api';
import { parseAliases, parseIssues } from '../briefText';
import { DocumentDrawer } from '../components/DocumentDrawer';
import { BriefScreen } from '../screens/Brief';
import { ExportScreen } from '../screens/Export';
import { Sources } from '../screens/Sources';

const brief = {
  time_zone: 'UTC', date_from: '', date_to: '', people: [], domains: [], keywords: [], issues: [],
  privileged_domains: [], privileged_words: [], sensitive_words: [], extra_query: '', aliases: {},
};
const matter: Matter = { id: 'm1', name: 'Sample', created_ms: 0, brief };

const doc = (over: Partial<DocSummary>): DocSummary => ({
  id: 'd1', file_name: '2025-03-04_A_Plan.pdf', subject: 'Plan', sender: 'A <a@x.example>',
  first_at: '2025-03-04', first_ms: 1, last_ms: 1, messages: 1, attachments: 0, custodians: ['A'],
  decision: 'unreviewed', title: '', note: '', hint_kinds: [], issues: [], date_drift: false, type: 'Email', ...over,
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;
function mockFetch(handler: Handler) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return handler(String(url), init);
  }) as typeof fetch;
  return calls;
}

describe('brief text', () => {
  it('splits an issue on its first colon only, so Gmail operators survive', () => {
    const { value, skipped } = parseIssues('Pricing: from:bob@x.example, subject:"deck: v2"\nDeck\n: orphan terms');
    expect(value).toEqual([
      { name: 'Pricing', terms: ['from:bob@x.example', 'subject:"deck: v2"'] },
      { name: 'Deck', terms: ['Deck'] },
    ]);
    expect(skipped).toEqual([': orphan terms']);
  });

  it('splits a short name on its first equals sign and reports lines it cannot read', () => {
    const { value, skipped } = parseAliases('a@x.example = A=B\nno separator\nb@x.example =\n = Nobody');
    expect(value).toEqual({ 'a@x.example': 'A=B' });
    expect(skipped).toEqual(['no separator', 'b@x.example =', '= Nobody']);
  });

  it('shows skipped lines in place and saves the lines it could read', async () => {
    const calls = mockFetch((_url, init) => json({ ...matter, brief: JSON.parse(String(init?.body)).brief }));
    render(<BriefScreen matter={matter} onSaved={() => undefined} />);
    fireEvent.change(screen.getByLabelText('Issues'), { target: { value: 'Pricing: from:bob\n: lost' } });
    fireEvent.change(screen.getByLabelText('Short names for file names'), { target: { value: 'a@x.example = A\nbroken' } });
    expect(screen.getByText(/not used.*": lost"/)).toBeTruthy();
    expect(screen.getByText(/not used.*"broken"/)).toBeTruthy();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save brief' }));
    });
    const sent = JSON.parse(String(calls.find((c) => c.init?.method === 'PUT')?.init?.body)).brief;
    expect(sent.issues).toEqual([{ name: 'Pricing', terms: ['from:bob'] }]);
    expect(sent.aliases).toEqual({ 'a@x.example': 'A' });
  });
});

describe('handoff folder screen', () => {
  it('shows an error in place, not endless skeletons, when the documents cannot be loaded', async () => {
    mockFetch((url) => (url.endsWith('/exports') ? json([]) : json({ detail: 'Storage is unavailable.' }, 500)));
    const { container } = render(<ExportScreen matter={matter} />);
    expect((await screen.findByRole('alert')).textContent).toContain('Storage is unavailable.');
    await waitFor(() => expect(container.querySelector('[aria-busy="true"]')).toBeNull());
    expect((screen.getByRole('button', { name: /Build handoff folder/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('asks in the page before leaving undecided documents out, and builds only when confirmed', async () => {
    const calls = mockFetch((url, init) => {
      if (init?.method === 'POST') return json({ id: 'e1' });
      return url.endsWith('/exports') ? json([]) : json([doc({ decision: 'produce' }), doc({ id: 'd2' }), doc({ id: 'd3', decision: 'unsure' })]);
    });
    const confirmSpy = vi.spyOn(window, 'confirm');
    render(<ExportScreen matter={matter} />);
    const build = await screen.findByRole('button', { name: /Build handoff folder/ });
    await waitFor(() => expect((build as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(build);
    expect(screen.getByText('2 undecided documents will be left out.')).toBeTruthy();
    expect(calls.some((c) => c.init?.method === 'POST')).toBe(false);
    expect(confirmSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByText('2 undecided documents will be left out.')).toBeNull();
    expect(calls.some((c) => c.init?.method === 'POST')).toBe(false);

    fireEvent.click(build);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Build without them' }));
    });
    expect(calls.filter((c) => c.init?.method === 'POST').map((c) => c.url)).toEqual(['/api/matters/m1/exports']);
  });

  it('builds at once when every document is decided', async () => {
    const calls = mockFetch((url, init) => {
      if (init?.method === 'POST') return json({ id: 'e1' });
      return url.endsWith('/exports') ? json([]) : json([doc({ decision: 'produce' })]);
    });
    render(<ExportScreen matter={matter} />);
    const build = await screen.findByRole('button', { name: /Build handoff folder/ });
    await waitFor(() => expect((build as HTMLButtonElement).disabled).toBe(false));
    await act(async () => {
      fireEvent.click(build);
    });
    expect(screen.queryByText(/will be left out/)).toBeNull();
    expect(calls.some((c) => c.init?.method === 'POST')).toBe(true);
  });
});

const config: AppConfig = { google_ready: true, shared: false, redirect_uri: '', demo_custodians: ['avery'], decisions: [] };

describe('mailboxes screen', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.location.hash = '';
  });

  it('accepts only https://accounts.google.com as the sign-in address', () => {
    expect(isGoogleSignInUrl('https://accounts.google.com/o/oauth2/v2/auth?x=1')).toBe(true);
    expect(isGoogleSignInUrl('https://accounts.google.com.evil.example/o')).toBe(false);
    expect(isGoogleSignInUrl('http://accounts.google.com/o')).toBe(false);
    expect(isGoogleSignInUrl('https://evil.example/?https://accounts.google.com')).toBe(false);
    expect(isGoogleSignInUrl('javascript:alert(1)')).toBe(false);
    expect(isGoogleSignInUrl('/relative')).toBe(false);
  });

  it('does not open a sign-in address that is not Google', async () => {
    mockFetch((url, init) => {
      if (init?.method === 'POST') return json({ url: 'https://evil.example/login' });
      return json([]);
    });
    const assign = vi.fn();
    const original = window.location;
    Object.defineProperty(window, 'location', { configurable: true, value: { ...original, assign, hash: '' } });
    try {
      render(<Sources matter={matter} config={config} configError="" connect={null} />);
      fireEvent.change(screen.getByLabelText(/Whose mailbox/), { target: { value: 'Avery' } });
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Connect with Google' }));
      });
      expect(assign).not.toHaveBeenCalled();
      expect(screen.getByRole('alert').textContent).toContain("not Google's");
    } finally {
      Object.defineProperty(window, 'location', { configurable: true, value: original });
    }
  });

  it('keeps a settings error in place after other actions', async () => {
    mockFetch((_url, init) => (init?.method === 'POST' ? json({ id: 'a1' }) : json([])));
    render(<Sources matter={matter} config={null} configError="Settings are unavailable." connect={null} />);
    expect(screen.getByRole('alert').textContent).toContain('Settings are unavailable.');
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add demo mailbox' }));
    });
    expect(screen.getByRole('alert').textContent).toContain('Settings are unavailable.');
  });

  it("shows the Google round trip's outcome once and removes it from the address", async () => {
    window.location.hash = '#/matters/m1/sources?connect=ok';
    mockFetch(() => json([]));
    render(<Sources matter={matter} config={config} configError="" connect="ok" />);
    expect(screen.getByText(/The Gmail account is connected/)).toBeTruthy();
    expect(window.location.hash).toBe('#/matters/m1/sources');
  });

  it('says in place how many messages a collect could not read', async () => {
    mockFetch((url, init) => {
      if (init?.method === 'POST') return json({ added: 3, failed: 2, queries: [] });
      if (url.endsWith('/accounts')) {
        return json([{ id: 'a1', custodian: 'Avery', address: 'avery@x.example', kind: 'demo', connected: true, connected_ms: 1 }]);
      }
      return json([]);
    });
    render(<Sources matter={matter} config={config} configError="" connect={null} />);
    const collect = await screen.findByRole('button', { name: 'Collect' });
    await act(async () => {
      fireEvent.click(collect);
    });
    expect(await screen.findByText(/Collected 3 new messages from Avery\. 2 messages could not be read; they will be tried again/)).toBeTruthy();
  });
});

describe('document drawer', () => {
  it('ignores a slow answer for a document that is no longer selected', async () => {
    const detail = (id: string, subject: string): DocDetail => ({ ...doc({ id, subject }), items: [], hints: [] });
    let releaseFirst: (r: Response) => void = () => undefined;
    mockFetch((url) => {
      if (url.endsWith('/documents/d1')) return new Promise<Response>((resolve) => (releaseFirst = resolve));
      return json(detail('d2', 'Second'));
    });
    const props = { matterId: 'm1', onClose: () => undefined, onSaved: () => undefined, onRenamed: () => undefined };
    const { rerender } = render(<DocumentDrawer {...props} docId="d1" />);
    rerender(<DocumentDrawer {...props} docId="d2" />);
    expect(await screen.findByText('Second')).toBeTruthy();
    await act(async () => {
      releaseFirst(json(detail('d1', 'First')));
    });
    expect(screen.queryByText('First')).toBeNull();
    expect(screen.getByText('Second')).toBeTruthy();
  });
});
