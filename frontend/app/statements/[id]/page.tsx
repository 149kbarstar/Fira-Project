"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { CategoryCell, ErrorBox, Flag, Money, StatusPill } from "@/components/ui";
import { api, download, postJson, type Check, type StatementDetail } from "@/lib/api";
import { dateId, dateTime, money, period } from "@/lib/format";

function CheckRow({ check, statementId, onChange }: { check: Check; statementId: number; onChange: (d: StatementDetail) => void }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const blocking = !check.passed && check.severity === "error";

  async function accept() {
    try {
      onChange(await postJson<StatementDetail>(`/api/statements/${statementId}/checks/${check.id}/accept`, { note }));
      setOpen(false);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <tr>
      <td className="c">
        {check.passed ? <span className="ok">✓</span> : check.accepted ? <span className="muted">✓*</span>
          : check.severity === "warning" ? <span style={{ color: "var(--warn)" }}>!</span> : <span className="bad">✗</span>}
      </td>
      <td>
        {check.label}
        {check.detail && <div className="muted">{check.detail}</div>}
        {check.accepted && (
          <div className="muted">Diterima {dateTime(check.accepted_at)}: “{check.accept_note}”</div>
        )}
      </td>
      <td>
        {blocking && !check.accepted && !open && <button className="btn ghost" onClick={() => setOpen(true)}>Terima exception</button>}
        {open && (
          <div style={{ minWidth: 260 }}>
            <textarea rows={2} placeholder="Alasan (wajib, tercatat di audit log)" value={note} onChange={(e) => setNote(e.target.value)} />
            <ErrorBox error={error} />
            <button className="btn" onClick={accept} disabled={!note.trim()}>Simpan</button>{" "}
            <button className="btn ghost" onClick={() => setOpen(false)}>Batal</button>
          </div>
        )}
      </td>
    </tr>
  );
}

export default function StatementPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [st, setSt] = useState<StatementDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api<StatementDetail>(`/api/statements/${id}`).then(setSt).catch((e) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);

  async function remove() {
    if (!st || !confirm(`Hapus statement ${st.statement_key ?? st.file_name} beserta file PDF-nya?`)) return;
    try {
      await api(`/api/statements/${st.id}`, { method: "DELETE" });
      router.push("/statements");
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (error) return <ErrorBox error={error} />;
  if (!st) return <p className="muted">Memuat…</p>;

  if (st.status === "failed") {
    return (
      <>
        <h1>{st.file_name}</h1>
        <div className="alert err"><b>Gagal diproses:</b> {st.error_message}</div>
        <button className="btn danger" onClick={remove}>Hapus</button>
      </>
    );
  }

  const checkpoints = st.transactions.filter((t) => t.balance_checked);
  const okPoints = checkpoints.filter((t) => t.balance_ok).length;
  const computedCr = st.checks.find((c) => c.code === "TOTAL_CR")?.actual ?? null;
  const computedDb = st.checks.find((c) => c.code === "TOTAL_DB")?.actual ?? null;
  const flaggedSeq = new Set(st.checks.filter((c) => !c.passed && c.transaction_seq).map((c) => c.transaction_seq));

  return (
    <>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div>
          <h1>{st.product} · {st.account_number}</h1>
          <p className="sub">{period(st.period_start)} · {st.file_name} · {st.page_count} halaman</p>
        </div>
        <div style={{ textAlign: "right" }}>
          <StatusPill status={st.status} />
          <div style={{ marginTop: 8 }}>
            {st.file_available ? (
              <button className="btn ghost sm" onClick={() =>
                download(`/api/statements/${st.id}/file`, st.file_name).catch((e) => setError(e.message))}>
                Unduh PDF asli{st.file_encrypted ? " 🔒" : ""}
              </button>
            ) : (
              <small className="muted">
                PDF asli {st.file_deleted_at ? `dihapus ${dateTime(st.file_deleted_at)} (retensi)` : "tidak tersedia"}
              </small>
            )}
          </div>
        </div>
      </div>

      <dl className="meta panel">
        <dt>Nama</dt><dd>{st.account_name}</dd>
        <dt>No. Rekening</dt><dd>{st.account_number}</dd>
        <dt>Periode</dt><dd>{dateId(st.period_start)} – {dateId(st.period_end)}</dd>
        <dt>Cabang</dt><dd>{st.branch}</dd>
        <dt>Bank</dt><dd>{st.bank}</dd>
        <dt>Mata Uang</dt><dd>{st.currency}</dd>
      </dl>

      <h2>Mutasi rekening</h2>
      <div className="scroll">
        <table className="t sheet">
          <thead>
            <tr>
              <th className="c">Tanggal</th><th>Keterangan</th><th className="c">CBG</th>
              <th className="num">Mutasi</th><th className="c">CR/DB</th><th className="num">Saldo</th><th className="c">Hal.</th><th>Kategori</th>
            </tr>
          </thead>
          <tbody>
            <tr className="saldoawal">
              <td className="c">{dateId(st.period_start)}</td><td>SALDO AWAL</td><td></td><td></td>
              <td className="c"><span className="flag SA">—</span></td>
              <td className="num"><Money value={st.opening_balance} /></td><td className="c">1</td><td></td>
            </tr>
            {st.transactions.map((t) => (
              <tr key={t.id} style={flaggedSeq.has(t.seq) ? { background: "var(--db-bg)" } : undefined}>
                <td className="c">{dateId(t.date)}</td>
                <td>{t.description}</td>
                <td className="c">{t.cbg}</td>
                <td className="num"><Money value={t.amount} flag={t.flag} /></td>
                <td className="c"><Flag flag={t.flag} /></td>
                <td className="num" title={t.balance_checked ? `Dicetak bank: ${money(t.printed_balance)}` : "Saldo hasil hitung"}>
                  <Money value={t.balance} />{" "}
                  {t.balance_checked ? (t.balance_ok ? <span className="ok" title="Cocok dengan saldo yang dicetak bank">✓</span>
                    : <span className="bad">✗</span>) : <span style={{ visibility: "hidden" }}>✓</span>}
                </td>
                <td className="c">{t.source_page}</td>
                <td><CategoryCell t={t} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">✓ di kolom Saldo = titik saldo yang dicetak bank dan cocok dengan hasil hitung. Saldo lainnya dihitung dari saldo sebelumnya ± mutasi.</p>

      <div className="row">
        <div className="panel">
          <b>Rekonsiliasi</b>
          <table className="recon" style={{ marginTop: 8 }}>
            <tbody>
              <tr><td></td><td className="num muted">Statement</td><td className="num muted">Hasil hitung</td></tr>
              <tr><td>Saldo Awal</td><td className="num"><Money value={st.opening_balance} /></td><td className="num"><Money value={st.opening_balance} /></td></tr>
              <tr><td>+ Mutasi CR ({st.credit_count})</td><td className="num"><Money value={st.total_credit} flag="CR" /></td><td className="num"><Money value={computedCr} flag="CR" /></td></tr>
              <tr><td>− Mutasi DB ({st.debit_count})</td><td className="num"><Money value={st.total_debit} flag="DB" /></td><td className="num"><Money value={computedDb} flag="DB" /></td></tr>
              <tr className="tot"><td>= Saldo Akhir</td><td className="num"><Money value={st.closing_balance} /></td><td className="num"><Money value={st.computed_closing} /></td></tr>
              <tr><td>Selisih</td><td></td><td className={`num ${st.difference === "0.00" ? "ok" : "bad"}`}><Money value={st.difference} /></td></tr>
              <tr><td>Titik saldo bank</td><td></td><td className={`num ${okPoints === checkpoints.length ? "ok" : "bad"}`}>{okPoints} / {checkpoints.length} cocok</td></tr>
            </tbody>
          </table>
        </div>
        <div className="grow">
          <table className="t">
            <thead><tr><th style={{ width: 40 }}></th><th>Pemeriksaan</th><th></th></tr></thead>
            <tbody>
              {st.checks.map((c) => <CheckRow key={c.id} check={c} statementId={st.id} onChange={setSt} />)}
            </tbody>
          </table>
        </div>
      </div>

      <p style={{ marginTop: 24 }}>
        {(st.status === "reconciled" || st.status === "exported") && <Link className="btn" href="/export">Ke Export Google Sheets</Link>}{" "}
        <button className="btn danger" onClick={remove}>Hapus statement</button>
      </p>
    </>
  );
}
