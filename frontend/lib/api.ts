import { accessToken, supabase } from "@/lib/supabase";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type Check = {
  id: number;
  code: string;
  label: string;
  severity: "error" | "warning";
  passed: boolean;
  expected: string | null;
  actual: string | null;
  detail: string | null;
  transaction_seq: number | null;
  accepted: boolean;
  accepted_at: string | null;
  accept_note: string | null;
};

export type ReviewStatus = "auto_approved" | "approved" | "needs_review" | "uncategorized";

/** Field kategorisasi yang dibawa setiap transaksi (Fase 2). */
export type TxCategory = {
  normalized_description: string | null;
  category_id: number | null;
  category_label: string | null;
  classification_method: "rule" | "historical_exact" | "historical_similar" | "ai" | "manual" | null;
  confidence_score: number | null;
  review_status: ReviewStatus;
  classification_note: string | null;
  matched_rule_id: number | null;
};

export type Tx = TxCategory & {
  id: string;
  seq: number;
  date: string;
  description: string;
  cbg: string | null;
  amount: string;
  flag: "DB" | "CR";
  debit: string | null;
  credit: string | null;
  balance: string;
  printed_balance: string | null;
  balance_checked: boolean;
  balance_ok: boolean | null;
  source_page: number;
};

export type StatementSummary = {
  id: number;
  statement_key: string | null;
  bank: string | null;
  product: string | null;
  account_number: string | null;
  account_name: string | null;
  branch: string | null;
  currency: string | null;
  period_start: string | null;
  period_end: string | null;
  file_name: string;
  page_count: number | null;
  uploaded_at: string;
  status: string;
  error_message: string | null;
  opening_balance: string | null;
  closing_balance: string | null;
  computed_closing: string | null;
  difference: string | null;
  total_credit: string | null;
  total_debit: string | null;
  credit_count: number | null;
  debit_count: number | null;
  transaction_count: number;
  open_exceptions: number;
  last_exported_at: string | null;
  file_available: boolean;
  file_encrypted: boolean;
  file_deleted_at: string | null;
};

export type StatementDetail = StatementSummary & { transactions: Tx[]; checks: Check[] };

export type Dashboard = {
  statements_total: number;
  by_status: Record<string, number>;
  transactions_total: number;
  categorization: Partial<Record<ReviewStatus, number>>;
  total_debit: string;
  total_credit: string;
  by_category: { label: string; debit: string; credit: string; count: number }[];
  accounts: StatementSummary[];
  requires_review: StatementSummary[];
  google_connected: boolean;
  spreadsheet_url: string | null;
};

export type SheetPreview = { title: string; row_count: number; header_rows: number[]; rows: string[][] };
export type ExportPreview = {
  spreadsheet_url: string | null;
  included: string[];
  held: { statement_key: string; status: string }[];
  sheets: SheetPreview[];
};
export type ExportBatch = {
  id: string;
  status: string;
  spreadsheet_id: string;
  rows_written: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
  spreadsheet_url?: string | null;
};

export type Direction = "DB" | "CR" | "ANY";
export type Category = {
  id: number;
  name: string;
  label: string;
  parent_id: number | null;
  direction: Direction;
  active: boolean;
  usage: number;
};
export type MatchType = "contains" | "starts_with" | "exact" | "regex";
export type Rule = {
  id: number;
  pattern: string;
  match_type: MatchType;
  direction: Direction;
  category_id: number;
  category_label: string | null;
  priority: number;
  active: boolean;
  created_at: string;
};
export type RuleDraft = Pick<Rule, "pattern" | "match_type" | "direction" | "category_id">;
export type RuleTest = {
  count: number;
  approved_conflicts: number;
  samples: { id: string; description: string; flag: "DB" | "CR" }[];
};
export type ReviewTx = TxCategory & {
  id: string;
  statement_id: number;
  account_number: string;
  date: string;
  description: string;
  amount: string;
  flag: "DB" | "CR";
};
export type SetCategoryResult = {
  transaction: TxCategory & { id: string };
  corrected: boolean;
  rule_suggestion: RuleDraft | null;
};
export type AiStatus = { enabled: boolean; model: string; sends: string[] };

export type AuditItem = {
  id: number;
  created_at: string;
  actor: string | null;
  entity_type: string;
  entity_id: string;
  action: string;
  old: unknown;
  new: unknown;
};
export type AuditPage = { entity_types: string[]; items: AuditItem[] };

export type HealthCheck = { key: string; label: string; ok: boolean; detail: string; level: "error" | "warning" };
export type ErrorEventRow = {
  id: number;
  created_at: string;
  source: string;
  request_id: string | null;
  method: string | null;
  path: string | null;
  error_type: string;
  message: string;
  entity: string | null;
};
export type Monitoring = {
  checks: HealthCheck[];
  counts: { errors_24h: number; errors_30d: number; failed_statements: number; failed_exports_30d: number; running_exports: number };
  failed_statements: StatementSummary[];
  errors: ErrorEventRow[];
};
export type RetentionPlan = {
  retention_days: number | null;
  dry_run: boolean;
  statements: { id: number; statement_key: string | null; file_name: string; last_exported_at: string }[];
};

export type MappingColumn = { field: string; header: string };
export type MappingSheet = { key: string; enabled: boolean; title: string; columns?: MappingColumn[]; account_number?: string };
export type MappingConfig = { sheets: MappingSheet[] };
export type MappingCatalog = {
  sheet_types: { key: string; label: string; source: "account" | "ledger" | "transactions" | "statements"; description: string }[];
  fields: Record<"transactions" | "statements", { key: string; label: string; kind: string }[]>;
};
export type MappingResponse = { config: MappingConfig; default: MappingConfig; catalog: MappingCatalog };

export type WorksheetState = "new" | "append" | "overwrite" | "conflict" | "stale" | "untouched";
export type TargetInfo = {
  spreadsheet_id: string | null;
  spreadsheet_url: string | null;
  source: "created" | "selected" | null;
  title: string | null;
  accessible: boolean | null;
  error?: string;
  worksheets: { title: string; state: WorksheetState }[];
  conflicts: string[];
};
export type PickerConfig = { enabled: boolean; api_key?: string; app_id?: string; access_token?: string };

export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: unknown) {
    super(message);
  }
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers);
  const token = await accessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init, headers });
  } catch {
    throw new ApiError(0, `Backend tidak dapat dihubungi di ${API_URL}. Pastikan server API berjalan.`);
  }
  if (!res.ok) {
    let detail: unknown = undefined;
    let message = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      detail = body.detail;
      if (typeof body.detail === "string") message = body.detail;
      else if (body.detail?.message) message = body.detail.message;
    } catch {
      /* respons bukan JSON */
    }
    if (res.status === 401 && supabase) await supabase.auth.signOut(); // sesi habis: kembali ke login
    throw new ApiError(res.status, message, detail);
  }
  return res;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json() as Promise<T>;
}

/** Unduh file (mis. PDF asli) dengan header login, lalu simpan lewat browser. */
export async function download(path: string, fallbackName: string): Promise<void> {
  const res = await request(path);
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export const postJson = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const sendJson = <T,>(method: string, path: string, body?: unknown) =>
  api<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const patchJson = <T,>(path: string, body: unknown) => sendJson<T>("PATCH", path, body);
export const del = <T,>(path: string) => sendJson<T>("DELETE", path);
export const putJson = <T,>(path: string, body: unknown) => sendJson<T>("PUT", path, body);
