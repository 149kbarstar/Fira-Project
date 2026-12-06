"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ErrorBox } from "@/components/ui";
import { api, del, putJson, type MappingCatalog, type MappingConfig, type MappingResponse, type MappingSheet } from "@/lib/api";

function move<T>(list: T[], i: number, d: number): T[] {
  const j = i + d;
  if (j < 0 || j >= list.length) return list;
  const out = [...list];
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

export default function MappingPage() {
  const [data, setData] = useState<MappingResponse | null>(null);
  const [config, setConfig] = useState<MappingConfig | null>(null);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  useEffect(() => {
    api<MappingResponse>("/api/export/mapping").then((r) => { setData(r); setConfig(r.config); })
      .catch((e) => setError(e.message));
  }, []);

  const update = (sheets: MappingSheet[]) => {
    setConfig({ sheets });
    setDirty(true);
    setInfo(null);
  };
  const setSheet = (i: number, patch: Partial<MappingSheet>) =>
    update(config!.sheets.map((s, k) => (k === i ? { ...s, ...patch } : s)));

  const save = async () => {
    setError(null);
    try {
      const r = await putJson<{ config: MappingConfig }>("/api/export/mapping", config);
      setConfig(r.config);
      setDirty(false);
      setInfo("Pemetaan disimpan. Ekspor berikutnya memakai susunan ini.");
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const reset = async () => {
    if (!confirm("Kembalikan semua worksheet dan kolom ke susunan bawaan?")) return;
    try {
      const r = await del<{ config: MappingConfig }>("/api/export/mapping");
      setConfig(r.config);
      setDirty(false);
      setInfo("Pemetaan dikembalikan ke bawaan.");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <>
      <h1>Pemetaan Sheet</h1>
      <p className="sub">
        Pilih worksheet yang diekspor, nama tab, urutan, serta kolom dan judul kolomnya. Isi worksheet selalu
        ditulis ulang penuh dari database, jadi jangan menambah data manual di worksheet ini. Pengecualian:
        “Buku kas (format CDN)” hanya menambah baris di bawah dan aman untuk kolom isian manual.
      </p>
      <ErrorBox error={error} />
      {info && <div className="alert okay">{info}</div>}
      <div className="toolbar" style={{ position: "sticky", top: 0, background: "var(--bg)", zIndex: 1, padding: "8px 0" }}>
        <button className="btn" disabled={!dirty} onClick={save}>Simpan pemetaan</button>
        <button className="btn ghost" onClick={reset}>Kembalikan bawaan</button>
        {dirty && <span className="muted">Ada perubahan yang belum disimpan.</span>}
        <Link href="/export" style={{ marginLeft: "auto" }}>Lihat preview ekspor →</Link>
      </div>

      {data && config && config.sheets.map((sheet, i) => (
        <SheetCard
          key={sheet.key} sheet={sheet} catalog={data.catalog} index={i} count={config.sheets.length}
          onChange={(p) => setSheet(i, p)} onMove={(d) => update(move(config.sheets, i, d))}
        />
      ))}
    </>
  );
}

function SheetCard({ sheet, catalog, index, count, onChange, onMove }: {
  sheet: MappingSheet;
  catalog: MappingCatalog;
  index: number;
  count: number;
  onChange: (p: Partial<MappingSheet>) => void;
  onMove: (d: number) => void;
}) {
  const type = catalog.sheet_types.find((t) => t.key === sheet.key)!;
  const fixed = type.source === "account" || type.source === "ledger"; // tata letak kolom tetap
  const fields = fixed ? [] : catalog.fields[type.source as "transactions" | "statements"];
  const byKey = useMemo(() => Object.fromEntries(fields.map((f) => [f.key, f])), [fields]);
  const cols = sheet.columns ?? [];
  const unused = fields.filter((f) => !cols.some((c) => c.field === f.key));
  const [add, setAdd] = useState("");

  return (
    <div className="panel" style={{ marginBottom: 12, opacity: sheet.enabled ? 1 : 0.6 }}>
      <div className="form" style={{ alignItems: "center" }}>
        <input type="checkbox" checked={sheet.enabled} onChange={(e) => onChange({ enabled: e.target.checked })}
          aria-label="Aktif" />
        <b style={{ minWidth: 200 }}>{type.label}</b>
        <label style={{ flexDirection: "row", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
          {type.source === "account" ? "Awalan nama tab" : "Nama tab"}
          <input type="text" value={sheet.title} style={{ minWidth: 220 }}
            onChange={(e) => onChange({ title: e.target.value })} />
        </label>
        {type.source === "account" && <span className="muted">contoh: “{sheet.title}1234567890”</span>}
        {type.source === "ledger" && (
          <label style={{ flexDirection: "row", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
            No. rekening
            <input type="text" value={sheet.account_number ?? ""} placeholder="wajib bila ada >1 rekening"
              style={{ minWidth: 200 }} onChange={(e) => onChange({ account_number: e.target.value })} />
          </label>
        )}
        <span style={{ marginLeft: "auto" }}>
          <button className="btn ghost sm" disabled={index === 0} onClick={() => onMove(-1)} title="Naikkan">↑</button>{" "}
          <button className="btn ghost sm" disabled={index === count - 1} onClick={() => onMove(1)} title="Turunkan">↓</button>
        </span>
      </div>
      <p className="muted" style={{ margin: "6px 0" }}>{type.description}</p>

      {!fixed && sheet.enabled && (
        <>
          <table className="t">
            <thead><tr><th style={{ width: 40 }}>Kol.</th><th>Data</th><th>Judul kolom</th><th style={{ width: 140 }}></th></tr></thead>
            <tbody>
              {cols.map((c, k) => (
                <tr key={c.field}>
                  <td className="muted">{String.fromCharCode(65 + (k % 26))}{k >= 26 ? Math.floor(k / 26) : ""}</td>
                  <td>{byKey[c.field]?.label ?? c.field}</td>
                  <td>
                    <input type="text" value={c.header}
                      onChange={(e) => onChange({ columns: cols.map((x, j) => (j === k ? { ...x, header: e.target.value } : x)) })} />
                  </td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button className="btn ghost sm" disabled={k === 0} onClick={() => onChange({ columns: move(cols, k, -1) })}>↑</button>{" "}
                    <button className="btn ghost sm" disabled={k === cols.length - 1} onClick={() => onChange({ columns: move(cols, k, 1) })}>↓</button>{" "}
                    <button className="btn danger sm" disabled={cols.length === 1}
                      onClick={() => onChange({ columns: cols.filter((_, j) => j !== k) })}>✕</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {unused.length > 0 && (
            <div className="form" style={{ marginTop: 8 }}>
              <select value={add} onChange={(e) => setAdd(e.target.value)}>
                <option value="">— tambah kolom —</option>
                {unused.map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
              </select>
              <button className="btn ghost sm" disabled={!add} onClick={() => {
                onChange({ columns: [...cols, { field: add, header: byKey[add].label }] });
                setAdd("");
              }}>Tambah</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
