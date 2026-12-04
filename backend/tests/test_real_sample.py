"""Uji terhadap E-Statement asli.

File asli tidak disimpan di repo karena berisi data rekening. Jalankan dengan:
    FIRA_SAMPLE_PDF=/path/ke/09_SEP_ESTATEMENT_xxx.pdf pytest tests/test_real_sample.py
Angka yang diharapkan di bawah diverifikasi manual terhadap PDF September 2025.
"""

from __future__ import annotations

import os
from decimal import Decimal as D

import pytest

from app.parsers.bca_giro import parse_statement
from app.reconcile import reconcile

SAMPLE = os.environ.get("FIRA_SAMPLE_PDF")
pytestmark = pytest.mark.skipif(not SAMPLE, reason="FIRA_SAMPLE_PDF tidak diisi")


def test_september_2025_sample():
    st = parse_statement(SAMPLE)
    assert st.product == "REKENING GIRO"
    assert st.period_label == "SEPTEMBER 2025"
    assert st.currency == "IDR"
    assert len(st.transactions) == 7
    assert [(t.tx_date.strftime("%d/%m"), t.amount, t.flag) for t in st.transactions] == [
        ("02/09", D("484370.00"), "DB"), ("02/09", D("233388.00"), "DB"), ("02/09", D("42765438.00"), "DB"),
        ("02/09", D("25000.00"), "DB"), ("30/09", D("30000.00"), "DB"), ("30/09", D("103035.09"), "CR"),
        ("30/09", D("20607.02"), "DB"),
    ]
    # Keterangan multi-baris digabung utuh (nomor referensi tidak dicantumkan di repo).
    assert all(t.description.startswith("BYR VIA E-BANKING 02/09 95051 PENERIMAAN NEGARA ")
               and len(t.description.split()[-1]) == 15 for t in st.transactions[:4])
    assert [t.description for t in st.transactions[4:]] == ["BIAYA ADM", "BUNGA", "PAJAK BUNGA"]

    r = reconcile(st)
    assert r.blocking_failures == []
    assert r.running_balances == [
        D("292292822.51"), D("292059434.51"), D("249293996.51"), D("249268996.51"),
        D("249238996.51"), D("249342031.60"), D("249321424.58"),
    ]
