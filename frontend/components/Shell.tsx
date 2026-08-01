"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type Me } from "@/lib/api";

const LINKS = [
  { href: "/chat", label: "Tutor" },
  { href: "/inbox", label: "Inbox" },
  { href: "/rooms", label: "Rooms" },
  { href: "/forums", label: "Communities" },
  { href: "/learning", label: "My learning" },
  { href: "/settings", label: "Settings" },
];

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [unread, setUnread] = useState(0);

  useEffect(() => {
    api<Me>("/auth/me").then(setMe).catch(() => {});
    const poll = () =>
      api<{ id: string }[]>("/notifications?unread=true")
        .then((n) => setUnread(n.length))
        .catch(() => {});
    poll();
    const iv = setInterval(poll, 30000);
    return () => clearInterval(iv);
  }, [pathname]);

  async function logout() {
    try { await api("/auth/logout", { method: "POST" }); } catch { /* ignore */ }
    router.push("/login");
  }

  return (
    <div className="shell">
      <nav className="nav">
        <div className="brand">co<span>learn</span></div>
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href}
            className={pathname.startsWith(l.href) ? "active" : ""}>
            {l.label}
            {l.href === "/inbox" && unread > 0 && (
              <span className="chip" style={{ marginLeft: "auto" }}>{unread}</span>
            )}
          </Link>
        ))}
        {me && (me.role === "admin" || me.role === "mod") && (
          <Link href="/admin" className={pathname.startsWith("/admin") ? "active" : ""}>
            Moderation
          </Link>
        )}
        <div className="spacer" />
        {me && (
          <div className="whoami">
            <div style={{ color: "var(--text-dim)", fontWeight: 600 }}>{me.handle}</div>
            {!me.email_verified && (
              <div style={{ color: "var(--amber)", marginTop: 4 }}>
                unverified — matching off
              </div>
            )}
            <button className="btn ghost sm" style={{ marginTop: 8 }} onClick={logout}>
              Log out
            </button>
          </div>
        )}
      </nav>
      <main className="main">{children}</main>
    </div>
  );
}
