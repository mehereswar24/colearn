"""WebSocket hub (E2): per-user sockets, room subscriptions, presence,
per-room event ring buffer for resume/replay. Single-process (Redis later)."""
import asyncio
import itertools
import json
from collections import defaultdict, deque

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self._sockets: dict[str, set[WebSocket]] = defaultdict(set)  # user -> ws
        self._subs: dict[str, set[str]] = defaultdict(set)           # room -> users
        self._buffers: dict[str, deque] = defaultdict(lambda: deque(maxlen=500))
        self._event_seq = itertools.count(1)
        self._lock = asyncio.Lock()

    # -- connection lifecycle -------------------------------------------------
    async def connect(self, user_id: str, ws: WebSocket) -> None:
        async with self._lock:
            self._sockets[user_id].add(ws)

    async def disconnect(self, user_id: str, ws: WebSocket) -> None:
        async with self._lock:
            self._sockets[user_id].discard(ws)
            if not self._sockets[user_id]:
                del self._sockets[user_id]
                for room_id in [r for r, users in self._subs.items() if user_id in users]:
                    self._subs[room_id].discard(user_id)
                    await self._broadcast_presence(room_id)

    async def subscribe(self, user_id: str, room_ids: list[str]) -> None:
        for rid in room_ids:
            self._subs[rid].add(user_id)
            await self._broadcast_presence(rid)

    async def unsubscribe(self, user_id: str, room_ids: list[str]) -> None:
        for rid in room_ids:
            self._subs[rid].discard(user_id)
            await self._broadcast_presence(rid)

    def online_in_room(self, room_id: str) -> list[str]:
        return [u for u in self._subs.get(room_id, set()) if u in self._sockets]

    # -- delivery -------------------------------------------------------------
    async def send_to_user(self, user_id: str, event: dict) -> None:
        event.setdefault("event_id", next(self._event_seq))
        payload = json.dumps(event)
        for ws in list(self._sockets.get(user_id, ())):
            try:
                await ws.send_text(payload)
            except Exception:
                pass  # dead socket; cleaned up on its receive loop exit

    async def broadcast_room(self, room_id: str, event: dict,
                             buffer: bool = True) -> None:
        event.setdefault("event_id", next(self._event_seq))
        event["room_id"] = room_id
        if buffer:
            self._buffers[room_id].append(event)
        for user_id in list(self._subs.get(room_id, ())):
            await self.send_to_user(user_id, dict(event))

    async def replay(self, user_id: str, room_id: str, last_event_id: int) -> int:
        """Send buffered events newer than last_event_id. Returns count sent."""
        sent = 0
        for event in self._buffers.get(room_id, ()):
            if event.get("event_id", 0) > last_event_id:
                await self.send_to_user(user_id, dict(event))
                sent += 1
        return sent

    async def _broadcast_presence(self, room_id: str) -> None:
        await self.broadcast_room(
            room_id,
            {"t": "presence", "online": self.online_in_room(room_id)},
            buffer=False,
        )


hub = Hub()
