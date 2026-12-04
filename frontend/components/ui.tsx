import { STATUS_LABEL, money } from "@/lib/format";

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
