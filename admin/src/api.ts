// Клиент REST API. Токен администратора хранится в sessionStorage вкладки.

const TOKEN_KEY = "kb-admin-token";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export function getToken(): string {
  try {
    return sessionStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string | null): void {
  try {
    if (token === null) sessionStorage.removeItem(TOKEN_KEY);
    else sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* приватный режим — работаем без сохранения */
  }
}

function errorText(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : String(d)))
        .join("; ");
    }
  }
  return `Сервер ответил с ошибкой ${status}`;
}

export async function api<T>(
  path: string,
  opts: { method?: string; json?: unknown; form?: FormData; token?: string } = {},
): Promise<T> {
  const headers: Record<string, string> = { "X-Admin-Token": opts.token ?? getToken() };
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) {
    body = opts.form;
  }
  let res: Response;
  try {
    res = await fetch(path, { method: opts.method ?? (body ? "POST" : "GET"), headers, body });
  } catch {
    throw new ApiError(0, "Нет связи с сервером. Проверьте, что контейнер api запущен.");
  }
  if (res.status === 204) return undefined as T;
  const data: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && path !== "/auth/check") {
      setToken(null);
      location.hash = "#/login";
    }
    throw new ApiError(res.status, errorText(data, res.status));
  }
  return data as T;
}

// --- типы ответов -----------------------------------------------------------

export interface RunStats {
  fetched?: number;
  pages?: number;
  files?: number;
  new?: number;
  updated?: number;
  unchanged?: number;
  not_modified?: number;
  skipped?: number;
  errors?: number;
  fetch_errors?: number;
  ocr?: number;
  needs_ocr?: number;
  empty?: number;
  removed?: number;
}

export type RunStatus = "running" | "ok" | "failed" | "cancelled";

export interface Run {
  id: number;
  source_id: number;
  source_name?: string;
  started_at: string;
  finished_at: string | null;
  status: RunStatus;
  stats: RunStats;
  error: string | null;
  duration_s?: number;
  error_count?: number;
  cancel_requested?: boolean;
}

export interface CrawlError {
  url: string;
  stage: "fetch" | "parse" | "index";
  message: string;
  at: string;
}

export interface WebsiteConfig {
  start_urls: string[];
  stay_in_section: boolean;
  allowed_domains?: string[] | null;
  include_patterns: string[];
  exclude_patterns: string[];
  max_pages: number;
  max_files: number;
  max_depth: number;
  use_sitemap: boolean;
}

export interface Preview {
  pages: string[];
  files: { url: string; title: string | null }[];
  files_total: number;
  errors: { url: string; stage: string; message: string }[];
  limited: boolean;
}

export interface Source {
  id: number;
  name: string;
  kind: "website" | "upload";
  config: Partial<WebsiteConfig>;
  enabled: boolean;
  documents: number;
  last_run: Run | null;
}

export interface Stats {
  documents: number;
  chunks: number;
  revoked: number;
  superseded: number;
  needs_ocr: number;
  ocr_used: number;
  excluded: number;
  removed: number;
  no_number: number;
  relations: number;
  recent_errors: number;
  by_type: Record<string, number>;
  last_run: Run | null;
  queries_7d: { total: number; answered: number; liked: number; disliked: number; avg_latency_ms: number };
}

export type DocStatus = "active" | "revoked" | "superseded";

export interface DocRow {
  id: number;
  source_id: number;
  url: string;
  title: string | null;
  mime: string | null;
  doc_type: string | null;
  doc_number: string | null;
  doc_date: string | null;
  period: number | null;
  status: DocStatus;
  superseded_by: number | null;
  needs_ocr: boolean;
  ocr_used: boolean;
  excluded: boolean;
  updated_at: string;
  removed_at: string | null;
  chunks: number;
}

export interface Relation {
  relation: "revokes" | "amends";
  target_number: string;
  target_date: string | null;
  target_document_id: number | null;
  target_title: string | null;
}

export interface DocDetail extends DocRow {
  text: string | null;
  ocr_error: string | null;
  text_quality: number | null;
  source_name: string | null;
  superseded_by_title: string | null;
  fetched_at: string;
  relations: Relation[];
  referenced_by: { id: number; title: string | null; doc_number: string | null; doc_date: string | null; relation: string }[];
  older_versions: { id: number; title: string | null; period: number | null; doc_date: string | null }[];
}

export interface QueryAnalysis {
  query: string;
  doc_types: string[];
  only_current: boolean;
  date_from: string | null;
  source: "rules" | "llm" | "none";
}

export interface SearchResult {
  document_id: number;
  title: string | null;
  url: string;
  doc_type: string | null;
  doc_number: string | null;
  doc_date: string | null;
  status: DocStatus;
  superseded_by: number | null;
  score: number;
  chunks: string[];
}

export interface Claim {
  text: string;
  source: number;
  quote: string;
}

export interface SourceRef {
  n: number;
  document_id: number;
  title: string | null;
  url: string;
  doc_number: string | null;
  doc_date: string | null;
}

export interface AskResponse {
  answer: string;
  sources: SourceRef[];
  claims: Claim[];
  verification: { total: number; verified: number; rejected: string[] };
  query_analysis: QueryAnalysis;
  context: { documents: number; chars: number };
  latency_ms: number;
  query_id: number | null;
  error?: string;
}

export interface QueryRow {
  id: number;
  created_at: string;
  channel: string;
  question: string;
  rewritten: string | null;
  answer: string | null;
  claims: Claim[] | null;
  sources: { n: number; document_id: number; title: string | null }[] | null;
  verified: number;
  total: number;
  latency_ms: number | null;
  feedback: 1 | -1 | null;
  error: string | null;
}

export interface Golden {
  id: number;
  question: string;
  only_current: boolean;
  created_at: string;
  documents: { id: number; title: string | null }[];
}

export interface ModeMetrics {
  hit: number;
  recall: number;
  mrr: number;
  ms: number;
}

export interface EvalResult {
  id?: number;
  created_at?: string;
  k: number;
  questions: number;
  modes: Record<string, ModeMetrics>;
  details: { id: number; question: string; ranks: Record<string, number | null> }[];
}

export interface EvalRunSummary {
  id: number;
  created_at: string;
  k: number;
  questions: number;
  modes: Record<string, ModeMetrics>;
}
