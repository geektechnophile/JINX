# Refactor and performance plan

Thirty-seven changes, four groups, in the order they are safe to land. Every row has the
reason it exists and the thing that proves it worked, so "improved" never has to be taken on
trust. Effort: **S** half a day, **M** one to three days, **L** more than three.

Status legend: `[x]` done and pushed, `[~]` partly done (the row says what is left), `[ ]` not started.

## A. Structure and modularity

| # | Change | Benefit | Effort | Status |
|---|---|---|---|---|
| A1 | Split `common/` into `jinx-contract` (wire models only) and `jinx-runtime` (app factory, netguard, secretscan, health, config) | the schema has one home; a runtime change cannot drag domain models along | M | `[x]` three packages: `jinx_contract` (wire models), `jinx_runtime` (app factory, config, errors, health, netguard, secretscan, util, metrics, modules, breaker, diskguard), `jinx_cli` (client, measure, airgap probe); `sync/merge.py` moved to sync |
| A2 | `module.yaml` for every module: provides, requires, data, policy, health | the stack describes itself; docs, health gating and the CLI come from it | S | `[x]` |
| A3 | Resolver: provider check, policy check, one context size per model; refused at startup | a wrong shape is a message naming the file to edit, not a 500 later | M | `[x]` |
| A4 | `modules:` binding block in `config/jinx.yaml` + `provider: fake` for every port | provider swap by config; tests and demos need no GPU | M | `[x]` `modules:` in `config/jinx.yaml` binds `llm`, `embedder`, `speaker`, `transcriber`, `index`, `store`; `jinx_runtime.modules.binding()` refuses an unknown provider with `E_CONFIG` naming the file, and `scripts/jinx modules` prints the bindings. `fake` really runs: the brain answers and the memory searches through `jinx_testkit.providers` with no weights (`FakeLLM`, `FakeEmbedder`, `FakeSpeaker`, `FakeTranscriber`) |
| A5 | Promote the four existing registries (`TOOLS`, `voices.CATALOG`, router roles, `SHAPE_VISEME`) to Protocols | a new tool or voice engine is a new file, not an edit at every call site | M | `[x]` the shapes are in `jinx_contract/ports.py` (Speaker, Transcriber, Tool, Embedder, VisemeMapper, Choreographer); A4 made them resolvable (`modules:` bindings, `jinx_testkit.providers`), A8 checks every provider against its port, and `SHAPE_VISEME` moved into `jinx_speech` with the mapper that uses it |
| A6 | Compose profiles (`devices`, `heavy`) | chat-only install: less RAM, fewer containers | S | `[x]` as documentation, not profiles: `docs/RUN-AND-UPDATE.md` §2 shows the chat-only start (`docker compose up -d memory brain voice avatar gateway`, or `stop agent sync`) and why a profile was rejected — a profile cannot subtract from the default set, so `up -d` would start a different stack for a fresh clone than for an existing one |
| A7 | pydantic → JSON Schema → generated `protocol.ts` | kills the hand-mirrored enum lists; drift becomes a build error | M | `[x]` `jinx_contract/vocabulary.py` is the one source of the wire words; `scripts/gen_protocol.py` writes `clients/desktop-ui/src/core/vocabulary.generated.ts` (the lists the client used to hand-mirror) and `contract.generated.json` (JSON Schema of the twelve wire models). `protocol.ts` re-exports the generated file, `--check` is part of the suite, and a test fails on any stale generated file |
| A8 | Contract test matrix: every provider against every port | replacing Kokoro or the embedder cannot silently break chat | M | `[x]` `tests/test_ports.py`: each port bound in config must name a Protocol or a written reason, each fake must `isinstance` its Protocol and be called, the real engines are checked structurally (loading weights in a test would need the model files), and the avatar's mapper is fed a shape it does not know to prove it falls back instead of crashing. A5's ports and A4's bindings are what make the matrix one loop |

## B. Performance and VRAM

| # | Change | Benefit | Effort | Status |
|---|---|---|---|---|
| B1 | `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1` | −0.6 GB at 8k context, −1.2 GB at 16k | S | `[x]` |
| B2 | One `num_ctx` per model, checked (`common/modules.py`) | a model is never reloaded because two roles disagree about its context | S | `[x]` `config_checks` refuses two roles that load one model at two context sizes, and the shipped config keeps one value per model; with B5 the boardroom shares the day weights at the same 8192, and B4's broker decides what fits instead of shrinking the context per role |
| B3 | `night` uses the day weights; the 20B becomes the opt-in `heavy` role and leaves `models.lock` | removes a 12.5 GB model that cannot fit; no eviction twice a night | S | `[x]` |
| B4 | Residency broker (`jinx-vram`): roles, fits-or-smaller, release after idle, never evict priority 0 | one config for 8 GB and 12 GB machines; the GPU goes back to games | M | `[x]` `jinx_vram.Broker` decides from `residency:` in the config: loaded / fits / fits-or-smaller / needs-eviction, with `never_evict` (day) untouchable and a role that is only half on the card falling to the smaller weights. The brain's queue asks it instead of guessing, unloads what it names, and a quiet-card task releases the cast weights after `release_after_idle_minutes`. The broker never loads or unloads by itself, so it is tested without a GPU |
| B5 | Boardroom 4 calls → 1 structured + 1 synthesis | −60% prefill, −40–50% latency on decision turns | M | `[x]` one checked `CritiqueSet` call for the three critics (2 calls per boardroom turn instead of 4); the three-call path stays as the fallback when the model will not answer in that shape |
| B6 | Structure calls (routing, tools, progress, mood) on `small` | the big model is reserved for prose | S | `[x]` progress notes and the watch re-write run on `structure_role: small`; a role whose weights are missing falls back to day instead of failing the turn |
| B7 | Streaming voice path: stream from the brain, cut sentences, overlap TTS | first audio roughly 2.4 s → 0.9 s; cancel becomes instant | L | `[x]` |
| B8 | Prompt prefix discipline (`num_keep`, identical bytes across boardroom calls) | cached prefill actually hits | S | `[x]` `num_keep` pins the first system block (rules + persona + memory), so ollama reuses the cached prefill |
| B9 | Greeting and filler wavs cached at boot | instant presence, zero model cost | S | `[x]` the avatar warms two filler phrases at startup through the B14 cache, so the first “mm-hmm” is not a round trip |
| B10 | Bounded audio clips, freed on the UI's `playback` command and on expiry | flat RSS instead of growth for the container's whole life | S | `[x]` |
| B11 | Compiled memory context per session, invalidated by a write version | one fewer round trip per turn, deterministic prompts | M | `[x]` `memory.context`: the principles in force are the same every turn, so they are now read as one deterministically ordered set (`search.standing_principles`) and compiled once per *memory version* — the highest `ops` revision that is not a chat message. A conversation that changes nothing reuses the block byte for byte (so Ollama's cached prefill hits); saving an idea or a principle bumps the version and it is compiled again. The search for this message's own words is deliberately not cached |
| B12 | Embedding cache by chunk hash | a re-index stops re-embedding the corpus | S | `[x]` `CachedEmbedder` in `memory/index.py`: keyed by sha256 of the chunk text, deduplicated inside one batch, bounded at 8192 vectors |
| B13 | Qdrant scalar int8, `always_ram: true` | 4× less vector RAM | S | `[x]` every collection is created with `quantization_config.scalar {int8, always_ram}`, and a collection that predates it is upgraded in place with one PATCH at startup (`_quantize`, never fatal). `search.quantize: off` turns it back off |
| B14 | TTS cache keyed by (voice, text hash) | repeats ~300 ms → ~5 ms | S | `[x]` `SpeechCache` in the avatar: same sentence + same voice = no round trip, bounded at 32 phrases |
| B15 | SQLite WAL, `synchronous=NORMAL`, `busy_timeout`, one writer per database | fewer stalls, no `database is locked` | S | `[x]` `synchronous=NORMAL` and `busy_timeout=5000` on the open database (SQLite cannot take them before the key proves the file) |

## C. Stability

| # | Change | Benefit | Effort | Status |
|---|---|---|---|---|
| C1 | `ladder` module: per-port fallbacks (brain→small, memory→SQLite FTS, voice→captions, avatar→text) | degradation instead of 500s, and the user is told | M | `[x]` `jinx_ladder` names the rungs of a port and keeps the ones passed over. Memory: `/internal/v1/similar` answers by words when the index is dead, and both search routes say which rung spoke in `x-ladder` / `x-degraded`. Voice already fell to captions; its notice now comes from the ladder's `NOTE` |
| C2 | One breaker for every dependency (generalise `agent.breaker`) | a dead dependency cannot stall a turn | S | `[x]` `jinx_runtime.breaker.Breaker`; the LLM queue uses it and the brain's memory client opens after 5 failures instead of waiting 30 s each. Only transport errors and 5xx count |
| C3 | Ready = own health **and** dependencies healthy | orchestration stops lying about `Up` | S | `[x]` `/healthz` reports `deps` from `HEALTH_DEPS` (brain, agent). Reported, never enforced: a container must not restart because a neighbour did |
| C4 | Disk guard: under 2 GB, memory is read-only and the dream cycle pauses | no silent write failures on a full disk | S | `[x]` `jinx_runtime.diskguard`, checked in `Vault.tx()`: a full disk is `E_DISK` and nothing is written |
| C5 | `scripts/jinx verify`: sqlite integrity, Qdrant rows vs database, model hashes | corruption and drift are found before they are data loss | M | `[x]` `scripts/jinx verify` reports database integrity, record counts, whether Qdrant still agrees, and the agent's journal (`/internal/v1/verify`): how many actions ran, their states, and any that cannot be undone or never finished — an action that never finished makes `ok` false, because the owner was promised every write is reversible |
| C6 | Deterministic replay (LLM answers keyed by prompt hash) + prompt-budget gate in CI | prompt creep and regressions caught with no GPU | M | `[x]` `jinx_testkit`: `Replay` keys an answer by the hash of its prompt and refuses to answer a prompt that was never recorded, `Budget` measures a lane against `observe.budget` (2600 fast, 6800 boardroom). `tests/test_replay.py` holds the recorded prompt hashes in `tests/fixtures/prompts.json` — re-record with `python tests/test_replay.py --record` — and the fake Ollama can record once then replay, so the suite runs without a GPU |
| C7 | 24 h soak test asserting flat RSS and VRAM | leaks are found by the machine, not the user | M | `[x]` `tests/test_soak.py` speaks turn after turn through the avatar and asserts the clip cache, the phrase cache and the process's own RSS stay flat after the warm-up; it also asserts the model list does not grow turn by turn. `scripts/soak.sh` runs the same file for hours (default 24, `--hours` for a release check, `--turns` to cap it) inside the test image. Duration is `SOAK_SECONDS`, the limit `SOAK_RSS_LIMIT_MB` |
| C8 | Turn record (`data/metrics.jsonl`) + `scripts/jinx doctor` | every number in this table becomes checkable | S | `[x]` |

## D. Reusable packages

| # | Package | Benefit | Effort | Status |
|---|---|---|---|---|
| D1 | `jinx-vram` (residency broker) | usable by any Ollama app | M | `[x]` `packages/jinx-vram` ships `services/jinx_vram` (the B4 broker) as an installable tree; `scripts/build_packages.py` stages it and fails if the module ever imports a service |
| D2 | `jinx-ladder` (fallbacks, breaker) | usable by any multi-service app | M | `[x]` `packages/jinx-ladder` ships `services/jinx_ladder` (C1's ladders); `jinx_runtime.breaker` stays in the core |
| D3 | `jinx-speech` (chunker, wav+viseme, cache) | usable by any voice UI | M | `[x]` `services/jinx_speech` now owns `wav_bytes`, `lips_to_visemes`, `parse_speech_chunk`, `AudioClips` and `SpeechCache`; the avatar imports them (B9's warm-up and B10's bounds ride along), so the speech half of a voice UI exists without the avatar |
| D4 | `jinx-guard` (host_guard as a library) | usable by any background-GPU workload | S | `[x]` `services/jinx_guard` is the section 8.4 rules as `safe_to_work`/`why_not` with the limits as an argument; the agent keeps only the last heartbeat and calls it, and `Agent.host_guard_reason()` says why work is waiting |
| D5 | `jinx-observe` (the recorder and doctor, packaged) | diagnostics without the product | S | `[x]` `services/jinx_observe` reads the metrics file into the numbers a person wants (turns, first-word p50/p95, prompt size, model swaps, word-only searches) and `python -m jinx_observe` prints them; `scripts/doctor.sh` §5 now runs that instead of its own inline parser |
| D6 | `jinx-testkit` (fakes, contract helpers) | makes A8 and C6 cheap | S | `[x]` `packages/jinx-testkit` ships `services/jinx_testkit` (Replay, Budget, and the fake providers behind `modules.*: fake`) |

The rule that keeps D honest: a package in `packages/` may not import from `services/`. It is
enforced, not just written down: `scripts/build_packages.py --check` parses each module and fails on
an import of a service, and `tests/test_packages.py` stages the six trees into `dist/packages/` and
imports the standalone ones with `services/` off the path. `jinx_runtime`, `jinx_contract` and
`jinx_cli` are the core a package may depend on; they are not published on their own.

## Waves

| Wave | Contents | Why here |
|---|---|---|
| 0 | C8, B1, B10 | config-only or tiny, reversible, and they produce the baseline |
| 1 | A1, A2, A3, A4, A5, B2, B3 | the structure, plus the two VRAM decisions |
| 2 | B5, B6, B8, B9, B11, B12, B13, B14, B15 | each has its own metric; independent |
| 3 | B7, C1, C2, C3, C4, C5 | streaming touches the voice path; the ladder needs A2/A3 |
| 4 | A6, A7, A8, C6, C7, D1–D6 | protects everything above from regressing |

Progress: all five waves are complete. A1–A8 (structure, ports, bindings, generated client), B1–B15
(the VRAM and latency work), C1–C8 (degradation, verification, replay, soak), and D1–D6 (the six
reusable packages) are in, one commit each, and every row above says what landed and why.

Every landed change is proven by a test in the suite: 247 pass, 9 fail for reasons of this
sandbox (no espeak-ng, two `MemoryError` cases) exactly as before the refactor started.

B7 keeps the wire protocol at v1: the brain grew an *internal* route (`/internal/v1/llm/stream`),
not a new public shape. It answers with one JSON line per piece and a final totals line, or one
error line, so the avatar sees the first full stop while the model is still writing. If the route
is missing, or the stream dies before a word was spoken, the avatar falls back to the plain
`/internal/v1/llm` call; once a sentence is out it never starts over. `Router.streaming` turns the
whole thing off for one deploy without touching the client.
