"use client";
import { useCallback, useEffect, useState } from "react";
import Markdown from "@/components/Markdown";
import { api } from "@/lib/api";
import type { WsClient } from "@/lib/ws";

type ArtifactSummary = {
  id: string; kind: string; title: string | null; is_ai: boolean;
  content: Record<string, unknown>; created_at: string;
};

type TabsProps = {
  roomId: string; meId: string;
  ws?: WsClient | null; lockedBlocks?: Record<string, string>;
};

export default function RoomTabs({ roomId, meId, ws, lockedBlocks }: TabsProps) {
  const [tab, setTab] = useState<"notes" | "quiz" | "res" | "path">("notes");
  return (
    <div style={{ padding: "0 8px" }}>
      <div className="row" style={{ gap: 4, marginBottom: 12, flexWrap: "wrap" }}>
        {([["notes", "Notes"], ["quiz", "Quizzes"], ["res", "Resources"], ["path", "Path"]] as const)
          .map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)}
              className={`btn sm ${tab === k ? "" : "ghost"}`}>{label}</button>
          ))}
      </div>
      {tab === "notes" && (
        <NotesTab roomId={roomId} meId={meId} ws={ws}
          lockedBlocks={lockedBlocks ?? {}} />
      )}
      {tab === "quiz" && <QuizTab roomId={roomId} />}
      {tab === "res" && <ResourcesTab roomId={roomId} meId={meId} />}
      {tab === "path" && <PathTab roomId={roomId} meId={meId} />}
    </div>
  );
}

/* ---------------- Notes (G1) ---------------- */

function NotesTab({ roomId, meId, ws, lockedBlocks }: {
  roomId: string; meId: string; ws?: WsClient | null;
  lockedBlocks: Record<string, string>;
}) {
  const [note, setNote] = useState<ArtifactSummary | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [adding, setAdding] = useState("");

  const load = useCallback(
    () => api<ArtifactSummary>(`/rooms/${roomId}/note`).then(setNote).catch(() => {}),
    [roomId]);
  useEffect(() => { load(); }, [load]);

  function startEdit(blockId: string, md: string) {
    setEditing(blockId);
    setDraft(md);
    if (note) {
      ws?.send({ t: "note_lock", room_id: roomId,
                 artifact_id: note.id, block_id: blockId });
    }
  }

  function stopEdit(blockId: string) {
    setEditing(null);
    if (note) {
      ws?.send({ t: "note_unlock", room_id: roomId,
                 artifact_id: note.id, block_id: blockId });
    }
  }

  async function saveBlock(blockId: string) {
    await api(`/artifacts/${note!.id}`, {
      method: "PATCH", body: JSON.stringify({ block_id: blockId, md: draft }),
    }).catch((e) => alert(e.message));
    stopEdit(blockId);
    load();
  }
  async function addBlock() {
    if (!adding.trim()) return;
    await api(`/artifacts/${note!.id}`, {
      method: "PATCH", body: JSON.stringify({ add_block: adding }),
    });
    setAdding("");
    load();
  }

  const blocks = (note?.content.blocks ?? []) as
    { id: string; md: string; author_id: string | null }[];
  return (
    <div>
      {blocks.length === 0 && (
        <div style={{ fontSize: 13, color: "var(--text-faint)", marginBottom: 10 }}>
          Shared notes for this room. AI summaries land here too (/summarize).
        </div>
      )}
      {blocks.map((b) => {
        const lockedBy = note ? lockedBlocks[`${note.id}:${b.id}`] : undefined;
        const lockedByOther = Boolean(lockedBy && lockedBy !== meId);
        return (
          <div className="card" key={b.id} style={{ padding: 12, marginBottom: 8 }}>
            {editing === b.id ? (
              <>
                <textarea className="input" rows={4} value={draft}
                  onChange={(e) => setDraft(e.target.value)} />
                <div className="row" style={{ marginTop: 8 }}>
                  <button className="btn sm" onClick={() => saveBlock(b.id)}>Save</button>
                  <button className="btn ghost sm" onClick={() => stopEdit(b.id)}>Cancel</button>
                </div>
              </>
            ) : (
              <>
                <div style={{ fontSize: 14 }}><Markdown>{b.md}</Markdown></div>
                <div className="row" style={{ marginTop: 6 }}>
                  {b.author_id === null && <span className="chip dim">AI</span>}
                  {lockedByOther && (
                    <span className="chip dim">✎ someone is editing…</span>
                  )}
                  {b.author_id !== null && !lockedByOther && (
                    <button className="btn ghost sm"
                      onClick={() => startEdit(b.id, b.md)}>
                      Edit
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
        );
      })}
      <textarea className="input" rows={2} placeholder="Add a note block…"
        value={adding} onChange={(e) => setAdding(e.target.value)} />
      <button className="btn sm" style={{ marginTop: 6 }} onClick={addBlock}
        disabled={!adding.trim()}>Add block</button>
    </div>
  );
}

/* ---------------- Quizzes (G2) ---------------- */

function QuizTab({ roomId }: { roomId: string }) {
  const [quizzes, setQuizzes] = useState<ArtifactSummary[]>([]);
  const [open, setOpen] = useState<Record<string, unknown> | null>(null);
  const [answers, setAnswers] = useState<number[]>([]);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [agg, setAgg] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    () => api<ArtifactSummary[]>(`/rooms/${roomId}/artifacts`)
      .then((a) => setQuizzes(a.filter((x) => x.kind === "quiz")))
      .catch(() => {}),
    [roomId]);
  useEffect(() => { load(); }, [load]);

  async function generate() {
    setBusy(true);
    try {
      await api(`/rooms/${roomId}/commands`, {
        method: "POST", body: JSON.stringify({ command: "quiz", args: "4" }),
      });
      load();
    } catch (e) { alert(e instanceof Error ? e.message : "failed"); }
    finally { setBusy(false); }
  }

  async function openQuiz(id: string) {
    const q = await api<Record<string, unknown>>(`/artifacts/${id}`);
    setOpen(q);
    setResult(null);
    setAgg(null);
    const qs = (q.content as { questions: unknown[] }).questions ?? [];
    setAnswers(new Array(qs.length).fill(-1));
    if (q.attempted) {
      api<Record<string, unknown>>(`/artifacts/${id}/aggregate`).then(setAgg).catch(() => {});
    }
  }

  async function submit() {
    const r = await api<Record<string, unknown>>(`/artifacts/${(open as { id: string }).id}/attempt`, {
      method: "POST", body: JSON.stringify({ answers }),
    });
    setResult(r);
    api<Record<string, unknown>>(`/artifacts/${(open as { id: string }).id}/aggregate`)
      .then(setAgg).catch(() => {});
  }

  if (open) {
    const questions = ((open.content as { questions: { q: string; options: string[] }[] })
      .questions) ?? [];
    return (
      <div>
        <button className="btn ghost sm" onClick={() => setOpen(null)}>← Back</button>
        {questions.map((q, i) => (
          <div className="card" key={i} style={{ padding: 12, marginTop: 8 }}>
            <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 8 }}>
              {i + 1}. {q.q}
            </div>
            {q.options.map((opt, j) => {
              const chosen = answers[i] === j;
              const resArr = result?.results as { answer_idx: number }[] | undefined;
              const isCorrect = resArr ? resArr[i].answer_idx === j : null;
              return (
                <button key={j} className={`item ${chosen ? "active" : ""}`}
                  disabled={Boolean(result) || Boolean(open.attempted)}
                  style={isCorrect === true && (chosen || resArr)
                    ? { border: "1px solid var(--green)" } : {}}
                  onClick={() => {
                    const next = [...answers];
                    next[i] = j;
                    setAnswers(next);
                  }}>
                  <span style={{ fontSize: 13.5 }}>{opt}</span>
                </button>
              );
            })}
          </div>
        ))}
        {!result && !open.attempted && (
          <button className="btn sm" style={{ marginTop: 10 }}
            disabled={answers.includes(-1)} onClick={submit}>Submit</button>
        )}
        {result != null && (
          <div className="notice" style={{ marginTop: 10 }}>
            Score: {Math.round((result.score as number) * 100)}% — wrong answers
            went to your review queue (My learning).
          </div>
        )}
        {agg != null && (agg.attempts as number) >= 2 && (
          <div className="card" style={{ marginTop: 10, padding: 12, fontSize: 13.5 }}>
            <b>Group results — {agg.attempts as number} attempts, avg{" "}
              {Math.round((agg.avg_score as number) * 100)}%</b>
            {(agg.per_question as { q: string; wrong: number; total: number }[])
              .filter((p) => p.wrong > 0).map((p, i) => (
                <div key={i} style={{ color: "var(--text-dim)", marginTop: 4 }}>
                  “{p.q.slice(0, 60)}” — {p.wrong}/{p.total} missed it
                </div>
              ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div>
      <button className="btn sm" onClick={generate} disabled={busy}>
        {busy ? "Generating…" : "Generate quiz from discussion"}
      </button>
      {quizzes.map((q) => (
        <button key={q.id} className="item" onClick={() => openQuiz(q.id)}>
          <div className="t">{q.title ?? "Quiz"}</div>
          <div className="s">{String((q.content as { n_questions?: number }).n_questions ?? "?")} questions</div>
        </button>
      ))}
    </div>
  );
}

/* ---------------- Resources (G3) ---------------- */

function ResourcesTab({ roomId, meId }: { roomId: string; meId: string }) {
  const [items, setItems] = useState<ArtifactSummary[]>([]);
  const [url, setUrl] = useState("");

  const load = useCallback(
    () => api<ArtifactSummary[]>(`/rooms/${roomId}/artifacts`)
      .then((a) => setItems(a.filter((x) => x.kind === "resource")))
      .catch(() => {}),
    [roomId]);
  useEffect(() => { load(); }, [load]);

  async function add() {
    if (!url.trim()) return;
    try {
      await api(`/rooms/${roomId}/resources`, {
        method: "POST", body: JSON.stringify({ url: url.trim() }),
      });
      setUrl("");
      load();
    } catch (e) { alert(e instanceof Error ? e.message : "failed"); }
  }
  async function vote(id: string) {
    await api(`/artifacts/${id}/vote`, { method: "POST" });
    load();
  }

  return (
    <div>
      <div className="row">
        <input className="input" placeholder="https://…" value={url}
          onChange={(e) => setUrl(e.target.value)} />
        <button className="btn sm" onClick={add}>Add</button>
      </div>
      <div style={{ fontSize: 12.5, color: "var(--text-faint)", margin: "8px 0" }}>
        Links posted in chat are captured automatically.
      </div>
      {items.map((r) => {
        const c = r.content as { url: string; annotation?: string; votes?: string[] };
        return (
          <div className="card" key={r.id} style={{ padding: 12, marginBottom: 8 }}>
            <a href={c.url} target="_blank" rel="noreferrer"
              style={{ fontWeight: 600, fontSize: 14, color: "var(--accent)" }}>
              {r.title ?? c.url}
            </a>
            {c.annotation && (
              <div style={{ fontSize: 13, color: "var(--text-dim)", marginTop: 4 }}>
                {c.annotation}
              </div>
            )}
            <button className="btn ghost sm" style={{ marginTop: 6 }}
              onClick={() => vote(r.id)}>
              ▲ {(c.votes ?? []).length}{(c.votes ?? []).includes(meId) ? " (you)" : ""}
            </button>
          </div>
        );
      })}
    </div>
  );
}

/* ---------------- Path (G4) ---------------- */

function PathTab({ roomId, meId }: { roomId: string; meId: string }) {
  const [path, setPath] = useState<ArtifactSummary | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    () => api<ArtifactSummary[]>(`/rooms/${roomId}/artifacts`)
      .then((a) => setPath(a.filter((x) => x.kind === "path").at(-1) ?? null))
      .catch(() => {}),
    [roomId]);
  useEffect(() => { load(); }, [load]);

  async function generate() {
    setBusy(true);
    try {
      await api(`/rooms/${roomId}/commands`, {
        method: "POST", body: JSON.stringify({ command: "path" }),
      });
      load();
    } catch (e) { alert(e instanceof Error ? e.message : "failed"); }
    finally { setBusy(false); }
  }
  async function toggle(stepId: string) {
    await api(`/artifacts/${path!.id}`, {
      method: "PATCH", body: JSON.stringify({ toggle_step: stepId }),
    });
    load();
  }

  if (!path) {
    return (
      <button className="btn sm" onClick={generate} disabled={busy}>
        {busy ? "Drafting…" : "Generate a learning path"}
      </button>
    );
  }
  const c = path.content as {
    steps: { id: string; title: string; desc: string; est_hours: number }[];
    progress: Record<string, string[]>;
  };
  const mine = new Set(c.progress[meId] ?? []);
  const memberProgress = Object.entries(c.progress)
    .map(([uid, steps]) => ({ uid, pct: Math.round(100 * steps.length / c.steps.length) }));
  return (
    <div>
      <div style={{ fontWeight: 600, marginBottom: 8 }}>{path.title}</div>
      {memberProgress.map((m) => (
        <div key={m.uid} style={{ marginBottom: 6 }}>
          <div style={{ fontSize: 12, color: "var(--text-faint)" }}>
            {m.uid === meId ? "you" : "teammate"} — {m.pct}%
          </div>
          <div className="bar"><div style={{ width: `${m.pct}%` }} /></div>
        </div>
      ))}
      {c.steps.map((s) => (
        <label key={s.id} className="card row"
          style={{ padding: 10, marginTop: 8, cursor: "pointer", alignItems: "flex-start" }}>
          <input type="checkbox" checked={mine.has(s.id)}
            onChange={() => toggle(s.id)} style={{ marginTop: 3 }} />
          <div>
            <div style={{ fontSize: 14, fontWeight: 550 }}>
              {s.title} <span className="chip dim">{s.est_hours}h</span>
            </div>
            {s.desc && (
              <div style={{ fontSize: 13, color: "var(--text-dim)" }}>{s.desc}</div>
            )}
          </div>
        </label>
      ))}
    </div>
  );
}
