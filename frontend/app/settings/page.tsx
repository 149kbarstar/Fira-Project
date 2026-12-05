"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { ErrorBox } from "@/components/ui";
import { api, postJson, putJson, type RetentionPlan } from "@/lib/api";
import { dateTime } from "@/lib/format";

type Status = { configured: boolean; connected: boolean; spreadsheet_url: string | null };

const RESULT: Record<string, [string, string]> = {
  connected: ["okay", "Akun Google berhasil dihubungkan."],
  denied: ["warn", "Akses Google tidak diberikan."],
  failed: ["err", "Gagal menyelesaikan otorisasi Google. Coba lagi."],
};

function Settings() {
  const params = useSearchParams();
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  const result = RESULT[params.get("google") ?? ""];

  const load = () => api<Status>("/api/google/status").then(setStatus).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);

  async function connect() {
    try {
      const { auth_url } = await postJson<{ auth_url: string }>("/api/google/start", {});
      window.location.href = auth_url;
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function disconnect() {
    if (!confirm("Putuskan akun Google? Spreadsheet yang sudah dibuat tidak dihapus.")) return;
    await postJson("/api/google/disconnect", {});
    load();
  }

  return (
    <>
      <h1>Pengaturan</h1>
      <p className="sub">Koneksi ke Google Sheets memakai OAuth 2.0. Aplikasi tidak pernah meminta atau menyimpan password Google.</p>
      {result && <div className={`alert ${result[0]}`}>{result[1]}</div>}
      <ErrorBox error={error} />
      {status && (
        <div className="panel">
          <h2 style={{ marginTop: 0 }}>Google Sheets</h2>
          {!status.configured && (
            <div className="alert warn">
              Backend belum dikonfigurasi: isi <code>GOOGLE_CLIENT_ID</code>, <code>GOOGLE_CLIENT_SECRET</code>, dan{" "}
              <code>APP_SECRET_KEY</code> di <code>backend/.env</code>, lalu jalankan ulang backend. Lihat README.
            </div>
          )}
          <p>
            Status: {status.connected ? <b className="ok">Terhubung</b> : <b className="muted">Belum terhubung</b>}
          </p>
          <p className="muted">
            Izin yang diminta hanya <code>drive.file</code>: aplikasi hanya dapat membuka spreadsheet yang dibuatnya
            sendiri, bukan file lain di Google Drive Anda.
          </p>
          {status.spreadsheet_url && (
            <p>Spreadsheet: <a href={status.spreadsheet_url} target="_blank" rel="noreferrer">{status.spreadsheet_url}</a></p>
          )}
          {status.connected ? (
            <button className="btn danger" onClick={disconnect}>Putuskan</button>
          ) : (
            <button className="btn" onClick={connect} disabled={!status.configured}>Hubungkan akun Google</button>
          )}
        </div>
      )}
      <Retention />
    </>
  );
}

function Retention() {
  const [plan, setPlan] = useState<RetentionPlan | null>(null);
  const [days, setDays] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  useEffect(() => {
    api<RetentionPlan>("/api/retention").then((p) => {
      setPlan(p);
      setDays(p.retention_days === null ? "" : String(p.retention_days));
    }).catch((e) => setError(e.message));
  }, []);

  const save = async () => {
    setError(null);
    setInfo(null);
    try {
      const p = await putJson<RetentionPlan>("/api/retention", { days: days.trim() === "" ? null : Number(days) });
      setPlan(p);
      setInfo("Kebijakan retensi disimpan.");
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const runNow = async () => {
    if (!plan || !confirm(`Hapus PDF asli dari ${plan.statements.length} statement sekarang? Data transaksi tetap ada.`)) return;
    try {
      const r = await postJson<RetentionPlan>("/api/retention/run", {});
      setInfo(`${r.statements.length} file PDF dihapus.`);
      setPlan({ ...r, statements: [], dry_run: true });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="panel" style={{ marginTop: 16 }}>
      <h2 style={{ marginTop: 0 }}>Retensi PDF asli</h2>
      <p className="muted">
        PDF asli dihapus otomatis sejumlah hari setelah statement berhasil diekspor (dicek setiap backend dijalankan).
        Data transaksi, rekonsiliasi, kategori, sidik file (hash), dan audit log tetap disimpan. Statement yang belum
        diekspor tidak pernah dihapus otomatis. Kosongkan untuk menyimpan PDF tanpa batas waktu.
      </p>
      <ErrorBox error={error} />
      {info && <div className="alert okay">{info}</div>}
      <div className="form">
        <label>Hapus PDF setelah (hari)
          <input type="number" min={0} max={3650} value={days} placeholder="tanpa batas"
            style={{ width: 120 }} onChange={(e) => setDays(e.target.value)} />
        </label>
        <button className="btn" onClick={save}>Simpan</button>
      </div>
      {plan && plan.retention_days !== null && (
        plan.statements.length === 0 ? (
          <p className="muted">Belum ada PDF yang melewati masa retensi.</p>
        ) : (
          <div className="alert warn">
            {plan.statements.length} PDF sudah melewati masa retensi:
            <ul style={{ margin: "6px 0" }}>
              {plan.statements.map((s) => <li key={s.id}>{s.file_name} (diekspor {dateTime(s.last_exported_at)})</li>)}
            </ul>
            <button className="btn danger sm" onClick={runNow}>Hapus sekarang</button>
          </div>
        )
      )}
    </div>
  );
}

export default function SettingsPage() {
  return (
    <Suspense>
      <Settings />
    </Suspense>
  );
}
