import { fireEvent, render, screen, within } from '@testing-library/react';
import type { AppConfig, DocSummary, Matter, SearchDoc } from '../api';
import { SearchScreen } from '../screens/Search';

const brief = {
  time_zone: 'UTC', date_from: '', date_to: '', people: [], domains: [], keywords: [], issues: [],
  privileged_domains: [], privileged_words: [], sensitive_words: [], extra_query: '', aliases: {},
};
const matter: Matter = { id: 'm1', name: 'Sample', created_ms: 0, brief };

const summary: DocSummary = {
  id: 'd1', file_name: '2025-03-04_A_Plan.pdf', subject: 'Plan', sender: 'A <a@x.example>',
  first_at: '2025-03-04', first_ms: 1, last_ms: 1, messages: 1, attachments: 1, custodians: ['A'],
  decision: 'produce', title: '', note: '', hint_kinds: [], issues: [], date_drift: false, type: 'Email',
  redactions: 0, new_since_decision: 0,
};

const found: SearchDoc = {
  ...summary,
  parts: [
    { index: 0, filename: 'plan.eml', kind: 'email' },
    { index: 1, filename: 'bank.pdf', kind: 'attachment' },
  ],
  hits: [{ part: 1, page: 0, kind: 'account', label: 'Account numbers', text: '1234-5678-9012-345', before: 'Our account number is ', after: '.' }],
};

const config: AppConfig = {
  google_ready: false, shared: false, redirect_uri: '', demo_custodians: [], decisions: [],
  redaction_reasons: ['Personal information', 'Non-responsive'],
  bulk_redaction_reasons: ['Personal information'],
  search_detectors: [
    { kind: 'money', label: 'Money amounts', numeric: false },
    { kind: 'account', label: 'Account numbers', numeric: true },
  ],
};

function mockFetch(handler: (url: string, body: Record<string, unknown>) => unknown) {
  const calls: { url: string; body: Record<string, unknown> }[] = [];
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    calls.push({ url: String(url), body });
    return new Response(JSON.stringify(handler(String(url), body)), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }) as typeof fetch;
  return calls;
}

describe('Search', () => {
  it('searches by pattern, shows the verbatim hit, and applies reviewed boxes after a confirmation', async () => {
    const box = { part: 1, page: 0, x0: 10, y0: 10, x1: 80, y1: 22, reason: 'Personal information', kind: 'account', text: '1234-5678-901' };
    const calls = mockFetch((url) => {
      if (url.endsWith('/search')) return { searched: 3, documents: [found] };
      if (url.endsWith('/redactions/propose')) return { reason: 'Personal information', boxes: 1, documents: [{ id: 'd1', file_name: summary.file_name, decision: 'produce', boxes: [box] }] };
      return { documents: 1, boxes: 1 };
    });
    render(<SearchScreen matter={matter} config={config} />);
    fireEvent.click(screen.getByLabelText('Account numbers'));
    fireEvent.click(screen.getByRole('button', { name: /^Search$/ }));

    expect(await screen.findByText('1 hit in 1 document (of 3 searched).')).toBeTruthy();
    expect(screen.getByText('1234-5678-9012-345').tagName).toBe('MARK');
    expect(screen.getByText(/bank\.pdf, page 1/)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Plan' }).getAttribute('href')).toBe('#/matters/m1/redact?doc=d1');

    // Only bulk-allowed reasons are offered, and numbers keep their last four digits by default.
    const panel = screen.getByRole('region', { name: 'Redact what this search found' });
    expect(within(panel).queryByRole('option', { name: 'Non-responsive' })).toBeNull();
    expect((within(panel).getByLabelText(/last four digits/) as HTMLInputElement).checked).toBe(true);

    fireEvent.click(within(panel).getByRole('button', { name: 'Preview boxes' }));
    expect(await within(panel).findByText(/covers: 1234-5678-901/)).toBeTruthy();
    expect(calls.find((c) => c.url.endsWith('/redactions/propose'))?.body).toMatchObject({ detectors: ['account'], keep_last_digits: true, reason: 'Personal information' });
    expect(calls.some((c) => c.url.endsWith('/redactions/apply'))).toBe(false);

    fireEvent.click(within(panel).getByRole('button', { name: 'Apply to 1 document' }));
    const confirm = within(panel).getByRole('group', { name: 'Confirm redactions' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Add 1 box' }));
    expect(await within(panel).findByText(/Added 1 box to 1 document/)).toBeTruthy();
    expect(calls.find((c) => c.url.endsWith('/redactions/apply'))?.body).toMatchObject({ reason: 'Personal information', documents: [{ id: 'd1', boxes: [box] }] });
  });
});

describe('Ask AI', () => {
  const settings = {
    configured: true, available: true, provider: 'anthropic', model: 'claude-opus-5-5', base_url: '', key_hint: '…cdef', local: false,
    place: 'internet' as const, place_label: 'at an outside provider, over the internet', notes: [] as string[],
    providers: { anthropic: 'Anthropic', openai: 'OpenAI', openai_compatible: 'OpenAI-compatible server' },
    default_models: { anthropic: 'claude-opus-5-5', openai: '', openai_compatible: '' },
    place_labels: { this_computer: 'on this computer', local_network: 'on another computer on your network', internet: 'at an outside provider, over the internet' },
    warnings: {
      '1': { this_computer: 'Questions stay here.', local_network: 'Questions go to that computer.', internet: 'Your questions are sent.' },
      '2': { this_computer: 'Nothing leaves this computer.', local_network: 'Whoever runs that computer can read it.', internet: 'The full text of the documents you pick is sent.' },
    },
  };

  it('needs the warning accepted before AI turns on, then fills the search with its suggestion', async () => {
    let level = 0;
    const calls = mockFetch((url, body) => {
      if (url.endsWith('/api/ai/settings')) return settings;
      if (url.endsWith('/ai/consent')) {
        if (body.level !== undefined) level = body.level as number;
        return { level, acknowledged_ms: level ? 1 : 0, place: level ? 'internet' : '' };
      }
      if (url.endsWith('/ai/plan-search')) return { query: '"term sheet"', detectors: ['money'], explanation: 'Looks for the term sheet.', dropped: [] };
      if (url.endsWith('/search')) return { searched: 3, documents: [found] };
      return {};
    });
    render(<SearchScreen matter={matter} config={config} />);
    fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }));
    const drawer = await screen.findByRole('dialog', { name: 'Ask AI' });
    await within(drawer).findByText(/claude-opus-5-5/);
    expect(drawer.textContent).not.toContain('sk-');

    fireEvent.click(within(drawer).getByLabelText(/May read documents I pick/));
    expect(within(drawer).getByText('The full text of the documents you pick is sent.')).toBeTruthy();
    expect(within(drawer).getByText(/documents leave it/)).toBeTruthy();
    const turnOn = within(drawer).getByRole('button', { name: 'Turn on' }) as HTMLButtonElement;
    expect(turnOn.disabled).toBe(true);
    fireEvent.click(within(drawer).getByLabelText(/I have read this/));
    fireEvent.click(turnOn);
    await within(drawer).findByLabelText('Your question');
    expect(calls.find((c) => c.url.endsWith('/ai/consent') && c.body.level === 2)?.body).toEqual({ level: 2, acknowledged: true });

    fireEvent.change(within(drawer).getByLabelText('Your question'), { target: { value: 'What about the term sheet money?' } });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Turn into a search' }));
    fireEvent.click(await within(drawer).findByRole('button', { name: 'Use this search' }));
    expect(await screen.findByText('1 hit in 1 document (of 3 searched).')).toBeTruthy();
    expect(calls.find((c) => c.url.endsWith('/search'))?.body).toMatchObject({ query: '"term sheet"', detectors: ['money'] });
    expect((screen.getByLabelText('Money amounts') as HTMLInputElement).checked).toBe(true);
  });

  it('says when the model runs on this computer, and asks again when it moves farther away', async () => {
    const local = {
      ...settings, provider: 'openai_compatible', model: 'llama3.1', base_url: 'http://127.0.0.1:11434/v1', local: true,
      place: 'this_computer' as const, place_label: 'on this computer',
      notes: ['The model server also answers on your network (192.168.1.5:11434).'],
    };
    mockFetch((url) => {
      if (url.endsWith('/api/ai/settings')) return local;
      if (url.endsWith('/ai/consent')) return { level: 0, acknowledged_ms: 0, place: '' };
      return {};
    });
    render(<SearchScreen matter={matter} config={config} />);
    fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }));
    const drawer = await screen.findByRole('dialog', { name: 'Ask AI' });
    expect(await within(drawer).findByText(/Documents it reads do not leave this computer/)).toBeTruthy();
    expect(within(drawer).getByText(/also answers on your network/)).toBeTruthy();
    fireEvent.click(within(drawer).getByLabelText(/May read documents I pick/));
    expect(within(drawer).getByText('Nothing leaves this computer.')).toBeTruthy();
    expect(within(drawer).queryByText(/documents leave it/)).toBeNull();
    expect(within(drawer).getByLabelText(/does not forward requests/)).toBeTruthy();
  });

  it('flags a consent given for a nearer model', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/ai/settings')) return settings;
      if (url.endsWith('/ai/consent')) return { level: 2, acknowledged_ms: 1, place: 'this_computer' };
      return {};
    });
    render(<SearchScreen matter={matter} config={config} />);
    fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }));
    const drawer = await screen.findByRole('dialog', { name: 'Ask AI' });
    expect(await within(drawer).findByText(/it now runs at an outside provider/)).toBeTruthy();
    expect(within(drawer).getByText('The full text of the documents you pick is sent.')).toBeTruthy();
    expect((within(drawer).getByRole('button', { name: 'Turn on' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
