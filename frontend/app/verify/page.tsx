"use client";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api } from "@/lib/api";

function VerifyForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState(params.get("email") ?? "");
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const [cooldown, setCooldown] = useState(0);

  async function resend() {
    if (cooldown > 0 || !email) return;
    await api("/auth/resend", {
      method: "POST", body: JSON.stringify({ email }),
    }).catch(() => {});
    setCooldown(60);
    const iv = setInterval(() => {
      setCooldown((c) => {
        if (c <= 1) clearInterval(iv);
        return c - 1;
      });
    }, 1000);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      await api("/auth/verify", {
        method: "POST",
        body: JSON.stringify({ email, code }),
      });
      router.push("/chat");
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Verification failed");
    }
  }

  return (
    <form className="auth-card" onSubmit={submit}>
      <h1>Check your inbox</h1>
      <p className="sub">
        Enter the 6-digit code we sent you. (Dev mode: the code is printed in the
        backend console.) You can chat with the tutor right away — verification
        just unlocks matching.
      </p>
      <div className="field">
        <label>Email</label>
        <input className="input" type="email" value={email}
          onChange={(e) => setEmail(e.target.value)} required />
      </div>
      <div className="field">
        <label>Code</label>
        <input className="input" inputMode="numeric" maxLength={6} value={code}
          onChange={(e) => setCode(e.target.value)} required autoFocus
          style={{ letterSpacing: "0.4em", fontFamily: "var(--mono)" }} />
      </div>
      <button className="btn" style={{ width: "100%" }}>Verify</button>
      {err && <div className="error">{err}</div>}
      <div className="foot row">
        <button type="button" className="btn ghost sm" onClick={resend}
          disabled={cooldown > 0}>
          {cooldown > 0 ? `Resend in ${cooldown}s` : "Resend code"}
        </button>
        <span className="grow" />
        <a href="/chat">Skip for now →</a>
      </div>
    </form>
  );
}

export default function Verify() {
  return (
    <div className="auth-wrap">
      <Suspense><VerifyForm /></Suspense>
    </div>
  );
}
