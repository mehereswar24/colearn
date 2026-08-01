export type Me = {
  id: string; email: string; handle: string; email_verified: boolean;
  role: string; settings: Record<string, unknown>;
};

export async function api<T = unknown>(
  path: string, init?: RequestInit
): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (res.status === 401) {
    if (typeof window !== "undefined" && !location.pathname.startsWith("/login")) {
      location.href = "/login";
    }
    throw new Error("unauthenticated");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch { /* keep statusText */ }
    throw new Error(detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

/** POST a tutor message and consume the SSE stream. */
export async function streamChat(
  sessionId: string,
  content: string,
  onDelta: (text: string) => void,
  onDone: (interrupted: boolean) => void,
  onError: (detail: string) => void,
): Promise<void> {
  const res = await fetch(`/api/v1/sessions/${sessionId}/messages`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!res.ok || !res.body) {
    onError(`Request failed (${res.status})`);
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const events = buf.split("\n\n");
    buf = events.pop() ?? "";
    for (const raw of events) {
      const typeMatch = raw.match(/^event: (\w+)$/m);
      const dataMatch = raw.match(/^data: (.+)$/m);
      if (!typeMatch || !dataMatch) continue;
      const data = JSON.parse(dataMatch[1]);
      if (typeMatch[1] === "delta") onDelta(data.text);
      else if (typeMatch[1] === "done") onDone(data.interrupted);
      else if (typeMatch[1] === "error") onError(data.detail);
    }
  }
}
