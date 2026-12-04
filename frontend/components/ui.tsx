import { METHOD_LABEL, REVIEW_LABEL, STATUS_LABEL, money } from "@/lib/format";
import type { TxCategory } from "@/lib/api";

export function StatusPill({ status }: { status: string }) {
  return <span className={`pill ${status}`}>{STATUS_LABEL[status] ?? status}</span>;
}

export function Flag({ flag }: { flag: string }) {
  return <span className={`flag ${flag}`}>{flag}</span>;
}

export function Money({ value, flag }: { value: string | null | undefined; flag?: string }) {
  return <span className={flag ? `mut-${flag}` : undefined}>{money(value)}</span>;
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? <div className="alert err">{error}</div> : null;
}

export function ReviewPill({ status }: { status: string }) {
  return <span className={`pill rv-${status}`}>{REVIEW_LABEL[status] ?? status}</span>;
}

/** Kategori + metode + skor. Saran yang belum disetujui ditandai miring. */
export function CategoryCell({ t }: { t: TxCategory }) {
  const final = t.review_status === "approved" || t.review_status === "auto_approved";
  return (
    <span title={t.classification_note ?? undefined}>
      {t.category_label ? (
        final ? t.category_label : <i className="muted">Saran: {t.category_label}</i>
      ) : (
        <span className="muted">Uncategorized</span>
      )}
      {t.classification_method && (
        <small className="muted method">
          {" "}· {METHOD_LABEL[t.classification_method] ?? t.classification_method}
          {t.confidence_score != null && ` ${Math.round(t.confidence_score * 100)}%`}
        </small>
      )}
    </span>
  );
}
