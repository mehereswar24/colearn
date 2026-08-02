"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, type Me } from "@/lib/api";
import { WsClient, type WsEvent } from "@/lib/ws";

type Notif = {
  id: string; type: string; payload: Record<string, unknown>;
  read_at: string | null; created_at: string;
};
type Toast = { id: number; title: string; body: string; href?: string };

const I = {
  chat: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>,
  inbox: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/></svg>,
  rooms: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>,
  forums: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>,
  learn: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 10v6M2 10l10-5 10 5-10 5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/></svg>,
  cog: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>,
  shield: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>,
  bell: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ width: 17, height: 17 }}><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>,
};

const LINKS = [
  { href: "/chat", label: "Chat", icon: I.chat },
  { href: "/inbox", label: "Inbox", icon: I.inbox },
  { href: "/rooms", label: "Rooms", icon: I.rooms },
  { href: "/forums", label: "Communities", icon: I.forums },
  { href: "/learning", label: "My learning", icon: I.learn },
  { href: "/settings", label: "Settings", icon: I.cog },
];

function notifText(n: Notif): { title: string; body: string; href: string } {
  const p = n.payload as Record<string, string> & { topics?: string[] };
  switch (n.type) {
    case "match_proposed":
      return { title: "New match proposal", body: (p.topics ?? []).join(", "), href: "/inbox" };
    case "group_match_proposed":
      return { title: "Group match proposal", body: (p.topics ?? []).join(", "), href: "/inbox" };
    case "live_match":
      return { title: "Someone's learning this right now", body: (p.topics ?? []).join(", "), href: "/inbox" };
    case "match_accepted":
      return { title: "Match accepted — room is open", body: "Say hi!", href: `/rooms/${p.room_id}` };
    case "dm_opened":
      return { title: `${p.from} started a DM`, body: "", href: `/rooms/${p.room_id}` };
    case "room_catchup":
      return { title: `Catch-up: ${p.name ?? "room"}`, body: String(p.summary ?? "").slice(0, 140), href: `/rooms/${p.room_id}` };
    case "thread_reply":
      return { title: "Reply in your thread", body: String(p.title ?? ""), href: `/threads/${p.thread_id}` };
    case "forum_activity":
      return { title: "New activity in a community", body: String(p.title ?? ""), href: `/threads/${p.thread_id}` };
    case "forum_suggested":
      return { title: "A community fits you", body: String(p.name ?? ""), href: "/forums" };
    case "moderation_warning":
      return { title: "Moderator notice", body: String(p.note ?? ""), href: "/settings" };
    default:
      return { title: n.type.replaceAll("_", " "), body: "", href: "/inbox" };
  }
}

type RecentSession = { id: string; title: string | null; incognito: boolean };

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [notifs, setNotifs] = useState<Notif[]>([]);
  const [recents, setRecents] = useState<RecentSession[]>([]);
  const [meta, setMeta] = useState<{ chat_model: string; local: boolean } | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const toastSeq = useRef(0);

  const [dark, setDark] = useState(false);
  const [chatSearch, setChatSearch] = useState("");
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    setDark(document.documentElement.classList.contains("dark"));
    try {
      setCollapsed(localStorage.getItem("colearn-sidebar") === "collapsed");
    } catch { /* ignore */ }
  }, []);

  function toggleCollapsed() {
    const next = !collapsed;
    setCollapsed(next);
    try {
      localStorage.setItem("colearn-sidebar", next ? "collapsed" : "open");
    } catch { /* ignore */ }
  }

  function refreshRecents() {
    api<RecentSession[]>("/sessions").then((s) => setRecents(s.slice(0, 30))).catch(() => {});
  }

  async function renameRecent(s: RecentSession) {
    const title = prompt("Rename chat", s.title ?? "");
    if (!title?.trim()) return;
    await api(`/sessions/${s.id}`, {
      method: "PATCH", body: JSON.stringify({ title: title.trim() }),
    });
    refreshRecents();
    router.push(`/chat?session=${s.id}`);
  }

  async function deleteRecent(s: RecentSession) {
    if (!confirm(`Delete "${s.title ?? "this chat"}"? This also removes its derived topics.`)) return;
    await api(`/sessions/${s.id}`, { method: "DELETE" });
    refreshRecents();
    router.push("/chat?new=1");
  }

  function toggleTheme() {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle("dark", next);
    try { localStorage.setItem("colearn-theme", next ? "dark" : "light"); } catch { /* ignore */ }
  }

  const unread = notifs.filter((n) => !n.read_at).length;

  function pushToast(title: string, body: string, href?: string) {
    const id = ++toastSeq.current;
    setToasts((prev) => [...prev.slice(-2), { id, title, body, href }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 7000);
  }

  useEffect(() => {
    api<Me>("/auth/me").then(setMe).catch(() => {});
    api<RecentSession[]>("/sessions").then((s) => setRecents(s.slice(0, 30))).catch(() => {});
    api<{ chat_model: string; local: boolean }>("/meta").then(setMeta).catch(() => {});
    const poll = () => api<Notif[]>("/notifications").then(setNotifs).catch(() => {});
    poll();
    const iv = setInterval(poll, 30000);

    const ws = new WsClient();
    const off = ws.on((e: WsEvent) => {
      if (e.t === "match") {
        pushToast("⚡ Live match", `Someone is exploring ${((e.topics as string[]) ?? []).join(", ")} right now — check your inbox.`, "/inbox");
        poll();
      } else if (e.t === "notify") {
        poll();
      }
    });
    ws.connect();
    return () => {
      clearInterval(iv);
      off();
      ws.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname]);

  async function openNotif(n: Notif) {
    setPanelOpen(false);
    if (!n.read_at) {
      api("/notifications/read", { method: "POST", body: JSON.stringify([n.id]) })
        .catch(() => {});
    }
    router.push(notifText(n).href);
  }

  async function markAll() {
    const ids = notifs.filter((n) => !n.read_at).map((n) => n.id);
    if (ids.length) {
      await api("/notifications/read", { method: "POST", body: JSON.stringify(ids) });
      setNotifs((prev) => prev.map((n) => ({ ...n, read_at: n.read_at ?? "now" })));
    }
  }

  async function logout() {
    try { await api("/auth/logout", { method: "POST" }); } catch { /* ignore */ }
    router.push("/login");
  }

  return (
    <div className="shell">
      <nav className={`nav ${collapsed ? "collapsed" : ""}`}>
        <div className="row" style={{ gap: 0 }}>
          <div className="brand grow">
            <span className="mark">✳</span>
            <span className="lbl">co<span style={{ color: "var(--accent)" }}>learn</span></span>
          </div>
          <button className="collapse-btn" onClick={toggleCollapsed}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
            {collapsed ? "⟩" : "⟨"}
          </button>
        </div>

        <div className="row" style={{ gap: 4 }}>
          <button className="newchat" style={{ marginBottom: 0 }}
            title="New chat"
            onClick={() => router.push("/chat?new=1")}>
            <span className="plus">+</span> <span className="lbl">New chat</span>
          </button>
          <button className="btn ghost sm lbl" style={{ flexShrink: 0 }}
            title="New private chat — never analyzed for topics, never used for matching, invisible to everyone but you."
            onClick={async () => {
              const s = await api<{ id: string }>("/sessions", {
                method: "POST", body: JSON.stringify({ incognito: true }),
              });
              router.push(`/chat?session=${s.id}`);
              refreshRecents();
            }}>
            🕶
          </button>
        </div>

        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} title={l.label}
            className={pathname.startsWith(l.href) ? "active" : ""}>
            {l.icon}<span className="lbl">{l.label}</span>
            {l.href === "/inbox" && unread > 0 && (
              <span className="count lbl" style={{
                marginLeft: "auto", background: "var(--accent)", color: "#fff",
                fontSize: 11, fontWeight: 700, padding: "1px 7px",
                borderRadius: 999 }}>{unread}</span>
            )}
          </Link>
        ))}
        {me && (me.role === "admin" || me.role === "mod") && (
          <Link href="/admin" title="Moderation"
            className={pathname.startsWith("/admin") ? "active" : ""}>
            {I.shield}<span className="lbl">Moderation</span>
          </Link>
        )}

        {!collapsed && recents.length > 0 && (
          <>
            <div className="section">Recents</div>
            <input className="input" placeholder="Search chats…" value={chatSearch}
              onChange={(e) => setChatSearch(e.target.value)}
              style={{ margin: "2px 2px 6px", width: "calc(100% - 4px)",
                       padding: "6px 11px", fontSize: 13 }} />
            {recents
              .filter((s) => !chatSearch.trim()
                || (s.title ?? "").toLowerCase().includes(chatSearch.toLowerCase()))
              .slice(0, 12)
              .map((s) => (
                <div key={s.id} className="recent-row">
                  <button className="recent"
                    onClick={() => router.push(`/chat?session=${s.id}`)}>
                    {s.incognito ? "🕶 " : ""}{s.title ?? "New chat"}
                  </button>
                  <span className="recent-actions">
                    <button title="Rename" onClick={() => renameRecent(s)}>✎</button>
                    <button title="Delete" onClick={() => deleteRecent(s)}>🗑</button>
                  </span>
                </div>
              ))}
          </>
        )}

        <div className="spacer" />
        <button className="bellbtn" onClick={toggleTheme}
          title={dark ? "Light mode" : "Dark mode"}>
          {dark ? "☀" : "🌙"} <span className="lbl">{dark ? "Light mode" : "Dark mode"}</span>
        </button>
        <div className="bellwrap">
          <button className="bellbtn" onClick={() => setPanelOpen(!panelOpen)}
            title="Notifications">
            {I.bell} <span className="lbl">Notifications</span>
            {unread > 0 && <span className="count">{unread}</span>}
          </button>
          {panelOpen && (
            <div className="notif-panel">
              <div className="row" style={{ padding: "6px 12px 10px" }}>
                <b style={{ fontSize: 13.5 }} className="grow">Notifications</b>
                {unread > 0 && (
                  <button className="btn ghost sm" onClick={markAll}>Mark all read</button>
                )}
              </div>
              {notifs.length === 0 && (
                <div style={{ padding: 16, fontSize: 13, color: "var(--text-faint)" }}>
                  Nothing yet.
                </div>
              )}
              {notifs.slice(0, 30).map((n) => {
                const t = notifText(n);
                return (
                  <button key={n.id} onClick={() => openNotif(n)}
                    className={`notif-item ${n.read_at ? "" : "unread"}`}>
                    <b>{t.title}</b>
                    {t.body && <div style={{ marginTop: 2 }}>{t.body}</div>}
                    <div className="when">{n.created_at.slice(0, 16).replace("T", " ")}</div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
        {me && (
          <div className="userchip" title="Click to log out" role="button"
            onClick={logout}>
            <div className="avatar">{me.handle[0]}</div>
            <div className="who lbl">
              <div className="name">{me.handle}</div>
              <div className="plan">
                {!me.email_verified
                  ? "unverified — matching off"
                  : meta
                    ? `${meta.chat_model} · ${meta.local ? "local" : "cloud"}`
                    : "CoLearn"}
              </div>
            </div>
            <span style={{ color: "var(--text-faint)", fontSize: 12 }}>⏻</span>
          </div>
        )}
      </nav>
      <main className="main">{children}</main>
      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className="toast"
            style={{ cursor: t.href ? "pointer" : "default" }}
            onClick={() => t.href && router.push(t.href)}>
            <div className="t-title">{t.title}</div>
            {t.body}
          </div>
        ))}
      </div>
    </div>
  );
}
