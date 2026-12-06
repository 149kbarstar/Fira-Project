# Fira – Personal Financial Reconciliation System

Mengubah E-Statement bank (PDF) menjadi data transaksi terstruktur, memvalidasi
saldo, mengategorikan transaksi, lalu mengekspornya ke Google Sheets. Status: **Fase 3**
(upload → parsing → rekonsiliasi → kategorisasi → export Google Sheets, dashboard,
audit log, monitoring, login, enkripsi, dan retensi file).

Format yang didukung: **E-Statement BCA – Laporan Mutasi Rekening** (diuji pada
Rekening Giro), PDF digital. OCR tidak diperlukan untuk format ini.

## Struktur

```
backend/   Python FastAPI: parser PDF, rekonsiliasi, database, ekspor Google Sheets
frontend/  Next.js: dashboard, upload, review transaksi & exception, review kategori,
           kategori & rules, ekspor, audit log, status sistem, pengaturan, login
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

Worksheet bawaan (urutan, nama tab, dan kolomnya bisa diubah di menu **Pemetaan Sheet**):

| Worksheet | Isi |
|---|---|
| `Rek <no rekening>` | Satu worksheet per rekening. Replika statement: Tanggal · Keterangan · CBG · Mutasi · CR/DB · Saldo · Hal. Setiap periode ditumpuk berurutan, masing-masing dengan baris SALDO AWAL dan ringkasan rekonsiliasi. Kolom tetap; yang bisa diubah hanya awalan nama tab. |
| `Transaction` | Satu baris per transaksi; Debit dan Kredit di kolom terpisah; Transaction ID, Statement ID, Kategori, Subkategori. |
| `Categorization` | Satu baris per transaksi: Normalized Description, kategori, metode (Rule / Histori / Saran AI / Manual), skor, status review, catatan. |
| `Saldo Awal` | Saldo awal per statement/periode. |
| `Saldo Akhir` | Saldo akhir bank, saldo akhir hasil hitung, selisih, dan status per statement/periode. |
| `Mutasi DR` | Hanya transaksi debit. |
| `Mutasi CR` | Hanya transaksi kredit. |
| `Saldo` | Ringkasan per statement: saldo awal, mutasi CR/DB dan jumlahnya, saldo akhir, saldo akhir hitung, selisih, status. Bisa dimatikan jika sudah cukup dengan Saldo Awal/Akhir. |

### Pemetaan Sheet

Untuk setiap worksheet tabel, Anda bisa mengaktifkan/mematikannya, mengganti nama tab,
mengatur urutan tab, serta memilih kolom, urutan kolom, dan judul kolomnya. Data yang tersedia:

- Transaksi: Transaction ID, Statement ID, No. Rekening, Nama Rekening, Periode, Tanggal,
  Keterangan, Normalized Description, CBG, Mutasi, Debit, Kredit, CR/DB, Saldo, Saldo Dicetak Bank,
  Hal., Status Statement, Kategori, Subkategori, Metode, Skor, Status review, Catatan, File.
- Statement: Statement ID, No. Rekening, Nama, Bank, Produk, Cabang, Mata Uang, Periode, Tanggal
  Awal/Akhir, Saldo Awal, Mutasi CR/DB dan jumlahnya, Saldo Akhir, Saldo Akhir Hitung, Selisih,
  Status, File, Jml Halaman.

Mengubah pemetaan membuat ekspor berikutnya menulis ulang spreadsheet.

### Spreadsheet tujuan

Di halaman Export, pilih salah satu:

- **Dibuat oleh Fira** (bawaan): spreadsheet baru dibuat saat ekspor pertama.
- **Pilih dari Google Drive**: memakai spreadsheet yang sudah ada lewat Google Picker. Isi
  `GOOGLE_PICKER_API_KEY` dan `GOOGLE_PROJECT_NUMBER` di `backend/.env`, lalu aktifkan
  "Google Picker API" di proyek Google Cloud.
- **Tempel URL**: hanya berhasil untuk spreadsheet yang sudah boleh diakses Fira (dibuat Fira, atau
  pernah dipilih lewat Picker). Izin Google yang diminta tetap `drive.file`, jadi Fira tidak bisa membuka
  file lain di Drive Anda.

Aturan saat menulis ke spreadsheet yang sudah ada:

- Fira mencatat worksheet yang ia tulis di setiap spreadsheet. Hanya worksheet itu yang dikosongkan
  dan ditulis ulang; worksheet lain milik Anda tidak disentuh.
- Jika nama worksheet di pemetaan sama dengan worksheet milik Anda, ekspor berhenti dan meminta
  konfirmasi sebelum menimpanya. Halaman Export menampilkan status setiap worksheet sebelum ekspor:
  dibuat baru, ditulis ulang, akan ditimpa, atau tidak disentuh.
- Worksheet Fira yang tidak dipakai lagi (dimatikan atau diganti nama) tidak dihapus. Isinya
  dikosongkan dan diberi catatan; Anda bisa menghapusnya sendiri.

### Buku kas format CDN (tambah di bawah)

Worksheet **Buku kas (format CDN)** meniru tab `CDN 441`: baris 1 dibiarkan, judul kolom di baris 2,
data mulai baris 3. Nonaktif secara bawaan; aktifkan di Pemetaan Sheet, isi nama tab dan **nomor rekening**
(wajib bila ada lebih dari satu rekening, karena kolom BALANCE adalah satu rantai).

- Fira hanya menulis kolom A–G (YYYY, MMM, DATE, DESCRIPTION, CBG kosong, TRANSACTION AMOUNT, CR/DB) dan
  rumus H (BALANCE) dan J (INCOME / OUTCOME). Kolom I, K–Z (R dan S hanya judul) (isian manual dan milik pengguna) tidak
  pernah ditulis.
- Hanya **menambah baris di bawah**; tab tidak pernah dikosongkan atau ditimpa, dan tidak memicu konfirmasi
  timpa. Transaksi yang sudah ada di sheet (tahun, bulan, tanggal, nominal, dan CR/DB sama) dilewati, jadi
  ekspor ulang atau mengunggah PDF bulan lama tidak menggandakan baris.
- Tab yang sudah ada harus punya judul YYYY/MMM/DATE/DESCRIPTION/…/TRANSACTION AMOUNT/CR/DB di baris 2;
  jika tidak, Fira berhenti tanpa menulis apa pun.
- Kolom K (Category) dan M (SubCategory) diisi kategori sistem (induk dan anak di master kategori), termasuk
  saran AI yang belum disetujui; kosong bila tidak terkategori. Kolom L dan N–S tetap kosong (hanya judul).
- Bulan berikutnya otomatis melanjutkan nomor baris dan rantai BALANCE di bawah bulan sebelumnya, di
  spreadsheet yang sama.
- Baris baru mendapat dropdown di I, J, K, M (daftar dari spreadsheet Anda, ada di `app/export/ledger.py`);
  kolom L (Kategori Manual) sengaja tanpa dropdown.
- Tab baru dibuat dengan warna judul, kolom beku, dan kolom T–Z tersembunyi seperti aslinya.
- Keterangan ditulis satu baris (PDF BCA tidak menyimpan pemisah baris), berbeda dari tab asli yang
  memakai beberapa baris.

Aturan isi:

- **Saldo terisi di setiap transaksi.** BCA hanya mencetak saldo di sebagian baris.
  Sistem menghitung saldo baris demi baris dan mencocokkannya dengan setiap saldo
  yang dicetak bank.
- **Keterangan** = seluruh teks keterangan BCA digabung dalam satu sel, satu baris, tanpa diubah.
- **Flag CR** diisi eksplisit (di PDF, kredit tidak diberi tanda).
- Tanggal ditulis sebagai tanggal (format `dd/mm/yyyy`), nominal sebagai angka.
- Worksheet milik Fira **ditulis ulang penuh** dari database pada setiap ekspor, sehingga
  ekspor ulang tidak pernah menggandakan baris. Jangan menambah data manual di worksheet tersebut;
  buat worksheet lain jika perlu.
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

Mati secara default. Jika diaktifkan, AI dijalankan **otomatis saat upload** untuk transaksi yang belum
terpetakan oleh rule atau histori, dan hasilnya langsung dipakai di kolom K/M buku kas tanpa menunggu
persetujuan; checker memvalidasinya sesudahnya di spreadsheet. Kegagalan AI tidak menggagalkan upload
(kategori dibiarkan kosong). Master kategori bawaan di atas hanya terisi jika `SEED_DEFAULT_CATEGORIES=true`;
secara default master kosong dan diisi di halaman Kategori (induk → kolom K, anak → kolom M, juga menjadi
isi dropdown K dan M untuk baris baru; selama master kosong dipakai daftar dari spreadsheet Anda).
 Untuk mengaktifkan, isi di `backend/.env`:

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

## Keamanan, audit, dan monitoring (Fase 3)

**Login.** Isi `NEXT_PUBLIC_SUPABASE_URL` dan `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` di
`frontend/.env.local`, dan di `backend/.env`:

```
AUTH_MODE=supabase
SUPABASE_URL=https://<project-ref>.supabase.co
ALLOWED_EMAILS=anda@perusahaan.co.id
APP_SECRET_KEY=<kunci Fernet>
```

- Semua endpoint `/api/*` wajib membawa JWT Supabase, kecuali `/api/health` (hanya `{"ok": true}`)
  dan callback OAuth Google (dilindungi parameter `state`). Ada test yang memeriksa setiap route.
- `ALLOWED_EMAILS` membatasi siapa yang boleh masuk, karena JWT yang valid saja belum
  berarti akun itu berwenang. Matikan pendaftaran mandiri di Supabase (Authentication → Sign In / Providers),
  lalu buat akun lewat dashboard Supabase.
- Halaman login mendukung email + kata sandi atau link login lewat email.
- Pada `AUTH_MODE=supabase`, backend **menolak berjalan** jika `APP_SECRET_KEY` atau kunci verifikasi JWT kosong.
  Dokumentasi API (`/api/docs`) hanya tersedia pada mode lokal.

**Data tersimpan.**

- PDF asli dienkripsi (Fernet: AES-128-CBC + HMAC-SHA256) dengan `APP_SECRET_KEY` sebelum ditulis
  ke disk. Nama file berupa hash, bukan nama asli. PDF bisa diunduh lagi dari halaman detail statement
  (tercatat di audit log). Jangan mengganti `APP_SECRET_KEY` setelah dipakai.
- Token Google disimpan terenkripsi dengan kunci yang sama.
- Database Supabase Postgres sudah terenkripsi saat tersimpan; aktifkan backup harian di Supabase.

**Retensi PDF** (Pengaturan → Retensi PDF asli). PDF asli dihapus N hari setelah statement
diekspor. Pemeriksaan berjalan setiap backend dijalankan, atau lewat tombol "Hapus sekarang".
Data transaksi, rekonsiliasi, kategori, sidik file (SHA-256), dan audit log tetap disimpan.
Statement yang belum diekspor tidak pernah dihapus otomatis. Default: disimpan tanpa batas waktu.

**Audit log** (menu Audit Log). Mencatat upload, penggantian, dan penghapusan statement;
exception yang diterima; perubahan kategori, rule, dan persetujuan; ekspor; unduhan PDF; penghapusan
karena retensi; serta perubahan pengaturan. Setiap catatan menyimpan pelakunya (email login,
`local`, atau `system`).

**Monitoring** (menu Status Sistem).

- Pemeriksaan: database, folder penyimpanan, enkripsi, mode login, HTTPS, Google, dan retensi.
- Jumlah error, statement gagal, dan ekspor gagal; daftar error terbaru.
- Setiap request mendapat `X-Request-ID`. Error tak terduga dibalas 500 berisi kode referensi saja,
  tanpa detail internal. Detailnya dicatat di tabel `error_events` dan di log server.
- Token, JWT, kunci API, dan parameter OAuth disensor sebelum masuk log maupun `error_events`.
- `/api/health` mengecek koneksi database dan bisa dipakai untuk uptime monitor.

**Header keamanan.** Semua respons membawa `nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer`, dan `Cache-Control: no-store` untuk API. HSTS dikirim di balik HTTPS.

## Deploy

1. Database: isi `DATABASE_URL` dengan Postgres Supabase (`postgresql+psycopg://…`).
2. Backend (mis. Cloud Run / Render / Fly): set variabel di atas, `FRONTEND_URL=https://…`, dan
   `GOOGLE_REDIRECT_URI=https://<backend>/api/google/callback`. `STORAGE_DIR` harus berupa volume
   persisten.
3. Frontend (Vercel): `NEXT_PUBLIC_API_URL=https://<backend>` dan variabel Supabase.
4. Buka **Status Sistem**: semua pemeriksaan harus ✓, kecuali yang memang sengaja dimatikan.

## Belum termasuk

- OCR untuk PDF hasil scan (tidak diperlukan: E-Statement BCA berupa PDF digital)
- Bank/format lain
