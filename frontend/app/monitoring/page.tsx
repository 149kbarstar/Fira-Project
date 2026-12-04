"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ErrorBox } from "@/components/ui";
import { api, type Monitoring } from "@/lib/api";
import { dateTime } from "@/lib/format";

export default function MonitoringPage() {
  const [data, setData] = useState<Monitoring | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api<Monitoring>("/api/monitoring").then(setData).catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 60_000);
    return () => clearInterval(t);
  }, [load]);

  const c = data?.counts;
  return (
    <>
      <h1>Status Sistem</h1>
      <p className="sub">Kesehatan layanan, konfigurasi keamanan, dan error terbaru. Diperbarui otomatis setiap menit.</p>
      <ErrorBox error={error} />
      {data && c && (
        <>
          <div className="cards">
            <div className="card"><div className="k">Error 24 jam</div><div className={`v ${c.errors_24h ? "bad" : "ok"}`}>{c.errors_24h}</div></div>
            <div className="card"><div className="k">Error 30 hari</div><div className="v">{c.errors_30d}</div></div>
            <div className="card"><div className="k">Statement gagal diproses</div><div className={`v ${c.failed_statements ? "bad" : ""}`}>{c.failed_statements}</div></div>
            <div className="card"><div className="k">Ekspor gagal (30 hari)</div><div className={`v ${c.failed_exports_30d ? "bad" : ""}`}>{c.failed_exports_30d}</div></div>
            <div className="card"><div className="k">Ekspor berjalan</div><div className="v">{c.running_exports}</div></div>
          </div>

          <h2>Pemeriksaan</h2>
          <table className="t">
            <tbody>
              {data.checks.map((k) => (
                <tr key={k.key}>
                  <td style={{ width: 30 }} className={k.ok ? "check-ok" : k.level === "error" ? "check-err" : "check-warn"}>
                    {k.ok ? "✓" : k.level === "error" ? "✗" : "!"}
                  </td>
                  <td style={{ width: 220 }}>{k.label}</td>
                  <td className={k.ok ? "" : "muted"}>{k.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {data.failed_statements.length > 0 && (
            <>
              <h2>Statement gagal diproses</h2>
              <table className="t">
                <thead><tr><th>File</th><th>Diunggah</th><th>Pesan</th><th></th></tr></thead>
                <tbody>
                  {data.failed_statements.map((s) => (
                    <tr key={s.id}>
                      <td>{s.file_name}</td><td>{dateTime(s.uploaded_at)}</td><td>{s.error_message}</td>
                      <td><Link href={`/statements/${s.id}`}>Lihat →</Link></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}

          <h2>Error terbaru</h2>
          {data.errors.length === 0 ? (
            <div className="alert okay">Tidak ada error tercatat.</div>
          ) : (
            <div className="scroll">
              <table className="t">
                <thead><tr><th>Waktu</th><th>Sumber</th><th>Request</th><th>Jenis</th><th>Pesan</th><th>Kode referensi</th></tr></thead>
                <tbody>
                  {data.errors.map((e) => (
                    <tr key={e.id}>
                      <td style={{ whiteSpace: "nowrap" }}>{dateTime(e.created_at)}</td>
                      <td>{e.source}</td>
                      <td>{e.method} {e.path}</td>
                      <td>{e.error_type}</td>
                      <td className="desc">{e.message}</td>
                      <td><code>{e.request_id}</code></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="muted" style={{ fontSize: 12 }}>
            Token dan kredensial disensor sebelum dicatat. Kode referensi sama dengan yang tampil di pesan error
            pengguna dan di log server.
          </p>
        </>
      )}
    </>
  );
}
