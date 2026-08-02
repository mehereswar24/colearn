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

/** POST a chat message (or regenerate) and consume the SSE stream. */
export async function streamChat(
  sessionId: string,
  content: string | null,  // null -> regenerate the last reply
  onDelta: (text: string) => void,
  onDone: (interrupted: boolean) => void,
  onError: (detail: string) => void,
  signal?: AbortSignal,
): Promise<void> {
  const url = content === null
    ? `/api/v1/sessions/${sessionId}/regenerate`
    : `/api/v1/sessions/${sessionId}/messages`;
  let res: Response;
  try {
    res = await fetch(url, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: content === null ? undefined : JSON.stringify({ content }),
      signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") { onDone(true); return; }
    onError("Network error");
    return;
  }
  if (!res.ok || !res.body) {
    onError(`Request failed (${res.status})`);
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    let step: ReadableStreamReadResult<Uint8Array>;
    try {
      step = await reader.read();
    } catch (e) {
      if ((e as Error).name === "AbortError") { onDone(true); return; }
      throw e;
    }
    const { done, value } = step;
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
