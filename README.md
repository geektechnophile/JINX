# rasm-ai — JINX

A private assistant that runs on **one laptop**: local models, an encrypted memory, a face, and a
phone/watch that sync over the home Wi-Fi. No cloud account, no API key, no outbound connection
once setup is done. Everything in this repository is the whole thing — services, the avatar UI, the
phone and watch apps, the tests, and the design document.

Target host: Windows 11 + WSL2 Ubuntu, Docker Desktop, RTX 4070 Laptop (8 GB), 16–32 GB RAM.

![Jinx answering, with the caption over the scene and the conversation beside her](clients/desktop-ui/docs/acceptance/4-speaking.png)

| Idle | Listening | Thinking |
| :--: | :--: | :--: |
| ![Idle: breathing, blinking, eyes moving](clients/desktop-ui/docs/acceptance/1-idle.png) | ![Listening: the listening pose, mouth still](clients/desktop-ui/docs/acceptance/2-listening.png) | ![Thinking: the thinking pose while the model works](clients/desktop-ui/docs/acceptance/3-thinking.png) |

| Excited | Walking | Settings |
| :--: | :--: | :--: |
| ![Excited expression](clients/desktop-ui/docs/acceptance/5-excited.png) | ![Walking posture](clients/desktop-ui/docs/acceptance/7-walking.png) | ![Settings: sound, microphone, movement](clients/desktop-ui/docs/acceptance/settings.png) |

These are the UI's own screenshots, written by its acceptance run (`npm run build:test` →
`tests/acceptance.py`, 19 of 19 checks passing on 2026-12-22) — not mock-ups. That run drives the
demo backend, which is why the chat says the sample phrase is not real speech; against the local
models the window is the same and the answers are hers. When 3D is not wanted or not available,
`/?flat` drops it and keeps everything else:

![The flat fallback: the same UI without 3D](clients/desktop-ui/docs/acceptance/flat-fallback.png)

## What this repo gives you

**A voice you can talk to, offline.**
Speech in (faster-whisper), speech out (Kokoro neural TTS; espeak-ng for Telugu), per sentence, with
viseme timings so the lips follow the sound. **10 voices in 3 languages** — Indian English, Hindi and
Telugu, three modulations each (warm / bright / calm) plus the classic default. Barge-in at 250 ms,
end-of-speech at 700 ms, raw audio kept 7 days. Wake word is built but off by default.

**A memory that is yours and encrypted.**
One SQLCipher database that only the `memory` service opens. Seeds become goals, goals become
shipped or stalled; principles and past decisions are recalled into every prompt. Search is by
meaning *and* by words, blended with recency and domain weights you can tune. Daily backups are
written, reopened and integrity-checked, 7 daily + 4 weekly, with an optional second drive.

**A brain with two lanes and five personas.**
A fast day model (`qwen3.5-text:9b`), a night model (`gpt-oss:20b`), and a small model for when the
GPU is crowded — one queue, always **you first**. When a question looks like a trade-off it goes to
the **Boardroom**: several personas argue, then answer. Personas: `jinx`, `architect`, `skeptic`,
`lateral`, and `deadpool` (one-sentence cap).

**An agent that works while you sleep.**
The Dream Cycle (01:00–06:00, only on AC power, idle, GPU under 83 °C) consolidates, debates and
prepares; a contradiction detector holds back five kinds of conflict until it is confident
(≥ 0.70); nudges respect quiet hours and per-device caps; every job has step, token and time budgets,
a circuit breaker and an expiry, and anything consequential arrives as a **proposal you approve**.

**A face: Jinx, in 3D.**
A rigged character at three levels of detail, emotions derived from the words and from the brain's
mood events, body orders ("walk", "sit", "stop", "wave"…), a greeting on session start, persona
switching, and a microphone button. Desktop and phone layouts, a watch layout, and a no-3D fallback.

**Sync at home, never through a cloud.**
One-time pairing codes (5 minutes), device tokens of which the laptop keeps only the hash, a clock
per field so edits converge in any order and twice is harmless, an offline queue that replays with
zero data loss, 20 MB audio blobs named by their own SHA-256, a rolling 7-day cache, a live turn
from the phone, and approve/reject on proposals from the wrist.

**A sealed box, and proof of it.**
Nine containers; only the gateway (`127.0.0.1:8400` for the desktop app, `:8444` TLS for the phone)
and the avatar (`:8765`) publish anything. An audit hook in `jinx_runtime/netguard.py` refuses sockets and
DNS to anything outside the stack; Caddy refuses web pages on the API; the build runs a secret scan;
every image and model file is pinned by digest/SHA-256; `scripts/verify_airgap.sh` must print
`SEALED` for every container.

**Honest limits.** The phone and watch are a React Native project, not store-ready shells. The
Telugu voice is synthetic (espeak). The desktop/window packaging, the character's likeness rights and
the measured numbers on real hardware are listed as open in the design document — see
[section 17.5](docs/JINX-HLD-and-5-Sprint-Plan.md#175-what-has-been-tested-so-far).

## Navigate: pick what you want to do

| I want to… | Do this |
|---|---|
| **see it running for the first time** | `chmod +x scripts/*.sh` → `./scripts/setup_idempotent.sh` → `docker compose up -d` → `scripts/verify_airgap.sh` → `scripts/jinx` |
| **talk to it in a browser** | `cd clients/desktop-ui && npm install && npm run dev` → open `http://localhost:5173` |
| **have the floating desktop window** | `cd clients/desktop-ui && npm run build && npm run electron` (Electron libs in the [runbook](docs/RUN-AND-UPDATE.md#3-the-avatar-ui)) |
| **use it from the terminal** | `scripts/jinx ask "…"`, `idea "…"`, `principle "…"`, `find "…"`, `ideas`, `principles`, `backup`, `status`, `measure`, `lock` |
| **see why it is slow, or what the GPU is doing** | `scripts/jinx doctor` — stack, which model is loaded and how much of it is really in VRAM, GPU, per-container memory, disk, and the turn report (`jinx_observe`: counts, first-word p50/p95, prompt size, model swaps, word-only searches) |
| **see what the stack is made of** | `scripts/jinx modules` — every module's provides/needs from its `module.yaml`, plus the contradictions that would stop it starting |
| **start / stop / watch logs** | `docker compose up -d` · `stop` · `down` · `logs -f <service>` · `ps` |
| **prove nothing gets out** | `scripts/verify_airgap.sh` (every JINX line `SEALED`) |
| **run the tests** | `scripts/test.sh` — 240+ tests, offline, no GPU needed; the recorded-prompt gate and the fake providers run there too |
| **update to a newer commit** | [runbook §4](docs/RUN-AND-UPDATE.md#4-update-to-a-newer-commit): fetch → merge → `./scripts/setup_idempotent.sh` → `up -d` |
| **know the memory is intact** | `scripts/jinx verify` — database integrity, record counts, whether the search index still agrees with them, and the agent's journal (which actions ran, and any that cannot be undone or never finished) |
| **back up or restore** | `scripts/jinx backup` · `scripts/restore.sh` · `scripts/restore.sh --replace <file>` |
| **change a model, voice, threshold** | `config/jinx.yaml` — `modules:` (which provider answers each port; `fake` needs no GPU), `residency:` (one card, several roles), models, prompts, search, agent budgets, dream window, nudge caps, energy, voice timings, sync, retention |
| **choose her voice** | pick from the catalog in `services/voice/voices.py` (or the UI's settings dialog); ids are shared with `clients/desktop-ui/src/core/protocol.ts` |
| **pair my phone and watch** | `POST /v1/sync/pairing` from the desktop side, then `POST /sync/v1/pair` on `:8444` — [design §13](docs/JINX-HLD-and-5-Sprint-Plan.md#13-gravity-sync) |
| **understand the design** | [`docs/JINX-HLD-and-5-Sprint-Plan.md`](docs/JINX-HLD-and-5-Sprint-Plan.md) — architecture, contracts, the five sprints and their exit gates |
| **come from the old name (JARVIS)** | `scripts/migrate_to_jinx.sh --dry-run`, then without the flag — [runbook §5](docs/RUN-AND-UPDATE.md#5-coming-from-the-old-name-jarvis--jinx) |
| **fix something broken** | [runbook §6](docs/RUN-AND-UPDATE.md#6-when-something-is-wrong) — symptom → cause → fix |

## Everyday commands

```bash
./scripts/setup_idempotent.sh   # once, and after every update; only adds what is missing
docker compose up -d            # start the stack
scripts/jinx                  # talk; the first run creates the memory and prints your recovery code
scripts/verify_airgap.sh        # nine containers, no way out
docker compose logs -f avatar   # one service's log
docker compose down             # stop; data/ and the model volumes stay
```

Ports that are open: `127.0.0.1:8400` (desktop app API, refuses web pages by design), `:8444` (phone
sync over TLS), `:8765` (avatar UI WebSocket). Everything else is internal to the sealed network.

## Where things live

| Path | What is in it |
|---|---|
| `services/` | Six of the nine containers share one image: `memory`, `brain`, `agent`, `voice`, `sync`, `avatar_router`, plus `jinx_contract/` (the wire schema), `jinx_runtime/` (app factory, network guard, secret scan, errors, health, metrics, module manifests) and `jinx_cli/` (the command-line client and the airgap probe). The other three are Caddy, Ollama and Qdrant, pinned by digest. |
| `clients/desktop-ui/` | The Jinx avatar UI: React + Three.js, runs in a browser or in Electron. Its own [README](clients/desktop-ui/README.md). |
| `clients/android/` | Phone, watch and shared code (`npm test` in `clients/android`). |
| `config/` | `Caddyfile` (the only door), `jinx.yaml` (every knob), `models.lock` (each model pinned by SHA-256). |
| `scripts/` | `setup_idempotent.sh`, `jinx` (the command line), `verify_airgap.sh`, `restore.sh`, `migrate_to_jinx.sh`, `test.sh`, `check_sprint1.sh`, `firewall.ps1`, `doctor.sh`, `soak.sh` (the long memory test), `gen_protocol.py` (the client's vocabulary from Python), `build_packages.py` (the reusable packages). |
| `packages/` | Six reusable libraries — `jinx-vram`, `jinx-ladder`, `jinx-speech`, `jinx-guard`, `jinx-observe`, `jinx-testkit` — with the rule enforced by `scripts/build_packages.py --check`: a package may not import from `services/`. |
| `services/jinx_contract/` | The shared event and data contracts (pydantic, one home), the ports (`ports.py`) and the wire vocabulary (`vocabulary.py`). |
| `tests/` | The automated tests and their fakes (Ollama, Qdrant, embeddings, both voice models). |
| `data/` | Your encrypted state, made by setup. Never in Git. |

## Read next

1. [`docs/RUN-AND-UPDATE.md`](docs/RUN-AND-UPDATE.md) — deploy, run, the avatar UI, updating, rollback, troubleshooting.
2. [`docs/JINX-HLD-and-5-Sprint-Plan.md`](docs/JINX-HLD-and-5-Sprint-Plan.md) — the design and why each decision was made.
3. [`clients/desktop-ui/README.md`](clients/desktop-ui/README.md) — screens, addresses, the character build tools, known limits.
