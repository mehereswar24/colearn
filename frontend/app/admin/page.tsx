"use client";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api } from "@/lib/api";

type ReportItem = {
  id: string; system: boolean; subject_type: string; subject_id: string;
  reason: string; note: string; status: string;
  context: { id: string; content: string; flagged: boolean }[] | null;
  created_at: string;
};

const ACTIONS = ["dismiss", "delete_content", "warn", "mute_24h", "mute_7d", "ban"];

export default function Admin() {
  const [reports, setReports] = useState<ReportItem[]>([]);
  const [stats, setStats] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState("");

  const load = useCallback(() => {
    api<ReportItem[]>("/admin/reports").then(setReports)
      .catch((e) => setErr(e instanceof Error ? e.message : "forbidden"));
    api<Record<string, unknown>>("/admin/stats").then(setStats).catch(() => {});
  }, []);
  useEffect(load, [load]);

  async function act(id: string, action: string) {
    await api(`/admin/reports/${id}/action`, {
      method: "POST", body: JSON.stringify({ action }),
    });
    load();
  }

  return (
    <Shell>
      <div className="page">
        <h1>Moderation</h1>
        <p className="sub">Report queue and platform health.</p>
        {err && <div className="error">{err}</div>}

        {stats && (
          <div className="row" style={{ flexWrap: "wrap", gap: 10, marginBottom: 24 }}>
            {Object.entries(stats).map(([k, v]) => (
              <div className="card" key={k} style={{ padding: "10px 16px" }}>
                <div style={{ fontSize: 12, color: "var(--text-faint)" }}>
                  {k.replaceAll("_", " ")}
                </div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>
                  {v === null ? "—" : String(v)}
                </div>
              </div>
            ))}
          </div>
        )}

        <h1 style={{ fontSize: 16, marginBottom: 10 }}>Open reports</h1>
        {reports.length === 0 && <div className="empty"><p>Queue is clear. 🎉</p></div>}
        {reports.map((r) => (
          <div className="card" key={r.id}>
            <div className="row" style={{ marginBottom: 8 }}>
              <span className="chip">{r.reason}</span>
              <span className="chip dim">{r.subject_type}</span>
              {r.system && <span className="chip dim">auto-flagged</span>}
              <span style={{ fontSize: 12.5, color: "var(--text-faint)" }}>{r.note}</span>
            </div>
            {r.context && (
              <div style={{ maxHeight: 200, overflowY: "auto", marginBottom: 10,
                            fontSize: 13.5 }}>
                {r.context.map((m) => (
                  <div key={m.id} style={{
                    padding: "4px 8px", borderRadius: 6,
                    background: m.flagged ? "rgba(248,113,113,0.12)" : "transparent",
                  }}>
                    {m.content}
                  </div>
                ))}
              </div>
            )}
            <div className="row" style={{ flexWrap: "wrap" }}>
              {ACTIONS.map((a) => (
                <button key={a} className={`btn sm ${a === "ban" ? "danger" : "ghost"}`}
                  onClick={() => act(r.id, a)}>
                  {a.replaceAll("_", " ")}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </Shell>
  );
}
