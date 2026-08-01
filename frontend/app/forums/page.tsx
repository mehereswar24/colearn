"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type ForumItem = {
  id: string; name: string; description: string; topic_labels: string[];
  threads: number; members: number; joined: boolean; match?: number;
};

export default function Forums() {
  const [mine, setMine] = useState<ForumItem[]>([]);
  const [suggested, setSuggested] = useState<ForumItem[]>([]);

  const load = () => {
    api<ForumItem[]>("/forums").then(setMine).catch(() => {});
    api<ForumItem[]>("/forums?suggested=true").then(setSuggested).catch(() => {});
  };
  useEffect(load, []);

  async function join(id: string) {
    await api(`/forums/${id}/join`, { method: "POST" });
    load();
  }

  const Card = ({ f, action }: { f: ForumItem; action?: React.ReactNode }) => (
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="row">
        <div className="grow">
          <Link href={`/forums/${f.id}`} style={{ fontWeight: 600 }}>{f.name}</Link>
          <div style={{ fontSize: 13.5, color: "var(--text-dim)", margin: "4px 0" }}>
            {f.description}
          </div>
          <div>
            {f.topic_labels.slice(0, 4).map((t) => <span className="chip" key={t}>{t}</span>)}
            <span className="chip dim">{f.threads} threads</span>
            <span className="chip dim">{f.members} members</span>
          </div>
        </div>
        {action}
      </div>
    </div>
  );

  return (
    <Shell>
      <div className="page">
        <h1>Communities</h1>
        <p className="sub">
          Topic communities form automatically from what people are learning.
          You&apos;re never added to one without saying yes.
        </p>

        {suggested.length > 0 && (
          <>
            <h1 style={{ fontSize: 16, margin: "8px 0 10px" }}>Suggested for you</h1>
            {suggested.map((f) => (
              <Card key={f.id} f={f}
                action={<button className="btn" onClick={() => join(f.id)}>Join</button>} />
            ))}
          </>
        )}

        <h1 style={{ fontSize: 16, margin: "20px 0 10px" }}>Your communities</h1>
        {mine.length === 0 && (
          <div className="empty">
            <div className="big">🏘️</div>
            <p>No communities yet — they appear as more learners cluster around your topics.</p>
          </div>
        )}
        {mine.map((f) => <Card key={f.id} f={f} />)}
      </div>
    </Shell>
  );
}
