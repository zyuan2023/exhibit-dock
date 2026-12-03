/**
 * The brief's free-text fields, parsed line by line. Each line splits on its FIRST
 * separator only, so a Gmail operator in a term (`from:bob`, `subject:"a:b"`) or a
 * short name with `=` in it survives intact. A line that cannot be read is returned
 * in `skipped`, for the screen to show in place, never dropped silently.
 */
import type { Issue } from './api';

export interface Parsed<T> {
  value: T;
  skipped: string[];
}

export const list = (value: string) =>
  value
    .split(/[,\n]/)
    .map((v) => v.trim())
    .filter(Boolean);

function lines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

/** Splits at the first `separator`; null when the line has none. */
function splitFirst(line: string, separator: string): [string, string] | null {
  const at = line.indexOf(separator);
  return at < 0 ? null : [line.slice(0, at).trim(), line.slice(at + separator.length).trim()];
}

/** `Issue name: term, term`, one per line. A line with no `:` is a one-word issue (its name is its term). */
export function parseIssues(text: string): Parsed<Issue[]> {
  const value: Issue[] = [];
  const skipped: string[] = [];
  for (const line of lines(text)) {
    const parts = splitFirst(line, ':');
    const [name, terms] = parts ?? [line, ''];
    if (!name) {
      skipped.push(line);
      continue;
    }
    value.push({ name, terms: list(terms || name) });
  }
  return { value, skipped };
}

/** `address = ShortName`, one per line. A line without `=`, or with either side empty, is skipped. */
export function parseAliases(text: string): Parsed<Record<string, string>> {
  const value: Record<string, string> = {};
  const skipped: string[] = [];
  for (const line of lines(text)) {
    const parts = splitFirst(line, '=');
    if (!parts || !parts[0] || !parts[1]) {
      skipped.push(line);
      continue;
    }
    value[parts[0]] = parts[1];
  }
  return { value, skipped };
}

export function issuesToText(issues: Issue[]): string {
  return issues.map((issue) => `${issue.name}: ${issue.terms.join(', ')}`).join('\n');
}

export function aliasesToText(aliases: Record<string, string>): string {
  return Object.entries(aliases)
    .map(([address, label]) => `${address} = ${label}`)
    .join('\n');
}

/** The in-place message for skipped lines, or '' when every line was read. */
export function skippedMessage(skipped: string[], format: string): string {
  if (!skipped.length) return '';
  const shown = skipped.map((line) => `"${line}"`).join(', ');
  return `${skipped.length === 1 ? 'This line is' : 'These lines are'} not used (write ${format}): ${shown}`;
}
