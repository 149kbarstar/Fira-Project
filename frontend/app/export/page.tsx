"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import SpreadsheetTarget from "@/components/SpreadsheetTarget";
import { ErrorBox, StatusPill } from "@/components/ui";
import { ApiError, api, postJson, type ExportBatch, type ExportPreview } from "@/lib/api";
import { dateTime, money } from "@/lib/format";

const NUMERIC = /^-?\d+\.\d{2}$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function cell(v: string) {
  if (NUMERIC.test(v)) return <span>{money(v)}</span>;
  if (ISO_DATE.test(v)) return v.split("-").reverse().join("/");
  if (v === "DB" || v === "CR") return <span className={`flag ${v}`}>{v}</span>;
  return v;
}

export default function ExportPage() {
  const [preview, setPreview] = useState<ExportPreview | null>(null);
  const [batches, setBatches] = useState<ExportBatch[]>([]);
  const [tab, setTab] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<ExportBatch | null>(null);
  const [version, setVersion] = useState(0);

  const load = useCallback(() => {
    api<ExportPreview>("/api/export/preview").then(setPreview).catch((e) => setError(e.message));
    api<ExportBatch[]>("/api/export/batches").then(setBatches).catch(() => {});
  }, []);
  useEffect(load, [load]);

  async function run(force: boolean, confirm_overwrite = false) {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      setDone(await postJson<ExportBatch>("/api/export", { force, confirm_overwrite }));
      load();
      setVersion((v) => v + 1);
    } catch (e) {
      const d = e instanceof ApiError ? (e.detail as { code?: string; conflicts?: string[] } | undefined) : undefined;
      if (d?.code === "overwrite_conflict") {
        setBusy(false);
        if (confirm(`Spreadsheet tujuan sudah punya worksheet milik Anda: ${d.conflicts?.join(", ")}.\n\n`
          + "Isinya akan DIGANTI dengan data Fira. Worksheet lain tidak disentuh. Lanjutkan?")) {
          return run(force, true);
        }
        setError("Ekspor dibatalkan. Ganti nama worksheet di Pemetaan Sheet jika ingin mempertahankan worksheet tersebut.");
      } else setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const sheet = preview?.sheets[tab];
  return (
    <>
      <h1>Export Google Sheets</h1>
      <p className="sub">
        Ekspor menulis ulang worksheet milik Fira dari database; ekspor ulang tidak pernah menggandakan baris.
        Hanya statement berstatus Reconciled yang diekspor. Worksheet, nama, dan kolomnya diatur di{" "}
        <Link href="/export/mapping">Pemetaan Sheet</Link>.
      </p>
      <ErrorBox error={error} />
      {error?.includes("belum dihubungkan") && <p><Link href="/settings">Hubungkan akun Google →</Link></p>}
      {done && (
        <div className="alert okay">
          Ekspor berhasil · batch {done.id.slice(0, 8)} · {done.rows_written} baris.{" "}
          {done.spreadsheet_url && <a href={done.spreadsheet_url} target="_blank" rel="noreferrer">Buka spreadsheet ↗</a>}
        </div>
      )}

      <SpreadsheetTarget version={version} onChange={() => { load(); setVersion((v) => v + 1); }} />

      {preview && (
        <>
          <div className="row" style={{ alignItems: "center", marginTop: 16 }}>
            <button className="btn" disabled={busy || preview.included.length === 0} onClick={() => run(false)}>
              {busy ? "Mengekspor…" : "Export ke Google Sheets"}
            </button>
            <button className="btn ghost" disabled={busy || preview.included.length === 0} onClick={() => run(true)}
              title="Tulis ulang walaupun isi tidak berubah (mis. setelah worksheet diedit manual)">
              Tulis ulang paksa
            </button>
            {preview.spreadsheet_url && <a href={preview.spreadsheet_url} target="_blank" rel="noreferrer">Spreadsheet saat ini ↗</a>}
          </div>

          {preview.held.length > 0 && (
            <div className="alert warn">
              Tidak ikut diekspor (belum Reconciled):{" "}
              {preview.held.map((h) => (
                <span key={h.statement_key ?? Math.random()}>{h.statement_key ?? "(gagal diproses)"} <StatusPill status={h.status} /> </span>
              ))}
            </div>
          )}

          {preview.sheets.length === 0 ? (
            <div className="alert info">Belum ada statement yang siap diekspor.</div>
          ) : (
            <>
              <h2>Preview</h2>
              <div className="tabs">
                {preview.sheets.map((s, i) => (
                  <button key={s.title} className={i === tab ? "on" : ""} onClick={() => setTab(i)}>
                    {s.title} <span className="muted">({s.row_count})</span>
                  </button>
                ))}
              </div>
              {sheet && (
                <div className="scroll">
                  <table className="t">
                    <tbody>
                      {sheet.rows.map((row, r) => (
                        <tr key={r} style={sheet.header_rows.includes(r) ? { background: "var(--head)", color: "#fff", fontWeight: 600 } : undefined}>
                          <td className="muted" style={{ width: 34 }}>{r + 1}</td>
                          {row.map((v, c) => <td key={c} className={NUMERIC.test(v) ? "num" : undefined}>{cell(v)}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {sheet && sheet.row_count > sheet.rows.length && (
                <p className="muted">Menampilkan {sheet.rows.length} dari {sheet.row_count} baris.</p>
              )}
            </>
          )}
        </>
      )}

      {batches.length > 0 && (
        <>
          <h2>Riwayat ekspor</h2>
          <table className="t">
            <thead><tr><th>Batch</th><th>Waktu</th><th>Status</th><th className="num">Baris</th><th>Keterangan</th></tr></thead>
            <tbody>
              {batches.map((b) => (
                <tr key={b.id}>
                  <td><code>{b.id.slice(0, 8)}</code></td>
                  <td>{dateTime(b.started_at)}</td>
                  <td className={b.status === "succeeded" ? "ok" : b.status === "failed" ? "bad" : ""}>{b.status}</td>
                  <td className="num">{b.rows_written}</td>
                  <td className="muted">{b.error}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}
