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
        const on = i.href === "/" ? path === "/" : path.startsWith(i.href);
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
