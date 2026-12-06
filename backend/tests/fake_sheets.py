"""Google Sheets palsu di memori: menyimpan nilai per worksheet seperti API asli."""

from __future__ import annotations

import copy
import re


class FakeSheets:
    def __init__(self):
        self.books: dict[str, dict] = {}
        self.calls: list[str] = []
        self.fail_next_values_update = False
        self.requests: list[dict] = []  # semua request batchUpdate yang diterima
        self.input_options: list[str] = []
        self._next_sheet_id = 100

    def _sheet(self, title):
        self._next_sheet_id += 1
        return {"properties": {"sheetId": self._next_sheet_id, "title": title, "index": 0},
                "conditionalFormats": [], "values": []}

    def create_spreadsheet(self, title, sheet_titles):
        self.calls.append("create")
        sid = f"sheet-{len(self.books) + 1}"
        self.books[sid] = {"title": title, "sheets": [self._sheet(t) for t in sheet_titles]}
        return {"spreadsheetId": sid, "spreadsheetUrl": f"https://docs.google.com/spreadsheets/d/{sid}/edit"}

    def get_spreadsheet(self, spreadsheet_id):
        self.calls.append("get")
        if spreadsheet_id not in self.books:
            err = Exception("not found")
            err.resp = type("R", (), {"status": 404})()
            raise err
        book = self.books[spreadsheet_id]
        return {
            "spreadsheetId": spreadsheet_id,
            "spreadsheetUrl": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
            "properties": {"title": book["title"]},
            "sheets": [{"properties": dict(s["properties"]), "conditionalFormats": list(s["conditionalFormats"])}
                       for s in book["sheets"]],
        }

    def _by_id(self, sid, sheet_id):
        return next(s for s in self.books[sid]["sheets"] if s["properties"]["sheetId"] == sheet_id)

    def batch_update(self, spreadsheet_id, requests):
        self.calls.append("batch_update")
        book = self.books[spreadsheet_id]
        self.requests += requests
        for r in requests:
            if "addSheet" in r:
                book["sheets"].append(self._sheet(r["addSheet"]["properties"]["title"]))
            elif "updateSheetProperties" in r and r["updateSheetProperties"]["fields"] == "index":
                props = r["updateSheetProperties"]["properties"]
                sheet = self._by_id(spreadsheet_id, props["sheetId"])
                book["sheets"].remove(sheet)
                book["sheets"].insert(props["index"], sheet)
            elif "addConditionalFormatRule" in r:
                sheet_id = r["addConditionalFormatRule"]["rule"]["ranges"][0]["sheetId"]
                self._by_id(spreadsheet_id, sheet_id)["conditionalFormats"].append(r["addConditionalFormatRule"]["rule"])
            elif "deleteConditionalFormatRule" in r:
                self._by_id(spreadsheet_id, r["deleteConditionalFormatRule"]["sheetId"])["conditionalFormats"].pop(0)
            elif "updateCells" in r and "rows" in r["updateCells"]:
                sheet = self._by_id(spreadsheet_id, r["updateCells"]["start"]["sheetId"])
                sheet["values"] = [[r["updateCells"]["rows"][0]["values"][0]["userEnteredValue"]["stringValue"]]]
        return {}

    def _title(self, a1):
        m = re.match(r"^'((?:[^']|'')*)'", a1)
        return m[1].replace("''", "'")

    def values_batch_clear(self, spreadsheet_id, ranges):
        self.calls.append("clear")
        for a1 in ranges:
            title = self._title(a1)
            next(s for s in self.books[spreadsheet_id]["sheets"] if s["properties"]["title"] == title)["values"] = []
        return {}

    @staticmethod
    def _col(letters):
        n = 0
        for ch in letters:
            n = n * 26 + ord(ch) - 64
        return n - 1

    def _start(self, a1):
        """(indeks baris, indeks kolom) dari bagian sel pertama pada rentang A1, 0-based."""
        m = re.search(r"!([A-Z]+)(\d+)", a1)
        return int(m[2]) - 1, self._col(m[1])

    def values_batch_update(self, spreadsheet_id, data, value_input_option="RAW"):
        self.calls.append("values_update")
        self.input_options.append(value_input_option)
        if self.fail_next_values_update:
            self.fail_next_values_update = False
            raise RuntimeError("koneksi terputus")
        for d in data:
            title = self._title(d["range"])
            sheet = next(s for s in self.books[spreadsheet_id]["sheets"] if s["properties"]["title"] == title)
            r0, c0 = self._start(d["range"])
            grid = sheet["values"]
            for i, row in enumerate(copy.deepcopy(d["values"])):
                while len(grid) <= r0 + i:
                    grid.append([])
                line = grid[r0 + i]
                while len(line) < c0 + len(row):
                    line.append("")
                line[c0:c0 + len(row)] = row
        return {}

    def values_get(self, spreadsheet_id, a1_range):
        self.calls.append("values_get")
        title = self._title(a1_range)
        sheet = next(s for s in self.books[spreadsheet_id]["sheets"] if s["properties"]["title"] == title)
        r0, c0 = self._start(a1_range)
        m = re.search(r"!([A-Z]+)\d+:([A-Z]+)", a1_range)
        c1 = self._col(m[2]) + 1 if m else None
        out = [[("" if c == "" else c) for c in row[c0:c1]] for row in sheet["values"][r0:]]
        while out and not any(str(c) != "" for c in out[-1]):
            out.pop()  # Sheets API membuang baris kosong di ujung
        return out

    def add_user_spreadsheet(self, sid, title, sheets: dict[str, list[list]]):
        """Spreadsheet milik pengguna yang sudah berisi data (untuk test pilih spreadsheet)."""
        self.books[sid] = {"title": title, "sheets": []}
        for t, values in sheets.items():
            sh = self._sheet(t)
            sh["values"] = copy.deepcopy(values)
            self.books[sid]["sheets"].append(sh)

    def values(self, spreadsheet_id, title):
        return next(s for s in self.books[spreadsheet_id]["sheets"] if s["properties"]["title"] == title)["values"]

    def titles(self, spreadsheet_id):
        return [s["properties"]["title"] for s in self.books[spreadsheet_id]["sheets"]]
