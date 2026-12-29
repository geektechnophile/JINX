#!/usr/bin/env bash
# Is JINX healthy, where is the GPU memory going, and how fast were the last turns? One page.
#
#   scripts/doctor.sh          the report
#
# Read-only: it starts nothing, changes nothing, and works while the stack is down. Every
# number comes from something that already exists (docker, nvidia-smi, Ollama's /api/ps,
# the avatar's state route, data/metrics.jsonl), so a support question can be answered with
# one paste instead of five guesses.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
. scripts/lib.sh

say() { printf '\n%s\n' "$*"; }
row() { printf '  %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }

running=$(docker compose ps -q --status running 2>/dev/null || true)
ollama_id=$(docker compose ps -q --status running ollama 2>/dev/null || true)
avatar_id=$(docker compose ps -q --status running avatar 2>/dev/null || true)

say "1. The stack"
if [ -z "$running" ]; then
  warn "nothing is running. Start it with: docker compose up -d"
else
  docker compose ps --format 'table {{.Service}}\t{{.Status}}' 2>/dev/null | sed 's/^/  /' || true
fi

say "2. Models and the GPU"
if [ -n "$ollama_id" ]; then
  app --network "container:$ollama_id" -v "$PWD/config:/config:ro" -e JINX_CONFIG=/config/jinx.yaml "$APP" \
    python - <<'PY' | sed 's/^/  /'
"""Loaded models and their share of the card, from Ollama itself."""
import json
import os
import urllib.request

import yaml

try:
    loaded = json.load(urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=5)).get("models", [])
except Exception as e:                                    # noqa: BLE001 - the report must not crash
    print(f"Ollama is not answering ({type(e).__name__})")
    raise SystemExit

try:
    cfg = yaml.safe_load(open(os.environ["JINX_CONFIG"], encoding="utf-8"))
except Exception:                                         # noqa: BLE001
    cfg = {"models": {}}
roles = {v["name"]: f"{k} (num_ctx {v.get('num_ctx', '?')})" for k, v in (cfg.get("models") or {}).items()}

if not loaded:
    print("no model is loaded: the card is free")
for m in loaded:
    size, vram = m.get("size") or 0, m.get("size_vram") or 0
    where = ("fully on the GPU" if size and vram >= size
             else f"only {100 * vram // max(size, 1)}% on the GPU, the rest is on the CPU")
    print(f"{m.get('name')}: {size // 2**20} MB, of that {vram // 2**20} MB in VRAM, {where}")
    if m.get("name") in roles:
        print(f"    used as {roles[m['name']]}")
PY
else
  row "not running, so no model is loaded"
fi

if command -v nvidia-smi >/dev/null; then
  gpu=$(nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null || true)
  [ -n "$gpu" ] && row "GPU: $gpu"
else
  row "GPU: nvidia-smi is not available here (WSL without the driver, or no card)"
fi

say "3. What the containers use"
if [ -n "$running" ]; then
  docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}' 2>/dev/null |
    awk 'NR == 1 || /jinx-/' | sed 's/^/  /' || true
  if [ -n "$avatar_id" ]; then
    app --network "container:$avatar_id" "$APP" python - <<'PY' | sed 's/^/  /'
import json
import urllib.request

try:
    state = json.load(urllib.request.urlopen("http://127.0.0.1:8765/internal/v1/avatar/state", timeout=3))
    print(f"avatar: {state.get('sessions', 0)} connection(s), {state.get('clips', 0)} wav clip(s) held, "
          f"{state.get('clip_bytes', 0) // 1024} KB")
except Exception as e:                                    # noqa: BLE001
    print(f"avatar: not answering ({type(e).__name__})")
PY
  fi
fi

say "4. Disk"
row "$(df -h . | tail -1 | awk '{print "free on this disk: " $4 " of " $2 " (" $5 " used)"}')"
free_mb=$(df -BM --output=avail . | tail -1 | tr -dc 0-9)
row "images, containers and volumes:"
docker system df 2>/dev/null | sed 's/^/    /' || true
sizes=$(docker system df -v 2>/dev/null | awk '/VOLUME NAME/{p = 1; next} p && NF && $1 ~ /jinx_|jarvis_/' || true)
[ -n "$sizes" ] && printf '%s\n' "$sizes" | sed 's/^/    /'
if [ "$free_mb" -lt 2048 ]; then
  warn "less than 2 GB free: backups and the dream cycle will start to fail"
fi

say "5. The last turns"
if [ -s data/metrics.jsonl ] && command -v python3 >/dev/null; then
  python3 - <<'PY' | sed 's/^/  /'
"""The last few turns, from the file the brain writes."""
import json
import time

turns = []
for line in open("data/metrics.jsonl", encoding="utf-8", errors="replace").read().splitlines()[-40:]:
    try:
        entry = json.loads(line)
    except ValueError:
        continue
    if entry.get("kind") == "turn":
        turns.append(entry)

if not turns:
    print("no turns recorded yet")
else:
    print(f"{'time':<9}{'lane':<10}{'model':<24}{'prompt':>7}{'answer':>7}{'first word':>12}{'search':>9}")
    for e in turns[-5:]:
        print(f"{time.strftime('%H:%M:%S', time.localtime(e.get('ts', 0))):<9}"
              f"{str(e.get('lane', '-'))[:9]:<10}{str(e.get('model', '-'))[:23]:<24}"
              f"{e.get('prompt_tokens', 0):>7}{e.get('answer_tokens', 0):>7}"
              f"{str(e.get('first_word_ms', '-')) + ' ms':>12}{str(e.get('search_ms', '-')) + ' ms':>9}")
    speeds = [e.get("answer_speed", 0) for e in turns if e.get("answer_speed")]
    if speeds:
        print(f"\nanswer speed: {round(sum(speeds) / len(speeds), 1)} tokens/s on average over {len(speeds)} turns")
PY
elif [ -s data/metrics.jsonl ]; then
  tail -5 data/metrics.jsonl | sed 's/^/  /'
else
  row "no turns recorded yet (the brain writes one line per answer to data/metrics.jsonl)"
fi

say "6. Verdict"
problems=0
if [ -z "$running" ]; then
  warn "the stack is down"
  problems=$((problems + 1))
fi
if [ "$free_mb" -lt 2048 ]; then
  warn "disk: keep at least 2 GB free"
  problems=$((problems + 1))
fi
if [ -n "$ollama_id" ]; then
  partial=$(app --network "container:$ollama_id" "$APP" python - <<'PY' 2>/dev/null | tr -dc 0-9 || true
import json
import urllib.request

try:
    models = json.load(urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=5)).get("models", [])
    print(sum(1 for m in models if (m.get("size_vram") or 0) < (m.get("size") or 0)))
except Exception:                                         # noqa: BLE001
    print(0)
PY
)
  if [ "${partial:-0}" -gt 0 ]; then
    warn "a model is only partly on the GPU: lower num_ctx for that role, or let the small one answer"
    problems=$((problems + 1))
  fi
fi
incomplete=$(grep -c '"memory_complete":false' data/metrics.jsonl 2>/dev/null || true)
if [ "${incomplete:-0}" -gt 0 ]; then
  warn "$incomplete of the recorded turns answered without complete memory (Qdrant was behind)"
fi
[ "$problems" -eq 0 ] && row "nothing looks wrong."
echo
echo "Raw data: data/metrics.jsonl (numbers only, no message text, safe to paste into an issue)"
