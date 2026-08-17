"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";

export default function Signup() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await api("/auth/signup", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      // Signup deliberately returns no session cookie: it answers identically
      // for a new and an already-registered address, so it cannot be used to
      // enumerate accounts. The session therefore comes from an explicit
      // login. Raw fetch, not api(): a failure here means the address was
      // already taken, and api() would bounce to /login and say so.
      await fetch("/api/v1/auth/login", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      }).catch(() => {});
      router.push(`/verify?email=${encodeURIComponent(email)}`);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Signup failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={submit}>
        <h1>Join CoLearn</h1>
        <p className="sub">
          You get a pseudonym. Your chats stay private — only the <em>topics</em> you
          learn are ever used to connect you with others, and only if you say yes.
        </p>
        <div className="field">
          <label>Email</label>
          <input className="input" type="email" value={email}
            onChange={(e) => setEmail(e.target.value)} required autoFocus />
        </div>
        <div className="field">
          <label>Password (8+ characters)</label>
          <input className="input" type="password" minLength={8} value={password}
            onChange={(e) => setPassword(e.target.value)} required />
        </div>
        <button className="btn" style={{ width: "100%" }} disabled={busy}>
          {busy ? "Creating…" : "Create account"}
        </button>
        {err && <div className="error">{err}</div>}
        <div className="foot">
          Already have an account? <Link href="/login">Log in</Link>
        </div>
      </form>
    </div>
  );
}
