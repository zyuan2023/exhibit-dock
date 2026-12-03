import { render, screen } from '@testing-library/react';
import { App } from '../App';

describe('sign-in gate', () => {
  it('shows only the sign-in button when the API says to sign in, and keeps the page to return to', async () => {
    window.location.hash = '#/matters/m1/review';
    globalThis.fetch = vi.fn(async (url: RequestInfo | URL) =>
      String(url).endsWith('/api/config')
        ? new Response(JSON.stringify({ google_ready: false, shared: true, redirect_uri: '', demo_custodians: [], decisions: [] }))
        : new Response(JSON.stringify({ detail: 'Sign in to continue.' }), { status: 401 }),
    ) as typeof fetch;
    render(<App />);
    const link = await screen.findByRole('link', { name: 'Sign in' });
    expect(link.getAttribute('href')).toBe('/auth/door/start?next=%2Fmatters%2Fm1%2Freview');
    expect(document.querySelector('input[type="password"]')).toBeNull();
  });

  it('explains a refused sign-in', async () => {
    window.location.hash = '#/signin?reason=no_access';
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: 'x' }), { status: 401 })) as typeof fetch;
    render(<App />);
    expect((await screen.findByRole('alert')).textContent).toContain('does not have access');
  });
});
