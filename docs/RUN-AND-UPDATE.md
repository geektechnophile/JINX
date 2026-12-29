# Run, update and check JINX

The command-by-command version of "how do I get this running, and how do I take the next commit".
The design and the reasons are in [`JINX-HLD-and-5-Sprint-Plan.md`](JINX-HLD-and-5-Sprint-Plan.md);
this file is only what you type.

Everything runs on one laptop. There is no server to deploy to, no cloud account, and after
setup no internet: nine containers talk over a sealed network, and the only ports that are open
are the three listed below, all on this machine.

## 0. What runs where

| Service | Container | Port | Who talks to it |
|---|---|---|---|
| gateway | `jinx-gateway-1` | `127.0.0.1:8400` | the Electron desktop app only (**not** web pages: `403`) |
| gateway | `jinx-gateway-1` | `:8444` (TLS) | the phone and watch on the home Wi-Fi (`/sync/v1/*` only) |
| avatar | `jinx-avatar-1` | `:8765` | the Jinx UI in a browser or in Electron (`ws://…/avatar`) |
| ollama, qdrant | `jinx-ollama-1`, `jinx-qdrant-1` | internal | brain, memory |
| memory, brain, agent, voice, sync | five containers | internal `:8000` | each other, and the gateway |

State lives in `./data` (never in Git). Model weights are in `./models` and the two named Docker
volumes `jinx_ollama_models` / `jinx_qdrant_index`.

## 1. First deploy (once)

**Prerequisites**

| Need | Check | If missing |
|---|---|---|
| Ubuntu in WSL2, repo in Linux storage (not `/mnt/c`) | `pwd` → `~/ai-space/rasm-ai` | move it: the database is slow and can break on a Windows drive |
| Docker Engine 28+ with WSL integration | `docker version -f '{{.Server.Version}}'` | update Docker Desktop, turn this distro on in Settings → Resources → WSL integration |
| NVIDIA driver in **Windows** | `nvidia-smi` | install it in Windows, then `wsl --shutdown` |
| ~45 GB free, 8 GB VRAM, 20 GB+ RAM | `df -h .`, `nvidia-smi --query-gpu=memory.total --format=csv` | see the `.wslconfig` note in section 2 of the design |
| Node 20.19+ or 22.12+ (UI only) | `node -v` | apt's Node 18 is too old for Vite 8: `nvm install 22` |

**Steps**

```bash
cd ~ && git clone -b <branch> https://github.com/geektechnophile/rasm-ai.git jinx-local
cd jinx-local
chmod +x scripts/*.sh
./scripts/setup_idempotent.sh      # first run needs internet
```

The setup script is idempotent — run it as often as you like, it only changes what is missing:

1. creates `data/{agent,backups,blobs,certs,cli,sync,workspace}`, `.env` (random `QDRANT_KEY`,
   `JINX_USER=uid:gid`, `TZ`, optional `SECOND_BACKUP_DIR`) and the phone-sync certificate;
   it also takes back any `data/` folder Docker made as root before setup ran;
2. pulls the pinned images and builds `jinx/app:2.0.0` from `services/` (one image, six services),
   every Python package pinned by version and SHA-256;
3. downloads the LLMs through a throw-away Ollama on its own `setup` network and creates
   `qwen3.5-text:9b` / `:4b` and `gpt-oss:20b`, copying weights an existing Ollama already had;
4. fetches the embedding and speech models and checks each file against `config/models.lock`;
5. runs the secret scan. Ends with "Everything is in place."

Then, in **Windows PowerShell as administrator** (home Wi-Fi must be Private):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\firewall.ps1
```

## 2. Start, stop, look

```bash
docker compose up -d                 # start; waits for ollama, then the rest
scripts/verify_airgap.sh             # every line must say SEALED
scripts/jinx                       # talk on the command line; first run creates the memory
docker compose ps                    # every service Up, healthy ones (healthy)
docker compose logs -f --tail=100    # all logs; Ctrl-C leaves JINX running
docker compose logs -f sync          # one service
docker compose restart sync          # bounce one service
docker compose stop                  # stop, keep everything
docker compose down                  # remove containers; data/, data/sync, volumes stay
```

`scripts/jinx` is the console before the desktop app: `ask "…"`, `idea "…"`, `principle "…"`,
`find "…"`, `backup`, `status`, `measure`, `lock`. The first run prints your recovery code once —
write it on paper; without it a backup cannot be opened on another computer.

Only the gateway and the avatar publish ports. If `verify_airgap.sh` prints `FAIL`, a container is
missing (a crash-loop is the usual reason: `docker compose ps` shows `Restarting`).

### A smaller install: chat only

The seven containers are not all needed to talk. `memory`, `brain`, `voice`, `avatar` and `gateway`
are the conversation; `agent` is the background work (jobs, dreams, nudges) and `sync` is the phone.
If the laptop is short of memory, start the five:

```bash
docker compose up -d memory brain voice avatar gateway
docker compose stop agent sync        # after a full start, the same thing
docker compose start agent sync       # bring them back
```

Nothing else has to change: the brain reports the agent as a missing dependency (it says so, it does
not block), and the avatar, the CLI and the desktop app keep working. Compose *profiles* were the
obvious way to do this and are deliberately not used: a profile cannot subtract from the default
set, so `docker compose up -d` would silently start a different stack for a fresh clone than for an
existing one. Naming the services is explicit, works the same for everyone, and is one line.

## 3. The avatar UI

The UI is `clients/desktop-ui` — a Vite/React app that talks to the avatar service over one
WebSocket, `ws://127.0.0.1:8765/avatar`. It never needs the gateway, and the gateway never serves
web pages: Caddy answers `403` to any request whose `Origin` is not `app://jinx`.

**In a browser (fastest, good for development)**

```bash
cd clients/desktop-ui
npm install           # once, or after package-lock.json changes
npm run dev           # -> http://localhost:5173  (vite --host 0.0.0.0)
```

Open `http://localhost:5173` from Windows Chrome; WSL2 forwards `localhost`. Addresses:

| Address | What it shows |
|---|---|
| `/` | desktop or phone layout, chosen by window size |
| `/?view=watch` | watch layout |
| `/devices.html` | phone and watch side by side |
| `/?flat` | the version without 3D, when the GPU is busy |
| `/?dev` | rig sliders, gestures, frame rate (dev and test builds) |

The page reads `public/config.json` at start-up: `{"backend": "websocket", "url": "ws://127.0.0.1:8765/avatar"}`.
Check the backend it will use, and that you are getting real answers (not the demo lines):

```bash
curl -s http://127.0.0.1:8765/internal/v1/avatar/state    # {"mood":{...},"sessions":0}
```

**Built files, same browser**

```bash
npm run build
npm run preview       # -> http://localhost:4173
```

**The real desktop window (Electron)**

```bash
sudo apt install -y libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libgtk-3-0 libgbm1 libx11-xcb1 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libxkbcommon0 libxss1 libpango-1.0-0 libcairo2 libatspi2.0-0
sudo apt install -y libasound2t64 || sudo apt install -y libasound2   # the name differs: 24.04 vs 22.04
cd clients/desktop-ui && npm run build && npm run electron
```

WSLg draws it on the Windows desktop and shares WSL's localhost, so it reaches `127.0.0.1:8400`
with the right origin by itself. If no window appears, run `wsl --update` in Windows.

## 4. Update to a newer commit

`git pull` alone changes files on disk; it does not rebuild the image and does not recreate
containers, so nothing new runs until you do.

```bash
cd ~/ai-space/rasm-ai

# 1. take the commit
git fetch origin <branch>
git merge --ff-only FETCH_HEAD            # or: git pull

# 2. make anything new on disk (folders, .env, models, the image) — safe to rerun
./scripts/setup_idempotent.sh

# 3. recreate exactly what changed
docker compose up -d

# 4. prove it
docker compose ps                          # all Up; healthy ones (healthy)
scripts/verify_airgap.sh                   # every JINX line SEALED
curl -s http://127.0.0.1:8765/internal/v1/avatar/state
scripts/test.sh                            # optional: the automated tests, offline
```

Rules of thumb:

- **`setup_idempotent.sh` is the update step.** It rebuilds `jinx/app:2.0.0` only when something
  under `services/` changed (a hash label on the image decides), and it repairs `data/` folders
  that are not yours.
- **One image, six services.** After a rebuild, services keep running the old image until they are
  recreated: `docker compose up -d` recreates a service only when its config or image changed. If
  you rebuilt the image by hand (`docker build --target app -t jinx/app:2.0.0 services`), follow
  with `docker compose up -d --force-recreate`.
- **A crash-looping or "Running but wrong" container needs `--force-recreate`.** Bind mounts are
  fixed when a container is created: a container made while `data/sync` was missing keeps that
  mount forever. `docker compose up -d --force-recreate sync` is the cure.
- **The UI updates itself.** `npm run dev` picks up source changes live; after a
  `package-lock.json` change run `npm install` again; for Electron, `npm run build` again.
- **Take a backup before a big jump** (`scripts/jinx backup`), or at least know the restore:
  `scripts/restore.sh` tests the newest backup in an empty folder,
  `scripts/restore.sh --replace <file>` puts it back and keeps the old memory in `data/before-<time>/`.
- **Never `docker compose down -v`** unless you want to re-download the models: `-v` deletes
  `jinx_ollama_models` and `jinx_qdrant_index` — or the `jarvis_*` pair, if `.env` still points
  there (section 5). `down` without `-v` is always safe.

**Roll back**

```bash
git checkout <previous commit>
./scripts/setup_idempotent.sh              # rebuilds the image for that code
docker compose up -d --force-recreate
```

`data/` is untouched by a rollback; a schema written by a newer version is why you keep a backup
before updating.

## 5. Coming from the old name (JARVIS → JINX)

The product was renamed on 2026-12-29. Everything that carried the old name in a path, a container
or a volume changed with it, so an installation made before that date needs one script:

```bash
git fetch origin <branch> && git merge --ff-only FETCH_HEAD
scripts/migrate_to_jinx.sh --dry-run     # see every step first; nothing is changed
./scripts/migrate_to_jinx.sh             # keeps memory, backups, models, the search index
```

What it does, in this order: `docker compose -p jarvis down` (the old containers and network belong
to the old project name), `data/jarvis.db` → `data/jinx.db` (with `-wal` and `-shm`),
`data/backups/jarvis-*.db` → `jinx-*.db` (the prefix is what the code looks for, so old backups are
otherwise invisible), `JARVIS_USER` → `JINX_USER` in `.env`, a fresh phone certificate (the old one
names `jarvis.local` in its subject), then `jarvis_ollama_models` → `jinx_ollama_models` and
`jarvis_qdrant_index` → `jinx_qdrant_index` — Docker cannot rename a volume, so a new one is cloned,
and finally `setup_idempotent.sh`, `docker compose up -d`.

Docker cannot rename a volume, so the models (about 21 GB) and the search index get a new one.
The script tries three things, in this order, and says which one it used:

1. **copy** — a real `cp -a`, only when the models fit twice on the disk.
2. **hardlink** — `cp -al`: the new name shares the blocks, so it costs no space and takes a
   second. This is what happens when a copy would not fit but both volumes sit on one filesystem.
   It compares file counts afterwards, so a half-done clone is never trusted.
3. **share** — on Docker Desktop every volume is *its own mount*, so even a hardlink comes back as
   `cp: cannot create hard link …: Invalid cross-device link`. Nothing is copied then: the script
   removes the empty new volume and writes the old name into `.env`, where `docker-compose.yml`
   picks it up:

   ```
   OLLAMA_VOLUME=jarvis_ollama_models
   QDRANT_VOLUME=jarvis_qdrant_index
   ```

   The stack runs the new names everywhere except those two volume names, which is invisible from
   the outside: same models, same index, same memory. `--link-volumes` and `--copy-volumes` force
   step 1 or 2, and `--skip-volumes` leaves the models to setup, which re-downloads them (needs
   internet and ~45 GB free, so it is the option for a fresh machine, not for a full disk).

**While `.env` holds those two lines, do not run `docker compose down -v`.** `-v` deletes the
volumes compose knows about, and compose knows the old names now: that would delete the models and
the index. `scripts/setup_idempotent.sh` reads the same line, so it does not demand 45 GB free.

**Leaving the shared state** is optional and needs no internet: once there is room for a copy, run
`scripts/migrate_to_jinx.sh --copy-volumes`. It copies the volumes to `jinx_*`, deletes the two
`_VOLUME=` lines from `.env` (the script's own comment header goes with them), and the old volumes
are then yours to `docker volume rm`. With a hardlink instead, deleting the old volume frees
nothing until the shared blocks are gone: the data counted once is the same data as before.

Nothing is deleted. The old volumes, the old image and `data/certs.jarvis-backup` stay until you
have checked the new stack and remove them yourself:

```bash
scripts/jinx                     # the same key and recovery code still open the memory
scripts/verify_airgap.sh         # every JINX line SEALED
docker volume rm jarvis_ollama_models jarvis_qdrant_index
docker image rm jarvis/app:2.0.0
```

If you set `SECOND_BACKUP_DIR`, the copy on that drive keeps its old `jarvis-*.db` names; the next
backup adds a `jinx-*.db` beside them, and the old ones can be deleted by hand.

## 6. When something is wrong

| Symptom | Cause | Fix |
|---|---|---|
| `error while interpolating … QDRANT_KEY is missing a value` | `.env` does not exist yet | `./scripts/setup_idempotent.sh` (or `cp` the `.env` it writes) |
| `sync` crash-loops: `unable to open database file` | `data/sync` is missing or not yours, or the container predates the repair | `ls -ld data` (must be yours) → `sudo chown -R "$(id -u):$(id -g)" data/sync` → `docker compose up -d --force-recreate sync` |
| `migrate_to_jinx.sh` says `cp refused (Invalid cross-device link)` | Docker Desktop gives every volume its own filesystem, so a hardlink is impossible, and the models do not fit twice | nothing to do: the script falls back to the shared name in `.env` (section 5). Do not `down -v` afterwards |
| `.env` contains `OLLAMA_VOLUME=jarvis_ollama_models` | the volumes were shared instead of copied, because a copy did not fit | that is a working install; to leave it, `scripts/migrate_to_jinx.sh --copy-volumes` once there is room |
| `migrate_to_jinx.sh` says a volume `has N of M files: a copy stopped halfway` | an interrupted copy left a partial volume, and it is not trusted | `docker volume rm jinx_ollama_models` (or the index one) and run the script again; nothing was deleted |
| A container says `Restarting` while `up -d` said everything is fine | it is crash-looping; `up -d` reports the container, not the process | `docker compose logs --tail=50 <service>` |
| `jinx-avatar-1` is `(unhealthy)` | its health probe asks the wrong port (fixed in `c6da5fa`: `HEALTH_PORT=8765` + `/healthz`) | pull and `docker compose up -d --build` |
| A code change does not appear | old image, or old container | `./scripts/setup_idempotent.sh && docker compose up -d --force-recreate <service>` |
| Browser: `This site can't be reached` on `:5173` | `npm run dev` is not running on this machine | start it in `clients/desktop-ui`; check `curl -I http://127.0.0.1:5173` |
| Browser: `npm run dev` fails on Node | apt ships Node 18, Vite 8 needs 20.19+/22.12+ | `nvm install 22`, then `npm install` again |
| Browser: UI loads but she never answers | the avatar service is unreachable from the page | `curl -s http://127.0.0.1:8765/internal/v1/avatar/state`; `docker compose logs -f avatar` |
| `http://127.0.0.1:8400` gives `403` in a browser | by design: that port is the Electron app's API (`Origin: app://jinx`) | use `http://localhost:5173` for the browser UI |
| `verify_airgap.sh` prints `FAIL … 1.1.1.1` | a network with a route out, or the Windows Firewall rule is missing | `scripts/verify_airgap.sh` again after the firewall rule; check `docker network inspect jinx_core` |
| Ollama runs out of VRAM / the night model will not fit | another model is loaded, or WSL has too little RAM | `scripts/jinx doctor`; close other GPU programs; `.wslconfig` `memory=22GB` |
| The dream cycle used to want a 20B model | it cannot fit in 8 GB, and loading it evicted the day model, so the switch cost seconds twice a night. `models.night` is the day weights with `think: low` | nothing to do. On 12 GB or more, point `models.night.name` at `models.heavy` (`gpt-oss:20b`), put its line back in `config/models.lock`, and run `scripts/fetch_llms.sh` |

Logs are the first stop in every case: `docker compose logs --tail=100 <service>`. Containers log
JSON to Docker (`10m` × `5` files per service), and nothing in this stack writes to the network.
