"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ErrorBox } from "@/components/ui";
import { api, type AuditItem, type AuditPage } from "@/lib/api";
import { dateTime } from "@/lib/format";

const ACTION_LABEL: Record<string, string> = {
  ingested: "Statement diunggah & diproses",
  ingest_failed: "Pemrosesan gagal",
  replaced: "Statement diganti",
  deleted: "Statement dihapus",
  exception_accepted: "Exception diterima",
  file_downloaded: "PDF asli diunduh",
  file_deleted_retention: "PDF dihapus (retensi)",
  categorized: "Dikategorikan",
  category_set: "Kategori disetel",
  succeeded: "Berhasil",
  failed: "Gagal",
  created: "Dibuat",
  updated: "Diubah",
};

function entityLink(a: AuditItem) {
  if (a.entity_type === "statement" && /^\d+$/.test(a.entity_id)) {
    return <Link href={`/statements/${a.entity_id}`}>statement #{a.entity_id}</Link>;
  }
  return <span>{a.entity_type} {a.entity_id}</span>;
}

function Json({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  return <pre className="json">{typeof value === "string" ? value : JSON.stringify(value, null, 1)}</pre>;
}

export default function AuditPage() {
  const [type, setType] = useState("");
  const [items, setItems] = useState<AuditItem[]>([]);
  const [types, setTypes] = useState<string[]>([]);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (before?: number) => {
    try {
      const q = new URLSearchParams({ limit: "100" });
      if (type) q.set("entity_type", type);
      if (before) q.set("before_id", String(before));
      const page = await api<AuditPage>(`/api/audit?${q}`);
      setTypes(page.entity_types);
      setItems((prev) => (before ? [...prev, ...page.items] : page.items));
      setMore(page.items.length === 100);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [type]);
  useEffect(() => { load(); }, [load]);

  return (
    <>
      <h1>Audit Log</h1>
      <p className="sub">
        Jejak semua perubahan: upload, exception yang diterima, kategori, rule, ekspor, unduhan PDF, dan penghapusan
        file. Log tidak dapat diubah dari aplikasi.
      </p>
      <ErrorBox error={error} />
      <div className="toolbar">
        <label className="muted">Jenis data{" "}
          <select value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">Semua</option>
            {types.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
      </div>
      <div className="scroll">
        <table className="t">
          <thead><tr><th>Waktu</th><th>Oleh</th><th>Data</th><th>Aksi</th><th>Sebelum</th><th>Sesudah</th></tr></thead>
          <tbody>
            {items.map((a) => (
              <tr key={a.id}>
                <td style={{ whiteSpace: "nowrap" }}>{dateTime(a.created_at)}</td>
                <td>{a.actor ?? <span className="muted">—</span>}</td>
                <td>{entityLink(a)}</td>
                <td>{ACTION_LABEL[a.action] ?? a.action}</td>
                <td><Json value={a.old} /></td>
                <td><Json value={a.new} /></td>
              </tr>
            ))}
            {items.length === 0 && <tr><td colSpan={6} className="muted">Belum ada catatan.</td></tr>}
          </tbody>
        </table>
      </div>
      {more && <p><button className="btn ghost sm" onClick={() => load(items[items.length - 1].id)}>Muat lebih lama</button></p>}
    </>
  );
}
