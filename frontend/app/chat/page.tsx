"use client";
import { useEffect, useRef, useState } from "react";
import Markdown from "@/components/Markdown";
import Shell from "@/components/Shell";
import { api, streamChat } from "@/lib/api";

type Session = {
  id: string; title: string | null; incognito: boolean;
  topic_labels: string[]; last_activity_at: string | null;
};
type Msg = { id?: string; role: "user" | "assistant"; content: string; interrupted?: boolean };

const PRIVATE_HINT =
  "A private session is just you and the tutor. It is never analyzed for "
  + "topics, never used for matching, and no one can ever join or see it.";

const STARTERS = [
  "Explain transformer attention like I know basic linear algebra",
  "Help me plan how to learn FastAPI properly",
  "What are eigenvalues, intuitively?",
];

export default function Chat() {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [active, setActive] = useState<Session | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api<Session[]>("/sessions").then(setSessions).catch(() => {});
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs]);

  async function openSession(s: Session) {
    setActive(s);
    setMsgs(await api<Msg[]>(`/sessions/${s.id}/messages`));
  }

  async function newSession(incognito = false) {
    const s = await api<Session>("/sessions", {
      method: "POST",
      body: JSON.stringify({ incognito }),
    });
    setSessions((prev) => [s, ...prev]);
    setActive(s);
    setMsgs([]);
  }

  async function toggleIncognito() {
    if (!active) return;
    const updated = await api<Session>(`/sessions/${active.id}`, {
      method: "PATCH",
      body: JSON.stringify({ incognito: !active.incognito }),
    });
    setActive(updated);
    setSessions((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
  }

  const [sharePick, setSharePick] = useState<{ content: string;
    rooms: { id: string; name: string | null }[] } | null>(null);

  async function shareToRoom(content: string) {
    // G5: explicit, user-initiated — the only path tutor content reaches others
    const rooms = await api<{ id: string; name: string | null;
      archived: boolean }[]>("/rooms");
    const open = rooms.filter((r) => !r.archived);
    if (open.length === 0) {
      alert("You're not in any rooms yet — accept a match first.");
      return;
    }
    setSharePick({ content: content.slice(0, 600), rooms: open });
  }

  async function doShare(roomId: string) {
    if (!sharePick) return;
    await api(`/rooms/${roomId}/share`, {
      method: "POST", body: JSON.stringify({ content: sharePick.content }),
    });
    setSharePick(null);
  }

  async function send(text?: string) {
    const content = (text ?? input).trim();
    if (!content || streaming) return;
    let sess = active;
    if (!sess) {
      sess = await api<Session>("/sessions", { method: "POST", body: "{}" });
      setSessions((prev) => [sess!, ...prev]);
      setActive(sess);
    }
    setInput("");
    setMsgs((prev) => [...prev, { role: "user", content }, { role: "assistant", content: "" }]);
    setStreaming(true);
    await streamChat(
      sess.id, content,
      (delta) =>
        setMsgs((prev) => {
          const next = [...prev];
          next[next.length - 1] = {
            ...next[next.length - 1],
            content: next[next.length - 1].content + delta,
          };
          return next;
        }),
      () => {
        setStreaming(false);
        api<Session[]>("/sessions").then(setSessions).catch(() => {});
      },
      (detail) => {
        setStreaming(false);
        setMsgs((prev) => [...prev.slice(0, -1),
          { role: "assistant", content: `⚠ ${detail}`, interrupted: true }]);
      },
    );
  }

  return (
    <Shell>
      <div className="split">
        <aside className="sidebar">
          <div className="head">
            <h2>Sessions</h2>
            <div className="row" style={{ gap: 6 }}>
              <button className="btn ghost sm" title={PRIVATE_HINT}
                onClick={() => newSession(true)}>
                🕶 Private
              </button>
              <button className="btn sm" onClick={() => newSession(false)}>New</button>
            </div>
          </div>
          {sessions.map((s) => (
            <button key={s.id} onClick={() => openSession(s)}
              className={`item ${active?.id === s.id ? "active" : ""}`}>
              <div className="t">
                {s.incognito ? "🕶 " : ""}{s.title ?? "Untitled session"}
              </div>
              <div className="s">{s.topic_labels.join(" · ") || "no topics yet"}</div>
            </button>
          ))}
          {sessions.length === 0 && (
            <div className="empty" style={{ marginTop: 30, fontSize: 13 }}>
              No sessions yet
            </div>
          )}
        </aside>

        <section className="chatpane">
          <div className="topbar">
            <div className="title">{active?.title ?? "AI Tutor"}</div>
            {active && (
              <label className="toggle"
                title={PRIVATE_HINT + " Turning this on also deletes any topics already derived from this session."}>
                <input type="checkbox" checked={active.incognito}
                  onChange={toggleIncognito} />
                private
              </label>
            )}
          </div>
          {active?.incognito && (
            <div className="row" style={{
              margin: "10px 20px 0", padding: "9px 14px", borderRadius: 10,
              background: "var(--bg-hover)", border: "1px solid var(--border-strong)",
              fontSize: 13, color: "var(--text-dim)" }}>
              🕶 <span><b>Private session.</b> Just you and the tutor — never
              analyzed for topics, invisible to matching, and no one can ever
              join or see it.</span>
            </div>
          )}
          <div className="msgs">
            {msgs.length === 0 && (
              <div className="empty">
                <div className="big">📚</div>
                <p>Ask the tutor anything you&apos;re learning.</p>
                <p style={{ fontSize: 13, marginTop: 6 }}>
                  As you learn, CoLearn quietly figures out your topics and finds
                  people learning the same things.
                </p>
                <div style={{ marginTop: 20, display: "flex", flexDirection: "column", gap: 8, alignItems: "center" }}>
                  {STARTERS.map((s) => (
                    <button key={s} className="btn ghost sm" onClick={() => send(s)}>
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {msgs.map((m, i) => (
              <div key={m.id ?? i} className={`msg ${m.role}`}>
                {m.role === "assistant"
                  ? (m.content
                      ? <Markdown>{m.content}</Markdown>
                      : (streaming && i === msgs.length - 1 ? "…" : ""))
                  : m.content}
                {m.role === "assistant" && m.content && !streaming && (
                  <div style={{ marginTop: 8 }}>
                    <button className="btn ghost sm"
                      onClick={() => shareToRoom(m.content)}>
                      Share to room
                    </button>
                  </div>
                )}
              </div>
            ))}
            <div ref={bottomRef} />
          </div>
          <div className="composer">
            <textarea rows={1} value={input} placeholder="Ask your tutor…"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }} />
            <button className="btn" disabled={streaming || !input.trim()}
              onClick={() => send()}>
              Send
            </button>
          </div>
        </section>
      </div>
      {sharePick && (
        <div style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.55)",
                      display: "grid", placeItems: "center", zIndex: 90 }}
          onClick={() => setSharePick(null)}>
          <div className="card" style={{ width: 380 }} onClick={(e) => e.stopPropagation()}>
            <b style={{ display: "block", marginBottom: 10 }}>Share excerpt to…</b>
            {sharePick.rooms.map((r) => (
              <button key={r.id} className="item" onClick={() => doShare(r.id)}>
                <div className="t">{r.name ?? "Study room"}</div>
              </button>
            ))}
            <button className="btn ghost sm" style={{ marginTop: 8 }}
              onClick={() => setSharePick(null)}>Cancel</button>
          </div>
        </div>
      )}
    </Shell>
  );
}
