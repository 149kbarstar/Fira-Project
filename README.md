# Fira – Personal Financial Reconciliation System

Mengubah E-Statement bank (PDF) menjadi data transaksi terstruktur, memvalidasi
saldo, mengategorikan transaksi, lalu mengekspornya ke Google Sheets. Status: **Fase 2**
(upload → parsing → rekonsiliasi → kategorisasi → export Google Sheets + dashboard).

Format yang didukung: **E-Statement BCA – Laporan Mutasi Rekening** (diuji pada
Rekening Giro), PDF digital. OCR tidak diperlukan untuk format ini.

## Struktur

```
backend/   Python FastAPI: parser PDF, rekonsiliasi, database, ekspor Google Sheets
frontend/  Next.js: dashboard, upload, review transaksi & exception, review kategori,
           kategori & rules, ekspor, pengaturan
```

## Menjalankan secara lokal

Backend (Python 3.11+):

```bash
cd backend && python3 -m venv ../.venv && . ../.venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
cp backend/.env.example backend/.env
```

```bash
cd backend && ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend (Node 20+), di terminal lain:

```bash
cd frontend && npm install && npm run dev
```

Buka http://localhost:3000. Tanpa konfigurasi tambahan, upload dan rekonsiliasi
sudah berjalan dengan database SQLite lokal (`backend/storage/`). Ekspor ke
Google Sheets membutuhkan langkah di bawah.

## Menghubungkan Google Sheets

1. Di Google Cloud Console, buat project, aktifkan **Google Sheets API**.
2. Atur **OAuth consent screen** (tipe External, tambahkan email Anda sebagai test user).
3. Buat **OAuth client ID** tipe *Web application* dengan Authorized redirect URI
   `http://localhost:8000/api/google/callback`.
4. Isi `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, dan `APP_SECRET_KEY` di `backend/.env`.
   Buat `APP_SECRET_KEY` dengan:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
5. Jalankan ulang backend, buka menu **Pengaturan → Hubungkan akun Google**.

Izin yang diminta hanya `drive.file`: aplikasi hanya dapat membuka spreadsheet yang
dibuatnya sendiri. Token disimpan terenkripsi di database; password Google tidak
pernah diminta.

Ekspor pertama **membuat spreadsheet baru**. Ekspor berikutnya memakai spreadsheet yang sama.

## Isi Google Sheets

| Worksheet | Isi |
|---|---|
| `Rek <no rekening>` | Satu worksheet per rekening. Replika statement: Tanggal · Keterangan · CBG · Mutasi · CR/DB · Saldo · Hal. Setiap periode ditumpuk berurutan, masing-masing dengan baris SALDO AWAL dan ringkasan rekonsiliasi. |
| `Transaction` | Satu baris per transaksi; Debit dan Kredit di kolom terpisah; Transaction ID dan Statement ID; Kategori dan Subkategori. |
| `Categorization` | Satu baris per transaksi: Normalized Description, kategori, metode (Rule / Histori / Saran AI / Manual), skor, status review, catatan. |
| `Saldo` | Satu baris per statement: saldo awal, mutasi CR/DB dan jumlahnya, saldo akhir, saldo akhir hitung, selisih, status. |

Aturan isi:

- **Saldo terisi di setiap transaksi.** BCA hanya mencetak saldo di sebagian baris.
  Sistem menghitung saldo baris demi baris dan mencocokkannya dengan setiap saldo
  yang dicetak bank.
- **Keterangan** = seluruh teks keterangan BCA digabung dalam satu sel, satu baris, tanpa diubah.
- **Flag CR** diisi eksplisit (di PDF, kredit tidak diberi tanda).
- Tanggal ditulis sebagai tanggal (format `dd/mm/yyyy`), nominal sebagai angka.
- Worksheet yang dikelola aplikasi **ditulis ulang penuh** dari database pada setiap
  ekspor, sehingga ekspor ulang tidak pernah menggandakan baris. Jangan menambah
  data manual di worksheet tersebut; buat worksheet lain jika perlu.
- Hanya statement berstatus **Reconciled** yang diekspor.

## Rekonsiliasi

Setiap statement diperiksa:

- Total dan jumlah transaksi CR/DB terbaca = ringkasan bank
- Ringkasan bank: Saldo Awal + CR − DB = Saldo Akhir
- Saldo berjalan cocok di setiap titik saldo yang dicetak bank
- Saldo akhir hasil hitung = saldo akhir bank
- Tanggal transaksi dalam periode; halaman lengkap (1/N … N/N)
- Baris identik berurutan → peringatan (tidak memblokir; bisa sah)

Jika ada yang gagal, status menjadi **Requires Review**. Sistem tidak pernah membuat
adjustment untuk menyeimbangkan saldo. Exception bisa diterima secara eksplisit dengan
alasan; penerimaan tercatat di audit log dan tetap terlihat di spreadsheet.

Status: `uploaded → processing → requires_review | reconciled → exported`, atau `failed`.

## Kategorisasi (Fase 2)

Setiap transaksi dikategorikan saat upload, dengan urutan:

1. **Rule** (halaman *Kategori & Rules*): mengandung / diawali / sama persis / regex,
   dibatasi arah DB/CR, prioritas kecil diperiksa dulu. Hasilnya langsung *Otomatis*.
2. **Histori persis**: keterangan ternormalisasi yang sama pernah **Anda setujui**.
   Jika histori konsisten → *Otomatis*; jika pernah disetujui ke kategori berbeda → *Perlu Review*.
3. **Histori mirip** (skor 0–100%): ≥ 95% dengan minimal 2 persetujuan konsisten → *Otomatis*;
   ≥ 80% → *Perlu Review*; di bawahnya → *Uncategorized*.
4. **Saran AI** (opsional, manual): selalu masuk *Perlu Review*, ambang keyakinan 80%.

Catatan desain:

- Rule diperiksa **sebelum** histori (PRD menaruh histori lebih dulu). Dengan begitu rule
  yang baru Anda buat langsung berlaku, tidak kalah oleh persetujuan lama.
- Histori hanya berasal dari transaksi yang **Anda setujui**, bukan dari hasil otomatis,
  supaya kesalahan rule tidak "mengajari" sistem.
- Transaksi yang sudah Anda setujui **tidak pernah diubah otomatis**. Menambah, mengubah,
  atau menghapus rule mengategorikan ulang sisanya.
- Normalized Description membuang nomor referensi, tanggal, dan nominal yang tertanam di
  keterangan BCA (mis. `BYR VIA E-BANKING 02/09 95051 PENERIMAAN NEGARA 0000…` →
  `BYR VIA E-BANKING PENERIMAAN NEGARA`). Rule dicocokkan ke keterangan asli maupun versi ini.
- Saat Anda mengoreksi kategori, aplikasi menawarkan rule dari keterangan tersebut.
- Di Google Sheets, kolom Kategori hanya berisi kategori final (Otomatis/Disetujui).
  Saran yang belum direview ditulis "Uncategorized"; sarannya terlihat di worksheet `Categorization`.

Master kategori dan rule awal (bisa diubah):

- Pendapatan (CR): Penjualan / Pendapatan Usaha, Pendapatan Bunga, Pendapatan Lain-lain
- Beban (DB): Pajak, Pajak Bunga, Biaya Bank, Gaji & Tunjangan, Pembayaran Supplier,
  Operasional, Sewa, Utilitas, Beban Lain-lain
- Transfer & Kas: Transfer Antar Rekening, Setoran Tunai, Penarikan Tunai
- Rule: `BIAYA ADM` → Biaya Bank; `PAJAK BUNGA` → Pajak Bunga; `BUNGA` (CR) → Pendapatan Bunga;
  `PENERIMAAN NEGARA` (DB) → Pajak. Pembayaran ke Penerimaan Negara (MPN) diasumsikan pajak;
  ubah jika di perusahaan Anda juga dipakai untuk PNBP/bea lain.

### Saran AI (opsional)

Mati secara default. Untuk mengaktifkan, isi di `backend/.env`:

```
AI_SUGGESTIONS_ENABLED=true
AI_MODEL=claude-opus-5-5
```

Lalu sediakan kredensial Anthropic di mesin backend:

```bash
ant auth login
```

Atau isi `ANTHROPIC_API_KEY`. Saran hanya diminta saat Anda menekan **Minta saran AI**
di halaman Review, untuk transaksi Uncategorized. Data yang dikirim hanya keterangan
ternormalisasi, arah DB/CR, dan daftar kategori; nomor rekening, nama pemilik rekening,
nominal, tanggal, dan ID transaksi tidak dikirim.

## Pengujian

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

Test memakai PDF sintetis yang meniru layout BCA (termasuk multi-halaman, transfer
masuk, dan keterangan yang terpotong antarhalaman), Google Sheets palsu di memori,
dan validasi request terhadap skema resmi Sheets API v4.

E-Statement asli **tidak disimpan di repo**. Untuk menguji dengan file asli:

```bash
cd backend && FIRA_SAMPLE_PDF=/path/ke/statement.pdf ../.venv/bin/python -m pytest -q tests/test_real_sample.py
```

## Deploy (belum dilakukan)

- Database: isi `DATABASE_URL` dengan Postgres Supabase (`postgresql+psycopg://…`).
- Login: set `AUTH_MODE=supabase` dan `SUPABASE_URL` (atau `SUPABASE_JWT_SECRET`).
  Backend sudah memverifikasi JWT Supabase; halaman login di frontend belum ada (Fase 3),
  jadi saat ini jalankan dengan `AUTH_MODE=none` hanya di komputer sendiri.
- Ubah `GOOGLE_REDIRECT_URI` dan `FRONTEND_URL` ke domain produksi.

## Belum termasuk (fase berikutnya)

- Login di frontend, monitoring, kebijakan retensi file – Fase 3
- Bank/format lain, OCR untuk PDF hasil scan
