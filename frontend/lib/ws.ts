/** WebSocket client with auto-reconnect + event replay (E2). */

export type WsEvent = {
  t: string;
  event_id?: number;
  room_id?: string;
  [k: string]: unknown;
};

type Listener = (e: WsEvent) => void;

// Same host the page was loaded from, so remote visitors connect back to the
// right machine. Override with NEXT_PUBLIC_WS_URL when deploying behind a
// tunnel/reverse proxy (e.g. wss://api.example.com/api/v1/ws).
const WS_URL =
  process.env.NEXT_PUBLIC_WS_URL
  ?? (typeof window !== "undefined"
    ? `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.hostname}:8020/api/v1/ws`
    : "ws://localhost:8020/api/v1/ws");

export class WsClient {
  private ws: WebSocket | null = null;
  private listeners = new Set<Listener>();
  private rooms = new Set<string>();
  private lastEventId = 0;
  private backoff = 1000;
  private closed = false;

  connect(): void {
    this.closed = false;
    this.open();
  }

  private open(): void {
    if (this.closed) return;
    this.ws = new WebSocket(WS_URL);
    this.ws.onopen = () => {
      this.backoff = 1000;
      if (this.rooms.size) {
        this.send({ t: "sub", rooms: [...this.rooms] });
        this.send({ t: "resume", rooms: [...this.rooms], last_event_id: this.lastEventId });
      }
    };
    this.ws.onmessage = (ev) => {
      const event: WsEvent = JSON.parse(ev.data);
      if (event.event_id && event.event_id > this.lastEventId) {
        this.lastEventId = event.event_id;
      }
      this.listeners.forEach((fn) => fn(event));
    };
    this.ws.onclose = () => {
      if (this.closed) return;
      setTimeout(() => this.open(), this.backoff);
      this.backoff = Math.min(this.backoff * 2, 30000);
    };
    this.ws.onerror = () => this.ws?.close();
  }

  close(): void {
    this.closed = true;
    this.ws?.close();
  }

  send(payload: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(payload));
    }
  }

  subscribe(roomId: string): void {
    this.rooms.add(roomId);
    this.send({ t: "sub", rooms: [roomId] });
  }

  unsubscribe(roomId: string): void {
    this.rooms.delete(roomId);
    this.send({ t: "unsub", rooms: [roomId] });
  }

  sendMessage(roomId: string, content: string): void {
    this.send({
      t: "msg", room_id: roomId, content,
      client_msg_id: crypto.randomUUID(),
    });
  }

  typing(roomId: string): void {
    this.send({ t: "typing", room_id: roomId });
  }

  on(fn: Listener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }
}
