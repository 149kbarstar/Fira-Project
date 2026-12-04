"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ErrorBox, Money, StatusPill } from "@/components/ui";
import { api, type StatementSummary } from "@/lib/api";
import { dateTime, period } from "@/lib/format";

export default function StatementsPage() {
  const [rows, setRows] = useState<StatementSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<StatementSummary[]>("/api/statements").then(setRows).catch((e) => setError(e.message));
  }, []);

  return (
    <>
      <h1>Transaksi &amp; Rekonsiliasi</h1>
      <p className="sub">Semua statement yang pernah diunggah. Pilih satu untuk melihat transaksi dan hasil rekonsiliasi.</p>
      <ErrorBox error={error} />
      {rows && rows.length === 0 && <div className="alert info">Belum ada statement. <Link href="/upload">Upload</Link>.</div>}
      {rows && rows.length > 0 && (
        <table className="t">
          <thead>
            <tr>
              <th>Rekening</th><th>Periode</th><th>File</th><th className="num">Transaksi</th>
              <th className="num">Saldo Akhir</th><th className="num">Selisih</th><th>Status</th><th>Diunggah</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((st) => (
              <tr key={st.id}>
                <td><Link href={`/statements/${st.id}`}>{st.account_number ?? "—"}</Link></td>
                <td>{period(st.period_start)}</td>
                <td>{st.file_name}{st.error_message && <div className="bad" style={{ fontWeight: 400 }}>{st.error_message}</div>}</td>
                <td className="num">{st.transaction_count}</td>
                <td className="num"><Money value={st.closing_balance} /></td>
                <td className="num"><Money value={st.difference} /></td>
                <td><StatusPill status={st.status} /></td>
                <td className="muted">{dateTime(st.uploaded_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
