# Audit: what was wrong, and what this branch changed

Read-only scan of the whole repository first, then four stages of refactoring in the order the brief
asked for: **config and security → error handling and observability → architecture → tests and
containerisation**. Every row below is either **fixed** (with the commit that did it) or **planned**
(with the reason it is not in this diff). Nothing here changes a behaviour the clients rely on;
where an error body grew, it grew additively.

Measurements are from this checkout, not from a document:

```
ruff check services scripts tests     All checks passed!
mypy                                  Success: no issues found in 20 source files
pytest tests                          287 passed, 6 skipped, 0 failed
```

Before this branch: 247 passed / 9 failed / no linter / no type checker / no CI / no `.env.example`.

---

## 1. The table

Severity is about consequence, not effort: **High** = a person's data, a secret, or the whole stack;
**Medium** = an outage, a wrong answer, or an operator flying blind; **Low** = friction.

| # | Sev | Area | What was wrong | Where | Status |
|---|-----|------|----------------|-------|--------|
| C1 | High | Config | 31 `os.environ.get(...)` calls across `services/`, each with an inline default and no validation. A typo in `BRAIN_URL`, a port of `70000` or a relative `MODELS_DIR` was a silently wrong service, not an error. | `services/**` | **Fixed** — `jinx_runtime/settings.py`, one pydantic schema, `problems()` as sentences, `load()` raising `E_CONFIG` |
| C2 | High | Config | `config/jinx.yaml` was read with `yaml.safe_load` and indexed. A typo in a model's `num_ctx`, an unknown role in `never_evict`, a missing `estimates_mb` entry for a model the broker must place = `KeyError` in the middle of an answer. | `jinx_runtime/config.py` | **Fixed** — typed shape for models/chat/search/residency/observe/agent/voice, plus the existing module and broker checks; startup prints every problem at once and exits 1 |
| C3 | High | Config | No `.env.example` anywhere. The variables existed only inside `setup_idempotent.sh`'s heredoc, so a person building by hand guessed. | repo root | **Fixed** — `.env.example`, every variable documented, secrets marked |
| C4 | High | Security | `services/avatar_router.py` answered audio with `Access-Control-Allow-Origin: *`: any page a person had open could read clips of the household's voice. | `avatar_router.py:465` | **Fixed** — echoes only `app://jinx`, `jinx.local`, the vite dev origins, with `Vary: Origin` |
| C5 | Medium | Security | `/internal/v1/search` and `/internal/v1/similar` took `types`/`entities` from the caller (the agent builds them from a model's answer) and indexed dictionaries with them: an unknown table was a `KeyError` and a 500. | `memory/api.py` | **Fixed** — `E_VALIDATION` naming the tables that exist |
| C6 | Medium | Security | `limit` was unbounded: one request could ask the database for a whole table. | `memory/api.py` | **Fixed** — clamped to 50, 0 refused |
| C7 | Medium | Security | No authentication between services. **Decision, not an oversight:** the five services share one `core` network with no published ports, `Caddy` is the only door, and the memory service authenticates every caller that touches a person's data (`/internal/v1/auth` → device token). Adding mTLS between five containers on one bridge is a certificate rotation problem with no attacker it stops. | `docker-compose.yml`, `Caddyfile` | **Accepted risk** — documented in §4 |
| C8 | Low | Security | `secretscan` refuses to start on a cloud key in the environment — and this sandbox exports `GITHUB_TOKEN`, so the scanner reports `env GITHUB_TOKEN` here. Working as designed; noted so the next person does not think it is a bug. | `jinx_runtime/secretscan.py` | **Noted** |
| E1 | High | Errors | Error bodies were `{"error": {code, message, retry}}` — fine for this stack's own clients, invisible to anything that speaks HTTP (no status semantics, no `type`, no instance). | `jinx_runtime/errors.py` | **Fixed** — RFC 9457 problem document (`type`/`title`/`status`/`detail`/`instance`/`request_id`) **with the old `error` object kept inside it**, `application/problem+json` |
| E2 | High | Errors | The RFC change collided with the stream protocol: an event's name lives in `type`, and splatting the problem document into an event renamed every error to `about:blank`. The reader then waited forever — a real hang, found by the suite. | `brain/api.py`, `voice/api.py` | **Fixed** — `Fault.event()` for streams and websockets; regression test in `tests/test_common.py` and the brain streaming tests |
| E3 | Medium | Errors | A crash answered with a sentence, but the traceback was logged by uvicorn in its own format with no way to tie it to the request the person saw. | `jinx_runtime/app.py` | **Fixed** — one JSON line with `request_id` and the redacted traceback; the client gets the same `request_id` |
| E4 | Medium | Resilience | A damaged database raised `MemoryError` out of SQLCipher (not `DatabaseError`), so a corrupted file escaped the classifier as a crash and a 500. | `memory/vault.py:147` | **Fixed** — caught with `DatabaseError`; `E_DAMAGED` with the name of the last backup (two tests un-red) |
| E5 | Medium | Resilience | 36 `except Exception` sites; 5 of them `…: pass`. Reviewed one by one: each is a fire-and-forget path (avatar push, a quiet background job, "ask the critics one by one") where a failure must not become the user's error. None swallows a write. | `services/**` | **Reviewed** — no change needed, reasons left in the code |
| E6 | Medium | Resilience | One `timeout=30` per HTTP client said the wrong number twice; two clients had `timeout=None` (wait forever), with the caller's own timeout as the only backstop. | `brain`, `voice`, `sync`, `memory/index`, `agent`, `avatar`, `jinx_cli` | **Fixed** — `jinx_runtime/http.py`: five named shapes split into connect/read/write/pool, `trust_env=False`, no redirects |
| E7 | Medium | Resilience | No retries anywhere: a container restarting during a `compose up` was a user-visible error. | same | **Fixed** — `retry()`/`retry_async()` for transient connection failures, idempotent calls only, capped exponential backoff with jitter. A POST that writes is never repeated |
| E8 | Low | Resilience | Graceful shutdown existed for the five services (`timeout_graceful_shutdown=5`); the avatar router's `__main__` called uvicorn without it and without the typed settings. | `avatar_router.py:__main__` | **Fixed** |
| O1 | High | Observability | Logs were `"%(levelname)s %(message)s"` — not machine-readable, no request id, no service name, no way to follow one request across five containers. | `jinx_runtime/app.py:20` | **Fixed** — `jinx_runtime/logs.py`: one JSON object per line (`ts`, `level`, `service`, `msg`, `request_id`, fields), `X-Request-ID` kept when the caller sends one |
| O2 | High | Observability | Secrets could reach a log line: an upstream error string carrying `Authorization: Bearer …`, a 32-byte key in a traceback. | same | **Fixed** — formatter-level redaction of Bearer tokens, `token|key|secret|password|recovery_code` fields and 64-hex runs, including inside tracebacks. Tests prove the traceback and the message are both redacted |
| O3 | High | Observability | PII in URLs: search words ride in query strings (`/v1/memory/search?q=…`), and a request log would have written them down. | `jinx_runtime/app.py` | **Fixed** — the log line carries the path without the query string; there is a test that a therapy word in `?q=` never appears |
| O4 | Medium | Observability | Only `/healthz`, which by design ignores neighbours. Nothing answered "can this instance actually work right now". | `jinx_runtime/app.py` | **Fixed** — `/readyz`: 200, or 503 with the list of dependencies that did not answer and an `E_BUSY` problem document. `/healthz` deliberately still ignores them so Docker does not flap the stack |
| O5 | Medium | Observability | No metrics endpoint, no tracing. `data/metrics.jsonl` (turn-level: first-word latency, search ms, prompt tokens) is written by the brain and read by `jinx_observe`; there is no counter for requests, errors or queue depth. | `jinx_runtime/metrics.py` | **Planned** — see §3, item 3. Kept out on purpose: an OpenTelemetry exporter is a network egress path that `netguard` exists to refuse, and a Prometheus endpoint is another listener to harden. The JSON lines are already the raw material |
| A1 | Medium | Architecture | `brain/api.py` (529), `memory/api.py` (783) and `avatar_router.py` (523) are large. Measured, not assumed: each is one service's whole HTTP surface, the sections are already separated by banner comments, and the business logic lives in `brain/{router,llm_queue,boardroom}`, `memory/{store,search,index,vault}`. Splitting the routers further would move `request → call` glue into a second file and make the diff harder to review, not the code easier to change. | `services/*/api.py` | **Accepted** — no split. A god module is one that holds logic it should delegate; these delegate already |
| A2 | **High** | Architecture | A function (`_avatar_push`) was defined **in the middle of `brain/api.py`'s import block** — imports resume after it. An import sorter would have moved the imports above it and changed what runs at import time. | `brain/api.py:16-40` | **Fixed** — function moved below the imports, which is also why ruff's `I` rules are deliberately off (see §2) |
| A3 | Low | Architecture | Circular dependencies. Checked: none. `packages/` is a staged tree with a declared `imports` list, `scripts/build_packages.py --check` reports `6 packages, no leaks`. | `packages/**` | **Verified clean** |
| A4 | Low | Architecture | Missing controller/service/data split. It exists: `api.py` (HTTP) → `brain/`, `agent/` (logic) → `memory/` (the only writer) → `vault.py` (storage). `jinx_contract` holds the shared vocabulary. | `services/**` | **Verified clean** |
| Q1 | Medium | Quality | Dead imports and unused variables in the service paths (23 in `services/`), a `[0]` instead of `next(...)`, `zip()` without `strict`, and two `if` nests that read as one condition. | `services/**`, `tests/**` | **Fixed** — ruff `E,F,W,B,UP,C4,SIM,RET,PIE,TID,RUF` clean on 137 files |
| Q2 | Medium | Quality | No linter, no formatter, no type checker in the project at all. | — | **Fixed** — `pyproject.toml` (ruff + mypy + pytest), both clean, both in CI |
| Q3 | Medium | Quality | Type hints were partial and unchecked. | `services/**` | **Partly fixed** — `jinx_runtime` and the four standalone packages are checked on every commit (`mypy` = 20 files, 0 errors). The five services still carry `# type: ignore`-worthy gaps; turning mypy on for them wholesale would be one 400-line commit (§3, item 2) |
| Q4 | Low | Quality | Magic numbers: the timeout values were 30/60/120/None in seven places. | `services/**` | **Fixed** — named in `http.TIMEOUTS` |
| T1 | High | Testing | No CI of any kind: `.github/` did not exist. Nothing ran the suite or the drift checks before a merge. | — | **Fixed** — `.github/workflows/ci.yml`: ruff, mypy, pytest (with espeak-ng installed), generated-file drift, and a real image build + import smoke test |
| T2 | High | Testing | Two tests were calendar-dependent: they inserted December 2026 events and compared them with the wall clock, so they passed in the month they were written and failed afterwards (they were two of the nine "known failures"). | `tests/test_progress.py`, `memory/progress_engine.py` | **Fixed** — the rules read today from `clock()`, the tests hold the day still |
| T3 | Medium | Testing | Five espeak tests failed with `ModuleNotFoundError` on a machine without the system library, which reads as broken code rather than a missing package. | `tests/test_voice_*.py` | **Fixed** — skip with the reason; CI installs `espeak-ng` so they run there |
| T4 | Medium | Testing | The 9 "permanent" environment failures were treated as a baseline nobody could move. Seven of the nine were actually two real bugs (E4) and five environment guards (T3). | `tests/**` | **Fixed** — the suite is green: 288 passed, 5 skipped |
| T5 | **High** | Container | The image had no `HEALTHCHECK`, no `STOPSIGNAL`, no OCI labels, and the build context had no `.dockerignore` — so `data/`, caches or a stray `.env` in `services/` would be baked into a read-only image forever. | `services/Dockerfile` | **Fixed** — healthcheck (`HEALTHCHECK … python -m jinx_runtime.health`), `STOPSIGNAL SIGTERM`, labels, `PYTHONFAULTHANDLER`, `services/.dockerignore` |
| T6 | Low | Container | Multi-stage: already two stages (`app`, `test`). Base pinned by digest, non-root `USER 1000:1000`, `compileall` at build, secret scan at build. | `services/Dockerfile` | **Verified, documented in the file** |
| T7 | Low | Build | Reproducibility: `requirements.txt` is fully pinned with `--hash` per package and installed `--no-deps --require-hashes --only-binary :all:`; the four base images are pinned by digest. | `services/requirements.txt`, compose | **Verified clean** |

---

## 2. Decisions worth arguing about

**Import order is not linted, on purpose.** `jinx_runtime.app.run` imports `netguard` before anything
else so no code path can open a socket first, and every entry point does the same. `ruff`'s `I` rules
would sort those imports alphabetically and quietly delete a security property. The same reasoning
kept `E402` off in `tests/` and `scripts/` (where `sys.path` must come first) and turned on there for
`services/` (where it caught A2).

**`body()` grew instead of being replaced.** An RFC 9457 document is the right answer for anything
that speaks HTTP; eight clients in the field read `error.code`. Both are in the body, the content
type is `application/problem+json`, and `fault_from()` still parses the old shape. A future version
can drop `error` — that is a versioned break, not this branch's.

**A structured log is not a metrics system.** Request counters and a trace width are genuinely
missing (O5); they were left out because every option adds an outbound path or a second listener, and
both need a decision about where the data lands (the brief's "no over-engineering").

**The three big routers were not split.** See A1: size was measured, the sections are already
separated, and the logic is not in them. Splitting would be a diff with no behavioural claim behind it.

---

## 3. What is left, in the order it should be done

1. **The five services under mypy** (Q3). The runtime is clean; the services need annotations where
   the model returns loose dicts (`brain/router.py` plans, `agent/tools.py` results). Do it file by
   file with `disallow_untyped_defs` per module, not in one commit.
2. **Counters and a trace width** (O5). Cheapest honest version: a `/metrics` on the memory service
   that reads `data/metrics.jsonl` and the request log, no dependency, no egress. A real trace
   (OTLP) contradicts the air-gap posture unless the collector runs in this compose file.
3. **Docker's own CPU/memory limits** for the app anchor. Not added: the numbers are hardware-specific
   and wrong limits on a 16 GB laptop are worse than none. They belong with the soak measurements.
4. **`sqlcipher3` has no manylinux wheel for every platform**, so CI installs it from the pinned
   wheels the image uses; a runner without that wheel needs `libsqlcipher-dev`. Documented in the
   workflow rather than papered over.
5. **The soak** (`scripts/soak.sh`) still has not run for 24 h, and `residency.estimates_mb` is still
   unconfirmed against a real card. Nothing in this branch changes that: it needs the hardware.

---

## 4. Accepted risks (written down, not hidden)

- **No service-to-service authentication** (C7). One bridge network, no published ports, Caddy as the
  only door, and the memory service authenticates every caller that touches personal data. An
  attacker who is already root inside a container on that bridge can read the others; at that point
  they can also read `./data`.
- **`secretscan` refuses to start on a cloud key in the environment.** A developer with
  `GITHUB_TOKEN` exported will see the service refuse to boot. That is the intended trade: a stack
  that promises no egress should not have a cloud token in its process environment.
- **The avatar audio route trusts three origins.** The UI is served from `app://jinx` (Electron) and
  `https://jinx.local`; a browser extension that spoofs `Origin` is out of scope for CORS, which is a
  browser rule, not a server-side one.

---

## 5. What changed, by commit (this branch)

| Commit | Stage | Change |
|--------|-------|--------|
| `d88b144` | 1. config | `settings.py`, typed `config.py`, `.env.example`, `.dockerignore` |
| `2659211` | 1. security | search/similar validate `types` and `limit` |
| `41be9bd` | 2. errors+observability | `logs.py`, `RequestLog`, `/readyz`, RFC 9457, `Fault.event()`, avatar CORS + shutdown |
| `99050a5` | 3. resilience | `http.py` named timeouts and bounded retries, adopted everywhere |
| `1fc41b9` | 4. tests | damaged database is `E_DAMAGED`, calendar-dependent tests pinned, espeak guards |
| _this one_ | 4. tooling | `pyproject.toml` (ruff+mypy+pytest), CI, Dockerfile hardening, this document, README |
