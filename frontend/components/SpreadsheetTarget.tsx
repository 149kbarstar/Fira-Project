"use client";

import { useCallback, useEffect, useState } from "react";
import { ErrorBox } from "@/components/ui";
import { ApiError, api, postJson, type PickerConfig, type TargetInfo, type WorksheetState } from "@/lib/api";
import { pickSpreadsheet } from "@/lib/picker";

const STATE: Record<WorksheetState, [string, string]> = {
  new: ["Dibuat baru", "muted"],
  append: ["Milik Anda — hanya ditambah baris di bawah", "ok"],
  overwrite: ["Ditulis ulang (milik Fira)", ""],
  conflict: ["Milik Anda — akan DITIMPA", "bad"],
  stale: ["Tidak dipakai lagi — dikosongkan", "muted"],
  untouched: ["Tidak disentuh", "ok"],
};

/** Memilih spreadsheet tujuan dan menampilkan worksheet yang akan ditulis/ditimpa/dibiarkan. */
export default function SpreadsheetTarget({ version, onChange }: { version: number; onChange: () => void }) {
  const [info, setInfo] = useState<TargetInfo | null>(null);
  const [connected, setConnected] = useState(true);
  const [url, setUrl] = useState("");
  const [picker, setPicker] = useState<PickerConfig | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setInfo(await api<TargetInfo>("/api/google/spreadsheet"));
      setConnected(true);
    } catch (e) {
      // Belum terhubung ke Google: tampilkan rencana tanpa membaca spreadsheet.
      if (e instanceof ApiError && e.status === 409) {
        setConnected(false);
        setInfo(await api<TargetInfo>("/api/export/target"));
      } else setError((e as Error).message);
    }
  }, []);
  useEffect(() => { load(); }, [load, version]);
  useEffect(() => {
    api<PickerConfig>("/api/google/picker").then(setPicker).catch(() => setPicker({ enabled: false }));
  }, []);

  const act = async (fn: () => Promise<TargetInfo | null>) => {
    setBusy(true);
    setError(null);
    try {
      const r = await fn();
      if (r) setInfo(r);
      onChange();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const select = (value: string) => act(() => postJson<TargetInfo>("/api/google/spreadsheet", { spreadsheet: value }));
  const fromDrive = () => act(async () => {
    const cfg = await api<PickerConfig>("/api/google/picker"); // token segar
    const id = await pickSpreadsheet(cfg);
    return id ? postJson<TargetInfo>("/api/google/spreadsheet", { spreadsheet: id }) : null;
  });
  const newOne = () => {
    if (!confirm("Ekspor berikutnya akan membuat spreadsheet baru. Spreadsheet saat ini tidak dihapus. Lanjutkan?")) return;
    act(() => postJson<TargetInfo>("/api/google/spreadsheet/new", {}));
  };

  if (!info) return <ErrorBox error={error} />;
  return (
    <div className="panel">
      <h2 style={{ marginTop: 0 }}>Spreadsheet tujuan</h2>
      <ErrorBox error={error} />
      {info.spreadsheet_id ? (
        <p>
          {info.title ? <b>{info.title}</b> : <code>{info.spreadsheet_id}</code>}{" "}
          <span className="muted">({info.source === "selected" ? "dipilih" : "dibuat oleh Fira"})</span>{" "}
          {info.spreadsheet_url && <a href={info.spreadsheet_url} target="_blank" rel="noreferrer">Buka ↗</a>}
          {info.accessible === false && (
            <span className="bad"> · tidak dapat diakses: pilih ulang atau buat baru</span>
          )}
        </p>
      ) : (
        <p>Spreadsheet baru akan dibuat saat ekspor berikutnya.</p>
      )}

      {connected ? (
        <div className="form">
          {picker?.enabled && (
            <button className="btn ghost" disabled={busy} onClick={fromDrive}>Pilih dari Google Drive</button>
          )}
          <label>atau tempel URL spreadsheet
            <input type="text" value={url} placeholder="https://docs.google.com/spreadsheets/d/…"
              onChange={(e) => setUrl(e.target.value)} />
          </label>
          <button className="btn ghost" disabled={busy || !url.trim()} onClick={() => select(url)}>Pakai</button>
          {info.spreadsheet_id && (
            <button className="btn ghost" disabled={busy} onClick={newOne}>Buat spreadsheet baru</button>
          )}
        </div>
      ) : (
        <p className="muted">Hubungkan akun Google di Pengaturan untuk memilih spreadsheet yang sudah ada.</p>
      )}
      <p className="muted" style={{ fontSize: 12 }}>
        Fira hanya punya izin ke spreadsheet yang dibuatnya sendiri atau yang Anda pilih lewat Google Drive
        (scope <code>drive.file</code>). URL yang ditempel hanya bisa dipakai untuk spreadsheet seperti itu.
        {!picker?.enabled && connected && <> Tombol “Pilih dari Google Drive” aktif setelah <code>GOOGLE_PICKER_API_KEY</code> dan <code>GOOGLE_PROJECT_NUMBER</code> diisi di backend.</>}
      </p>

      {info.worksheets.length > 0 && (
        <table className="t" style={{ marginTop: 8 }}>
          <thead><tr><th>Worksheet</th><th>Saat ekspor</th></tr></thead>
          <tbody>
            {info.worksheets.map((w) => (
              <tr key={w.title}>
                <td>{w.title}</td>
                <td className={STATE[w.state][1]}>{STATE[w.state][0]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {info.conflicts.length > 0 && (
        <div className="alert warn">
          Worksheet milik Anda dengan nama yang sama akan ditimpa: <b>{info.conflicts.join(", ")}</b>. Ganti nama
          worksheet di Pemetaan Sheet jika ingin mempertahankannya; jika tidak, Anda akan diminta konfirmasi saat ekspor.
        </div>
      )}
    </div>
  );
}
