"use client";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type Topic = {
  label: string; strength: number; level: string; sessions: string[];
};
type ReviewCard = { id: string; q: string; options: string[] };

function Reviews() {
  const [cards, setCards] = useState<ReviewCard[]>([]);
  const [feedback, setFeedback] = useState<string>("");

  const load = () =>
    api<ReviewCard[]>("/me/reviews").then(setCards).catch(() => {});
  useEffect(() => { load(); }, []);

  async function answer(card: ReviewCard, idx: number) {
    const r = await api<{ correct: boolean; explanation: string; graduated: boolean }>(
      `/me/reviews/${card.id}/answer?answer_idx=${idx}`, { method: "POST" });
    setFeedback(r.correct
      ? (r.graduated ? "Correct — card graduated! 🎉" : "Correct ✓")
      : `Not quite — ${r.explanation}`);
    setTimeout(() => setFeedback(""), 4000);
    load();
  }

  if (cards.length === 0) return null;
  const card = cards[0];
  return (
    <div className="card" style={{ marginBottom: 20, borderColor: "var(--accent)" }}>
      <div style={{ fontSize: 13, color: "var(--accent)", fontWeight: 600, marginBottom: 8 }}>
        REVIEW DUE · {cards.length} card{cards.length === 1 ? "" : "s"}
      </div>
      <div style={{ fontWeight: 600, marginBottom: 10 }}>{card.q}</div>
      {card.options.map((opt, i) => (
        <button key={i} className="item" onClick={() => answer(card, i)}>
          <span style={{ fontSize: 14 }}>{opt}</span>
        </button>
      ))}
      {feedback && <div className="notice" style={{ marginTop: 8 }}>{feedback}</div>}
    </div>
  );
}

export default function Learning() {
  const [topics, setTopics] = useState<Topic[]>([]);

  const load = () =>
    api<{ topics: Topic[] }>("/me/learning").then((r) => setTopics(r.topics)).catch(() => {});
  useEffect(() => { load(); }, []);

  async function forget(label: string) {
    await api(`/me/topics/${encodeURIComponent(label)}`, { method: "DELETE" });
    load();
  }

  const max = Math.max(...topics.map((t) => t.strength), 0.001);

  return (
    <Shell>
      <div className="page">
        <h1>What CoLearn knows about me</h1>
        <p className="sub">
          These topic labels — never your actual chats — are all the system uses
          to match you. Forget any topic and it&apos;s gone from matching immediately.
        </p>
        <Reviews />
        {topics.length === 0 && (
          <div className="empty">
            <div className="big">🌱</div>
            <p>Nothing yet. Learn something with the tutor and topics appear here.</p>
          </div>
        )}
        {topics.map((t) => (
          <div className="card" key={t.label}>
            <div className="row">
              <div className="grow">
                <div className="row" style={{ marginBottom: 8 }}>
                  <span style={{ fontWeight: 600 }}>{t.label}</span>
                  <span className="chip dim">{t.level}</span>
                  <span style={{ fontSize: 12.5, color: "var(--text-faint)" }}>
                    from {t.sessions.length} session{t.sessions.length === 1 ? "" : "s"}
                  </span>
                </div>
                <div className="bar" style={{ maxWidth: 420 }}>
                  <div style={{ width: `${(t.strength / max) * 100}%` }} />
                </div>
              </div>
              <button className="btn danger sm" onClick={() => forget(t.label)}>
                Forget
              </button>
            </div>
          </div>
        ))}
      </div>
    </Shell>
  );
}
