"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { ErrorBox } from "@/components/ui";
import { api, postJson } from "@/lib/api";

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
    </>
  );
}

export default function SettingsPage() {
  return (
    <Suspense>
      <Settings />
    </Suspense>
  );
}
