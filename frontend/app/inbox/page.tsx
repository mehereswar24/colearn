"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type Proposal = {
  id: string; kind: string; status: string; shared_topics: string[];
  their_levels: Record<string, string>; their_activity: string; why: string;
  my_response: string | null; room_id: string | null; their_handle?: string;
  created_at: string; expires_at: string;
};

export default function Inbox() {
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [err, setErr] = useState("");

  const load = () => api<Proposal[]>("/matches").then(setProposals).catch(() => {});
  useEffect(() => { load(); }, []);

  async function respond(id: string, action: "accept" | "decline") {
    setErr("");
    try {
      await api(`/matches/${id}/respond`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      load();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Failed");
    }
  }

  const open = proposals.filter((p) => p.status === "proposed");
  const resolved = proposals.filter((p) => p.status !== "proposed");

  return (
    <Shell>
      <div className="page">
        <h1>Inbox</h1>
        <p className="sub">
          People learning what you&apos;re learning. Nobody sees your name — or you
          theirs — until you both say yes.
        </p>
        {err && <div className="error">{err}</div>}

        {open.length === 0 && (
          <div className="empty">
            <div className="big">🔭</div>
            <p>No match proposals right now.</p>
            <p style={{ fontSize: 13, marginTop: 6 }}>
              Keep learning with the tutor — proposals appear as CoLearn learns
              what you&apos;re into. (Matching requires a verified email.)
            </p>
          </div>
        )}

        {open.map((p) => (
          <div className="card" key={p.id}>
            <div className="row">
              <div className="grow">
                <div style={{ fontWeight: 600, marginBottom: 6 }}>{p.why}</div>
                <div>
                  {p.shared_topics.map((t) => (
                    <span className="chip" key={t}>
                      {t}
                      {p.their_levels[t] ? ` · ${p.their_levels[t]}` : ""}
                    </span>
                  ))}
                </div>
                <div style={{ fontSize: 13, color: "var(--text-faint)", marginTop: 8 }}>
                  They&apos;re {p.their_activity}.
                  {p.my_response === "accept" && " You accepted — waiting for them."}
                </div>
              </div>
              {p.my_response !== "accept" && (
                <>
                  <button className="btn" onClick={() => respond(p.id, "accept")}>
                    Accept
                  </button>
                  <button className="btn ghost" onClick={() => respond(p.id, "decline")}>
                    Decline
                  </button>
                </>
              )}
            </div>
          </div>
        ))}

        {resolved.length > 0 && (
          <>
            <h1 style={{ fontSize: 16, margin: "28px 0 10px" }}>Earlier</h1>
            {resolved.map((p) => (
              <div className="card" key={p.id} style={{ opacity: 0.8 }}>
                <div className="row">
                  <div className="grow">
                    <span className="chip dim">{p.status}</span>{" "}
                    {p.shared_topics.map((t) => (
                      <span className="chip dim" key={t}>{t}</span>
                    ))}
                    {p.their_handle && (
                      <span style={{ marginLeft: 8, fontSize: 13.5 }}>
                        with <b>{p.their_handle}</b>
                      </span>
                    )}
                  </div>
                  {p.room_id && (
                    <Link className="btn sm" href={`/rooms/${p.room_id}`}>
                      Open room →
                    </Link>
                  )}
                </div>
              </div>
            ))}
          </>
        )}
      </div>
    </Shell>
  );
}
