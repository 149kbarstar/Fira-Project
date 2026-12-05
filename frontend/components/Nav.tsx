"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { supabase } from "@/lib/supabase";

const ITEMS = [
  { href: "/", label: "Dashboard" },
  { href: "/upload", label: "Upload E-Statement" },
  { href: "/statements", label: "Transaksi & Rekonsiliasi" },
  { href: "/review", label: "Review Kategori" },
  { href: "/categories", label: "Kategori & Rules" },
  { href: "/export", label: "Export Google Sheets" },
  { href: "/export/mapping", label: "Pemetaan Sheet" },
  { href: "/audit", label: "Audit Log" },
  { href: "/monitoring", label: "Status Sistem" },
  { href: "/settings", label: "Pengaturan" },
];

export default function Nav() {
  const path = usePathname();
  const [email, setEmail] = useState<string | null>(null);
  useEffect(() => {
    supabase?.auth.getUser().then(({ data }) => setEmail(data.user?.email ?? null));
  }, []);
  return (
    <nav className="nav">
      <div className="brand">
        Fira Recon<small>Rekonsiliasi E-Statement</small>
      </div>
      {ITEMS.map((i) => {
        // Item dengan awalan terpanjang yang cocok yang aktif (/export vs /export/mapping).
        const match = (h: string) => (h === "/" ? path === "/" : path === h || path.startsWith(h + "/"));
        const best = ITEMS.filter((x) => match(x.href)).sort((a, b) => b.href.length - a.href.length)[0];
        const on = best?.href === i.href;
        return (
          <Link key={i.href} href={i.href} className={on ? "on" : ""}>
            {i.label}
          </Link>
        );
      })}
      {supabase && (
        <div className="who">
          <small>{email}</small>
          <button className="btn ghost sm" onClick={() => supabase!.auth.signOut()}>Keluar</button>
        </div>
      )}
    </nav>
  );
}
