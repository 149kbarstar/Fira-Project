// Nominal datang dari API sebagai string desimal ("1234567.89").
// Diformat dengan manipulasi string, tanpa konversi ke float.

export function money(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "";
  const negative = value.startsWith("-");
  const [intPart, frac = "00"] = value.replace("-", "").split(".");
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${negative ? "−" : ""}${grouped}.${frac.padEnd(2, "0").slice(0, 2)}`;
}

export function dateId(value: string | null | undefined): string {
  if (!value) return "";
  const [y, m, d] = value.slice(0, 10).split("-");
  return `${d}/${m}/${y}`;
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return "";
  return new Date(value).toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" });
}

const MONTHS = [
  "JANUARI", "FEBRUARI", "MARET", "APRIL", "MEI", "JUNI",
  "JULI", "AGUSTUS", "SEPTEMBER", "OKTOBER", "NOVEMBER", "DESEMBER",
];

export function period(start: string | null | undefined): string {
  if (!start) return "—";
  const [y, m] = start.split("-");
  return `${MONTHS[Number(m) - 1]} ${y}`;
}

export const STATUS_LABEL: Record<string, string> = {
  uploaded: "Uploaded",
  processing: "Processing",
  extraction_completed: "Extraction Completed",
  requires_review: "Requires Review",
  reconciled: "Reconciled",
  exported: "Exported",
  failed: "Failed",
};

export const REVIEW_LABEL: Record<string, string> = {
  auto_approved: "Otomatis",
  approved: "Disetujui",
  needs_review: "Perlu Review",
  uncategorized: "Uncategorized",
};

export const METHOD_LABEL: Record<string, string> = {
  rule: "Rule",
  historical_exact: "Histori (persis)",
  historical_similar: "Histori (mirip)",
  ai: "Saran AI",
  manual: "Manual",
};

export const MATCH_LABEL: Record<string, string> = {
  contains: "mengandung",
  starts_with: "diawali",
  exact: "sama persis",
  regex: "regex",
};
