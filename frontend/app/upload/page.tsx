"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { ErrorBox, Money, StatusPill } from "@/components/ui";
import { API_URL, ApiError, type StatementDetail } from "@/lib/api";
import { period } from "@/lib/format";

type Conflict = { message: string; existing_id?: number };

async function upload(file: File, replace: boolean): Promise<StatementDetail> {
  const form = new FormData();
  form.append("file", file);
  form.append("replace", String(replace));
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/statements`, { method: "POST", body: form });
  } catch {
    throw new ApiError(0, `Backend tidak dapat dihubungi di ${API_URL}.`);
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body.detail;
    throw new ApiError(res.status, typeof d === "string" ? d : d?.message ?? res.statusText, d);
  }
  return body as StatementDetail;
}

export default function UploadPage() {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<StatementDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<Conflict | null>(null);

  async function send(f: File, replace = false) {
    setFile(f);
    setBusy(true);
    setError(null);
    setConflict(null);
    setResult(null);
    try {
      setResult(await upload(f, replace));
    } catch (e) {
      const err = e as ApiError;
      if (err.status === 409) setConflict({ ...(err.detail as Conflict), message: err.message });
      else setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const isPeriodConflict = conflict?.message.includes("opsi 'ganti'");

  return (
    <>
      <h1>Upload E-Statement</h1>
      <p className="sub">Format yang didukung: E-Statement BCA (Laporan Mutasi Rekening) dalam bentuk PDF digital.</p>

      <div
        className={`drop${over ? " over" : ""}`}
        onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const f = e.dataTransfer.files[0];
          if (f) send(f);
        }}
      >
        {busy ? `Memproses ${file?.name}…` : "⬆ Tarik PDF E-Statement ke sini, atau klik untuk memilih file"}
        <input
          ref={input} type="file" accept="application/pdf,.pdf" hidden
          onChange={(e) => { const f = e.target.files?.[0]; if (f) send(f); e.target.value = ""; }}
        />
      </div>

      <ErrorBox error={error} />

      {conflict && (
        <div className="alert warn">
          {conflict.message}{" "}
          {conflict.existing_id && <Link href={`/statements/${conflict.existing_id}`}>Lihat statement yang ada</Link>}
          {isPeriodConflict && file && (
            <p style={{ marginBottom: 0 }}>
              <button className="btn danger" onClick={() => send(file, true)} disabled={busy}>
                Ganti statement lama dengan file ini
              </button>
            </p>
          )}
        </div>
      )}

      {result && result.status === "failed" && (
        <div className="alert err">
          <b>Gagal diproses:</b> {result.error_message}
        </div>
      )}

      {result && result.status !== "failed" && (
        <div className="panel" style={{ marginTop: 16 }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div>
              <b>{result.file_name}</b> · {result.page_count} halaman · {result.product} · Rek {result.account_number} ·{" "}
              {period(result.period_start)}
            </div>
            <StatusPill status={result.status} />
          </div>
          <div className="cards">
            <div className="card"><div className="k">Saldo Awal</div><div className="v"><Money value={result.opening_balance} /></div></div>
            <div className="card"><div className="k">Mutasi CR ({result.credit_count})</div><div className="v"><Money value={result.total_credit} flag="CR" /></div></div>
            <div className="card"><div className="k">Mutasi DB ({result.debit_count})</div><div className="v"><Money value={result.total_debit} flag="DB" /></div></div>
            <div className="card"><div className="k">Saldo Akhir</div><div className="v"><Money value={result.closing_balance} /></div></div>
          </div>
          <p>
            {result.transaction_count} transaksi terbaca · selisih saldo akhir <b><Money value={result.difference} /></b> ·{" "}
            {result.open_exceptions === 0 ? <span className="ok">semua pemeriksaan lulus</span>
              : <span className="bad">{result.open_exceptions} exception perlu ditinjau</span>}
          </p>
          <Link className="btn" href={`/statements/${result.id}`}>Lihat detail &amp; transaksi</Link>
        </div>
      )}
    </>
  );
}
