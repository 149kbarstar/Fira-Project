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

export type Tx = {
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
};

export type StatementDetail = StatementSummary & { transactions: Tx[]; checks: Check[] };

export type Dashboard = {
  statements_total: number;
  by_status: Record<string, number>;
  transactions_total: number;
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

export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: unknown) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init });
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
    throw new ApiError(res.status, message, detail);
  }
  return res.json() as Promise<T>;
}

export const postJson = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
