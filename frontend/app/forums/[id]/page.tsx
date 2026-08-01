"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type ForumDetail = {
  id: string; name: string; description: string; joined: boolean;
  topic_labels: string[];
};
type ThreadItem = {
  id: string; title: string; author_handle: string | null; is_ai: boolean;
  pinned: boolean; posts: number; last_post_at: string;
};

export default function ForumPage() {
  const { id } = useParams<{ id: string }>();
  const [forum, setForum] = useState<ForumDetail | null>(null);
  const [threads, setThreads] = useState<ThreadItem[]>([]);
  const [sort, setSort] = useState<"latest" | "top">("latest");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [composing, setComposing] = useState(false);

  const load = useCallback(() => {
    api<ForumDetail>(`/forums/${id}`).then(setForum).catch(() => {});
    api<ThreadItem[]>(`/forums/${id}/threads?sort=${sort}`)
      .then(setThreads).catch(() => {});
  }, [id, sort]);
  useEffect(load, [load]);

  async function join() {
    await api(`/forums/${id}/join`, { method: "POST" });
    load();
  }

  async function createThread() {
    try {
      await api(`/forums/${id}/threads`, {
        method: "POST", body: JSON.stringify({ title, body }),
      });
      setTitle("");
      setBody("");
      setComposing(false);
      load();
    } catch (e) { alert(e instanceof Error ? e.message : "failed"); }
  }

  return (
    <Shell>
      <div className="page">
        <h1>{forum?.name}</h1>
        <p className="sub">{forum?.description}</p>
        <div className="row" style={{ marginBottom: 16 }}>
          {!forum?.joined
            ? <button className="btn" onClick={join}>Join community</button>
            : <button className="btn ghost sm" onClick={() => setComposing(!composing)}>
                New thread
              </button>}
          <div className="grow" />
          <button className={`btn sm ${sort === "latest" ? "" : "ghost"}`}
            onClick={() => setSort("latest")}>Latest</button>
          <button className={`btn sm ${sort === "top" ? "" : "ghost"}`}
            onClick={() => setSort("top")}>Top</button>
        </div>

        {composing && (
          <div className="card" style={{ marginBottom: 16 }}>
            <input className="input" placeholder="Thread title" value={title}
              onChange={(e) => setTitle(e.target.value)} />
            <textarea className="input" rows={4} placeholder="Say more…"
              style={{ marginTop: 8 }} value={body}
              onChange={(e) => setBody(e.target.value)} />
            <button className="btn sm" style={{ marginTop: 8 }}
              disabled={title.trim().length < 3 || !body.trim()}
              onClick={createThread}>Post</button>
          </div>
        )}

        {threads.map((t) => (
          <Link key={t.id} href={`/threads/${t.id}`}>
            <div className="card" style={{ marginBottom: 10 }}>
              <div className="row">
                <div className="grow">
                  <span style={{ fontWeight: 600 }}>
                    {t.pinned && "📌 "}{t.title}
                  </span>
                  <div style={{ fontSize: 12.5, color: "var(--text-faint)", marginTop: 4 }}>
                    {t.is_ai ? "AI" : t.author_handle} · {t.posts} post{t.posts === 1 ? "" : "s"}
                  </div>
                </div>
                {t.is_ai && <span className="chip dim">AI</span>}
              </div>
            </div>
          </Link>
        ))}
      </div>
    </Shell>
  );
}
