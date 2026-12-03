import { useEffect, useState } from 'react';

/** `redact` is the redaction editor for one document (`?doc=`); it has no rail entry of its own. */
export type Tab = 'brief' | 'sources' | 'review' | 'search' | 'export' | 'production' | 'activity' | 'redact';
export const TABS: Tab[] = ['brief', 'sources', 'review', 'search', 'export', 'production', 'activity', 'redact'];

export type Route = { page: 'matters' } | { page: 'signin'; reason: string } | { page: 'matter'; matterId: string; tab: Tab; query: URLSearchParams };

export function parse(hash: string): Route {
  const [path, search = ''] = hash.replace(/^#/, '').split('?');
  const parts = path.split('/').filter(Boolean);
  if (parts[0] === 'signin') return { page: 'signin', reason: new URLSearchParams(search).get('reason') ?? '' };
  if (parts[0] === 'matters' && parts[1]) {
    const tab = (TABS as string[]).includes(parts[2] ?? '') ? (parts[2] as Tab) : 'brief';
    return { page: 'matter', matterId: decodeURIComponent(parts[1]), tab, query: new URLSearchParams(search) };
  }
  return { page: 'matters' };
}

export function href(matterId?: string, tab?: Tab): string {
  return matterId ? `#/matters/${encodeURIComponent(matterId)}/${tab ?? 'brief'}` : '#/';
}

/** The redaction editor for one document. */
export function redactHref(matterId: string, docId: string): string {
  return `${href(matterId, 'redact')}?doc=${encodeURIComponent(docId)}`;
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parse(window.location.hash));
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return route;
}
