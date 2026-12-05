"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import CategorySelect from "@/components/CategorySelect";
import { ErrorBox, Flag } from "@/components/ui";
import {
  api, del, patchJson, postJson,
  type Category, type Direction, type MatchType, type Rule, type RuleTest,
} from "@/lib/api";
import { MATCH_LABEL } from "@/lib/format";

const DIRS: Direction[] = ["ANY", "DB", "CR"];
const MATCHES: MatchType[] = ["contains", "starts_with", "exact", "regex"];

export default function CategoriesPage() {
  const [cats, setCats] = useState<Category[]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [c, r] = await Promise.all([api<Category[]>("/api/categories"), api<Rule[]>("/api/rules")]);
      setCats(c);
      setRules(r);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setError(null);
    setInfo(null);
    try {
      await fn();
      if (done) setInfo(done);
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <>
      <h1>Kategori &amp; Rules</h1>
      <p className="sub">
        Master kategori dan rule klasifikasi. Rule diperiksa lebih dulu (prioritas kecil dulu), lalu histori transaksi
        yang pernah Anda setujui. Setiap perubahan langsung mengkategorikan ulang transaksi yang belum disetujui;
        transaksi yang sudah Anda setujui tidak pernah diubah otomatis.
      </p>
      <ErrorBox error={error} />
      {info && <div className="alert okay">{info}</div>}
      <RulesSection cats={cats} rules={rules} run={run} />
      <CategoriesSection cats={cats} run={run} />
    </>
  );
}

type Run = (fn: () => Promise<unknown>, done?: string) => Promise<void>;

function RulesSection({ cats, rules, run }: { cats: Category[]; rules: Rule[]; run: Run }) {
  const [pattern, setPattern] = useState("");
  const [matchType, setMatchType] = useState<MatchType>("contains");
  const [direction, setDirection] = useState<Direction>("ANY");
  const [categoryId, setCategoryId] = useState<number | "">("");
  const [priority, setPriority] = useState(100);
  const [test, setTest] = useState<RuleTest | null>(null);
  const [testErr, setTestErr] = useState<string | null>(null);

  const doTest = async () => {
    setTest(null);
    setTestErr(null);
    try {
      setTest(await postJson<RuleTest>("/api/rules/test", { pattern, match_type: matchType, direction }));
    } catch (e) {
      setTestErr((e as Error).message);
    }
  };
  const add = () =>
    run(async () => {
      await postJson("/api/rules", { pattern, match_type: matchType, direction, category_id: categoryId, priority });
      setPattern("");
      setTest(null);
    }, "Rule ditambahkan dan transaksi dikategorikan ulang.");

  return (
    <>
      <h2>Rule klasifikasi</h2>
      <div className="panel">
        <div className="form">
          <label>Jika keterangan
            <select value={matchType} onChange={(e) => setMatchType(e.target.value as MatchType)}>
              {MATCHES.map((m) => <option key={m} value={m}>{MATCH_LABEL[m]}</option>)}
            </select>
          </label>
          <label>Pola
            <input type="text" value={pattern} placeholder="mis. PENERIMAAN NEGARA" onChange={(e) => setPattern(e.target.value)} />
          </label>
          <label>Arah
            <select value={direction} onChange={(e) => setDirection(e.target.value as Direction)}>
              {DIRS.map((d) => <option key={d} value={d}>{d === "ANY" ? "DB & CR" : d}</option>)}
            </select>
          </label>
          <label>Maka kategori
            <CategorySelect cats={cats} value={categoryId} onChange={setCategoryId} flag={direction} />
          </label>
          <label>Prioritas
            <input type="number" value={priority} onChange={(e) => setPriority(Number(e.target.value))} />
          </label>
          <button className="btn ghost" disabled={!pattern.trim()} onClick={doTest}>Tes rule</button>
          <button className="btn" disabled={!pattern.trim() || categoryId === ""} onClick={add}>Tambah rule</button>
        </div>
        <p className="muted" style={{ margin: "8px 0 0", fontSize: 12 }}>
          Pola dicocokkan tanpa membedakan huruf besar/kecil, ke keterangan asli maupun versi normalisasinya
          (tanpa nomor referensi, tanggal, dan nominal).
        </p>
        <ErrorBox error={testErr} />
        {test && (
          <div className="alert info">
            Cocok dengan <b>{test.count}</b> transaksi
            {test.approved_conflicts > 0 && <> ({test.approved_conflicts} sudah disetujui manual dan tidak akan diubah)</>}.
            {test.samples.length > 0 && (
              <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                {test.samples.slice(0, 8).map((s) => <li key={s.id}><Flag flag={s.flag} /> {s.description}</li>)}
              </ul>
            )}
          </div>
        )}
      </div>

      <table className="t" style={{ marginTop: 12 }}>
        <thead>
          <tr><th>Prioritas</th><th>Kondisi</th><th>Arah</th><th>Kategori</th><th>Aktif</th><th></th></tr>
        </thead>
        <tbody>
          {rules.map((r) => (
            <tr key={r.id} className={r.active ? "" : "inactive"}>
              <td className="num">{r.priority}</td>
              <td>{MATCH_LABEL[r.match_type]} <code>{r.pattern}</code></td>
              <td>{r.direction === "ANY" ? "DB & CR" : <Flag flag={r.direction} />}</td>
              <td>{r.category_label}</td>
              <td>
                <input
                  type="checkbox" checked={r.active}
                  onChange={() => run(() => patchJson(`/api/rules/${r.id}`, { active: !r.active }),
                    r.active ? "Rule dinonaktifkan." : "Rule diaktifkan.")}
                />
              </td>
              <td>
                <button className="btn danger sm" onClick={() => {
                  if (confirm(`Hapus rule "${r.pattern}"? Transaksi hasil rule ini akan dikategorikan ulang.`))
                    run(() => del(`/api/rules/${r.id}`), "Rule dihapus.");
                }}>Hapus</button>
              </td>
            </tr>
          ))}
          {rules.length === 0 && <tr><td colSpan={6} className="muted">Belum ada rule.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

function CategoriesSection({ cats, run }: { cats: Category[]; run: Run }) {
  const [name, setName] = useState("");
  const [parentId, setParentId] = useState<number | "">("");
  const [direction, setDirection] = useState<Direction>("ANY");
  const parents = useMemo(() => cats.filter((c) => c.parent_id === null), [cats]);

  const rename = (c: Category) => {
    const n = prompt("Nama kategori baru", c.name);
    if (n && n.trim() && n !== c.name) run(() => patchJson(`/api/categories/${c.id}`, { name: n.trim() }), "Kategori diubah.");
  };

  return (
    <>
      <h2>Master kategori</h2>
      <div className="panel form">
        <label>Nama
          <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="mis. Retribusi" />
        </label>
        <label>Induk
          <select value={parentId} onChange={(e) => setParentId(e.target.value ? Number(e.target.value) : "")}>
            <option value="">(kategori utama)</option>
            {parents.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label>Arah
          <select value={direction} onChange={(e) => setDirection(e.target.value as Direction)}>
            {DIRS.map((d) => <option key={d} value={d}>{d === "ANY" ? "DB & CR" : d}</option>)}
          </select>
        </label>
        <button className="btn" disabled={!name.trim()} onClick={() => run(async () => {
          await postJson("/api/categories", { name: name.trim(), parent_id: parentId || null, direction });
          setName("");
        }, "Kategori ditambahkan.")}>Tambah kategori</button>
      </div>

      <table className="t" style={{ marginTop: 12 }}>
        <thead><tr><th>Kategori</th><th>Arah</th><th className="num">Dipakai</th><th>Aktif</th><th></th></tr></thead>
        <tbody>
          {parents.flatMap((p) => [p, ...cats.filter((c) => c.parent_id === p.id)]).map((c) => (
            <tr key={c.id} className={c.active ? "" : "inactive"}>
              <td className={c.parent_id ? "child" : ""}>{c.parent_id ? c.name : <b>{c.name}</b>}</td>
              <td>{c.direction === "ANY" ? "DB & CR" : <Flag flag={c.direction} />}</td>
              <td className="num">{c.usage}</td>
              <td>
                <input type="checkbox" checked={c.active} onChange={() =>
                  run(() => patchJson(`/api/categories/${c.id}`, { active: !c.active }),
                    c.active ? "Kategori dinonaktifkan." : "Kategori diaktifkan.")} />
              </td>
              <td><button className="btn ghost sm" onClick={() => rename(c)}>Ubah nama</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted" style={{ fontSize: 12 }}>
        Kategori tidak dihapus agar histori tetap utuh; nonaktifkan bila tidak dipakai lagi.
      </p>
    </>
  );
}
