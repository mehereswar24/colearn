"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

const FEATURES = [
  {
    ic: "🧠",
    h: "An AI tutor that adapts to you",
    p: "Learn anything in a private chat. The tutor calibrates to your level, streams answers instantly, and runs on local or hosted models.",
  },
  {
    ic: "🫂",
    h: "Matched by what you're actually learning",
    p: "While you learn, CoLearn derives topic labels — never your raw chats — and finds people exploring the same ideas, sometimes at the very same moment.",
  },
  {
    ic: "🚪",
    h: "Rooms where the AI participates",
    p: "Accepted matches open a study room with an AI facilitator that introduces you, answers when everyone's stuck, and knows when to stay quiet.",
  },
  {
    ic: "📝",
    h: "More than chat",
    p: "Shared notes, quizzes generated from your discussion, an auto-curated resource library, and group learning paths with visible progress.",
  },
  {
    ic: "🏘️",
    h: "Communities that form themselves",
    p: "When enough learners cluster around a topic, a community appears — named and seeded by AI, grown by humans.",
  },
  {
    ic: "🔁",
    h: "Never forget what you learned",
    p: "Questions you miss become spaced-repetition flashcards, resurfacing at 1, 3, 7 and 14 days until they stick.",
  },
];

export default function Home() {
  const router = useRouter();
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    fetch("/api/v1/auth/me", { credentials: "include" })
      .then((r) => {
        if (r.ok) router.replace("/chat");
        else setChecked(true);
      })
      .catch(() => setChecked(true));
  }, [router]);

  if (!checked) return <div className="landing" />;

  return (
    <div className="landing">
      <div className="topnav">
        <div className="brand" style={{ fontWeight: 800, fontSize: 19, letterSpacing: "-0.03em" }}>
          co<span style={{
            background: "var(--accent-grad)", WebkitBackgroundClip: "text",
            backgroundClip: "text", color: "transparent" }}>learn</span>
        </div>
        <div style={{ flex: 1 }} />
        <Link href="/login" className="btn ghost sm">Log in</Link>
        <Link href="/signup" className="btn sm">Get started</Link>
      </div>

      <div className="hero">
        <h1>
          Learning alone is over.<br />
          <span className="grad">Someone out there is learning this too.</span>
        </h1>
        <p>
          CoLearn is an AI tutor that quietly notices <em>what</em> you&apos;re
          learning and connects you with people on the same path — for real
          discussions, shared notes, quizzes, and study groups where the AI is
          a participant, not just a tool.
        </p>
        <Link href="/signup" className="btn" style={{ padding: "12px 28px", fontSize: 15 }}>
          Start learning — it&apos;s free
        </Link>
      </div>

      <div className="features">
        {FEATURES.map((f) => (
          <div className="feature" key={f.h}>
            <div className="ic">{f.ic}</div>
            <h3>{f.h}</h3>
            <p>{f.p}</p>
          </div>
        ))}
      </div>

      <div className="privacy">
        <b style={{ color: "var(--text-dim)" }}>Privacy is structural, not a promise.</b><br />
        Your tutor conversations never leave your account. Matching uses only
        derived topic labels, every connection is double opt-in, identities stay
        hidden until both sides say yes, and any session can be incognito.
        You can see — and delete — everything CoLearn knows about you, anytime.
      </div>
    </div>
  );
}
