"""Validasi bentuk request batchUpdate terhadap skema resmi Sheets API v4.

Skema diambil dari dokumen discovery yang dibundel google-api-python-client,
jadi test ini berjalan tanpa akses jaringan. Fake Sheets di test lain tidak
memeriksa nama field; test ini menangkap salah ketik nama field/request.
"""

from __future__ import annotations

import json
import os

import googleapiclient

from app.export.layout import build_workbook
from app.export.sheets import format_requests
from app.services import ingest_pdf
from tests.fixtures.bca_pdf import make_statement_pdf, sample_like_rows

DOC = json.load(open(os.path.join(
    os.path.dirname(googleapiclient.__file__), "discovery_cache", "documents", "sheets.v4.json")))
SCHEMAS = DOC["schemas"]


def _check(value, schema: dict, path: str, errors: list[str]) -> None:
    if "$ref" in schema:
        schema = SCHEMAS[schema["$ref"]]
    t = schema.get("type")
    if t == "object" and "properties" in schema:
        if not isinstance(value, dict):
            errors.append(f"{path}: harus object")
            return
        for k, v in value.items():
            if k not in schema["properties"]:
                errors.append(f"{path}.{k}: field tidak dikenal")
            else:
                _check(v, schema["properties"][k], f"{path}.{k}", errors)
    elif t == "array":
        if not isinstance(value, list):
            errors.append(f"{path}: harus array")
            return
        for i, item in enumerate(value):
            _check(item, schema["items"], f"{path}[{i}]", errors)
    elif t == "integer" and not isinstance(value, int):
        errors.append(f"{path}: harus integer")
    elif t == "string" and "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: nilai {value!r} tidak valid")


def test_format_requests_match_official_schema(session, tmp_path):
    opening, rows = sample_like_rows()
    pdf = make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening)
    st = ingest_pdf(session, "s.pdf", pdf.read_bytes())
    errors: list[str] = []
    for i, spec in enumerate(build_workbook([st])):
        for j, req in enumerate(format_requests(spec, sheet_id=10 + i, existing_cf_count=2)):
            _check(req, {"$ref": "Request"}, f"sheet{i}.req{j}", errors)
    assert errors == []


def test_add_sheet_and_create_bodies_match_schema():
    errors: list[str] = []
    _check({"addSheet": {"properties": {"title": "Rek 1"}}}, {"$ref": "Request"}, "addSheet", errors)
    _check({"properties": {"title": "X", "locale": "en_US"}, "sheets": [{"properties": {"title": "Saldo"}}]},
           {"$ref": "Spreadsheet"}, "create", errors)
    assert errors == []
