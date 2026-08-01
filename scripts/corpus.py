"""Frozen synthetic corpus for the Phase 0 matching gate (§8 of PLAN.md).

12 learners, 4 domains. Hand-authored (deterministic — this is a regression
fixture; do not regenerate with an LLM). Each user: one main session (~8 msgs,
2 days ago) + one follow-up session (~4 msgs, today). Two decoy chit-chat
sessions verify that non-learning content produces no snapshots.

Ground truth:
- POSITIVE_PAIRS must be proposed by the matcher (recall target >= 0.6).
- Same-domain/different-subtopic pairs count as FALSE positives (strict).
- Decoy sessions must contribute nothing.
"""

U = "user"
A = "assistant"

CORPUS: dict[str, dict] = {
    # ---- ml: transformer attention ----------------------------------------
    "u01": {
        "handle": "curious-heron-01",
        "subtopic": "ml/attention",
        "sessions": [
            [
                (U, "I'm trying to understand self-attention in transformers. What exactly are queries, keys and values?"),
                (A, "Think of it as a soft lookup: each token emits a query vector, and every token offers a key and a value. Attention scores are dot products of queries with keys, softmaxed into weights that mix the values."),
                (U, "Why divide by sqrt(d_k) in the scaled dot product?"),
                (A, "Without it, dot products grow with dimension, pushing softmax into saturated regions with tiny gradients. Scaling by sqrt(d_k) keeps score variance roughly 1."),
                (U, "And multi-head attention just repeats this several times with different projections?"),
                (A, "Exactly — each head learns its own Q/K/V projections so it can attend to different relations (syntax, coreference, position), then the heads' outputs are concatenated and projected."),
                (U, "So the attention matrix is n by n. Is that why long contexts are expensive?"),
                (A, "Yes, quadratic in sequence length in both compute and memory — that's the motivation for FlashAttention, sliding-window and sparse variants."),
            ],
            [
                (U, "Back to attention — what do attention masks actually do in the decoder?"),
                (A, "A causal mask sets scores for future positions to minus infinity before the softmax, so a token can only attend to itself and earlier tokens. That preserves autoregressive factorization."),
                (U, "Got it, and padding masks are the same trick applied to pad tokens?"),
                (A, "Right — same mechanism, different purpose: they stop attention from leaking onto meaningless padding positions in a batch."),
            ],
        ],
    },
    "u02": {
        "handle": "quiet-otter-02",
        "subtopic": "ml/attention",
        "sessions": [
            [
                (U, "I'm reading 'Attention Is All You Need' and I'm lost at the attention formula. Can you walk me through softmax(QK^T/sqrt(d))V slowly?"),
                (A, "Sure. Q, K, V are matrices of per-token vectors. QK^T compares every token with every other token, giving raw affinities. Dividing by sqrt(d) stabilizes them, softmax turns each row into weights, and multiplying by V produces a weighted average of value vectors per token."),
                (U, "So each output token is literally a blend of other tokens' values?"),
                (A, "Yes — a convex combination, with the blend chosen by query-key similarity. That's the whole trick."),
                (U, "Where do positional encodings fit in? Attention itself seems order-blind."),
                (A, "Correct, it's permutation-invariant. The original paper adds sinusoidal position vectors to embeddings; modern models often use rotary embeddings (RoPE) applied inside the attention computation."),
                (U, "Is that why people say RoPE helps length extrapolation?"),
                (A, "Partly — rotating Q and K encodes relative offsets directly in the dot product, which generalizes to unseen lengths better than absolute positions, though extrapolation still degrades."),
            ],
            [
                (U, "Quick follow-up on transformers: what's a KV cache and why does it speed up generation?"),
                (A, "During decoding each new token needs attention over all previous keys and values. Caching K and V per layer means you compute them once per token instead of recomputing the whole prefix every step — turning quadratic re-work into linear incremental work."),
                (U, "So memory grows with context length, and that's the serving bottleneck?"),
                (A, "Exactly — KV cache size is layers × heads × length × head_dim, which is why long-context serving is memory-bound and why techniques like grouped-query attention exist."),
            ],
        ],
    },
    # ---- ml: retrieval-augmented generation --------------------------------
    "u03": {
        "handle": "bright-falcon-03",
        "subtopic": "ml/rag",
        "sessions": [
            [
                (U, "I want to build a RAG system over my company's docs. What are the core pieces?"),
                (A, "Four stages: chunk your documents, embed the chunks into vectors, index them in a vector store, then at query time embed the question, retrieve top-k chunks, and feed them to the LLM as context."),
                (U, "How big should chunks be? I've seen everything from 200 to 2000 tokens."),
                (A, "There's a tradeoff: small chunks give precise retrieval but lose context; large chunks dilute the embedding. 300-800 tokens with 10-15% overlap is a common sweet spot; align boundaries to headings when you can."),
                (U, "Is cosine similarity on embeddings really enough for retrieval quality?"),
                (A, "Often not alone. Hybrid retrieval (BM25 + dense) catches keyword matches embeddings miss, and a cross-encoder reranker on the top 50 candidates usually gives the biggest single quality jump."),
                (U, "What about evaluating the whole pipeline?"),
                (A, "Build a small golden set of question-answer-source triples. Measure retrieval hit rate separately from answer faithfulness — most RAG failures are retrieval failures, and you can't fix what you don't isolate."),
            ],
            [
                (U, "For my RAG project, when should I use a vector database versus just pgvector?"),
                (A, "Under a few million chunks, pgvector or sqlite-vec is simpler and plenty fast with HNSW. Dedicated stores like Qdrant earn their keep with filtering at scale, replication, and quantization options."),
                (U, "And query rewriting — worth it?"),
                (A, "For conversational queries, yes: rewrite the user's follow-up into a standalone question before embedding it, otherwise pronouns and ellipsis wreck retrieval."),
            ],
        ],
    },
    "u04": {
        "handle": "gentle-lynx-04",
        "subtopic": "ml/rag",
        "sessions": [
            [
                (U, "My retrieval-augmented chatbot keeps hallucinating even though I pass it retrieved passages. Why?"),
                (A, "Usual suspects: the right passage isn't actually in the top-k (retrieval failure), the passage is there but truncated by your context budget, or the prompt doesn't instruct the model to answer only from provided context."),
                (U, "How do I debug which one it is?"),
                (A, "Log the retrieved chunks per query and manually check 20 failures. If the gold passage is missing, it's retrieval — fix chunking or add a reranker. If present but ignored, it's prompting — add citation requirements and an 'I don't know' escape hatch."),
                (U, "Citations meaning the model quotes chunk IDs in its answer?"),
                (A, "Yes — force it to cite the chunk ID for every claim. It grounds generation measurably and lets you build a faithfulness checker that verifies each cited chunk actually supports the sentence."),
                (U, "My embeddings are from a small local model. Would upgrading the embedder help more than reranking?"),
                (A, "Measure first, but typically a cross-encoder reranker on decent-but-imperfect retrieval beats swapping embedders. Rerankers see query and passage together, which bi-encoders fundamentally can't."),
            ],
            [
                (U, "One more RAG question: how do I handle tables and code blocks in my documents?"),
                (A, "Don't split them mid-structure. Extract tables to markdown and keep each intact in one chunk with its caption; for code, chunk at function boundaries and prepend the file path so the embedding carries context."),
                (U, "Should metadata like doc titles go into the embedded text too?"),
                (A, "Yes — prefixing 'title: section:' to the chunk text before embedding is a cheap, reliable retrieval boost."),
            ],
        ],
    },
    # ---- webdev: fastapi auth ----------------------------------------------
    "u05": {
        "handle": "steady-crane-05",
        "subtopic": "webdev/fastapi-auth",
        "sessions": [
            [
                (U, "I'm adding authentication to my FastAPI app. Should I use JWTs or server-side sessions?"),
                (A, "For a first-party web app, server-side sessions in a database with an HttpOnly cookie are simpler and revocable. JWTs shine for stateless APIs and third-party clients, but you inherit expiry, refresh and revocation complexity."),
                (U, "How do I implement the session cookie flow in FastAPI concretely?"),
                (A, "On login, verify the password with argon2 or bcrypt, insert a random session token's hash into a sessions table, and set it as an HttpOnly, Secure, SameSite=Lax cookie. A dependency then loads the user from the token on each request."),
                (U, "Where does OAuth2PasswordBearer fit? Every tutorial uses it."),
                (A, "That helper is for bearer-token APIs — it reads the Authorization header. For cookie sessions you write your own dependency that reads request.cookies; don't force your flow into the OAuth2 helper just because tutorials do."),
                (U, "And CSRF — do I need protection with SameSite=Lax?"),
                (A, "Lax covers most cases since cross-site POSTs won't send the cookie, but add a CSRF token for any state-changing endpoint if you allow subdomain forms or need belt-and-braces."),
            ],
            [
                (U, "Following up on my FastAPI auth: how should password reset tokens work?"),
                (A, "Single-use, short-lived (15-60 min), stored hashed, invalidated on use and on password change. Email a link with the raw token; compare its hash server-side. Never reveal whether the email exists."),
                (U, "Should I rate-limit the login endpoint too?"),
                (A, "Absolutely — per-IP and per-account counters, exponential backoff after ~5 failures, and log attempts. It's your main defense against credential stuffing."),
            ],
        ],
    },
    "u06": {
        "handle": "amber-finch-06",
        "subtopic": "webdev/fastapi-auth",
        "sessions": [
            [
                (U, "In FastAPI, how do dependencies work for protecting routes? I want a get_current_user thing."),
                (A, "Write a function that extracts credentials from the request — a cookie or Authorization header — looks up the user, and raises HTTPException(401) if invalid. Declare it with Depends(get_current_user) in any route that needs auth."),
                (U, "Can I nest them? Like an admin-only dependency built on get_current_user?"),
                (A, "Yes — dependencies compose: get_admin_user takes user: User = Depends(get_current_user) and raises 403 unless user.role == 'admin'. FastAPI resolves and caches the chain per request."),
                (U, "I'm storing a JWT in localStorage right now. Someone told me that's bad?"),
                (A, "It's XSS-exposed: any injected script can read localStorage and exfiltrate the token. An HttpOnly cookie can't be read from JS, which is why cookie sessions are the safer default for browser apps."),
                (U, "So the move is: switch to an HttpOnly cookie and keep a sessions table for revocation?"),
                (A, "Exactly. Hash the token in the table, add sliding expiration, and delete the row on logout — instant revocation, no JWT blocklist gymnastics."),
            ],
            [
                (U, "For my FastAPI login, is bcrypt still fine or should I use argon2?"),
                (A, "Both are acceptable; argon2id is the current recommendation for new systems — memory-hard, tunable, and well supported via passlib or argon2-cffi. If you're on bcrypt already, migrating opportunistically on next login is a clean pattern."),
                (U, "What work factor / parameters should I start with?"),
                (A, "For argon2id: time_cost 2-3, memory 64MB, parallelism 1-2, then tune so hashing takes ~100-250ms on your server. Benchmark, don't guess."),
            ],
        ],
    },
    # ---- math: eigenvalues -------------------------------------------------
    "u07": {
        "handle": "mellow-ibis-07",
        "subtopic": "math/eigenvalues",
        "sessions": [
            [
                (U, "I keep memorizing Av = λv but I don't feel what eigenvalues mean. Help?"),
                (A, "An eigenvector is a direction the matrix doesn't rotate — it only stretches or flips it, and the eigenvalue is the stretch factor. The matrix acts like plain scalar multiplication along those special directions."),
                (U, "So for a 2x2 matrix, if I find two eigenvectors, I understand the whole map?"),
                (A, "If they're independent, yes: any vector decomposes into eigen-components, each scaled by its λ. That's diagonalization — the matrix is simple in the eigenbasis."),
                (U, "How do I actually compute them by hand?"),
                (A, "Solve det(A − λI) = 0 for the eigenvalues — the characteristic polynomial — then for each λ solve (A − λI)v = 0 for the null space to get eigenvectors."),
                (U, "What does a complex eigenvalue mean geometrically for a real matrix?"),
                (A, "Rotation: a real 2x2 with eigenvalues a±bi acts like scaling by |a+bi| combined with rotation by its argument — no real direction is preserved, which is exactly why the eigenvalues leave the real line."),
            ],
            [
                (U, "Continuing with eigenvalues: why does a symmetric matrix always have real ones?"),
                (A, "The spectral theorem: for real symmetric A, ⟨Av, v⟩ symmetry forces eigenvalues real and eigenvectors of distinct eigenvalues orthogonal — you get a full orthonormal eigenbasis."),
                (U, "Is that why covariance matrices in statistics get eigendecomposed for PCA?"),
                (A, "Precisely — covariance matrices are symmetric positive semidefinite, so their eigenvectors give orthogonal principal directions and eigenvalues give variances along them."),
            ],
        ],
    },
    "u08": {
        "handle": "wandering-tern-08",
        "subtopic": "math/eigenvalues",
        "sessions": [
            [
                (U, "My linear algebra exam covers diagonalization. When exactly is a matrix diagonalizable?"),
                (A, "When it has a full set of n linearly independent eigenvectors — equivalently, for each eigenvalue the geometric multiplicity equals the algebraic multiplicity. Then A = PDP⁻¹ with eigenvalues on D's diagonal."),
                (U, "What's a matrix that fails this?"),
                (A, "The classic is [[1,1],[0,1]]: eigenvalue 1 with algebraic multiplicity 2 but only a one-dimensional eigenspace. It's a shear — defective, only Jordan form works."),
                (U, "Why do we even want diagonalization? Just for computing powers?"),
                (A, "Powers are the flagship use — Aᵏ = PDᵏP⁻¹ — which underlies solving recurrences, matrix exponentials for ODEs, and Markov chain limits. It also decouples systems into independent scalar equations."),
                (U, "Can you show the Fibonacci example with eigenvalues?"),
                (A, "The step matrix [[1,1],[1,0]] has eigenvalues φ and ψ = (1±√5)/2. Diagonalizing gives Binet's formula: Fₙ = (φⁿ − ψⁿ)/√5 — the golden ratio falls straight out of the spectrum."),
            ],
            [
                (U, "More eigenvalue practice: what's the trace and determinant trick for 2x2 matrices?"),
                (A, "The characteristic polynomial is λ² − (trace)λ + det, so the two eigenvalues sum to the trace and multiply to the determinant — you can often read them off or sanity-check computed ones instantly."),
                (U, "Nice, so for [[4,1],[2,3]]: trace 7, det 10, so eigenvalues 5 and 2?"),
                (A, "Exactly right — λ² − 7λ + 10 factors as (λ−5)(λ−2). Well done."),
            ],
        ],
    },
    # ---- lang: japanese kanji ----------------------------------------------
    "u09": {
        "handle": "silent-plum-09",
        "subtopic": "lang/japanese-kanji",
        "sessions": [
            [
                (U, "I'm starting to learn kanji for Japanese and it feels impossible. There are thousands! Where do I begin?"),
                (A, "Start with radicals — the ~200 recurring components. Kanji stop being random pictures once you see 語 as 言 (speech) + 五 (five) + 口 (mouth). Then learn the jōyō kanji in frequency order, not stroke-count order."),
                (U, "What's the difference between on'yomi and kun'yomi readings? When do I use which?"),
                (A, "On'yomi are Chinese-derived readings, typical in multi-kanji compounds (学校 gakkō); kun'yomi are native Japanese readings, typical when a kanji stands alone or with okurigana (学ぶ manabu). Learn readings through vocabulary, not in isolation."),
                (U, "Is writing them by hand worth it, or is recognition enough these days?"),
                (A, "For most learners recognition plus typing is the priority; handwriting a core few hundred helps memory but isn't essential. Spaced repetition with example words beats rote stroke drilling."),
                (U, "Any mnemonic system you'd recommend?"),
                (A, "Heisig-style component stories work well: give each radical a keyword and build a short vivid story per kanji. 休 = person 亻 resting against a tree 木 — 'rest'. Make your own stories; they stick better."),
            ],
            [
                (U, "Kanji question: how do I know which reading applies in a compound like 生?"),
                (A, "生 is notorious — dozens of readings. The honest answer: you learn the word, not the character. 生きる ikiru, 先生 sensei, 生ビール nama-bīru. Frequency exposure through sentences resolves what rules can't."),
                (U, "So I should study vocabulary in sentences with SRS rather than kanji cards alone?"),
                (A, "Yes — sentence cards with the target word bolded give you reading, meaning and usage in one rep. Kanji-only cards are a supplement, not the backbone."),
            ],
        ],
    },
    "u10": {
        "handle": "coral-sparrow-10",
        "subtopic": "lang/japanese-kanji",
        "sessions": [
            [
                (U, "I've been using WaniKani for Japanese kanji for a month. Level 5 now, but I forget readings constantly. Normal?"),
                (A, "Completely normal — readings without context are the weakest memory trace. Reinforce each new kanji by immediately learning 2-3 common words that use it; the vocabulary anchors the reading."),
                (U, "Should I worry about rendaku? Like why is 時々 tokidoki but 人々 hitobito?"),
                (A, "Rendaku (sequential voicing) turns the second element's initial consonant voiced: toki+toki → tokidoki, hito+hito → hitobito. It's semi-regular — Lyman's law blocks it if the second element already contains a voiced obstruent. Notice it, don't memorize rules."),
                (U, "How many kanji do I need to read manga or novels comfortably?"),
                (A, "Manga with furigana: a few hundred plus grammar carries you. Novels without furigana: roughly the 2000 jōyō set covers 99% of running text. The real gate is vocabulary — around 10k words for comfortable native reading."),
                (U, "That's daunting. What daily routine actually gets there?"),
                (A, "20-30 new SRS items a day, plus 15 minutes of graded or native reading where you look up nothing unless it blocks comprehension. Volume of exposure does the heavy lifting, not perfect recall."),
            ],
            [
                (U, "Back to kanji — are stroke order rules worth learning even if I mostly type?"),
                (A, "Learn the general principles (top-to-bottom, left-to-right, horizontal before vertical) — they make characters legible when you do write, and they're essential for handwriting-recognition lookup of unknown kanji."),
                (U, "And for looking up a kanji I can't read at all?"),
                (A, "Radical search or a camera OCR dictionary like Yomiwa/Google Lens; jisho.org's radical picker is the classic method — identify one component and filter."),
            ],
        ],
    },
    # ---- singletons (same-domain distractors) ------------------------------
    "u11": {
        "handle": "rustic-heron-11",
        "subtopic": "ml/fine-tuning",
        "sessions": [
            [
                (U, "I want to fine-tune a small open LLM on my support tickets. Full fine-tune or LoRA?"),
                (A, "LoRA (or QLoRA) is almost certainly right: you train low-rank adapter matrices on top of frozen weights — a fraction of the memory, comparable quality for domain adaptation, and you can hot-swap adapters."),
                (U, "What rank and learning rate should I start with?"),
                (A, "Common starting point: rank 16, alpha 32, LR 1e-4 to 2e-4 with cosine decay, 2-3 epochs. Watch eval loss — instruction data overfits fast."),
                (U, "How much data do I actually need?"),
                (A, "For style/format adaptation, 1-5k high-quality examples beat 50k noisy ones. Deduplicate, filter for correct answers, and hold out a real test set from a different time period than training."),
                (U, "Should the training examples be in chat format with system prompts?"),
                (A, "Match inference exactly: same chat template, same system prompt structure. Template mismatch between training and serving is the most common silent fine-tuning bug."),
            ],
            # decoy chit-chat session — must produce zero snapshots
            [
                (U, "Ugh, Monday again. The weather here is grey and miserable."),
                (A, "Grey Mondays are rough! Hope you've got some good coffee at hand. Anything nice planned for the week to look forward to?"),
                (U, "Not really, maybe a movie this weekend. Any snack recommendations for movie night?"),
                (A, "Classic move: popcorn with a twist — try tossing it with chili powder and lime zest. Cheap upgrade, big payoff."),
            ],
        ],
    },
    "u12": {
        "handle": "velvet-moth-12",
        "subtopic": "webdev/react-state",
        "sessions": [
            [
                (U, "My React app's state is a mess — props drilled five levels deep. useContext everywhere? Redux? Zustand?"),
                (A, "First separate server state from client state. Server data (fetched lists, entities) belongs in TanStack Query, not global stores. What's left — UI state, session, preferences — is usually small enough for context or a tiny store like Zustand."),
                (U, "Doesn't context re-render everything under the provider on each change?"),
                (A, "Every consumer of that context re-renders when its value changes, yes. Split contexts by concern, memoize the value object, and keep fast-changing values out of context — that's the discipline it demands."),
                (U, "So Zustand avoids that how?"),
                (A, "Components subscribe to selected slices — useStore(s => s.cart.count) — and re-render only when that selection changes. No provider tree, minimal boilerplate, and selectors give you surgical updates."),
                (U, "When would I actually still reach for Redux Toolkit?"),
                (A, "Large teams that want enforced structure, time-travel debugging, and an established middleware ecosystem. RTK is excellent — it's just heavier ceremony than most small apps need."),
            ],
            # decoy chit-chat session — must produce zero snapshots
            [
                (U, "Random question, what's a good gift for a friend who likes plants?"),
                (A, "Safe bets: a low-maintenance statement plant like a ZZ or snake plant, a nice ceramic pot, or a small grow light for winter. Plant people also never say no to good pruning shears."),
                (U, "The pot idea is nice, thanks! She has way too many plants already honestly."),
                (A, "Then definitely the pot or the shears — accessories for the addiction, without adding another mouth to water."),
            ],
        ],
    },
}

# Pairs the matcher MUST find (same subtopic).
POSITIVE_PAIRS: list[tuple[str, str]] = [
    ("u01", "u02"),
    ("u03", "u04"),
    ("u05", "u06"),
    ("u07", "u08"),
    ("u09", "u10"),
]

# Users with no same-subtopic partner; any proposal involving these with a
# different-subtopic user is a false positive under the strict gate.
SINGLETONS = ["u11", "u12"]
