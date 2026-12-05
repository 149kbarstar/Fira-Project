"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import CategorySelect from "@/components/CategorySelect";
import { CategoryCell, ErrorBox, Flag, Money, ReviewPill } from "@/components/ui";
import {
  api, postJson,
  type AiStatus, type Category, type ReviewStatus, type ReviewTx, type RuleDraft, type SetCategoryResult,
} from "@/lib/api";
import { MATCH_LABEL, dateId } from "@/lib/format";

const FILTERS: { key: string; label: string; statuses: ReviewStatus[] }[] = [
  { key: "todo", label: "Perlu tindakan", statuses: ["needs_review", "uncategorized"] },
  { key: "needs_review", label: "Perlu Review", statuses: ["needs_review"] },
  { key: "uncategorized", label: "Uncategorized", statuses: ["uncategorized"] },
  { key: "auto", label: "Otomatis", statuses: ["auto_approved"] },
  { key: "approved", label: "Disetujui", statuses: ["approved"] },
];

type Pending = { suggestion: RuleDraft; label: string };

export default function ReviewPage() {
  const [filter, setFilter] = useState("todo");
  const [rows, setRows] = useState<ReviewTx[] | null>(null);
  const [cats, setCats] = useState<Category[]>([]);
  const [ai, setAi] = useState<AiStatus | null>(null);
  const [choice, setChoice] = useState<Record<string, number | "">>({});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [rulePrompt, setRulePrompt] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const statuses = FILTERS.find((f) => f.key === filter)!.statuses;
  const load = useCallback(async () => {
    try {
      const [t, c] = await Promise.all([
        api<ReviewTx[]>(`/api/transactions?review_status=${statuses.join(",")}`),
        api<Category[]>("/api/categories"),
      ]);
      setRows(t);
      setCats(c);
      setChoice({});
      setSelected(new Set());
    } catch (e) {
      setError((e as Error).message);
    }
  }, [statuses.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { load(); }, [load]);
  useEffect(() => { api<AiStatus>("/api/ai/status").then(setAi).catch(() => setAi(null)); }, []);

  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setInfo(null);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const approve = (t: ReviewTx) =>
    act(async () => {
      const cid = choice[t.id] ?? t.category_id ?? "";
      if (cid === "") throw new Error("Pilih kategori terlebih dahulu.");
      const res = await postJson<SetCategoryResult>(`/api/transactions/${t.id}/category`, { category_id: cid });
      if (res.corrected && res.rule_suggestion) {
        setRulePrompt({ suggestion: res.rule_suggestion, label: res.transaction.category_label ?? "" });
      }
      setInfo("Kategori disimpan. Transaksi serupa dikategorikan ulang dari histori.");
      await load();
    });

  const approveSelected = () =>
    act(async () => {
      const ids = [...selected];
      const res = await postJson<{ approved: number }>("/api/transactions/approve-suggestions", { ids });
      setInfo(`${res.approved} saran disetujui.`);
      await load();
    });

  const askAi = () =>
    act(async () => {
      const ids = (rows ?? []).filter((t) => t.review_status === "uncategorized").map((t) => t.id);
      const res = await postJson<{ requested: number; suggested: number; below_threshold: number }>(
        "/api/ai/suggest", { ids });
      setInfo(`AI memeriksa ${res.requested} transaksi: ${res.suggested} saran masuk "Perlu Review", `
        + `${res.below_threshold} di bawah ambang keyakinan (tetap Uncategorized).`);
      await load();
    });

  const createRule = () =>
    act(async () => {
      if (!rulePrompt) return;
      await postJson("/api/rules", rulePrompt.suggestion);
      setRulePrompt(null);
      setInfo("Rule dibuat. Transaksi yang cocok dikategorikan ulang.");
      await load();
    });

  const suggestable = (rows ?? []).filter((t) => t.review_status === "needs_review" && t.category_id);
  const uncategorized = (rows ?? []).filter((t) => t.review_status === "uncategorized").length;

  return (
    <>
      <h1>Review Kategori</h1>
      <p className="sub">
        Setujui atau koreksi kategori transaksi. Hanya kategori yang Anda setujui (atau hasil rule) yang masuk ke
        kolom Kategori di Google Sheets; saran lain diekspor sebagai “Uncategorized”.
      </p>
      <ErrorBox error={error} />
      {info && <div className="alert okay">{info}</div>}

      {rulePrompt && (
        <div className="alert info">
          Anda mengoreksi kategori. Buat rule agar transaksi serupa otomatis masuk{" "}
          <b>{rulePrompt.label}</b>?
          <div style={{ margin: "6px 0" }}>
            Jika keterangan {MATCH_LABEL[rulePrompt.suggestion.match_type]}{" "}
            <input
              type="text" style={{ width: 360 }} value={rulePrompt.suggestion.pattern}
              onChange={(e) => setRulePrompt({ ...rulePrompt, suggestion: { ...rulePrompt.suggestion, pattern: e.target.value } })}
            />{" "}
            dan arah <Flag flag={rulePrompt.suggestion.direction} />
          </div>
          <button className="btn sm" disabled={busy || !rulePrompt.suggestion.pattern.trim()} onClick={createRule}>Buat rule</button>{" "}
          <button className="btn ghost sm" onClick={() => setRulePrompt(null)}>Tidak perlu</button>
        </div>
      )}

      <div className="tabs">
        {FILTERS.map((f) => (
          <button key={f.key} className={filter === f.key ? "on" : ""} onClick={() => setFilter(f.key)}>{f.label}</button>
        ))}
      </div>

      <div className="toolbar">
        <button className="btn ghost sm" disabled={busy || selected.size === 0} onClick={approveSelected}>
          Setujui saran terpilih ({selected.size})
        </button>
        {ai?.enabled ? (
          <button
            className="btn ghost sm" disabled={busy || uncategorized === 0} onClick={askAi}
            title={`Dikirim ke ${ai.model}: ${ai.sends.join(", ")}. Tidak dikirim: nomor rekening, nama, nominal, tanggal.`}
          >
            Minta saran AI ({uncategorized})
          </button>
        ) : (
          <span className="muted" style={{ fontSize: 12 }}>Saran AI nonaktif (AI_SUGGESTIONS_ENABLED=false).</span>
        )}
        <Link href="/categories" style={{ marginLeft: "auto" }}>Kelola kategori &amp; rules →</Link>
      </div>
      {ai?.enabled && (
        <p className="muted" style={{ fontSize: 12, marginTop: -4 }}>
          Saran AI hanya mengirim {ai.sends.join(", ")} — tanpa nomor rekening, nama, nominal, atau tanggal.
          Hasilnya selalu masuk “Perlu Review”.
        </p>
      )}

      {rows === null ? (
        <p className="muted">Memuat…</p>
      ) : rows.length === 0 ? (
        <div className="alert okay">Tidak ada transaksi pada filter ini.</div>
      ) : (
        <div className="scroll">
          <table className="t">
            <thead>
              <tr>
                <th>
                  <input
                    type="checkbox"
                    checked={suggestable.length > 0 && suggestable.every((t) => selected.has(t.id))}
                    onChange={(e) => setSelected(new Set(e.target.checked ? suggestable.map((t) => t.id) : []))}
                    title="Pilih semua saran"
                  />
                </th>
                <th>Tanggal</th><th>Rekening</th><th>Keterangan</th><th className="num">Mutasi</th><th className="c">CR/DB</th>
                <th>Kategori saat ini</th><th>Status</th><th>Setel kategori</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((t) => (
                <tr key={t.id}>
                  <td>
                    {t.review_status === "needs_review" && t.category_id && (
                      <input type="checkbox" checked={selected.has(t.id)} onChange={(e) => {
                        const s = new Set(selected);
                        if (e.target.checked) s.add(t.id); else s.delete(t.id);
                        setSelected(s);
                      }} />
                    )}
                  </td>
                  <td>{dateId(t.date)}</td>
                  <td>{t.account_number}</td>
                  <td className="desc">
                    {t.description}
                    {t.classification_note && <div className="muted" style={{ fontSize: 12 }}>{t.classification_note}</div>}
                  </td>
                  <td className="num"><Money value={t.amount} flag={t.flag} /></td>
                  <td className="c"><Flag flag={t.flag} /></td>
                  <td><CategoryCell t={t} /></td>
                  <td><ReviewPill status={t.review_status} /></td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <CategorySelect
                      cats={cats} flag={t.flag}
                      value={choice[t.id] ?? t.category_id ?? ""}
                      onChange={(v) => setChoice({ ...choice, [t.id]: v })}
                    />{" "}
                    <button className="btn sm" disabled={busy} onClick={() => approve(t)}>
                      {t.review_status === "approved" ? "Simpan" : "Setujui"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
