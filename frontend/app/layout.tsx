import type { Metadata } from "next";
import AuthGate from "@/components/AuthGate";
import Nav from "@/components/Nav";
import "./globals.css";

export const metadata: Metadata = {
  title: "Fira Recon",
  description: "Rekonsiliasi E-Statement bank ke Google Sheets",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="id">
      <body>
        <AuthGate>
          <div className="shell">
            <Nav />
            <main>{children}</main>
          </div>
        </AuthGate>
      </body>
    </html>
  );
}
