"use client";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import Markdown from "@/components/Markdown";
import Shell from "@/components/Shell";
import RoomTabs from "@/components/RoomTabs";
import { api, type Me } from "@/lib/api";
import { WsClient, type WsEvent } from "@/lib/ws";

type RoomDetail = {
  id: string; kind: string; name: string | null; description: string | null;
  topic_labels: string[]; archived: boolean;
  members: { user_id: string; handle: string; role: string }[];
  online: string[]; my_role: string;
  eligible_for_graduation: boolean; invite_code: string | null;
  match_id: string | null; my_match_feedback: string | null;
  human_msg_count: number;
};
type RoomMsg = {
  id: string; author_id: string | null; author_handle: string | null;
  is_ai: boolean; kind: string; content: string; created_at: string;
};

export default function RoomPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [room, setRoom] = useState<RoomDetail | null>(null);
  const [msgs, setMsgs] = useState<RoomMsg[]>([]);
  const [me, setMe] = useState<Me | null>(null);
  const [input, setInput] = useState("");
  const [online, setOnline] = useState<string[]>([]);
  const [typing, setTyping] = useState<string | null>(null);
  const [sideTab, setSideTab] = useState<"about" | "artifacts">("about");
  const [gradName, setGradName] = useState("");
  const [lockedBlocks, setLockedBlocks] = useState<Record<string, string>>({});
  const wsRef = useRef<WsClient | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const typingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadRoom = () =>
    api<RoomDetail>(`/rooms/${id}`).then((r) => {
      setRoom(r);
      setOnline(r.online);
    }).catch(() => {});

  useEffect(() => {
    api<Me>("/auth/me").then(setMe).catch(() => {});
    loadRoom();
    api<RoomMsg[]>(`/rooms/${id}/messages`).then(setMsgs).catch(() => {});

    const ws = new WsClient();
    wsRef.current = ws;
    const off = ws.on((e: WsEvent) => {
      if (e.room_id !== id) return;
      if (e.t === "msg") {
        const m = e.message as RoomMsg;
        setMsgs((prev) => (prev.some((x) => x.id === m.id) ? prev : [...prev, m]));
        setTyping(null);
      } else if (e.t === "presence") {
        setOnline(e.online as string[]);
      } else if (e.t === "typing") {
        setTyping(e.handle as string);
        if (typingTimer.current) clearTimeout(typingTimer.current);
        typingTimer.current = setTimeout(() => setTyping(null), 3000);
      } else if (e.t === "artifact") {
        // resource auto-captured etc. — sidebar refetches on next open
      } else if (e.t === "note_locked") {
        setLockedBlocks((prev) => ({ ...prev,
          [`${e.artifact_id}:${e.block_id}`]: e.user_id as string }));
      } else if (e.t === "note_unlocked") {
        setLockedBlocks((prev) => {
          const next = { ...prev };
          delete next[`${e.artifact_id}:${e.block_id}`];
          return next;
        });
      }
    });
    ws.connect();
    ws.subscribe(id);
    return () => {
      off();
      ws.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs]);

  function send() {
    const content = input.trim();
    if (!content) return;
    if (content.startsWith("/")) {
      const [command, ...rest] = content.slice(1).split(" ");
      api(`/rooms/${id}/commands`, {
        method: "POST",
        body: JSON.stringify({ command, args: rest.join(" ") }),
      }).catch((e) => alert(e instanceof Error ? e.message : "Command failed"));
      setInput("");
      return;
    }
    wsRef.current?.sendMessage(id, content);
    setInput("");
  }

  async function graduate() {
    const name = gradName.trim() || room?.name || "Study group";
    await api(`/rooms/${id}/graduate`, {
      method: "POST", body: JSON.stringify({ name, description: "" }),
    }).catch((e) => alert(e.message));
    loadRoom();
  }

  async function sendFeedback(value: "up" | "down") {
    if (!room?.match_id) return;
    await api(`/matches/${room.match_id}/feedback`, {
      method: "POST", body: JSON.stringify({ value }),
    }).catch(() => {});
    loadRoom();
  }

  async function blockUser(userId: string, handle: string) {
    if (!confirm(`Block ${handle}? You will never be matched or share rooms again.`)) return;
    await api(`/users/${userId}/block`, { method: "POST" });
    alert(`${handle} blocked.`);
  }

  async function reportUser(userId: string, handle: string) {
    const note = prompt(`Report ${handle} — what happened?`);
    if (note === null) return;
    await api("/reports", {
      method: "POST",
      body: JSON.stringify({ subject_type: "user", subject_id: userId,
                             reason: "user_report", note }),
    });
    alert("Reported. A moderator will review.");
  }

  async function invite() {
    const r = await api<{ invite_code: string }>(`/rooms/${id}/invite`, { method: "POST" });
    const link = `${location.origin}/join/${r.invite_code}`;
    await navigator.clipboard.writeText(link).catch(() => {});
    alert(`Invite link copied:\n${link}\n(valid 7 days)`);
    loadRoom();
  }

  async function dm(userId: string) {
    try {
      const r = await api<{ room_id: string }>(`/users/${userId}/dm`, { method: "POST" });
      router.push(`/rooms/${r.room_id}`);
    } catch (e) {
      alert(e instanceof Error ? e.message : "DM unavailable");
    }
  }

  return (
    <Shell>
      <div className="split">
        <section className="chatpane">
          <div className="topbar">
            <div className="title">
              {room?.name ?? "Room"}{" "}
              {room?.kind === "dm" && <span className="chip dim">DM</span>}
              {room?.kind === "persistent" && <span className="chip dim">group</span>}
            </div>
            <div className="presence">
              <span className="on">●</span> {online.length} online
            </div>
          </div>

          {room?.eligible_for_graduation && (
            <div className="notice row" style={{ margin: "10px 20px 0" }}>
              <span className="grow">
                This room has momentum — make it a permanent study group?
              </span>
              <input className="input" style={{ width: 180 }} placeholder="Group name"
                value={gradName} onChange={(e) => setGradName(e.target.value)} />
              <button className="btn sm" onClick={graduate}>Graduate</button>
            </div>
          )}

          {room?.match_id && !room.my_match_feedback
            && (room.human_msg_count ?? 0) >= 20 && (
            <div className="notice row" style={{ margin: "10px 20px 0" }}>
              <span className="grow">Was this a good match?</span>
              <button className="btn ghost sm" onClick={() => sendFeedback("up")}>👍</button>
              <button className="btn ghost sm" onClick={() => sendFeedback("down")}>👎</button>
            </div>
          )}
          <div className="msgs">
            {msgs.map((m) => {
              const mine = m.author_id === me?.id;
              return (
                <div key={m.id}
                  className={`msg ${m.is_ai ? "ai-room" : mine ? "user" : "assistant"}`}
                  style={m.kind === "shared_excerpt"
                    ? { borderStyle: "dashed" } : undefined}>
                  {!mine && (
                    <div className={`who ${m.is_ai ? "ai" : ""}`}>
                      {m.is_ai ? "AI facilitator" : m.author_handle}
                    </div>
                  )}
                  {m.is_ai ? <Markdown>{m.content}</Markdown> : m.content}
                </div>
              );
            })}
            {typing && (
              <div style={{ fontSize: 13, color: "var(--text-faint)" }}>
                {typing} is typing…
              </div>
            )}
            <div ref={bottomRef} />
          </div>
          <div className="composer">
            <textarea rows={1} value={input}
              placeholder={room?.archived ? "This room is archived."
                : room?.kind === "dm" ? "Message…"
                : "Message… (@ai to ask · /summarize /quiz /explain /resources /path)"}
              disabled={room?.archived}
              onChange={(e) => {
                setInput(e.target.value);
                wsRef.current?.typing(id);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }} />
            <button className="btn" onClick={send}
              disabled={!input.trim() || room?.archived}>
              Send
            </button>
          </div>
        </section>

        <aside className="sidebar" style={{ borderRight: "none", borderLeft: "1px solid var(--border)", width: 320 }}>
          <div className="row" style={{ gap: 4, padding: "0 8px 12px" }}>
            <button className={`btn sm ${sideTab === "about" ? "" : "ghost"}`}
              onClick={() => setSideTab("about")}>Members</button>
            {room?.kind !== "dm" && (
              <button className={`btn sm ${sideTab === "artifacts" ? "" : "ghost"}`}
                onClick={() => setSideTab("artifacts")}>Workspace</button>
            )}
          </div>

          {sideTab === "artifacts" && me && (
            <RoomTabs roomId={id} meId={me.id} ws={wsRef.current}
              lockedBlocks={lockedBlocks} />
          )}

          {sideTab === "about" && (
            <div style={{ padding: "0 8px" }}>
              <div style={{ marginBottom: 12 }}>
                {room?.topic_labels.map((t) => <span className="chip" key={t}>{t}</span>)}
              </div>
              {room?.kind === "persistent" && (
                <button className="btn ghost sm" style={{ marginBottom: 12 }}
                  onClick={invite}>
                  {room.invite_code ? "Copy invite link" : "Create invite link"}
                </button>
              )}
              <div className="head"><h2>Members</h2></div>
              {room?.members.map((m) => (
                <div key={m.user_id} className="row" style={{ padding: "6px 0", fontSize: 14 }}>
                  <span style={{ color: online.includes(m.user_id) ? "var(--green)" : "var(--text-faint)" }}>●</span>
                  <span className="grow">{m.handle}</span>
                  {m.role === "founder" && <span className="chip dim">founder</span>}
                  {m.user_id !== me?.id && (
                    <>
                      {room?.kind !== "dm" && (
                        <button className="btn ghost sm" onClick={() => dm(m.user_id)}>DM</button>
                      )}
                      <button className="btn ghost sm" title="Report"
                        onClick={() => reportUser(m.user_id, m.handle)}>⚑</button>
                      <button className="btn danger sm" title="Block"
                        onClick={() => blockUser(m.user_id, m.handle)}>⛔</button>
                    </>
                  )}
                </div>
              ))}
              {room?.kind !== "dm" && (
                <div className="row" style={{ padding: "6px 0", fontSize: 14 }}>
                  <span style={{ color: "var(--green)" }}>●</span>
                  <span>AI facilitator</span>
                </div>
              )}
            </div>
          )}
        </aside>
      </div>
    </Shell>
  );
}
