# rasm-ai — JARVIS

A private assistant that runs on one laptop: local models, encrypted memory, no cloud, no
outbound connection once setup is done.

```bash
git clone -b <branch> https://github.com/geektechnophile/rasm-ai.git jarvis-local   # Arena names each branch
cd jarvis-local
chmod +x scripts/*.sh
./scripts/setup_idempotent.sh     # first run needs internet; rerun it any time (it only adds what is missing)
docker compose up -d
scripts/verify_airgap.sh          # every JARVIS line must say SEALED
scripts/jarvis                    # first run creates the memory and prints your recovery code once
```

Then the avatar UI, in a browser:

```bash
cd clients/desktop-ui && npm install && npm run dev     # http://localhost:5173
```

## Where to read next

| File | What it is |
|---|---|
| [`docs/RUN-AND-UPDATE.md`](docs/RUN-AND-UPDATE.md) | **Deploy, start, stop, the avatar UI (browser and Electron), updating to a newer commit, rollback, and a troubleshooting table.** Start here when you are operating it. |
| [`docs/JARVIS-HLD-and-5-Sprint-Plan.md`](docs/JARVIS-HLD-and-5-Sprint-Plan.md) | The design: architecture, contracts, security model, the five sprints and their exit gates. |
| [`clients/desktop-ui/README.md`](clients/desktop-ui/README.md) | The Jinx avatar UI itself: screens, addresses, the character build tools, known limits. |

## The parts

| Folder | What is in it |
|---|---|
| `services/` | Six of the nine containers share one image: `memory`, `brain`, `agent`, `voice`, `sync`, `avatar_router`, plus the shared `common/` (network guard, secret scan, errors, health). The other three are the gateway (Caddy), Ollama and Qdrant, all pinned by digest. |
| `clients/desktop-ui/` | The Electron/browser avatar UI. |
| `clients/android/` | Phone and watch. |
| `config/` | `Caddyfile`, `jarvis.yaml`, `models.lock` (every model pinned by SHA-256). |
| `scripts/` | `setup_idempotent.sh`, `jarvis`, `verify_airgap.sh`, `restore.sh`, `test.sh`, `firewall.ps1`. |
| `tests/` | The automated tests, run offline by `scripts/test.sh`. |
| `data/` | Your encrypted state. Never in Git. |
