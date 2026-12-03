import type { Decision } from './api';
import type { StatusFamily } from '@ux-kit/react';

/** One status, one color, everywhere: the decision pill's wording and family. */
export const DECISIONS: { value: Decision; label: string; family: StatusFamily; help: string }[] = [
  { value: 'produce', label: 'Produce', family: 'positive', help: 'Goes to the Bates-ready folder.' },
  { value: 'redact', label: 'Needs redaction', family: 'attention', help: 'Goes to the Bates-ready folder, flagged for counsel to redact first.' },
  { value: 'privileged', label: 'Privileged', family: 'waived', help: 'Held back in the do-not-produce folder and listed in the index.' },
  { value: 'not_relevant', label: 'Not relevant', family: 'neutral', help: 'Left out of the handoff.' },
  { value: 'unsure', label: 'Unsure', family: 'attention', help: 'Left out until decided; the checks list it.' },
  { value: 'unreviewed', label: 'Not reviewed', family: 'neutral', help: 'No decision yet.' },
];

export function decisionMeta(value: Decision) {
  return DECISIONS.find((d) => d.value === value) ?? DECISIONS[DECISIONS.length - 1];
}

export const HINT_LABELS: Record<string, string> = {
  relevant: 'Matches the brief',
  issue: 'Issue',
  privileged: 'Possibly privileged',
  sensitive: 'May need redaction',
};

export function when(ms: number | null | undefined): string {
  if (!ms) return '';
  const d = new Date(ms);
  return d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

export function bytes(size: number): string {
  if (size < 1024) return `${size} bytes`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

const ACTIONS: Record<string, string> = {
  matter_created: 'Matter created',
  brief_updated: 'Brief saved',
  account_connected: 'Mailbox connected',
  account_disconnected: 'Mailbox disconnected',
  collected: 'Mail collected',
  collection_failed: 'Collection failed',
  decision: 'Review decision',
  export_built: 'Handoff folder built',
  export_downloaded: 'Handoff folder downloaded',
  redactions_saved: 'Redactions saved',
  production_requested: 'Production requested',
  production_built: 'Production volume built',
  production_refused: 'Production refused',
  production_downloaded: 'Production downloaded',
};

export function actionLabel(action: string): string {
  return ACTIONS[action] ?? action.replace(/_/g, ' ');
}

/** A count with its noun: `1 message`, `2 messages`. */
export const plural = (n: number, noun: string) => {
  if (n === 1) return `${n} ${noun}`;
  if (/[^aeiou]y$/.test(noun)) return `${n} ${noun.slice(0, -1)}ies`;
  if (/(x|s|ch|sh)$/.test(noun)) return `${n} ${noun}es`;
  return `${n} ${noun}s`;
};
