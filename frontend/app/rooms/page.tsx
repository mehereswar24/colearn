"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type RoomListItem = {
  id: string; kind: string; name: string | null; topic_labels: string[];
  archived: boolean;
  last_message: { content: string; is_ai: boolean; author_handle: string | null } | null;
  last_activity_at: string | null;
};

export default function Rooms() {
  const [rooms, setRooms] = useState<RoomListItem[]>([]);

  useEffect(() => {
    api<RoomListItem[]>("/rooms").then(setRooms).catch(() => {});
  }, []);

  return (
    <Shell>
      <div className="page">
        <h1>Rooms</h1>
        <p className="sub">Study rooms from your accepted matches — humans + the AI facilitator.</p>
        {rooms.length === 0 && (
          <div className="empty">
            <div className="big">🚪</div>
            <p>No rooms yet. Accept a match in your inbox to open one.</p>
          </div>
        )}
        {rooms.map((r) => (
          <Link key={r.id} href={`/rooms/${r.id}`}>
            <div className="card" style={{ marginBottom: 12 }}>
              <div className="row">
                <div className="grow">
                  <div style={{ fontWeight: 600 }}>
                    {r.name ?? "Study room"}{" "}
                    <span className="chip dim">{r.archived ? "archived" : r.kind}</span>
                  </div>
                  <div style={{ marginTop: 6 }}>
                    {r.topic_labels.map((t) => <span className="chip" key={t}>{t}</span>)}
                  </div>
                  {r.last_message && (
                    <div style={{ fontSize: 13, color: "var(--text-faint)", marginTop: 8,
                                  whiteSpace: "nowrap", overflow: "hidden",
                                  textOverflow: "ellipsis", maxWidth: 560 }}>
                      {r.last_message.is_ai ? "AI" : r.last_message.author_handle}:{" "}
                      {r.last_message.content}
                    </div>
                  )}
                </div>
              </div>
            </div>
          </Link>
        ))}
      </div>
    </Shell>
  );
}
