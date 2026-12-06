/* Google Picker: memilih spreadsheet yang sudah ada dengan scope drive.file.
   File yang dipilih lewat Picker otomatis memberi izin kepada aplikasi untuk file itu saja. */

import type { PickerConfig } from "@/lib/api";

/* eslint-disable @typescript-eslint/no-explicit-any */
declare global {
  interface Window { gapi?: any; google?: any }
}

let loading: Promise<void> | null = null;

function loadPicker(): Promise<void> {
  if (loading) return loading;
  loading = new Promise((resolve, reject) => {
    const done = () => window.gapi.load("picker", { callback: () => resolve(), onerror: () => reject(new Error("Google Picker gagal dimuat.")) });
    if (window.gapi) return done();
    const s = document.createElement("script");
    s.src = "https://apis.google.com/js/api.js";
    s.async = true;
    s.onload = done;
    s.onerror = () => { loading = null; reject(new Error("Script Google tidak dapat dimuat (cek koneksi/ad-blocker).")); };
    document.head.appendChild(s);
  });
  return loading;
}

/** Membuka Picker; resolve dengan ID spreadsheet, atau null jika dibatalkan. */
export async function pickSpreadsheet(cfg: PickerConfig): Promise<string | null> {
  await loadPicker();
  const g = window.google.picker;
  return new Promise((resolve) => {
    const view = new g.DocsView(g.ViewId.SPREADSHEETS).setMode(g.DocsViewMode.LIST).setIncludeFolders(true);
    const picker = new g.PickerBuilder()
      .addView(view)
      .setOAuthToken(cfg.access_token)
      .setDeveloperKey(cfg.api_key)
      .setAppId(cfg.app_id)
      .setTitle("Pilih spreadsheet tujuan")
      .setCallback((data: any) => {
        if (data.action === g.Action.PICKED) resolve(data.docs?.[0]?.id ?? null);
        else if (data.action === g.Action.CANCEL) resolve(null);
      })
      .build();
    picker.setVisible(true);
  });
}
