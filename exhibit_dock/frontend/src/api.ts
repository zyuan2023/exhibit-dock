/** The backend API. Every write carries the tool's header (the server refuses writes without it). */

export type Decision = 'unreviewed' | 'produce' | 'privileged' | 'redact' | 'not_relevant' | 'unsure';

export interface Issue {
  name: string;
  terms: string[];
}

export interface Brief {
  time_zone: string;
  date_from: string;
  date_to: string;
  people: string[];
  domains: string[];
  keywords: string[];
  issues: Issue[];
  privileged_domains: string[];
  privileged_words: string[];
  sensitive_words: string[];
  extra_query: string;
  aliases: Record<string, string>;
}

export interface Matter {
  id: string;
  name: string;
  brief: Brief;
  created_ms: number;
  queries?: string[];
}

export interface AppConfig {
  google_ready: boolean;
  shared: boolean;
  redirect_uri: string;
  demo_custodians: string[];
  decisions: Decision[];
  /** Reasons a reviewer can give a redaction box. */
  redaction_reasons?: string[];
  /** Generated test mailboxes of invented people, and their sizes. */
  synthetic_custodians?: string[];
  synthetic_sizes?: string[];
  /** Reasons a search may apply in bulk (never "Non-responsive"). */
  bulk_redaction_reasons?: string[];
  /** What smart search can find; numeric ones may keep their last four digits. */
  search_detectors?: SearchDetector[];
}

export interface SearchDetector {
  kind: string;
  label: string;
  numeric: boolean;
}

export interface Account {
  id: string;
  custodian: string;
  address: string;
  kind: 'gmail' | 'demo' | 'synthetic';
  connected: boolean;
  connected_ms: number;
}

export interface Run {
  id: string;
  custodian: string;
  address: string;
  query: string;
  started_ms: number;
  finished_ms: number | null;
  found: number;
  added: number;
  error: string;
  /** Messages this run could not fetch or read; the next collect tries them again. */
  failed?: number;
  failures?: { gmail_id: string; error: string }[];
}

export interface CollectResult {
  added: number;
  failed?: number;
  queries: { query: string; found: number; added: number; failed?: number }[];
}

export interface DocSummary {
  id: string;
  file_name: string;
  subject: string;
  sender: string;
  first_at: string;
  first_ms: number;
  last_ms: number;
  messages: number;
  attachments: number;
  custodians: string[];
  decision: Decision;
  /** Messages that arrived after the decision was made (the decision is reopened). */
  new_since_decision?: number;
  /** How many redaction boxes are drawn on this document. */
  redactions?: number;
  title: string;
  note: string;
  hint_kinds: string[];
  issues: string[];
  date_drift: boolean;
  type: string;
}

export interface Hint {
  kind: 'relevant' | 'privileged' | 'sensitive' | 'issue';
  label: string;
  quote: string;
  message_index: number;
}

export interface MessageView {
  from: string;
  to: string;
  cc: string;
  bcc: string;
  subject: string;
  date_header: string;
  received: string;
  message_id: string;
  custodians: string[];
  body: string;
  was_html: boolean;
  date_drift: boolean;
  sha256: string;
  attachments: { filename: string; type: string; size: number; sha256: string }[];
}

export interface DocDetail extends DocSummary {
  items: MessageView[];
  hints: Hint[];
}

export interface CheckResult {
  name: string;
  passed: boolean;
  detail: string;
}

export interface ExportFile {
  name: string;
  folder: string;
  date: string;
  type: string;
  flag: string;
  pages: number;
}

export interface ExportRow {
  id: string;
  built_ms: number;
  folder: string;
  summary: {
    folder: string;
    privileged_folder?: string;
    documents: number;
    privileged: number;
    redaction: number;
    files: ExportFile[];
    checks: CheckResult[];
  };
}

export interface AuditRow {
  seq: number;
  at_ms: number;
  action: string;
  detail: Record<string, unknown>;
}

/** One part of a document family: the email thread (index 0) or an attachment. Page sizes are PDF points. */
export interface DocPart {
  index: number;
  kind: 'email' | 'attachment';
  filename: string;
  pages: { width: number; height: number }[];
}

/** A redaction box in PDF points, origin at the bottom-left of the page. */
export interface RedactionBox {
  part: number;
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  reason: string;
}

export interface SearchHit {
  part: number;
  page: number;
  kind: string;
  label: string;
  text: string;
  before: string;
  after: string;
}

export interface SearchDoc extends DocSummary {
  parts: { index: number; filename: string; kind: 'email' | 'attachment' }[];
  hits: SearchHit[];
}

export interface SearchRequest {
  query: string;
  detectors: string[];
  decisions?: Decision[];
}

export interface ProposedBox extends RedactionBox {
  kind: string;
  text: string;
}

export interface ProposedDoc {
  id: string;
  file_name: string;
  decision: Decision;
  boxes: ProposedBox[];
}

export interface AISettings {
  configured: boolean;
  available: boolean;
  provider?: string;
  model?: string;
  base_url?: string;
  /** The saved key's last characters; the key itself never comes back. */
  key_hint?: string;
  /** The model runs on this computer. */
  local?: boolean;
  /** Where the documents go: on this computer, on the network, or over the internet. */
  place?: AIPlace;
  place_label?: string;
  /** What a check of a self-hosted server found (not answering, also on the network, a hosted model). */
  notes: string[];
  providers: Record<string, string>;
  default_models: Record<string, string>;
  place_labels: Record<AIPlace, string>;
  /** The warning to accept for each level ("1" questions, "2" documents), by place. */
  warnings: Record<string, Record<AIPlace, string>>;
}

export type AIPlace = 'this_computer' | 'local_network' | 'internet';
export const AI_PLACES: AIPlace[] = ['this_computer', 'local_network', 'internet'];

export interface AIConsent {
  level: 0 | 1 | 2;
  acknowledged_ms: number;
  /** Where the AI ran when the person agreed ('' before any consent). */
  place: AIPlace | '';
}

export interface AIPlan {
  query: string;
  detectors: string[];
  explanation: string;
  dropped: string[];
}

export interface AIReview {
  id: string;
  assessment: 'relevant' | 'not_relevant' | 'unsure';
  reason: string;
  quotes: string[];
  redaction_phrases: string[];
  unverified: number;
  truncated: boolean;
}

export interface ProductionSettings {
  prefix: string;
  start: number;
  padding: number;
  volume: string;
  designation: string;
}

export interface ProductionRow {
  id: string;
  volume: string;
  prefix: string;
  begin_bates: string;
  end_bates: string;
  built_ms: number;
  summary: {
    documents: number;
    parts?: number;
    pages: number;
    redacted_pages: number;
    natives: number;
    families: number;
    designation?: string;
    checks: CheckResult[];
    manifest_sha256: string;
  };
}

export interface AuditVerify {
  ok: boolean;
  entries: number;
  first_bad_seq: number | null;
}

export class ApiError extends Error {}

/** The caller is not signed in (shared mode): the app shows the sign-in screen. */
export class SignInNeeded extends ApiError {}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (method !== 'GET') headers['X-Exhibit-Dock'] = '1';
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (response.status === 401) {
    window.dispatchEvent(new Event('exhibit-dock:signin'));
    throw new SignInNeeded('Sign in to continue.');
  }
  if (!response.ok) {
    let detail = `The request failed (${response.status}).`;
    try {
      const parsed = await response.json();
      if (typeof parsed.detail === 'string') detail = parsed.detail;
    } catch {
      /* keep the generic message */
    }
    throw new ApiError(detail);
  }
  return (await response.json()) as T;
}

/** Where Google's sign-in lives. The app navigates to a server-given address only when it is exactly this origin. */
export const GOOGLE_SIGN_IN_ORIGIN = 'https://accounts.google.com';

export function isGoogleSignInUrl(url: string): boolean {
  try {
    return new URL(url).origin === GOOGLE_SIGN_IN_ORIGIN;
  } catch {
    return false;
  }
}

const m = (id: string) => `/api/matters/${encodeURIComponent(id)}`;

export const api = {
  config: () => call<AppConfig>('GET', '/api/config'),
  whoami: () => call<{ email: string; shared: boolean }>('GET', '/api/whoami'),
  logout: () => call<{ next: string }>('POST', '/api/auth/logout'),
  matters: () => call<Matter[]>('GET', '/api/matters'),
  createMatter: (name: string, brief: Partial<Brief>) => call<Matter>('POST', '/api/matters', { name, brief }),
  matter: (id: string) => call<Matter>('GET', m(id)),
  saveMatter: (id: string, name: string, brief: Brief) => call<Matter>('PUT', m(id), { name, brief }),
  accounts: (id: string) => call<Account[]>('GET', `${m(id)}/accounts`),
  addDemo: (id: string, mailbox: string, custodian: string) =>
    call<Account>('POST', `${m(id)}/accounts/demo`, { mailbox, custodian }),
  startGoogle: (id: string, custodian: string) => call<{ url: string }>('POST', `${m(id)}/accounts/google`, { custodian }),
  disconnect: (id: string, accountId: string) => call<{ ok: boolean; revoked?: boolean }>('DELETE', `${m(id)}/accounts/${accountId}`),
  collect: (id: string, accountId: string) => call<CollectResult>('POST', `${m(id)}/accounts/${accountId}/collect`),
  runs: (id: string) => call<Run[]>('GET', `${m(id)}/runs`),
  documents: (id: string) => call<DocSummary[]>('GET', `${m(id)}/documents`),
  document: (id: string, docId: string) => call<DocDetail>('GET', `${m(id)}/documents/${docId}`),
  decide: (id: string, docId: string, decision: Decision, title: string, note: string) =>
    call<DocDetail>('PUT', `${m(id)}/documents/${docId}/decision`, { decision, title, note }),
  previewUrl: (id: string, docId: string) => `${m(id)}/documents/${docId}/preview.pdf`,
  exports: (id: string) => call<ExportRow[]>('GET', `${m(id)}/exports`),
  buildExport: (id: string) => call<ExportRow>('POST', `${m(id)}/exports`),
  downloadUrl: (id: string, exportId: string) => `${m(id)}/exports/${exportId}/download`,
  privilegedUrl: (id: string, exportId: string) => `${m(id)}/exports/${exportId}/download?part=privileged`,
  activity: (id: string) => call<AuditRow[]>('GET', `${m(id)}/activity`),
  verifyAudit: (id: string) => call<AuditVerify>('GET', `${m(id)}/audit/verify`),
  addSynthetic: (id: string, custodian: string, seed: number, size: string) =>
    call<Account>('POST', `${m(id)}/accounts/synthetic`, { custodian, seed, size }),
  parts: (id: string, docId: string) => call<DocPart[]>('GET', `${m(id)}/documents/${docId}/parts`),
  pageImageUrl: (id: string, docId: string, part: number, page: number) => `${m(id)}/documents/${docId}/parts/${part}/pages/${page}.png`,
  redactions: (id: string, docId: string) => call<{ boxes: RedactionBox[] }>('GET', `${m(id)}/documents/${docId}/redactions`),
  saveRedactions: (id: string, docId: string, boxes: RedactionBox[]) =>
    call<{ boxes: RedactionBox[] }>('PUT', `${m(id)}/documents/${docId}/redactions`, { boxes }),
  nextProduction: (id: string) => call<ProductionSettings>('GET', `${m(id)}/productions/next`),
  productions: (id: string) => call<ProductionRow[]>('GET', `${m(id)}/productions`),
  buildProduction: (id: string, settings: ProductionSettings) => call<ProductionRow>('POST', `${m(id)}/productions`, settings),
  productionDownloadUrl: (id: string, productionId: string) => `${m(id)}/productions/${productionId}/download`,
  aiSettings: () => call<AISettings>('GET', '/api/ai/settings'),
  saveAiSettings: (settings: { provider: string; model: string; base_url: string; api_key: string }) =>
    call<AISettings>('PUT', '/api/ai/settings', settings),
  clearAiSettings: () => call<AISettings>('DELETE', '/api/ai/settings'),
  aiConsent: (id: string) => call<AIConsent>('GET', `${m(id)}/ai/consent`),
  setAiConsent: (id: string, level: number, acknowledged: boolean) => call<AIConsent>('PUT', `${m(id)}/ai/consent`, { level, acknowledged }),
  aiPlanSearch: (id: string, question: string) => call<AIPlan>('POST', `${m(id)}/ai/plan-search`, { question }),
  aiReview: (id: string, question: string, documents: string[]) =>
    call<{ documents: AIReview[] }>('POST', `${m(id)}/ai/review`, { question, documents }),
  search: (id: string, request: SearchRequest) => call<{ searched: number; documents: SearchDoc[] }>('POST', `${m(id)}/search`, request),
  proposeRedactions: (id: string, request: SearchRequest & { reason: string; keep_last_digits: boolean }) =>
    call<{ reason: string; boxes: number; documents: ProposedDoc[] }>('POST', `${m(id)}/redactions/propose`, request),
  applyRedactions: (id: string, request: SearchRequest & { reason: string; documents: { id: string; boxes: RedactionBox[] }[] }) =>
    call<{ documents: number; boxes: number }>('POST', `${m(id)}/redactions/apply`, request),
};
