"use client";
import { useEffect, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { api, streamChat } from "@/lib/api";

type Session = {
  id: string; title: string | null; incognito: boolean;
  topic_labels: string[]; last_activity_at: string | null;
};
type Msg = { id?: string; role: "user" | "assistant"; content: string; interrupted?: boolean };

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

  async function shareToRoom(content: string) {
    // G5: explicit, user-initiated — the only path tutor content reaches others
    const rooms = await api<{ id: string; name: string | null }[]>("/rooms");
    const open = rooms.filter((r) => !("archived" in r) || !r.archived);
    if (open.length === 0) {
      alert("You're not in any rooms yet — accept a match first.");
      return;
    }
    const names = open.map((r, i) => `${i + 1}. ${r.name ?? "room"}`).join("\n");
    const pick = prompt(`Share a 600-char excerpt to which room?\n${names}\n\nEnter number:`);
    const idx = Number(pick) - 1;
    if (!pick || Number.isNaN(idx) || !open[idx]) return;
    await api(`/rooms/${open[idx].id}/share`, {
      method: "POST", body: JSON.stringify({ content: content.slice(0, 600) }),
    });
    alert("Shared.");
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
            <button className="btn sm" onClick={() => newSession()}>New</button>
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
              <label className="toggle" title="Incognito sessions are never used for matching. Turning this on also deletes topics already derived from this session.">
                <input type="checkbox" checked={active.incognito}
                  onChange={toggleIncognito} />
                incognito
              </label>
            )}
          </div>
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
                {m.content || (streaming && i === msgs.length - 1 ? "…" : "")}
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
    </Shell>
  );
}
