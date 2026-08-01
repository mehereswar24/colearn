"use client";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { api, type Me } from "@/lib/api";

export default function Settings() {
  const [me, setMe] = useState<Me | null>(null);
  const [saved, setSaved] = useState(false);
  const [handleDraft, setHandleDraft] = useState("");

  useEffect(() => {
    api<Me>("/auth/me").then((m) => {
      setMe(m);
      setHandleDraft(m.handle);
    }).catch(() => {});
  }, []);

  async function saveHandle() {
    try {
      const next = await api<Me>("/me/handle", {
        method: "PATCH", body: JSON.stringify({ handle: handleDraft }),
      });
      setMe(next);
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      alert(e instanceof Error ? e.message : "Failed");
    }
  }

  async function patch(update: Record<string, unknown>) {
    const next = await api<Me>("/me/settings", {
      method: "PATCH",
      body: JSON.stringify(update),
    });
    setMe(next);
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  }

  async function exportData() {
    const data = await api<Record<string, unknown>>("/me/export", { method: "POST" });
    const blob = new Blob([JSON.stringify(data, null, 2)],
      { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "colearn-export.json";
    a.click();
    URL.revokeObjectURL(a.href);
  }

  async function deleteAccount() {
    if (!confirm("Delete your account? You have 7 days to change your mind "
                 + "by logging back in and cancelling.")) return;
    await api("/me/delete", { method: "POST" });
    alert("Deletion scheduled. Sorry to see you go.");
    location.href = "/login";
  }

  if (!me) return <Shell><div className="page" /></Shell>;
  const s = me.settings as Record<string, unknown>;

  return (
    <Shell>
      <div className="page" style={{ maxWidth: 620 }}>
        <h1>Settings</h1>
        <p className="sub">Signed in as <b>{me.handle}</b> ({me.email})</p>

        <div className="card">
          <label className="toggle" style={{ fontSize: 15 }}>
            <input type="checkbox" checked={Boolean(s.discoverable)}
              onChange={(e) => patch({ discoverable: e.target.checked })} />
            <span>
              <b>Discoverable</b> — allow CoLearn to propose matches with people
              learning similar topics. Off means you&apos;re invisible to matching.
            </span>
          </label>
        </div>
        <div className="card">
          <label className="toggle" style={{ fontSize: 15 }}>
            <input type="checkbox" checked={Boolean(s.incognito_default)}
              onChange={(e) => patch({ incognito_default: e.target.checked })} />
            <span>
              <b>Incognito by default</b> — new tutor sessions start incognito
              (never analyzed for topics).
            </span>
          </label>
        </div>
        <div className="card">
          <div className="row">
            <span style={{ fontWeight: 600 }}>Digest email</span>
            <select className="input" style={{ width: 140 }}
              value={String(s.digest_email ?? "weekly")}
              onChange={(e) => patch({ digest_email: e.target.value })}>
              <option value="off">off</option>
              <option value="daily">daily</option>
              <option value="weekly">weekly</option>
            </select>
          </div>
        </div>
        {saved && <div className="notice" style={{ marginTop: 14 }}>Saved.</div>}

        <h1 style={{ fontSize: 16, margin: "28px 0 10px" }}>Identity</h1>
        <div className="card">
          <div className="row">
            <div className="grow" style={{ fontSize: 14 }}>
              <b>Handle</b> — your public name. Changeable once every 30 days.
            </div>
            <input className="input" style={{ width: 180 }} value={handleDraft}
              onChange={(e) => setHandleDraft(e.target.value.toLowerCase())}
              pattern="[a-z0-9-]{3,24}" />
            <button className="btn ghost sm" disabled={handleDraft === me.handle}
              onClick={saveHandle}>Save</button>
          </div>
        </div>

        <h1 style={{ fontSize: 16, margin: "28px 0 10px" }}>Your data</h1>
        <div className="card">
          <div className="row">
            <div className="grow" style={{ fontSize: 14 }}>
              Download everything CoLearn has about you as JSON.
            </div>
            <button className="btn ghost sm" onClick={exportData}>Export</button>
          </div>
        </div>
        <div className="card">
          <div className="row">
            <div className="grow" style={{ fontSize: 14 }}>
              Delete your account. 7-day grace period, then everything is
              permanently removed. Matching stops immediately.
            </div>
            <button className="btn danger sm" onClick={deleteAccount}>
              Delete account
            </button>
          </div>
        </div>
      </div>
    </Shell>
  );
}
