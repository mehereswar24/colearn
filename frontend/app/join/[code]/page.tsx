"use client";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

export default function JoinPage() {
  const { code } = useParams<{ code: string }>();
  const router = useRouter();
  const [err, setErr] = useState("");

  useEffect(() => {
    api<{ room_id: string }>(`/join/${code}`, { method: "POST" })
      .then((r) => router.replace(`/rooms/${r.room_id}`))
      .catch((e) => setErr(e instanceof Error ? e.message : "Invite invalid"));
  }, [code, router]);

  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <h1>{err ? "Can't join" : "Joining…"}</h1>
        {err && <p className="sub">{err}</p>}
        {err && <a className="btn ghost sm" href="/rooms">Back to rooms</a>}
      </div>
    </div>
  );
}
