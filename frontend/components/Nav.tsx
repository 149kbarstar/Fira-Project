"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const ITEMS = [
  { href: "/", label: "Dashboard" },
  { href: "/upload", label: "Upload E-Statement" },
  { href: "/statements", label: "Transaksi & Rekonsiliasi" },
  { href: "/review", label: "Review Kategori" },
  { href: "/categories", label: "Kategori & Rules" },
  { href: "/export", label: "Export Google Sheets" },
  { href: "/settings", label: "Pengaturan" },
];

export default function Nav() {
  const path = usePathname();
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
    </nav>
  );
}
