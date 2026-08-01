"use client";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import Markdown from "@/components/Markdown";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type PostItem = {
  id: string; parent_post_id: string | null; author_handle: string;
  is_ai: boolean; content: string; edited: boolean;
  reactions: Record<string, number>; created_at: string;
};
type ThreadDetail = {
  id: string; forum_id: string; title: string; is_ai: boolean;
  posts: PostItem[];
};

const EMOJI = ["👍", "🎯", "🤯"];

export default function ThreadPage() {
  const { id } = useParams<{ id: string }>();
  const [thread, setThread] = useState<ThreadDetail | null>(null);
  const [reply, setReply] = useState("");
  const [replyTo, setReplyTo] = useState<string | null>(null);

  const load = useCallback(
    () => api<ThreadDetail>(`/threads/${id}`).then(setThread).catch(() => {}),
    [id]);
  useEffect(() => { load(); }, [load]);

  async function post() {
    try {
      await api(`/threads/${id}/posts`, {
        method: "POST",
        body: JSON.stringify({ content: reply, parent_post_id: replyTo }),
      });
      setReply("");
      setReplyTo(null);
      load();
    } catch (e) { alert(e instanceof Error ? e.message : "failed"); }
  }

  async function react(postId: string, emoji: string) {
    await api(`/posts/${postId}/react?emoji=${encodeURIComponent(emoji)}`,
      { method: "POST" });
    load();
  }

  const roots = thread?.posts.filter((p) => !p.parent_post_id) ?? [];
  const children = (pid: string) =>
    thread?.posts.filter((p) => p.parent_post_id === pid) ?? [];

  const PostCard = ({ p, nested }: { p: PostItem; nested?: boolean }) => (
    <div className="card" style={{ marginBottom: 10, marginLeft: nested ? 32 : 0,
                                   padding: 14 }}>
      <div className="row" style={{ marginBottom: 6 }}>
        <span style={{ fontWeight: 600, fontSize: 13.5 }}>
          {p.author_handle}
        </span>
        {p.is_ai && <span className="chip dim">AI</span>}
        {p.edited && <span style={{ fontSize: 12, color: "var(--text-faint)" }}>edited</span>}
      </div>
      <div style={{ fontSize: 14.5 }}><Markdown>{p.content}</Markdown></div>
      <div className="row" style={{ marginTop: 8 }}>
        {EMOJI.map((e) => (
          <button key={e} className="btn ghost sm" onClick={() => react(p.id, e)}>
            {e}{p.reactions[e] ? ` ${p.reactions[e]}` : ""}
          </button>
        ))}
        {!nested && (
          <button className="btn ghost sm" onClick={() => setReplyTo(p.id)}>Reply</button>
        )}
      </div>
    </div>
  );

  return (
    <Shell>
      <div className="page" style={{ maxWidth: 760 }}>
        <h1>{thread?.title}</h1>
        <p className="sub">{thread?.is_ai && "Started by the AI facilitator"}</p>
        {roots.map((p) => (
          <div key={p.id}>
            <PostCard p={p} />
            {children(p.id).map((c) => <PostCard key={c.id} p={c} nested />)}
          </div>
        ))}
        <div className="card" style={{ marginTop: 16 }}>
          {replyTo && (
            <div className="notice row" style={{ marginBottom: 8 }}>
              <span className="grow">Replying to a post</span>
              <button className="btn ghost sm" onClick={() => setReplyTo(null)}>×</button>
            </div>
          )}
          <textarea className="input" rows={3} placeholder="Write a reply…"
            value={reply} onChange={(e) => setReply(e.target.value)} />
          <button className="btn sm" style={{ marginTop: 8 }} disabled={!reply.trim()}
            onClick={post}>Post</button>
        </div>
      </div>
    </Shell>
  );
}
