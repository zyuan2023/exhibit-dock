import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { AppConfig, AuditVerify, DocSummary, Matter, ProductionRow, RedactionBox } from '../api';
import { batesLabel, pdfToPercent, pdfToPixels, pixelsToPdf, readiness } from '../production';
import { Activity } from '../screens/Activity';
import { ProductionScreen } from '../screens/Production';
import { RedactScreen } from '../screens/Redact';
import { Sources } from '../screens/Sources';

const brief = {
  time_zone: 'UTC', date_from: '', date_to: '', people: [], domains: [], keywords: [], issues: [],
  privileged_domains: [], privileged_words: [], sensitive_words: [], extra_query: '', aliases: {},
};
const matter: Matter = { id: 'm1', name: 'Sample', created_ms: 0, brief };

const doc = (over: Partial<DocSummary>): DocSummary => ({
  id: 'd1', file_name: '2025-03-04_A_Plan.pdf', subject: 'Plan', sender: 'A <a@x.example>',
  first_at: '2025-03-04', first_ms: 1, last_ms: 1, messages: 1, attachments: 0, custodians: ['A'],
  decision: 'unreviewed', title: '', note: '', hint_kinds: [], issues: [], date_drift: false, type: 'Email',
  redactions: 0, new_since_decision: 0, ...over,
});

const config: AppConfig = {
  google_ready: false, shared: false, redirect_uri: '', demo_custodians: ['avery'], decisions: [],
  redaction_reasons: ['Attorney-client privilege', 'Personal information'],
  synthetic_custodians: ['morgan', 'riley'], synthetic_sizes: ['small', 'medium'],
};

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

describe('coordinate conversion', () => {
  const letter = { width: 612, height: 792 };
  const a4 = { width: 595.28, height: 841.89 };

  it('turns a drag on a 110 dpi Letter image into bottom-up PDF points', () => {
    const image = { width: 935, height: 1210 }; // 8.5 x 11 in at 110 dpi
    const box = pixelsToPdf({ left: 110, top: 110, right: 220, bottom: 165 }, image, letter);
    // One inch in from the left and the top; 1 in wide, 0.5 in tall.
    expect(box.x0).toBeCloseTo(72, 1);
    expect(box.x1).toBeCloseTo(144, 1);
    expect(box.y1).toBeCloseTo(792 - 72, 1);
    expect(box.y0).toBeCloseTo(792 - 108, 1);
  });

  it('normalises a drag made up and to the left, and clamps it to the page', () => {
    const image = { width: 612, height: 792 };
    const box = pixelsToPdf({ left: 700, top: 900, right: 500, bottom: 700 }, image, letter);
    expect(box).toEqual({ x0: 500, x1: 612, y0: 0, y1: 92 });
  });

  it('round-trips both ways on a non-Letter page drawn at any size', () => {
    const shown = { width: 640, height: (640 * a4.height) / a4.width };
    const drawn = { left: 37, top: 412.5, right: 301.25, bottom: 498 };
    const pdf = pixelsToPdf(drawn, shown, a4);
    expect(pdf.y0).toBeLessThan(pdf.y1);
    const back = pdfToPixels(pdf, shown, a4);
    for (const key of ['left', 'top', 'right', 'bottom'] as const) expect(back[key]).toBeCloseTo(drawn[key], 0);
    // The same box shown at another size lands on the same part of the page.
    const bigger = { width: shown.width * 1.5, height: shown.height * 1.5 };
    expect(pdfToPixels(pdf, bigger, a4).left).toBeCloseTo(drawn.left * 1.5, 0);
    const pct = pdfToPercent(pdf, a4);
    expect(pct.left).toBeCloseTo((drawn.left / shown.width) * 100, 1);
    expect(pct.top).toBeCloseTo((drawn.top / shown.height) * 100, 1);
  });

  it('places a stored box back where it was drawn (PDF to pixels to PDF)', () => {
    const stored = { x0: 50, y0: 600.5, x1: 300, y1: 640 };
    const image = { width: 935, height: 1210 };
    const px = pdfToPixels(stored, image, letter);
    expect(pixelsToPdf(px, image, letter)).toEqual(stored);
  });
});

describe('Bates preview label', () => {
  it('pads the start number to the digits and upper-cases the prefix', () => {
    expect(batesLabel('ABC', 1, 7)).toBe('ABC0000001');
    expect(batesLabel('abc_', 1234, 6)).toBe('ABC_001234');
    expect(batesLabel('X', 12345678, 6)).toBe('X12345678');
  });
});

describe('production blocking rule', () => {
  it('is blocked while a Needs redaction document has no boxes', () => {
    const r = readiness([
      doc({ id: 'a', decision: 'produce' }),
      doc({ id: 'b', decision: 'redact', redactions: 2 }),
      doc({ id: 'c', decision: 'redact', redactions: 0 }),
      doc({ id: 'd', decision: 'privileged' }),
    ]);
    expect(r).toMatchObject({ produce: 1, redact: 2, ready: false });
    expect(r.missing.map((d) => d.id)).toEqual(['c']);
  });

  it('is ready once every one has boxes, and not ready with nothing to produce', () => {
    expect(readiness([doc({ decision: 'redact', redactions: 1 })]).ready).toBe(true);
    expect(readiness([doc({ decision: 'privileged' }), doc({ decision: 'not_relevant' })]).ready).toBe(false);
  });
});

const next = { prefix: 'ABC', start: 1, padding: 7, volume: 'ABC_PROD001', designation: 'CONFIDENTIAL' };
const volume: ProductionRow = {
  id: 'p1', volume: 'ABC_PROD001', prefix: 'ABC', begin_bates: 'ABC0000001', end_bates: 'ABC0000009', built_ms: 1,
  summary: {
    documents: 2, parts: 3, pages: 9, redacted_pages: 1, natives: 1, families: 2, manifest_sha256: 'ab'.repeat(32),
    checks: [
      { name: 'Bates contiguous', passed: true, detail: 'ABC0000001 to ABC0000009' },
      { name: 'Redactions hold', passed: false, detail: 'Box 1 on ABC0000004 has text under it' },
    ],
  },
};

describe('Production screen', () => {
  it('blocks building in place, with links, while boxes are missing', async () => {
    mockFetch((url) => {
      if (url.endsWith('/productions/next')) return json(next);
      if (url.endsWith('/productions')) return json([]);
      return json([doc({ decision: 'produce' }), doc({ id: 'd2', subject: 'Salary', decision: 'redact' })]);
    });
    render(<ProductionScreen matter={matter} />);
    expect(await screen.findByText('1 document marked Needs redaction has no redaction boxes yet.')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Salary' }).getAttribute('href')).toBe('#/matters/m1/redact?doc=d2');
    expect(screen.getByRole('link', { name: 'Go to Review' }).getAttribute('href')).toBe('#/matters/m1/review');
    await waitFor(() => expect(screen.getByTestId('bates-preview').textContent).toBe('ABC0000001'));
    expect((screen.getByRole('button', { name: /Build production volume/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('previews the first label live as the settings change', async () => {
    mockFetch((url) => {
      if (url.endsWith('/productions/next')) return json(next);
      if (url.endsWith('/productions')) return json([]);
      return json([doc({ decision: 'produce' })]);
    });
    render(<ProductionScreen matter={matter} />);
    await screen.findByTestId('bates-preview');
    fireEvent.change(screen.getByLabelText(/Bates prefix/), { target: { value: 'xyz' } });
    fireEvent.change(screen.getByLabelText(/Start number/), { target: { value: '42' } });
    fireEvent.change(screen.getByLabelText(/Digits/), { target: { value: '6' } });
    expect(screen.getByTestId('bates-preview').textContent).toBe('XYZ000042');
  });

  it('shows a 409 detail in place and keeps the form', async () => {
    const calls = mockFetch((url, init) => {
      if (init?.method === 'POST') return json({ detail: 'ABC0000001 was already produced. Start at ABC0000010 or later.' }, 409);
      if (url.endsWith('/productions/next')) return json(next);
      if (url.endsWith('/productions')) return json([]);
      return json([doc({ decision: 'produce' })]);
    });
    render(<ProductionScreen matter={matter} />);
    await screen.findByText(/1 document will be produced/);
    const build = screen.getByRole('button', { name: /Build production volume/ });
    await waitFor(() => expect((build as HTMLButtonElement).disabled).toBe(false));
    await act(async () => {
      fireEvent.click(build);
    });
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('ABC0000001 was already produced. Start at ABC0000010 or later.');
    expect(document.querySelector('dialog[open]')).toBeNull();
    const post = calls.find((c) => c.init?.method === 'POST');
    expect(post?.url).toBe('/api/matters/m1/productions');
    expect((post?.init?.headers as Record<string, string>)['X-Exhibit-Dock']).toBe('1');
    expect(JSON.parse(String(post?.init?.body))).toEqual(next);
  });

  it('lists volumes with the checks and manifest one click away', async () => {
    mockFetch((url) => {
      if (url.endsWith('/productions/next')) return json({ ...next, start: 10, volume: 'ABC_PROD002' });
      if (url.endsWith('/productions')) return json([volume]);
      return json([]);
    });
    render(<ProductionScreen matter={matter} />);
    expect(await screen.findByText('ABC0000001 to ABC0000009')).toBeTruthy();
    expect(screen.getByRole('link', { name: /Download .zip/ }).getAttribute('href')).toBe('/api/matters/m1/productions/p1/download');
    expect(screen.queryByText('Box 1 on ABC0000004 has text under it')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /1 need attention/ }));
    expect(screen.getByText('Box 1 on ABC0000004 has text under it')).toBeTruthy();
    expect(screen.getByText('ab'.repeat(32))).toBeTruthy();
  });
});

describe('Redaction editor', () => {
  const parts = [
    { index: 0, kind: 'email', filename: 'thread.pdf', pages: [{ width: 612, height: 792 }] },
    { index: 1, kind: 'attachment', filename: 'scan.pdf', pages: [{ width: 595.28, height: 841.89 }, { width: 595.28, height: 841.89 }] },
  ];
  const stored: RedactionBox[] = [{ part: 0, page: 0, x0: 72, y0: 600, x1: 300, y1: 640, reason: 'Personal information' }];

  function backend(onPut?: (body: { boxes: RedactionBox[] }) => Response) {
    return mockFetch((url, init) => {
      if (init?.method === 'PUT') return onPut ? onPut(JSON.parse(String(init.body))) : json(JSON.parse(String(init.body)));
      if (url.endsWith('/parts')) return json(parts);
      if (url.endsWith('/redactions')) return json({ boxes: stored });
      return json({ ...doc({ decision: 'redact' }), items: [], hints: [] });
    });
  }

  it('draws saved boxes where they were, deletes the selected one with Delete, and saves', async () => {
    const calls = backend();
    render(<RedactScreen matter={matter} config={config} docId="d1" />);
    const box = await screen.findByRole('button', { name: 'Box 1: Personal information' });
    expect(box.style.left).toBe(`${(72 / 612) * 100}%`);
    expect(box.style.top).toBe(`${((792 - 640) / 792) * 100}%`);
    expect(screen.getByRole('button', { name: /Page 2/ })).toBeTruthy();
    fireEvent.click(box);
    fireEvent.keyDown(window, { key: 'Delete' });
    expect(screen.queryByRole('button', { name: 'Box 1: Personal information' })).toBeNull();
    expect(screen.getByText(/Unsaved changes/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Save redactions/ }));
    });
    const put = calls.find((c) => c.init?.method === 'PUT');
    expect(put?.url).toBe('/api/matters/m1/documents/d1/redactions');
    expect(JSON.parse(String(put?.init?.body))).toEqual({ boxes: [] });
    expect(await screen.findByText('Saved 0 redaction boxes.')).toBeTruthy();
  });

  it('shows a 400 detail in place and keeps the unsaved boxes', async () => {
    backend(() => json({ detail: 'A redaction box is outside its page.' }, 400));
    render(<RedactScreen matter={matter} config={config} docId="d1" />);
    const reason = await screen.findByLabelText('Reason for box 1');
    fireEvent.change(reason, { target: { value: 'Attorney-client privilege' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Save redactions/ }));
    });
    expect((await screen.findByRole('alert')).textContent).toContain('A redaction box is outside its page.');
    expect(screen.getByRole('button', { name: 'Box 1: Attorney-client privilege' })).toBeTruthy();
  });

  it('asks in the page before leaving with unsaved boxes', async () => {
    backend();
    render(<RedactScreen matter={matter} config={config} docId="d1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete box 1' }));
    fireEvent.click(screen.getByRole('link', { name: /Back to Review/ }));
    const group = screen.getByRole('group', { name: 'The redaction boxes have unsaved changes.' });
    expect(within(group).getByRole('button', { name: 'Leave without saving' })).toBeTruthy();
    fireEvent.click(within(group).getByRole('button', { name: 'Keep editing' }));
    expect(screen.queryByRole('group', { name: 'The redaction boxes have unsaved changes.' })).toBeNull();
  });
});

describe('Activity audit chain', () => {
  const at = (verify: AuditVerify) =>
    mockFetch((url) => (url.endsWith('/audit/verify') ? json(verify) : json([{ seq: 1, at_ms: 1, action: 'matter_created', detail: {} }])));

  it('says the chain is intact', async () => {
    at({ ok: true, entries: 12, first_bad_seq: null });
    render(<Activity matter={matter} />);
    expect(await screen.findByText('12 entries, chain intact.')).toBeTruthy();
  });

  it('says where the trail was altered, prominently', async () => {
    at({ ok: false, entries: 12, first_bad_seq: 5 });
    render(<Activity matter={matter} />);
    expect((await screen.findByRole('alert')).textContent).toContain('The audit trail was altered at entry 5');
  });
});

describe('Synthetic mailbox', () => {
  it('adds a generated mailbox with custodian, size and seed', async () => {
    const calls = mockFetch((url, init) => {
      if (init?.method === 'POST') return json({ id: 'a1' });
      return json([]);
    });
    render(<Sources matter={matter} config={config} configError="" connect={null} />);
    await screen.findByText('No mailboxes yet');
    expect(screen.getByText(/same seed gives the same messages/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Custodian'), { target: { value: 'riley' } });
    fireEvent.change(screen.getByLabelText('Size'), { target: { value: 'medium' } });
    fireEvent.change(screen.getByLabelText(/^Seed/), { target: { value: '11' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add synthetic mailbox' }));
    });
    const post = calls.find((c) => c.init?.method === 'POST');
    expect(post?.url).toBe('/api/matters/m1/accounts/synthetic');
    expect(JSON.parse(String(post?.init?.body))).toEqual({ custodian: 'riley', seed: 11, size: 'medium' });
  });
});
