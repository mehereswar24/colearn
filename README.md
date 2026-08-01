# CoLearn

An AI-native co-learning network: while you learn with an AI tutor, CoLearn
derives *what* you're learning (topic labels + embeddings — never your raw
chat), matches you with people learning adjacent things, and pulls you into
shared rooms and forums where the AI is a participant, not just a tool.

Full spec: [PLAN.md](PLAN.md).

## Status

- [x] **Phase 0** — snapshot pipeline + matching eval gate (p=1.00, r=0.80 on frozen corpus)
- [x] **Phase 1** — MVP: auth, tutor chat (SSE), async matching, rooms (WS) + AI facilitator, Next.js UI
- [ ] **Phase 2** — artifacts (notes, quizzes, resources, paths), auto-forums, graduation
- [ ] **Phase 3** — live matching, DMs, Postgres/pgvector, scale

## Run it

```powershell
scripts\dev.ps1          # FastAPI :8020 + Next.js :3100
```

Open http://localhost:3100 — sign up (the email verification code is printed in
the backend console), chat with the tutor, and check **My learning** to watch
topics appear. Run the matcher manually in dev:

```powershell
.venv\Scripts\python scripts\run_matcher.py
```

End-to-end MVP smoke (two users → match → room, real LLM):

```powershell
.venv\Scripts\python scripts\smoke_mvp.py
```

## Dev setup (Windows)

Prereqs: Python 3.13+, Node 20+, [Ollama](https://ollama.com) with
`qwen2.5:7b` and `nomic-embed-text` pulled.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt

# Phase 0 gate: seed synthetic corpus, run pipeline, evaluate matching
.venv\Scripts\python scripts\seed_synthetic_users.py --fresh
.venv\Scripts\python scripts\run_pipeline.py
.venv\Scripts\python scripts\eval_matching.py --verbose
```

All LLM work runs locally through Ollama by default (`LLM_PROVIDER=ollama`).
Set `LLM_PROVIDER=claude` + `ANTHROPIC_API_KEY` in `.env` for hosted models.

## Gates

No hosted CI — local gate scripts only:

```powershell
gates\run_all.ps1
```
