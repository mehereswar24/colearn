# CoLearn — End-to-End Implementation Plan (v2, detailed)

An AI-native co-learning network: while you learn with an AI tutor, the platform
derives *what* you're learning, matches you with people learning adjacent things,
and pulls you into shared spaces (rooms, forums, artifacts) where the AI is a
participant.

Stack: Next.js (App Router) · FastAPI · SQLite+sqlite-vec (dev) → Postgres+pgvector (prod)
· Ollama `nomic-embed-text` embeddings · Claude API (tutor/facilitator, Ollama fallback in dev)
· FastAPI WebSockets · local gate scripts (no hosted CI).

---

## 0. Glossary

| Term | Meaning |
|---|---|
| Session | One tutor-chat conversation belonging to a user |
| Snapshot | Derived record: topic labels + embedding for a window of a session |
| Session vector | Recency-weighted mean of a session's snapshot embeddings |
| Profile vector | Decayed aggregate of a user's session vectors (half-life 7 days) |
| Match event | A proposed connection between 2+ users, requiring double opt-in |
| Room | Real-time chat space (ephemeral → persistent) with an AI facilitator |
| Forum | Persistent async community auto-created from topic clusters |
| Artifact | Structured object attached to a room/forum: note, quiz, resource, path |

---

## 1. Feature catalog (complete, numbered)

Conventions per feature: **Behavior** (exact), **Edge cases**, **AC** (acceptance criteria).
Phases: P0 spike, P1 MVP, P2 collaboration, P3 scale.

### EPIC A — Identity, Auth, Account

**A1. Email/password auth (P1)**
- Behavior: Signup with email + password (argon2id). Email verification token
  (6-digit code, 15-min expiry) required before matching is enabled (chat works
  unverified). Login issues an opaque session token stored server-side
  (`auth_sessions` table), delivered as HttpOnly `Secure` `SameSite=Lax` cookie
  via the Next.js BFF route (`/api/auth/*` proxies to FastAPI). Sliding
  expiration 30 days, absolute 90 days. Logout deletes the server session.
- Edge: duplicate email → generic "check your inbox" (no enumeration); 5 failed
  logins per 15 min per email+IP → 429 with backoff.
- AC: signup→verify→login→refresh page keeps session→logout kills it; cookie
  never readable from JS; passwords never logged.

**A2. Pseudonymous identity (P1)**
- Behavior: On signup, generate handle `adjective-noun-NN` (e.g. `curious-heron-42`);
  user may edit once per 30 days (uniqueness enforced, 3–24 chars, `[a-z0-9-]`).
  Deterministic identicon avatar from handle hash. Real name/email are NEVER
  exposed in any API response other than `/me`.
- AC: grep the OpenAPI schema — no endpoint except `/me` returns `email`.

**A3. Settings (P1)**
- Behavior: `GET/PATCH /me/settings`. Fields: `discoverable` (bool, default true —
  master matching switch), `incognito_default` (bool, default false), `timezone`
  (IANA), `languages` (list, default ["en"]), `digest_email` (off|daily|weekly,
  default weekly), `dm_policy` (matches_only|room_members|nobody).
- AC: setting `discoverable=false` removes the user's vectors from the match
  index within 60s (worker honors a tombstone) and hides them from all k-NN results.

**A4. Data export & deletion (P2)**
- Behavior: `POST /me/export` → background job → downloadable JSON zip (sessions,
  messages, artifacts, matches). `POST /me/delete` → 7-day grace, then hard
  delete rows + vectors; room messages are re-attributed to `deleted-user`.
- AC: after deletion completes, the user's embedding count in the vector index is 0.

### EPIC B — AI Tutor (capture surface)

**B1. Session management (P1)**
- Behavior: `POST /sessions` (optional `title`, `incognito`), `GET /sessions`
  (paginated, newest first, shows title + top 3 topic labels + last activity),
  `PATCH /sessions/{id}` (rename, toggle incognito), `DELETE /sessions/{id}`
  (deletes messages AND all derived snapshots/vector entries from that session,
  and triggers profile-vector recompute).
- Edge: toggling incognito ON mid-session deletes snapshots already derived
  from it (retroactive, so the toggle is trustworthy).
- AC: delete session → its snapshots gone from vector index within 60s.

**B2. Tutor chat with streaming (P1)**
- Behavior: `POST /sessions/{id}/messages` with SSE streaming response
  (`text/event-stream`; events: `delta`, `done`, `error`). Frontend renders
  markdown + syntax-highlighted code, copy button per code block. Message
  history window sent to LLM: rolling summary (updated every 20 messages by a
  cheap model call) + last 12 raw messages. Max user message 8k chars.
- Edge: stream aborts → partial assistant message persisted with `interrupted=true`
  and a "continue" affordance; provider timeout 60s → `error` event + retry button.
- AC: p50 first-token < 1.5s (API) ; refresh mid-stream shows persisted partial.

**B3. Model routing (P1)**
- Behavior: `LLM_PROVIDER=claude|ollama` env. Roles: `tutor` → claude-sonnet-5
  (dev fallback: qwen2.5-coder:7b via Ollama), `extractor` (topic snapshots,
  titles, summaries) → claude-haiku-4-5 (fallback: same local model),
  `facilitator` → claude-sonnet-5. Single `llm.py` service exposing
  `complete(role, messages, stream=False)`; provider-agnostic; retries 2× with
  exponential backoff on 429/5xx; per-user daily token budget (env, default
  200k) → over budget returns a friendly 402-style chat notice.
- AC: switching env var swaps providers with no code change; budget exhaustion
  never 500s.

**B4. Auto-titling (P1)**
- Behavior: after message #2, extractor generates ≤6-word title; regenerated at
  message #10 if user hasn't renamed manually (`title_locked` flag on manual rename).
- AC: manual rename is never overwritten.

**B5. Topic snapshot pipeline (P0 — this is the spike)**
- Behavior: Trigger = every 6 new messages in a session OR 5 min of inactivity
  with ≥2 unprocessed messages (debounced worker). Window = up to last 10
  messages. Extractor returns strict JSON:
  `{topics:[{label, confidence 0..1}] (2–5), difficulty:"intro|intermediate|advanced", language:"en"}`.
  Labels are canonicalized: lowercase, `domain: subtopic` format (e.g.
  `"ml: transformer attention"`, `"webdev: fastapi auth"`). Window text is
  embedded with nomic-embed-text (768-d, cosine-normalized). Persist snapshot
  row + vector. Snapshots from incognito sessions are never created.
- Edge: JSON parse failure → 1 retry with repair prompt → skip window (log);
  non-learning chit-chat → extractor may return `topics: []` → no snapshot.
- AC (spike exit): on the synthetic corpus (§8), ≥80% of extracted labels judged
  correct by manual review; embedding of two sessions about the same subtopic
  has cosine ≥ 0.80; unrelated pairs < 0.60.

**B6. "What CoLearn knows about me" transparency page (P1)**
- Behavior: `/me/learning` — list of current topic labels with strength bars,
  source sessions, and per-topic **Forget** button (`DELETE /me/topics/{label}`)
  which removes contributing snapshots and recomputes the profile vector.
- AC: forgetting a topic makes it disappear from future match explanations.

### EPIC C — Learning profile & vectors

**C1. Session vector (P0)**
- Exponentially weighted mean of the session's snapshot embeddings, weight
  `exp(-Δt/τ)`, τ = 30 min; re-normalized. Stored on the session row, updated
  on each new snapshot.

**C2. Profile vector (P1)**
- Nightly (and on-demand after deletions): weighted mean of session vectors,
  weight `exp(-age_days/7) × log(1+snapshot_count)`; normalized. Stored in
  `user_profiles` + vector index `profiles`.

**C3. Level signal (P2)**
- Per topic label: mode of `difficulty` across contributing snapshots →
  `intro|intermediate|advanced`. Used in match scoring and facilitator "level cards".

### EPIC D — Matching

**D1. Async matcher (P1 — the backbone)**
- Behavior: worker runs hourly. For each discoverable, verified user active in
  the last 7 days: k-NN (k=20) over `profiles` index, exclude self, existing
  non-expired matches with same user, blocked pairs, and language-incompatible
  users. Candidate filter: cosine ≥ **0.78** AND ≥1 shared canonical topic label
  (exact or same `domain:` prefix + label cosine ≥ 0.85). Score =
  `0.6·cosine + 0.2·label_overlap_ratio + 0.1·level_compat + 0.1·recency_boost`.
  Take top 3 per user per day (per-user daily cap). Create `match_events`
  (kind=async, status=proposed, expiry 7 days), notify both.
- Level compat: same level 1.0, adjacent 0.7, two apart 0.4 (mixing is fine,
  just slightly discouraged).
- AC: worker is idempotent (re-run creates no duplicate proposals); no user
  ever receives >3 proposals/day.

**D2. Match proposal card + inbox (P1)**
- Behavior: `/inbox` lists proposals. Card shows: shared topic labels (chips),
  "why you matched" sentence (template-generated from labels, no LLM needed),
  the other user's level per shared topic, and their activity recency bucket
  ("active today/this week"). **No handle, no avatar** until both accept.
  Actions: Accept / Decline / Report. Both accept → reveal handles + auto-create
  an ephemeral room seeded by the facilitator (E3). One declines → status
  declined (other side sees "expired", never "declined"). 7 days → expired.
- AC: identity is not present in the proposal API payload (verify by schema);
  double-accept always creates exactly one room (unique constraint on match_id).

**D3. Match feedback (P1)**
- Behavior: inside a match-created room, a one-tap "Was this a good match? 👍/👎"
  after 24h or 20 messages (whichever first). Stored on `match_events.feedback`.
  Weekly job prints threshold-tuning report (feedback vs. score buckets).
- AC: feedback recorded once per user per match; report script exists in `scripts/`.

**D4. Live matching (P3)**
- Behavior: every 60s, sessions active in last 10 min (non-incognito,
  discoverable) → k-NN over *session* vectors, cosine ≥ 0.80 + label overlap →
  WS toast: "Someone is exploring ⟨topic⟩ right now — start a room?" Same
  double-opt-in. Cooldown: max 1 live prompt per user per 2h.
- AC: prompt round-trip (both accept → in room) < 10s.

**D5. Group matches (P3)**
- Extend D1 to propose 3–5 person groups when a cluster of mutually-similar
  users exists (all pairwise cosine ≥ 0.75). All must accept within 72h; room
  opens when ≥2 accept.

### EPIC E — Rooms (real-time)

**E1. Room lifecycle (P1)**
- Kinds: `ephemeral` (from a match; auto-archives after 14 days of inactivity),
  `persistent` (graduated or user-created P2), `forum` thread rooms (F2).
- Graduation (P2): ephemeral room with ≥30 human messages from ≥2 users across
  ≥2 distinct days → banner "Make this a study group?" → any member confirms →
  name + description (LLM-suggested, editable) → kind=persistent, invite link enabled.
- AC: archive job closes stale ephemeral rooms and posts a farewell summary
  artifact (note) authored by the facilitator.

**E2. Real-time chat (P1)**
- Behavior: WS endpoint `GET /ws` (auth via cookie at upgrade). Protocol §5.
  Presence (online members), typing indicators (3s debounce), delivery of
  messages, message history via REST (`GET /rooms/{id}/messages?before=`,
  50/page). Text + markdown; images/files deferred to P3. Max 4k chars/message.
  Rate limit 10 msgs/10s per user per room.
- Edge: WS drop → client reconnects with `last_event_id`, server replays missed
  room events from a 500-event ring buffer; beyond that client refetches via REST.
- AC: two browsers exchange messages < 300ms locally; kill server → reconnect →
  no lost/duplicated messages (idempotent `client_msg_id`).

**E3. AI facilitator (P1 core, P2 tools)**
- Trigger policy — **decided in code, not by the LLM**. The facilitator is invoked when:
  1. Room created from a match → posts intro: shared topics, each member's level
     card (labels only, never chat excerpts), 2 suggested starter questions.
  2. `@ai` mention → responds (streamed into the room).
  3. A message ending in `?` gets no reply for 120s while ≥2 members online → answers.
  4. New member joins a room with ≥10 messages → posts catch-up summary (DM'd
     to the joiner, not the room, to reduce noise).
  5. Silence ≥10 min after an active burst (≥10 msgs in prior 30 min) → posts ONE
     nudge (next-step suggestion or 1-question quiz). Max 1 nudge/2h/room.
  - Global cap: facilitator ≤ 1 message per 5 human messages (except direct @ai).
- Slash commands (P2): `/summarize` (→ note artifact), `/quiz [n]` (→ quiz
  artifact, default 4 questions), `/explain <topic> [level]`, `/resources`
  (curates links mentioned + suggests 3 more), `/path` (proposes learning path
  artifact). Commands and outputs visible to the whole room.
- Context per invocation: room rolling summary (updated every 25 messages) +
  last 20 messages + member level cards + pinned artifacts list.
- AC: in a scripted 50-message replay test, facilitator speaks ≤ the cap and
  fires each trigger exactly per policy (unit-test the trigger engine with a
  fake clock — zero LLM calls needed to test it).

**E4. Invites & membership (P2)**
- Persistent rooms: invite links (`/join/{code}`, revocable, optional 7-day
  expiry), member list, founder can remove members, members can leave. Max
  room size 24 (beyond that, point people to the forum).
- AC: revoked link 404s; removed member's WS is closed and they lose read access.

**E5. DMs (P3)**
- 1:1 rooms creatable between users who share a room or an accepted match,
  gated by `dm_policy`. Same WS machinery, no facilitator by default.

### EPIC F — Forums (async communities)

**F1. Auto-community formation (P2)**
- Behavior: weekly worker builds k-NN graph (k=10) over profile vectors →
  Leiden community detection (fallback: HDBSCAN on vectors) → communities with
  ≥5 members and coherent labels (top-5 TF-IDF over topic labels) become
  forums. Extractor names them ("Transformer Internals", "FastAPI in
  Production"). Existing forums are matched to new clusters by centroid cosine
  ≥ 0.9 and updated, not duplicated. Users get a suggestion card: "You seem to
  be in ⟨forum⟩ territory — join?" (never auto-joined).
- AC: re-running the worker is idempotent; nobody is auto-subscribed.

**F2. Threads & posts (P2)**
- Behavior: forum → threads (title + body) → replies (1-level nesting) →
  reactions (👍 🎯 🤯). Markdown. Threads sortable by latest/top-week. An
  accepted async match (D2) can open as a private thread instead of a room if
  either user prefers ("Discuss async" option on the proposal card).
- AC: standard CRUD with author-or-mod permissions; edited posts show
  "edited" stamp.

**F3. AI seeding (P2 — cold-start killer)**
- Behavior: on forum creation, facilitator generates: pinned welcome post (what
  this community covers), 3 starter threads (one open question, one resource
  roundup, one "introduce your project"), and a weekly "digest" thread
  summarizing room/forum activity in that topic area. All AI posts are labeled
  `AI` visibly.
- AC: a brand-new forum is never empty; AI posts stop auto-generating once
  human weekly posts ≥ 5.

**F4. Subscriptions & watching (P2)**
- Join forum → in-app notifications for new threads; watch thread → notify on
  replies. Feeds the digest email (I2).

### EPIC G — Artifacts ("more than chat")

All artifacts live in one table (`artifacts`), rendered by `kind`, pinned in a
room/forum sidebar tab.

**G1. Shared notes (P2)**
- Behavior: one markdown doc per room (auto-created), plus user-created ones.
  Editing model: section-level locking — doc is a list of blocks; a user editing
  a block soft-locks it (WS-broadcast, 60s TTL heartbeat); others see the lock.
  Autosave 2s debounce; last-writer-wins *within* an unlocked block; full
  version history (every save = revision row, diff view). Facilitator
  `/summarize` appends a new block, never edits human blocks. (CRDT/Yjs is a
  P3+ upgrade only if block-locking proves painful.)
- AC: two users editing different blocks never clobber each other; history
  restores any revision.

**G2. Quizzes (P2)**
- Behavior: `/quiz` or Quiz tab "Generate" → facilitator produces 3–6 MCQs
  (strict JSON: question, 4 options, answer_idx, explanation) grounded in the
  room's recent discussion. Members answer independently; per-user scores
  private; aggregate revealed after ≥2 attempts or 24h ("¾ of us missed Q2" +
  facilitator offers to re-explain). Wrong answers append to a per-user
  "review queue" (P3: spaced repetition with SM-2-lite: intervals 1d/3d/7d/14d,
  daily "5 cards" prompt in tutor chat).
- AC: quiz JSON schema-validated (retry once on invalid); a user can't see
  aggregate before attempting.

**G3. Resource library (P2)**
- Behavior: any URL posted in a room/forum is auto-captured (worker fetches
  title + og:description only — no full scraping), deduped by normalized URL,
  AI-annotated with 1-sentence "why relevant", tagged with the room's topic
  labels, listed in the Resources tab with upvotes. Manual add supported.
  Community-level view aggregates across the forum's rooms.
- AC: same URL posted twice → one entry with 2 references; fetch failures
  degrade to bare URL entry.

**G4. Learning paths (P2)**
- Behavior: `/path` → facilitator proposes ordered checklist (5–12 steps, each:
  title, description, est. hours, optional linked resource) for the room's
  topic at the members' median level. Rendered as a shared checklist; each
  member checks items independently; per-member progress bars visible to the
  room ("social accountability"). Steps editable/reorderable by members;
  facilitator can suggest a step when a quiz reveals a gap.
- AC: progress is per-member; editing a step doesn't reset anyone's checkmarks.

**G5. Session→group handoff (P2, small but high-value)**
- Behavior: in tutor chat, a "Share to room" button on any assistant message →
  posts a quote-card (excerpt, max 600 chars, user-trimmed) into a chosen room.
  This is the ONLY path by which tutor-chat content reaches other users, and it
  is always explicit and user-initiated.
- AC: shared excerpt is stored as a room message of type `shared_excerpt` with
  a link back visible only to the sharer.

### EPIC H — Trust, safety, moderation

**H1. Block & report (P1)**
- Block: hides all content both ways, removes pair from matching forever,
  closes shared DMs. Report: on any message/post/user, reasons enum + free
  text → `reports` queue.
- AC: blocked pair can never be matched (matcher excludes; unit test).

**H2. Mod queue & roles (P2)**
- `role=admin|mod|user`. `/admin/reports`: view context (±10 messages),
  actions: dismiss, delete content, warn (templated DM from "CoLearn"),
  mute user 24h/7d (can read, can't post), ban. Audit log of all mod actions.

**H3. Automated flagging (P2)**
- Extractor-model toxicity check on room/forum posts (async, non-blocking);
  score ≥ threshold → auto-report to queue (never auto-delete). Facilitator
  never moralizes in-room.

**H4. Rate limits (P1)**
- Central middleware: auth 5/15min, messages 10/10s/room, sessions 20/day,
  reports 20/day, exports 1/day. 429 with `Retry-After`.

### EPIC I — Notifications

**I1. In-app (P1)**
- Bell + unread counts per room/forum. Types: match_proposed, match_accepted,
  room_message (mention or DM only — not every message), room_invite,
  thread_reply, quiz_ready, digest. Delivered over WS when online, else
  fetched on load (`GET /notifications`). Mark-read per item + all.

**I2. Email (P2)**
- Weekly (or daily, per setting) digest: new matches waiting, unread highlights,
  your topic momentum, one suggested forum. Transactional: verify-email,
  match-accepted. Provider: Resend/SES behind `email.py` interface; dev mode
  writes .eml files to disk.
- AC: unsubscribe link works without login (signed token).

### EPIC J — Admin & analytics

**J1. Metrics (P1, minimal)**
- Event log table: signup, session_started, snapshot_created, match_proposed/
  accepted/declined, room_message, artifact_created, feedback. Nightly rollup
  script → `/admin/stats` (counts, D1/D7 retention, match accept rate, % rooms
  with ≥10 human messages — the north-star: **weekly connected learners** =
  users who sent ≥1 human-to-human message this week).

**J2. Ops (P1)**
- `/healthz` (DB, vector index, LLM provider ping), structured JSON logs,
  error tracking (Sentry optional env).

---

## 2. Data model (full DDL, SQLite dialect; pgvector types noted)

```sql
CREATE TABLE users (
  id            TEXT PRIMARY KEY,          -- uuid7
  email         TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  handle        TEXT UNIQUE NOT NULL,
  handle_changed_at TEXT,
  email_verified INTEGER NOT NULL DEFAULT 0,
  role          TEXT NOT NULL DEFAULT 'user',      -- user|mod|admin
  settings      TEXT NOT NULL DEFAULT '{}',        -- json (A3 fields)
  created_at    TEXT NOT NULL, deleted_at TEXT
);
CREATE TABLE auth_sessions (
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE learning_sessions (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
  title TEXT, title_locked INTEGER DEFAULT 0,
  incognito INTEGER NOT NULL DEFAULT 0,
  rolling_summary TEXT,
  session_vector BLOB,                     -- float32[768]; pgvector: vector(768)
  last_activity_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE messages (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES learning_sessions(id),
  role TEXT NOT NULL,                      -- user|assistant
  content TEXT NOT NULL, interrupted INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE topic_snapshots (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES learning_sessions(id),
  user_id TEXT NOT NULL,
  topics TEXT NOT NULL,                    -- json [{label, confidence}]
  difficulty TEXT, language TEXT,
  embedding BLOB NOT NULL,                 -- also mirrored into sqlite-vec/pgvector index
  first_msg_id TEXT, last_msg_id TEXT, created_at TEXT NOT NULL
);
CREATE TABLE user_profiles (
  user_id TEXT PRIMARY KEY REFERENCES users(id),
  interest_vector BLOB, topic_labels TEXT DEFAULT '[]',  -- json [{label, strength, level}]
  updated_at TEXT
);
CREATE TABLE match_events (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,               -- async|live|group
  user_ids TEXT NOT NULL,                                -- json array
  score REAL, topic_overlap TEXT,                        -- json labels
  status TEXT NOT NULL DEFAULT 'proposed',               -- proposed|accepted|declined|expired
  responses TEXT NOT NULL DEFAULT '{}',                  -- json {user_id: accept|decline}
  room_id TEXT, feedback TEXT DEFAULT '{}',              -- json {user_id: up|down}
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE rooms (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,               -- ephemeral|persistent|thread
  name TEXT, description TEXT, topic_labels TEXT DEFAULT '[]',
  centroid BLOB, match_id TEXT UNIQUE REFERENCES match_events(id),
  forum_id TEXT, invite_code TEXT UNIQUE, invite_expires_at TEXT,
  rolling_summary TEXT, last_activity_at TEXT,
  archived_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE room_members (
  room_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT DEFAULT 'member',
  joined_at TEXT NOT NULL, last_read_msg_id TEXT,
  PRIMARY KEY (room_id, user_id)
);
CREATE TABLE room_messages (
  id TEXT PRIMARY KEY, room_id TEXT NOT NULL REFERENCES rooms(id),
  author_id TEXT,                          -- null → facilitator ('ai')
  client_msg_id TEXT, kind TEXT DEFAULT 'text',          -- text|shared_excerpt|system
  content TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (room_id, author_id, client_msg_id)
);
CREATE TABLE forums (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT,
  topic_labels TEXT, centroid BLOB, member_count INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE forum_members (forum_id TEXT, user_id TEXT, joined_at TEXT,
  PRIMARY KEY (forum_id, user_id));
CREATE TABLE threads (
  id TEXT PRIMARY KEY, forum_id TEXT NOT NULL REFERENCES forums(id),
  author_id TEXT,                          -- null → AI
  title TEXT NOT NULL, pinned INTEGER DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE posts (
  id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES threads(id),
  parent_post_id TEXT, author_id TEXT, content TEXT NOT NULL,
  edited_at TEXT, reactions TEXT DEFAULT '{}', created_at TEXT NOT NULL
);
CREATE TABLE artifacts (
  id TEXT PRIMARY KEY, room_id TEXT, forum_id TEXT,
  kind TEXT NOT NULL,                      -- note|quiz|resource|path
  title TEXT, content TEXT NOT NULL,       -- json, schema per kind (§6)
  created_by TEXT,                         -- null → AI
  created_at TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE artifact_revisions (id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL,
  content TEXT NOT NULL, edited_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE quiz_attempts (artifact_id TEXT, user_id TEXT, answers TEXT,
  score REAL, created_at TEXT, PRIMARY KEY (artifact_id, user_id));
CREATE TABLE blocks_ (blocker_id TEXT, blocked_id TEXT, created_at TEXT,
  PRIMARY KEY (blocker_id, blocked_id));
CREATE TABLE reports (id TEXT PRIMARY KEY, reporter_id TEXT, subject_type TEXT,
  subject_id TEXT, reason TEXT, note TEXT, status TEXT DEFAULT 'open',
  resolved_by TEXT, resolution TEXT, created_at TEXT);
CREATE TABLE notifications (id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
  type TEXT NOT NULL, payload TEXT NOT NULL, read_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT,
  name TEXT NOT NULL, props TEXT DEFAULT '{}', created_at TEXT NOT NULL);
```

Vector indexes (sqlite-vec virtual tables dev / pgvector HNSW prod):
`vec_snapshots(embedding, snapshot_id, user_id, session_id)`,
`vec_sessions(session_vector, session_id, user_id)`,
`vec_profiles(interest_vector, user_id)`.
Repository interface `VectorIndex.search(index, vector, k, exclude_user_ids, filters)`
so the backend swap is one class.

---

## 3. REST API (FastAPI, `/api/v1`, cookie auth via BFF)

Auth: `POST /auth/signup`, `POST /auth/verify`, `POST /auth/login`,
`POST /auth/logout`, `GET /me`, `PATCH /me/settings`, `POST /me/export`,
`POST /me/delete`, `GET /me/learning`, `DELETE /me/topics/{label}`.

Tutor: `POST /sessions`, `GET /sessions`, `GET /sessions/{id}`,
`PATCH /sessions/{id}`, `DELETE /sessions/{id}`,
`GET /sessions/{id}/messages?before&limit`,
`POST /sessions/{id}/messages` (SSE stream).

Matching: `GET /matches?status=`, `POST /matches/{id}/respond {accept|decline, mode?: room|thread}`,
`POST /matches/{id}/feedback {up|down}`, `POST /matches/{id}/report`.

Rooms: `GET /rooms`, `GET /rooms/{id}`, `GET /rooms/{id}/messages?before`,
`POST /rooms/{id}/messages` (REST fallback; WS is primary),
`POST /rooms/{id}/graduate {name, description}`, `POST /rooms/{id}/invite`,
`DELETE /rooms/{id}/invite`, `POST /join/{code}`, `DELETE /rooms/{id}/members/{uid}`,
`POST /rooms/{id}/leave`, `POST /rooms/{id}/commands {command, args}` (slash cmds),
`GET /rooms/{id}/artifacts`.

Forums: `GET /forums?suggested=`, `POST /forums/{id}/join|leave`,
`GET /forums/{id}/threads?sort=`, `POST /forums/{id}/threads`,
`GET /threads/{id}`, `POST /threads/{id}/posts`, `PATCH /posts/{id}`,
`POST /posts/{id}/react {emoji}`.

Artifacts: `GET /artifacts/{id}`, `PATCH /artifacts/{id}` (block edits for notes;
lock via WS), `GET /artifacts/{id}/revisions`, `POST /artifacts/{id}/revert/{rev}`,
`POST /artifacts/{id}/attempt` (quiz), `GET /artifacts/{id}/aggregate` (quiz),
`POST /rooms/{id}/resources {url}`, `POST /artifacts/{id}/vote`.

Safety/misc: `POST /users/{id}/block`, `DELETE /users/{id}/block`,
`POST /reports`, `GET /notifications?unread=`, `POST /notifications/read`,
`GET /healthz`. Admin: `GET /admin/reports`, `POST /admin/reports/{id}/action`,
`GET /admin/stats`.

Errors: RFC-7807 problem+json everywhere; 401/403/404/409/422/429 used precisely.

---

## 4. WebSocket protocol (single socket per client, `GET /ws`)

Client→server: `{t:"sub", rooms:[ids]}`, `{t:"unsub", rooms}`,
`{t:"msg", room_id, client_msg_id, content}`, `{t:"typing", room_id}`,
`{t:"note_lock", artifact_id, block_id}` / `note_unlock`,
`{t:"resume", last_event_id}`.

Server→client (all carry monotonically increasing `event_id`):
`{t:"msg", room_id, message}` · `{t:"ai_delta", room_id, message_id, delta}` /
`ai_done` · `{t:"presence", room_id, online:[user_ids]}` ·
`{t:"typing", room_id, user_id}` · `{t:"notify", notification}` ·
`{t:"match", match_event}` (live match toast) ·
`{t:"note_locked"|"note_unlocked", artifact_id, block_id, user_id}` ·
`{t:"artifact", room_id, artifact_summary}` · `{t:"error", code, detail}`.

Reconnect: exponential backoff 1s→30s; `resume` replays from per-room ring
buffer (500 events) else client refetches REST.

---

## 5. LLM prompt inventory (roles → exact jobs)

| # | Prompt | Model | Output contract |
|---|---|---|---|
| P-1 | Tutor system prompt: patient expert tutor, Socratic bias, asks level once, code in fenced blocks | sonnet | free text (streamed) |
| P-2 | Topic extractor: given window → strict JSON `{topics:[{label,confidence}],difficulty,language}`; labels `domain: subtopic`; return `topics:[]` for non-learning chat | haiku | JSON, schema-validated, 1 repair retry |
| P-3 | Session titler: ≤6 words | haiku | text |
| P-4 | Rolling summarizer (session & room): merge prev summary + new msgs → ≤200 words | haiku | text |
| P-5 | Facilitator intro: given shared labels + level cards → welcome + 2 starter questions | sonnet | text |
| P-6 | Facilitator answer: room summary + last 20 msgs + level cards; "be brief, defer to humans, never reveal private chat data" | sonnet | text (streamed) |
| P-7 | Catch-up summary for joiner | haiku | text |
| P-8 | Quiz generator: discussion → strict JSON MCQs | sonnet | JSON, schema-validated |
| P-9 | Resource annotator: url+title+desc → 1-sentence relevance | haiku | text |
| P-10 | Path generator: topic + level → JSON steps | sonnet | JSON |
| P-11 | Forum namer/seeder: cluster labels → name, description, welcome, 3 threads | sonnet | JSON |
| P-12 | Toxicity screen: message → `{score 0..1, reason}` | haiku | JSON |

Hard rule encoded in P-5/6/7: facilitator context contains **topic labels and
room content only** — private tutor-chat text is structurally absent from the
prompt, not merely "instructed away".

---

## 6. Artifact content schemas (json in `artifacts.content`)

- note: `{blocks:[{id, md, author_id, locked_by?, locked_at?}]}`
- quiz: `{questions:[{q, options[4], answer_idx, explanation}], source_msg_range}`
- resource: `{url, normalized_url, title, description, annotation, tags[], votes, refs[msg_ids]}`
- path: `{steps:[{id, title, desc, est_hours, resource_url?, order}], progress:{user_id:[step_ids]}}`

---

## 7. Frontend — every route/screen

| Route | Screen | Key states |
|---|---|---|
| `/` | Landing (logged out) / redirect to `/chat` | — |
| `/signup`, `/login`, `/verify` | Auth | error, resend-code cooldown |
| `/chat` | Tutor: session list sidebar + chat pane; incognito toggle (eye icon, tooltip explains matching exclusion); "Share to room" on AI messages | empty (first-run onboarding: 3 sample prompts), streaming, interrupted, budget-exhausted |
| `/inbox` | Match proposals + notifications | empty ("keep learning — matches appear as the system learns what you're into"), proposal card, accepted→room CTA |
| `/rooms` | My rooms list (unread badges, kind chips) | empty |
| `/rooms/[id]` | Chat + right sidebar tabs: Members · Notes · Quizzes · Resources · Path | joining, archived (read-only + farewell note), graduation banner |
| `/forums` | Joined + suggested forums | suggestion cards |
| `/forums/[id]` | Thread list | sort toggle |
| `/threads/[id]` | Thread + replies | — |
| `/me/learning` | Transparency: topic chips + strength + Forget | empty |
| `/settings` | A3 fields + export + delete | — |
| `/join/[code]` | Invite accept | invalid/expired |
| `/admin/reports`, `/admin/stats` | Mod/admin | role-gated |

Cross-cutting UI: WS status indicator, toast system (live matches arrive here),
bell with unread count, markdown renderer shared between tutor and rooms,
mobile-responsive (PWA later).

---

## 8. Phase 0 spike (week 1–2) — validate matching before building the app

Deliverables (no auth, no UI polish):
1. `scripts/seed_synthetic_users.py` — 12 synthetic learners × 2–3 sessions each,
   generated by LLM across 4 topic areas with 3 intra-area subtopic variants
   (e.g. ML: attention / fine-tuning / RAG) + 2 decoy chit-chat sessions.
2. Snapshot pipeline (B5) runnable as CLI over the corpus.
3. `scripts/eval_matching.py` — computes full pairwise session/profile cosine
   matrix, applies D1 thresholds, prints proposed matches with explanations +
   precision/recall against the known ground truth of the corpus.
4. Tuning loop: adjust thresholds (0.78/0.80), label canonicalization, window
   size until: precision ≥ 0.8, recall ≥ 0.6 on the corpus, decoys match nobody.
**Go/no-go gate:** if this can't be reached in 2 weeks, revisit the embedding
model (try `mxbai-embed-large`) or label-first matching before building more.

## 9. Phase 1 — MVP (weeks 3–7)

Week 3: repo scaffold, DB + migrations (alembic), auth (A1–A3), BFF, healthz,
rate-limit middleware, event log.
Week 4: tutor chat end-to-end (B1–B4), snapshot worker wired to real sessions,
transparency page (B6), profile vectors (C2).
Week 5: async matcher (D1), inbox + proposal flow (D2), consent/identity-reveal
rules, block (H1), notifications in-app (I1).
Week 6: WS layer + rooms (E1–E2), facilitator triggers 1/2/4 (E3 core),
match→room seeding, match feedback (D3).
Week 7: hardening — reconnect/replay tests, trigger-engine unit tests, rate
limits, `gates/` scripts (lint, typecheck, pytest, eval_matching regression,
Playwright smoke: signup→chat→match(seeded)→room→facilitator intro).
**MVP exit criterion:** two fresh accounts in two browsers, each chats ~10
messages on adjacent topics → within one matcher run both get a proposal →
double-accept → room opens with facilitator intro → live message exchange.

## 10. Phase 2 — collaboration & communities (weeks 8–11)

Week 8: artifacts framework + shared notes (G1) + `/summarize`.
Week 9: quizzes (G2) + `/quiz`, resource capture (G3), share-to-room (G5).
Week 10: room graduation (E4 invites), clustering + auto-forums (F1),
threads/posts (F2), AI seeding (F3).
Week 11: learning paths (G4), forum subscriptions (F4), email digests (I2),
mod queue + toxicity flagging (H2–H3), data export/delete (A4), admin stats (J1).

## 11. Phase 3 — scale & reach (weeks 12+)

Postgres+pgvector migration (repository swap + alembic), Redis pub/sub for
multi-process WS, live matching (D4) + group matches (D5), DMs (E5), spaced
repetition queue (G2 ext), PWA/mobile pass, file/image sharing in rooms,
optional browser extension (own privacy review; captures only explicit
"I'm learning X" signals, never page content by default), i18n.

## 12. Config (env)

`DATABASE_URL`, `VECTOR_BACKEND=sqlite-vec|pgvector`, `LLM_PROVIDER=claude|ollama`,
`ANTHROPIC_API_KEY`, `OLLAMA_URL`, `EMBED_MODEL=nomic-embed-text`,
`MATCH_COSINE_MIN=0.78`, `LIVE_COSINE_MIN=0.80`, `MATCH_DAILY_CAP=3`,
`TOKEN_BUDGET_DAILY=200000`, `EMAIL_PROVIDER=disk|resend`, `SENTRY_DSN?`,
`SESSION_TTL_DAYS=30`.

## 13. Testing & gates (local, no hosted CI)

- Unit: trigger engine (fake clock, zero LLM), matcher (fixture vectors),
  canonicalizer, rate limiter, consent/identity-leak schema test (A2 AC).
- Integration: snapshot pipeline with recorded LLM fixtures (vcr-style JSON),
  WS reconnect/replay, quiz schema validation.
- Regression: `eval_matching.py` on the frozen synthetic corpus — thresholds
  must not degrade below the Phase-0 numbers.
- E2E: Playwright smoke (MVP exit path) against a seeded dev DB.
- `gates/run_all.ps1` runs lint → mypy/pyright → pytest → eval → smoke.

## 14. Risks (ranked) & mitigations

1. **Matching quality** — mitigated by Phase-0 gate + D3 feedback loop + label
   overlap requirement.
2. **Cold start** — async matching backbone, AI-seeded forums (F3), digest
   emails; live matching deferred until traffic exists.
3. **Privacy trust** — labels-only sharing (structural, §5), transparency page,
   incognito, double opt-in, explicit-only sharing (G5).
4. **Facilitator annoyance** — code-level trigger caps, DM'd catch-ups, 1-nudge/2h.
5. **LLM cost** — haiku/local for all extraction, batched windows, token budgets.
6. **Abuse** — pseudonyms + block-from-day-one + mod queue before opening signups.
7. **Scope** — the phase gates are the defense; nothing in P2 starts before the
   MVP exit criterion passes.

## 15. Repo layout

```
colearn/
  backend/
    app/
      api/            # routers per epic: auth, sessions, matches, rooms, forums, artifacts, admin
      core/           # config, db, security, rate_limit, errors, ws_manager
      models/         # sqlalchemy models (§2)
      services/       # llm, tutor, topics, vectors(VectorIndex), matching,
                      # facilitator(trigger_engine + prompts), artifacts, email, safety
      workers/        # snapshot, matcher, profile, cluster, archive, digest, resource_fetch
      migrations/
    tests/            # unit, integration, fixtures/llm_recordings
  frontend/
    src/app/          # routes per §7
    src/components/   # chat, markdown, proposal-card, room-sidebar, artifacts/*
    src/lib/          # api client, ws client (resume logic), stores
  scripts/            # seed_synthetic_users.py, eval_matching.py, rollup_stats.py
  gates/              # run_all.ps1 + individual gate scripts
  PLAN.md             # this file
```
