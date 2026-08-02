"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import Markdown from "@/components/Markdown";
import Shell from "@/components/Shell";
import { api, streamChat } from "@/lib/api";

type Session = {
  id: string; title: string | null; incognito: boolean;
  topic_labels: string[]; last_activity_at: string | null;
};
type Msg = { id?: string; role: "user" | "assistant"; content: string; interrupted?: boolean };
type Meta = { llm_provider: string; chat_model: string; local: boolean };

const PRIVATE_HINT =
  "A private session is just you and the assistant. It is never analyzed for "
  + "topics, never used for matching, and no one can ever join or see it.";

const STARTERS = [
  "Explain transformer attention like I know basic linear algebra",
  "Write a Python script that renames files by date",
  "Help me draft a professional email",
  "What are eigenvalues, intuitively?",
];

function ChatInner() {
  const params = useSearchParams();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [active, setActive] = useState<Session | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [meta, setMeta] = useState<Meta | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    api<Session[]>("/sessions").then((list) => {
      setSessions(list);
      const sid = params.get("session");
      if (sid) {
        const s = list.find((x) => x.id === sid);
        if (s) openSession(s);
      } else if (params.get("new")) {
        setActive(null);
        setMsgs([]);
      }
    }).catch(() => {});
    api<Meta>("/meta").then(setMeta).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params]);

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

  async function renameSession(s: Session) {
    const title = renameDraft.trim();
    setRenaming(null);
    if (!title || title === s.title) return;
    const updated = await api<Session>(`/sessions/${s.id}`, {
      method: "PATCH", body: JSON.stringify({ title }),
    });
    setSessions((prev) => prev.map((x) => (x.id === s.id ? updated : x)));
    if (active?.id === s.id) setActive(updated);
  }

  async function deleteSession(s: Session) {
    if (!confirm(`Delete "${s.title ?? "this chat"}"? This also removes its derived topics.`)) return;
    await api(`/sessions/${s.id}`, { method: "DELETE" });
    setSessions((prev) => prev.filter((x) => x.id !== s.id));
    if (active?.id === s.id) {
      setActive(null);
      setMsgs([]);
    }
  }

  const [sharePick, setSharePick] = useState<{ content: string;
    rooms: { id: string; name: string | null }[] } | null>(null);

  async function shareToRoom(content: string) {
    // G5: explicit, user-initiated — the only path chat content reaches others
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

  function stopStreaming() {
    abortRef.current?.abort();
  }

  async function run(sessionId: string, content: string | null) {
    setStreaming(true);
    const controller = new AbortController();
    abortRef.current = controller;
    await streamChat(
      sessionId, content,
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
      controller.signal,
    );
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
    setMsgs((prev) => [...prev, { role: "user", content },
                       { role: "assistant", content: "" }]);
    await run(sess.id, content);
  }

  async function regenerate() {
    if (!active || streaming) return;
    setMsgs((prev) => {
      const next = [...prev];
      if (next.length && next[next.length - 1].role === "assistant") {
        next[next.length - 1] = { role: "assistant", content: "" };
      } else {
        next.push({ role: "assistant", content: "" });
      }
      return next;
    });
    await run(active.id, null);
  }

  const filtered = sessions.filter((s) =>
    !search.trim()
    || (s.title ?? "").toLowerCase().includes(search.toLowerCase())
    || s.topic_labels.join(" ").toLowerCase().includes(search.toLowerCase()));

  const lastAssistantIdx = msgs.map((m) => m.role).lastIndexOf("assistant");

  return (
    <Shell>
      <div className="split">
        <aside className="sidebar">
          <div className="head">
            <h2>Chats</h2>
            <div className="row" style={{ gap: 6 }}>
              <button className="btn ghost sm" title={PRIVATE_HINT}
                onClick={() => newSession(true)}>
                🕶
              </button>
              <button className="btn sm" onClick={() => newSession(false)}>New</button>
            </div>
          </div>
          <input className="input" placeholder="Search chats…" value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ marginBottom: 10 }} />
          {filtered.map((s) => (
            <div key={s.id} className={`item sess ${active?.id === s.id ? "active" : ""}`}
              onClick={() => renaming !== s.id && openSession(s)}>
              {renaming === s.id ? (
                <input className="input" autoFocus value={renameDraft}
                  onChange={(e) => setRenameDraft(e.target.value)}
                  onBlur={() => renameSession(s)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") renameSession(s);
                    if (e.key === "Escape") setRenaming(null);
                  }}
                  onClick={(e) => e.stopPropagation()} />
              ) : (
                <>
                  <div className="t">
                    {s.incognito ? "🕶 " : ""}{s.title ?? "New chat"}
                  </div>
                  <div className="s">{s.topic_labels.join(" · ") || " "}</div>
                  <div className="sess-actions" onClick={(e) => e.stopPropagation()}>
                    <button title="Rename" onClick={() => {
                      setRenaming(s.id);
                      setRenameDraft(s.title ?? "");
                    }}>✎</button>
                    <button title="Delete" onClick={() => deleteSession(s)}>🗑</button>
                  </div>
                </>
              )}
            </div>
          ))}
          {filtered.length === 0 && (
            <div className="empty" style={{ marginTop: 30, fontSize: 13 }}>
              {search ? "No matching chats" : "No chats yet"}
            </div>
          )}
        </aside>

        <section className="chatpane">
          <div className="topbar">
            <div className="title">{active?.title ?? "Assistant"}</div>
            {meta && (
              <span className="chip dim" title={meta.local
                ? "Running fully on your machine via Ollama"
                : "Running on the Claude API"}>
                {meta.chat_model} · {meta.local ? "local" : "cloud"}
              </span>
            )}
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
            <div className="row centered-note">
              🕶 <span><b>Private session.</b> Never analyzed for topics,
              invisible to matching — just you and the assistant.</span>
            </div>
          )}
          <div className="msgs">
            <div className="chat-col">
              {msgs.length === 0 && (
                <div className="empty" style={{ marginTop: "18vh" }}>
                  <div className="greeting">
                    <span className="star">✳</span>How can I help you today?
                  </div>
                  <p style={{ fontSize: 13.5, marginTop: 4 }}>
                    Code, writing, ideas — anything. When you&apos;re learning a
                    topic, CoLearn quietly finds people learning it too.
                  </p>
                  <div style={{ marginTop: 26, display: "flex", flexDirection: "column", gap: 8, alignItems: "center" }}>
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
                        : (streaming && i === msgs.length - 1
                            ? <span className="thinking">…</span> : ""))
                    : m.content}
                  {m.role === "assistant" && m.content
                    && !(streaming && i === msgs.length - 1) && (
                    <div className="msg-actions">
                      <button onClick={() =>
                        navigator.clipboard.writeText(m.content)}>Copy</button>
                      {i === lastAssistantIdx && !streaming && (
                        <button onClick={regenerate}>↻ Regenerate</button>
                      )}
                      <button onClick={() => shareToRoom(m.content)}>Share to room</button>
                    </div>
                  )}
                </div>
              ))}
              <div ref={bottomRef} />
            </div>
          </div>
          <div className="composer">
            <div className="chat-col row" style={{ alignItems: "flex-end", gap: 10 }}>
              <textarea rows={1} value={input}
                placeholder="Message the assistant…"
                onChange={(e) => {
                  setInput(e.target.value);
                  e.target.style.height = "auto";
                  e.target.style.height = Math.min(e.target.scrollHeight, 160) + "px";
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    send();
                  }
                }} />
              {streaming ? (
                <button className="btn danger" onClick={stopStreaming}>■ Stop</button>
              ) : (
                <button className="btn" disabled={!input.trim()}
                  onClick={() => send()}>
                  Send
                </button>
              )}
            </div>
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

export default function Chat() {
  return <Suspense><ChatInner /></Suspense>;
}
