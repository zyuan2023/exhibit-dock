import { href, parse } from '../router';

describe('router', () => {
  it('reads a matter tab and its query', () => {
    const route = parse('#/matters/abc/sources?connect=ok');
    expect(route).toMatchObject({ page: 'matter', matterId: 'abc', tab: 'sources' });
    if (route.page === 'matter') expect(route.query.get('connect')).toBe('ok');
  });

  it('falls back to the brief for an unknown tab, and to the list otherwise', () => {
    expect(parse('#/matters/abc/nope')).toMatchObject({ tab: 'brief' });
    expect(parse('')).toEqual({ page: 'matters' });
    expect(href('a b', 'review')).toBe('#/matters/a%20b/review');
  });
});
