"""Saran kategori dari Claude untuk transaksi yang belum terpetakan.

Hanya dipakai jika AI_SUGGESTIONS_ENABLED=true (persetujuan eksplisit pemilik
data) dan hanya dipicu manual dari halaman review.

Data yang dikirim per transaksi: keterangan asli dan arah (DB/CR). Nomor
rekening, nama pemilik rekening, nominal, tanggal, dan ID transaksi TIDAK
dikirim; transaksi dirujuk dengan nomor urut sementara (t1, t2, ...).
Saran AI selalu berstatus "perlu review"; tidak pernah disetujui otomatis.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from app.categorize import REVIEW_THRESHOLD
from app.config import get_settings
from app.models import Category

BATCH_SIZE = 50

SYSTEM_PROMPT = """Anda membantu mengategorikan mutasi rekening bank perusahaan di Indonesia \
(E-Statement BCA). Untuk setiap transaksi Anda menerima keterangan asli dari bank dan arahnya: \
DB = dana keluar, CR = dana masuk.

Pilih satu kategori yang paling tepat dari daftar yang diberikan, hanya dari ID yang tersedia, \
dan perhatikan arah transaksi (kategori bertanda DB hanya untuk dana keluar, CR hanya untuk dana masuk, \
ANY untuk keduanya). Istilah umum BCA: TRSF E-BANKING = transfer via internet banking, \
BYR VIA E-BANKING = pembayaran via internet banking, PENERIMAAN NEGARA = setoran ke kas negara \
(biasanya pajak), SETORAN/TARIKAN TUNAI = kas, BIAYA ADM = biaya administrasi bank.

Jika keterangan tidak cukup untuk menentukan kategori, isi category_id dengan 0 dan beri \
confidence rendah. Jangan menebak. confidence adalah perkiraan Anda antara 0 dan 1. \
reason: satu kalimat singkat dalam Bahasa Indonesia."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string"},
                    "category_id": {"type": "integer"},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["ref", "category_id", "confidence", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


class AISuggestionError(Exception):
    pass


@dataclass
class AIInput:
    key: str  # ID transaksi; tidak dikirim ke API
    description: str
    flag: str


@dataclass
class AISuggestion:
    key: str
    category_id: int | None  # None jika tidak valid / tidak yakin
    confidence: float
    reason: str


class AIClient(Protocol):
    def classify(self, system: str, user: str) -> str:
        """Kembalikan teks JSON sesuai OUTPUT_SCHEMA."""


class ClaudeClient:
    def __init__(self, model: str):
        import anthropic

        # Kredensial dibaca dari ANTHROPIC_API_KEY atau profil `ant auth login`.
        self._anthropic = anthropic
        self._client = anthropic.Anthropic(max_retries=2, timeout=120)
        self.model = model

    def classify(self, system: str, user: str) -> str:
        a = self._anthropic
        kwargs = dict(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        )
        try:
            if self.model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"):
                # Jika model menolak karena klasifikasi keamanan, server mencoba model cadangan.
                response = self._client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                response = self._client.messages.create(**kwargs)
        except a.AuthenticationError as exc:
            raise AISuggestionError("Kredensial Anthropic tidak valid. Jalankan `ant auth login` "
                                    "atau isi ANTHROPIC_API_KEY.") from exc
        except a.PermissionDeniedError as exc:
            raise AISuggestionError("Kredensial Anthropic tidak punya akses ke model ini.") from exc
        except a.NotFoundError as exc:
            raise AISuggestionError(f"Model {self.model} tidak ditemukan.") from exc
        except a.RateLimitError as exc:
            raise AISuggestionError("Batas pemakaian API tercapai. Coba lagi beberapa saat lagi.") from exc
        except a.APIStatusError as exc:
            raise AISuggestionError(f"API Anthropic error {exc.status_code}: {exc.message}") from exc
        except a.APIConnectionError as exc:
            raise AISuggestionError("Tidak dapat menghubungi API Anthropic.") from exc
        except TypeError as exc:  # SDK tidak menemukan kredensial sama sekali
            raise AISuggestionError("Kredensial Anthropic belum diatur. Jalankan `ant auth login` "
                                    "atau isi ANTHROPIC_API_KEY.") from exc

        if response.stop_reason == "refusal":
            raise AISuggestionError("Permintaan ditolak oleh model.")
        if response.stop_reason == "max_tokens":
            raise AISuggestionError("Jawaban model terpotong; kurangi jumlah transaksi per permintaan.")
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise AISuggestionError("Model tidak mengembalikan jawaban.")
        return text


def default_client() -> AIClient:
    s = get_settings()
    if not s.ai_suggestions_enabled:
        raise AISuggestionError("Saran AI belum diaktifkan (AI_SUGGESTIONS_ENABLED=true di backend/.env).")
    return ClaudeClient(s.ai_model)


def _category_lines(categories: list[Category]) -> str:
    return "\n".join(f"{c.id}: {c.label} [{c.direction}]" for c in categories)


def suggest(client: AIClient, items: list[AIInput], categories: list[Category]) -> list[AISuggestion]:
    usable = [c for c in categories if c.active and (c.parent_id is not None
              or not any(x.parent_id == c.id for x in categories))]  # pilih daun, bukan induk
    by_id = {c.id: c for c in usable}
    results: list[AISuggestion] = []
    for start in range(0, len(items), BATCH_SIZE):
        batch = items[start:start + BATCH_SIZE]
        refs = {f"t{i + 1}": item for i, item in enumerate(batch)}
        lines = "\n".join(f"{ref} | {item.flag} | {item.description}" for ref, item in refs.items())
        user = (f"Daftar kategori (id: nama [arah]):\n{_category_lines(usable)}\n\n"
                f"Transaksi (ref | arah | keterangan):\n{lines}\n\n"
                "Berikan satu hasil untuk setiap ref.")
        try:
            data = json.loads(client.classify(SYSTEM_PROMPT, user))
        except json.JSONDecodeError as exc:
            raise AISuggestionError("Jawaban model bukan JSON yang valid.") from exc

        seen = set()
        for row in data.get("results", []):
            item = refs.get(row.get("ref"))
            if item is None or row["ref"] in seen:
                continue
            seen.add(row["ref"])
            cat = by_id.get(row.get("category_id"))
            confidence = max(0.0, min(1.0, float(row.get("confidence", 0))))
            reason = str(row.get("reason", ""))[:300]
            if cat is not None and cat.direction not in ("ANY", item.flag):
                cat, reason = None, f"Saran ditolak: arah kategori {cat.direction} tidak cocok. {reason}"
            results.append(AISuggestion(item.key, cat.id if cat else None, round(confidence, 3), reason))
        for ref, item in refs.items():
            if ref not in seen:
                results.append(AISuggestion(item.key, None, 0.0, "Model tidak memberi jawaban untuk transaksi ini."))
    return results


def passes_threshold(s: AISuggestion) -> bool:
    return s.category_id is not None and s.confidence >= REVIEW_THRESHOLD
