import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { DocDetail, DocSummary, ExportRow, Matter } from '../api';
import { Review } from '../screens/Review';
import { ExportScreen } from '../screens/Export';

const matter: Matter = {
  id: 'm1',
  name: 'Sample',
  created_ms: 0,
  brief: {
    time_zone: 'UTC', date_from: '', date_to: '', people: [], domains: [], keywords: [], issues: [],
    privileged_domains: [], privileged_words: [], sensitive_words: [], extra_query: '', aliases: {},
  },
};

const doc = (over: Partial<DocSummary>): DocSummary => ({
  id: 'd1', file_name: '2025-03-04_A_Plan.pdf', subject: 'Plan', sender: 'A <a@x.example>',
  first_at: '2025-03-04 09:12:07 UTC (UTC+00:00), 09:12:07 UTC', first_ms: 1, last_ms: 1, messages: 1,
  attachments: 0, custodians: ['A'], decision: 'unreviewed', title: '', note: '', hint_kinds: [],
  issues: [], date_drift: false, type: 'Email', ...over,
});

type Handler = (url: string, init?: RequestInit) => unknown;
function mockFetch(handler: Handler) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(handler(String(url), init)), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }) as typeof fetch;
  return calls;
}

describe('Review', () => {
  it('shows a skeleton, then the documents, and filters by flag', async () => {
    mockFetch(() => [
      doc({}),
      doc({ id: 'd2', subject: 'Advice', hint_kinds: ['privileged'], file_name: '2025-03-05_B_Advice.pdf' }),
    ]);
    const { container } = render(<Review matter={matter} />);
    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
    await screen.findByText('Plan');
    expect(screen.getByText('2 documents, oldest first. 2 still need a decision. A thread is one document, with every message in it.')).toBeTruthy();
    fireEvent.click(within(screen.getByRole('group', { name: 'Flags' })).getByLabelText(/Possibly privileged/));
    expect(screen.queryByText('Plan')).toBeNull();
    expect(screen.getByText('Advice')).toBeTruthy();
  });

  it('saves a decision from the drawer with the tool header', async () => {
    const detail: DocDetail = { ...doc({}), items: [], hints: [{ kind: 'issue', label: 'Deck', quote: 'The deck is late.', message_index: 0 }] };
    const calls = mockFetch((url, init) => {
      if (init?.method === 'PUT') return { ...detail, decision: 'produce' };
      return url.endsWith('/documents') ? [doc({})] : detail;
    });
    render(<Review matter={matter} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Plan' }));
    expect(await screen.findByText('The deck is late.', { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole('radio', { name: /^Produce/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save decision' }));
    });
    const put = calls.find((c) => c.init?.method === 'PUT');
    expect(put?.url).toBe('/api/matters/m1/documents/d1/decision');
    expect((put?.init?.headers as Record<string, string>)['X-Exhibit-Dock']).toBe('1');
    expect(JSON.parse(String(put?.init?.body))).toMatchObject({ decision: 'produce' });
    await waitFor(() => expect(screen.getAllByText('Produce').length).toBeGreaterThan(0));
  });
});

describe('Handoff folder', () => {
  it('lists the checks of the latest build with a download link', async () => {
    const row: ExportRow = {
      id: 'e1', built_ms: 1, folder: 'handoff_1',
      summary: {
        folder: 'handoff_1', privileged_folder: 'handoff_1_PRIVILEGED', documents: 3, privileged: 1, redaction: 1, files: [],
        checks: [
          { name: 'Timestamps visible', passed: true, detail: 'ok' },
          { name: 'Text-searchable', passed: false, detail: 'Needs OCR: scan.pdf' },
        ],
      },
    };
    mockFetch((url) => (url.endsWith('/exports') ? [row] : [doc({ decision: 'produce' })]));
    render(<ExportScreen matter={matter} />);
    expect(await screen.findByText('Needs OCR: scan.pdf')).toBeTruthy();
    expect(screen.getByRole('link', { name: /Download handoff .zip/ }).getAttribute('href')).toBe('/api/matters/m1/exports/e1/download');
    expect(screen.getByRole('link', { name: /Privileged set/ }).getAttribute('href')).toBe(
      '/api/matters/m1/exports/e1/download?part=privileged',
    );
    expect(screen.getByRole('tab', { name: 'Checks (1 need attention)' })).toBeTruthy();
  });
});
