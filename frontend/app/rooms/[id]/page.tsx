"use client";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { api, type Me } from "@/lib/api";
import { WsClient, type WsEvent } from "@/lib/ws";

type RoomDetail = {
  id: string; kind: string; name: string | null; description: string | null;
  topic_labels: string[]; archived: boolean;
  members: { user_id: string; handle: string; role: string }[];
  online: string[];
};
type RoomMsg = {
  id: string; author_id: string | null; author_handle: string | null;
  is_ai: boolean; kind: string; content: string; created_at: string;
};

export default function RoomPage() {
  const { id } = useParams<{ id: string }>();
  const [room, setRoom] = useState<RoomDetail | null>(null);
  const [msgs, setMsgs] = useState<RoomMsg[]>([]);
  const [me, setMe] = useState<Me | null>(null);
  const [input, setInput] = useState("");
  const [online, setOnline] = useState<string[]>([]);
  const [typing, setTyping] = useState<string | null>(null);
  const wsRef = useRef<WsClient | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const typingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    api<Me>("/auth/me").then(setMe).catch(() => {});
    api<RoomDetail>(`/rooms/${id}`).then((r) => {
      setRoom(r);
      setOnline(r.online);
    }).catch(() => {});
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
      }
    });
    ws.connect();
    ws.subscribe(id);
    return () => {
      off();
      ws.close();
    };
  }, [id]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs]);

  function send() {
    const content = input.trim();
    if (!content) return;
    wsRef.current?.sendMessage(id, content);
    setInput("");
  }

  return (
    <Shell>
      <div className="split">
        <section className="chatpane">
          <div className="topbar">
            <div className="title">{room?.name ?? "Room"}</div>
            <div className="presence">
              <span className="on">●</span> {online.length} online
            </div>
          </div>
          <div className="msgs">
            {msgs.map((m) => {
              const mine = m.author_id === me?.id;
              return (
                <div key={m.id}
                  className={`msg ${m.is_ai ? "ai-room" : mine ? "user" : "assistant"}`}>
                  {!mine && (
                    <div className={`who ${m.is_ai ? "ai" : ""}`}>
                      {m.is_ai ? "AI facilitator" : m.author_handle}
                    </div>
                  )}
                  {m.content}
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
              placeholder={room?.archived ? "This room is archived." : "Message the room… (@ai to ask the facilitator)"}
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

        <aside className="sidebar" style={{ borderRight: "none", borderLeft: "1px solid var(--border)" }}>
          <div className="head"><h2>About</h2></div>
          <div style={{ padding: "0 8px" }}>
            <div style={{ marginBottom: 12 }}>
              {room?.topic_labels.map((t) => <span className="chip" key={t}>{t}</span>)}
            </div>
            <div className="head"><h2>Members</h2></div>
            {room?.members.map((m) => (
              <div key={m.user_id} className="row" style={{ padding: "6px 0", fontSize: 14 }}>
                <span style={{ color: online.includes(m.user_id) ? "var(--green)" : "var(--text-faint)" }}>●</span>
                <span>{m.handle}</span>
                {m.role === "founder" && <span className="chip dim">founder</span>}
              </div>
            ))}
            <div className="row" style={{ padding: "6px 0", fontSize: 14 }}>
              <span style={{ color: "var(--green)" }}>●</span>
              <span>AI facilitator</span>
            </div>
          </div>
        </aside>
      </div>
    </Shell>
  );
}
