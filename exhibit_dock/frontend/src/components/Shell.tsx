import type { ReactNode } from 'react';
import { useState } from 'react';
import { Activity, FileSearch, FolderOutput, Inbox, LogOut, NotebookPen, Scale, ScanSearch, Stamp } from 'lucide-react';
import { api } from '../api';
import type { Me } from '../App';
import { href } from '../router';
import type { Tab } from '../router';

const NAV: { tab: Tab; label: string; icon: ReactNode }[] = [
  { tab: 'brief', label: 'Brief', icon: <NotebookPen aria-hidden="true" /> },
  { tab: 'sources', label: 'Mailboxes', icon: <Inbox aria-hidden="true" /> },
  { tab: 'review', label: 'Review', icon: <FileSearch aria-hidden="true" /> },
  { tab: 'search', label: 'Search', icon: <ScanSearch aria-hidden="true" /> },
  { tab: 'export', label: 'Handoff folder', icon: <FolderOutput aria-hidden="true" /> },
  { tab: 'production', label: 'Production', icon: <Stamp aria-hidden="true" /> },
  { tab: 'activity', label: 'Activity', icon: <Activity aria-hidden="true" /> },
];

export interface ShellProps {
  matterId?: string;
  matterName?: string;
  tab?: Tab;
  me?: Me | null;
  children: ReactNode;
}

/** The left rail (application shell, left-rail form) and the light work surface. */
export function Shell({ matterId, matterName, tab, me, children }: ShellProps) {
  const [leaving, setLeaving] = useState(false);
  async function signOut() {
    setLeaving(true);
    try {
      const { next } = await api.logout();
      window.location.assign(next);
    } catch {
      setLeaving(false);
    }
  }
  return (
    <div className="ed-app">
      <a className="ux-btn ed-skip" href="#main">
        Skip to content
      </a>
      <nav className="ed-rail" aria-label="Main">
        <a className="ed-rail__brand" href={href()}>
          <Scale aria-hidden="true" />
          <span className="ed-rail__names">
            <span className="ed-rail__name">Exhibit Dock</span>
            <span className="ed-rail__module">Evidence for counsel</span>
          </span>
        </a>
        {matterId ? (
          <>
            <div className="ed-rail__matter" title={matterName}>
              <span className="ux-kicker">Matter</span>
              <span>{matterName ?? ''}</span>
            </div>
            <div className="ed-rail__nav">
              {NAV.map((item) => (
                <a
                  key={item.tab}
                  className="ed-rail__link"
                  href={href(matterId, item.tab)}
                  aria-current={item.tab === tab || (tab === 'redact' && item.tab === 'review') ? 'page' : undefined}
                >
                  {item.icon}
                  {item.label}
                </a>
              ))}
            </div>
          </>
        ) : null}
        <div className="ed-rail__foot">
          <a className="ed-rail__link" href={href()}>
            All matters
          </a>
          {me?.shared ? (
            <>
              <span className="ed-rail__who" title={me.email}>
                {me.email}
              </span>
              <button type="button" className="ed-rail__link ed-rail__signout" onClick={() => void signOut()} disabled={leaving}>
                <LogOut aria-hidden="true" />
                Sign out
              </button>
            </>
          ) : (
            <span className="ed-rail__module">Runs only on this computer</span>
          )}
        </div>
      </nav>
      <main id="main" className="ed-main" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
