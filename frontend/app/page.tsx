"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ErrorBox, Money, StatusPill } from "@/components/ui";
import { api, type Dashboard } from "@/lib/api";
import { period } from "@/lib/format";

export default function DashboardPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Dashboard>("/api/dashboard").then(setData).catch((e) => setError(e.message));
  }, []);

  const s = data?.by_status ?? {};
  const c = data?.categorization ?? {};
  return (
    <>
      <h1>Dashboard</h1>
      <p className="sub">Ringkasan statement yang diproses, status rekonsiliasi, dan saldo terakhir per rekening.</p>
      <ErrorBox error={error} />
      {data && (
        <>
          <div className="cards">
            <div className="card"><div className="k">Statement diproses</div><div className="v">{data.statements_total}</div></div>
            <div className="card"><div className="k">Transaksi diekstrak</div><div className="v">{data.transactions_total}</div></div>
            <div className="card"><div className="k">Reconciled / Exported</div><div className="v ok">{(s.reconciled ?? 0) + (s.exported ?? 0)}</div></div>
            <div className="card"><div className="k">Requires Review</div><div className="v" style={{ color: "var(--warn)" }}>{s.requires_review ?? 0}</div></div>
            <div className="card"><div className="k">Gagal diproses</div><div className="v bad">{s.failed ?? 0}</div></div>
            <div className="card"><div className="k">Total mutasi CR</div><div className="v mut-CR"><Money value={data.total_credit} /></div></div>
            <div className="card"><div className="k">Total mutasi DB</div><div className="v mut-DB"><Money value={data.total_debit} /></div></div>
          </div>

          {data.transactions_total > 0 && (
            <>
              <h2>Kategorisasi transaksi</h2>
              <div className="cards">
                <div className="card"><div className="k">Otomatis (rule/histori)</div><div className="v ok">{c.auto_approved ?? 0}</div></div>
                <div className="card"><div className="k">Disetujui manual</div><div className="v">{c.approved ?? 0}</div></div>
                <div className="card"><div className="k">Perlu Review</div><div className="v" style={{ color: "var(--warn)" }}>{c.needs_review ?? 0}</div></div>
                <div className="card"><div className="k">Uncategorized</div><div className="v muted">{c.uncategorized ?? 0}</div></div>
              </div>
              {(c.needs_review ?? 0) + (c.uncategorized ?? 0) > 0 && (
                <p><Link href="/review">Review kategori →</Link></p>
              )}
              <table className="t">
                <thead><tr><th>Kategori</th><th className="num">Transaksi</th><th className="num">Mutasi CR</th><th className="num">Mutasi DB</th></tr></thead>
                <tbody>
                  {data.by_category.map((r) => (
                    <tr key={r.label}>
                      <td className={r.label === "Uncategorized" ? "muted" : ""}>{r.label}</td>
                      <td className="num">{r.count}</td>
                      <td className="num"><Money value={r.credit === "0.00" ? null : r.credit} flag="CR" /></td>
                      <td className="num"><Money value={r.debit === "0.00" ? null : r.debit} flag="DB" /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="muted" style={{ fontSize: 12 }}>Saran yang belum disetujui dihitung sebagai Uncategorized.</p>
            </>
          )}

          {data.statements_total === 0 && (
            <div className="alert info">Belum ada statement. <Link href="/upload">Upload E-Statement pertama</Link>.</div>
          )}

          {data.requires_review.length > 0 && (
            <>
              <h2>Perlu review</h2>
              <table className="t">
                <thead><tr><th>Rekening</th><th>Periode</th><th>Exception terbuka</th><th className="num">Selisih</th><th></th></tr></thead>
                <tbody>
                  {data.requires_review.map((st) => (
                    <tr key={st.id}>
                      <td>{st.account_number}</td>
                      <td>{period(st.period_start)}</td>
                      <td>{st.open_exceptions}</td>
                      <td className="num"><Money value={st.difference} /></td>
                      <td><Link href={`/statements/${st.id}`}>Tinjau →</Link></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}

          {data.accounts.length > 0 && (
            <>
              <h2>Rekening (statement terbaru)</h2>
              <table className="t">
                <thead>
                  <tr>
                    <th>Rekening</th><th>Nama</th><th>Periode</th><th className="num">Saldo Awal</th>
                    <th className="num">Mutasi CR</th><th className="num">Mutasi DB</th><th className="num">Saldo Akhir</th><th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {data.accounts.map((st) => (
                    <tr key={st.id}>
                      <td><Link href={`/statements/${st.id}`}>{st.account_number}</Link></td>
                      <td>{st.account_name}</td>
                      <td>{period(st.period_start)}</td>
                      <td className="num"><Money value={st.opening_balance} /></td>
                      <td className="num"><Money value={st.total_credit} flag="CR" /></td>
                      <td className="num"><Money value={st.total_debit} flag="DB" /></td>
                      <td className="num"><Money value={st.closing_balance} /></td>
                      <td><StatusPill status={st.status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}

          <h2>Google Sheets</h2>
          {data.spreadsheet_url ? (
            <p><a href={data.spreadsheet_url} target="_blank" rel="noreferrer">Buka spreadsheet hasil ekspor ↗</a></p>
          ) : (
            <p className="muted">
              {data.google_connected ? "Akun Google terhubung. Spreadsheet dibuat saat ekspor pertama." : "Akun Google belum terhubung."}{" "}
              <Link href={data.google_connected ? "/export" : "/settings"}>{data.google_connected ? "Ke halaman ekspor" : "Hubungkan"}</Link>
            </p>
          )}
        </>
      )}
    </>
  );
}
