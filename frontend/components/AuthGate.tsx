"use client";

import type { Session } from "@supabase/supabase-js";
import { useEffect, useState } from "react";
import { supabase } from "@/lib/supabase";

/**
 * Jika Supabase dikonfigurasi, seluruh aplikasi hanya tampil setelah login.
 * Tanpa konfigurasi (mode lokal), anak komponen langsung ditampilkan.
 */
export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null | undefined>(supabase ? undefined : null);

  useEffect(() => {
    if (!supabase) return;
    supabase.auth.getSession().then(({ data }) => setSession(data.session));
    const { data } = supabase.auth.onAuthStateChange((_e, s) => setSession(s));
    return () => data.subscription.unsubscribe();
  }, []);

  if (!supabase) return <>{children}</>;
  if (session === undefined) return <div className="login"><p className="muted">Memeriksa sesi…</p></div>;
  if (!session) return <LoginForm />;
  return <>{children}</>;
}

function LoginForm() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const signIn = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const { error } = await supabase!.auth.signInWithPassword({ email: email.trim(), password });
    if (error) setError("Email atau kata sandi salah.");
    setBusy(false);
  };

  const magicLink = async () => {
    setBusy(true);
    setError(null);
    const { error } = await supabase!.auth.signInWithOtp({
      email: email.trim(),
      options: { shouldCreateUser: false, emailRedirectTo: window.location.origin },
    });
    if (error) setError("Link login tidak dapat dikirim. Pastikan email sudah terdaftar.");
    else setInfo("Link login sudah dikirim. Buka email Anda di perangkat ini.");
    setBusy(false);
  };

  return (
    <div className="login">
      <form className="panel" onSubmit={signIn}>
        <h1>Fira Recon</h1>
        <p className="sub">Masuk untuk mengakses data rekening.</p>
        {error && <div className="alert err">{error}</div>}
        {info && <div className="alert okay">{info}</div>}
        <label>Email<input type="email" autoComplete="username" required value={email}
          onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Kata sandi<input type="password" autoComplete="current-password" value={password}
          onChange={(e) => setPassword(e.target.value)} /></label>
        <button className="btn" disabled={busy || !email || !password}>Masuk</button>
        <button type="button" className="btn ghost" disabled={busy || !email} onClick={magicLink}>
          Kirim link login ke email
        </button>
        <p className="muted" style={{ fontSize: 12 }}>
          Akun dibuat oleh admin di Supabase; pendaftaran mandiri tidak tersedia.
        </p>
      </form>
    </div>
  );
}
