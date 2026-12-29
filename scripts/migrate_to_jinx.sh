#!/usr/bin/env bash
# One time only: moves an installation made under the old name (JARVIS) to this one (JINX).
#
#   scripts/migrate_to_jinx.sh --dry-run        show every step, change nothing
#   scripts/migrate_to_jinx.sh                  migrate; keeps memory, backups, models and the index
#   scripts/migrate_to_jinx.sh --link-volumes   clone the model volumes by hardlink (instant, no extra space)
#   scripts/migrate_to_jinx.sh --copy-volumes   force a real byte copy
#   scripts/migrate_to_jinx.sh --skip-volumes   leave the volumes to setup (it downloads the models again)
#
# The volumes are cloned by hardlink automatically when a real copy would not fit: they live on the
# same filesystem, so the new name shares the blocks instead of duplicating 20+ GB.
#
# What it moves: data/jarvis.db (+ -wal, -shm) -> data/jinx.db, data/backups/jarvis-*.db -> jinx-*.db,
# JARVIS_USER in .env -> JINX_USER, the phone certificate (the new name is in its subject, so setup
# makes a fresh one), the two Docker volumes jarvis_* -> jinx_*, and the old containers/network,
# which belong to the old project name. Nothing is deleted: the old volumes stay until you remove
# them yourself, after you have seen the new stack work.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
. scripts/lib.sh

dry=; volumes=1; clone=auto
for argument in "$@"; do
  case $argument in
    --dry-run) dry=1 ;;
    --skip-volumes) volumes= ;;
    --link-volumes) clone=link ;;
    --copy-volumes) clone=copy ;;
    -h | --help) sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
    *) die "Unknown option: $argument (try --help)" ;;
  esac
done

run() {                                # prints, and only runs when this is not a dry run
  echo "  $*"
  [ -n "$dry" ] || "$@"
}

[ -f config/jinx.yaml ] || die "This is not the renamed tree: config/jinx.yaml is missing. Take the rename commit first."
[ -f docker-compose.yml ] || die "Run this from the project folder."

old_db=$(ls data/jarvis.db 2>/dev/null || true)
old_volumes=$(docker volume ls -q -f name=^jarvis_ollama_models$ -f name=^jarvis_qdrant_index$ 2>/dev/null || true)
old_containers=$(docker ps -aq -f name=^jarvis- 2>/dev/null || true)
if [ -z "$old_db" ] && [ -z "$old_volumes" ] && [ -z "$old_containers" ]; then
  echo "Nothing to migrate: this laptop already runs under the new name."
  exit 0
fi

echo "Migrating JARVIS -> JINX in $PWD"
[ -n "$dry" ] && echo "(dry run: nothing is changed)"
[ -n "$old_db" ] && echo "  memory:   data/jarvis.db"
[ -n "$old_volumes" ] && echo "  volumes:  $(tr '\n' ' ' <<<"$old_volumes")"
[ -n "$old_containers" ] && echo "  containers: $(docker ps -a --format '{{.Names}}' -f name=^jarvis- 2>/dev/null | tr '\n' ' ')"

# ---- 1. stop the old stack (its containers and network carry the old project name) ----
echo; echo "1. Stopping the old stack"
run docker compose -p jarvis down

# ---- 2. the memory and its write-ahead files ----
echo; echo "2. Renaming the encrypted memory"
for suffix in "" "-wal" "-shm"; do
  if [ -e "data/jarvis.db$suffix" ]; then
    [ -e "data/jinx.db$suffix" ] && die "data/jinx.db$suffix already exists. Two memories cannot share a name; move one aside first."
    run mv "data/jarvis.db$suffix" "data/jinx.db$suffix"
  fi
done

# ---- 3. the backups: their names carry the prefix the code looks for ----
echo; echo "3. Renaming the backups"
for f in data/backups/jarvis-????-??-??.db; do
  [ -e "$f" ] || continue
  run mv "$f" "${f/\/jarvis-/\/jinx-}"
done
second=$(sed -n 's/^SECOND_BACKUP_DIR=//p' .env 2>/dev/null || true)
[ -n "$second" ] && [ -d "$second" ] &&
  echo "  note: the second copy in $second keeps its old names. It is only written to, never read, so"
[ -n "$second" ] && [ -d "$second" ] &&
  echo "        the next backup adds a jinx-*.db beside them. Delete the old jarvis-*.db there when you like."

# ---- 4. .env ----
echo; echo "4. Updating .env"
if [ -f .env ] && grep -q '^JARVIS_USER=' .env; then
  if [ -n "$dry" ]; then
    echo "  JARVIS_USER=$(sed -n 's/^JARVIS_USER=//p' .env) -> JINX_USER"
  else
    sed -i 's/^JARVIS_USER=/JINX_USER=/' .env
    echo "  JARVIS_USER -> JINX_USER"
  fi
else
  echo "  nothing to change (no JARVIS_USER in .env)"
fi

# ---- 5. the phone certificate carries the old name in its subject ----
echo; echo "5. Phone certificate"
if [ -f data/certs/lan.crt ] && ! openssl x509 -in data/certs/lan.crt -noout -text 2>/dev/null | grep -q "jinx.local"; then
  echo "  the old certificate names jarvis.local; setup makes a fresh one (phones must re-trust the fingerprint)"
  run mv data/certs "data/certs.jarvis-backup"
elif [ -d data/certs.jarvis-backup ] && [ ! -d data/certs ]; then
  echo "  already set aside by an earlier run; setup makes the new one"
else
  echo "  already correct"
fi

# ---- 6. the two volumes: Docker cannot rename one, so it is copied ----
if [ -n "$volumes" ]; then
  echo; echo "6. Cloning the model volumes (nothing is re-downloaded)"
  image=$APP
  docker image inspect "$image" >/dev/null 2>&1 || image="jarvis/app:2.0.0"
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "  no image to copy with yet: setup builds one, then this step is skipped and the models are fetched again."
    echo "  to avoid that: run 'docker build --target app -t jinx/app:2.0.0 services' first, then this script again."
    volumes=
  fi
fi
# Both volumes live on the same filesystem, so a hardlink clone makes the new name for free:
# same blocks, two directory entries. Use it when a real copy cannot fit, or when asked.
clone_volume() {
  local source=$1 target=$2 mode=$3
  run docker volume create "$target"
  if [ "$mode" = link ]; then
    docker run --rm --pull never --user 0 -v "$source:/from:ro" -v "$target:/to" "$image" \
      sh -c 'cp -al /from/. /to/'
  else
    docker run --rm --pull never --user 0 -v "$source:/from:ro" -v "$target:/to" "$image" \
      sh -c 'cp -a /from/. /to/'
  fi
}
if [ -n "$volumes" ]; then
  for pair in ollama_models:"the models" qdrant_index:"the search index"; do
    source=jarvis_${pair%%:*}; target=jinx_${pair%%:*}; what=${pair#*:}
    docker volume inspect "$source" >/dev/null 2>&1 || continue
    if docker volume inspect "$target" >/dev/null 2>&1; then
      echo "  $target already exists: left alone"
      continue
    fi
    # Both numbers in MB, so they can be compared: df asks for MB, du reports MB.
    free=$(df -BM --output=avail . | tail -1 | tr -dc 0-9)
    # One number, digits only: a stray line from docker must never become an arithmetic error.
    need=$(docker run --rm --pull never -v "$source:/from:ro" --entrypoint du "$image" -sm /from 2>/dev/null |
           awk 'END {print $1}' | tr -dc 0-9)
    need=$(( ${need:-0} + 1024 ))                       # a little headroom, in MB
    mode=$clone
    if [ "$mode" = auto ]; then
      if [ "${free:-0}" -lt "$need" ]; then mode=link; else mode=copy; fi
    fi
    if [ "$mode" = link ]; then
      echo "  $source -> $target ($what): hardlinked"
      if [ "$clone" = auto ]; then
        echo "    a real copy needs about ${need} MB and only ${free} MB is free, so the new name"
        echo "    shares the same blocks: same data, no extra space, and it is instant"
      else
        echo "    asked for hardlinks: the new name shares the same blocks, no extra space"
      fi
    else
      [ "${free:-0}" -ge "$need" ] ||
        die "Only $free MB free, copying $source needs about $need MB. Run with --link-volumes (hardlinks, no extra space)."
      echo "  $source -> $target ($what, about ${need} MB of real copy)"
    fi
    clone_volume "$source" "$target" "$mode"
    if [ -z "$dry" ]; then
      from_count=$(docker run --rm --pull never -v "$source:/from:ro" --entrypoint find "$image" /from -type f 2>/dev/null | wc -l)
      to_count=$(docker run --rm --pull never -v "$target:/to:ro" --entrypoint find "$image" /to -type f 2>/dev/null | wc -l)
      [ "$from_count" = "$to_count" ] ||
        die "$target has $to_count files but $source has $from_count. Remove the new volume (docker volume rm $target) and try again."
      echo "    checked: $to_count files in both"
    fi
  done
fi

# ---- 7. the rest: image, folders, folders' owner, certificate ----
echo; echo "7. Building the new image and preparing the folders"
[ -n "$dry" ] || ./scripts/setup_idempotent.sh

# ---- 8. up, and prove it ----
echo; echo "8. Starting the new stack"
run docker compose up -d
[ -n "$dry" ] || sleep 5
[ -n "$dry" ] || docker compose ps

cat <<END

Done. What to check, in this order:
  1. scripts/jinx            the memory opens (the same recovery code and key as before)
  2. docker compose ps       every service Up; healthy ones (healthy)
  3. scripts/verify_airgap.sh    every JINX line SEALED
  4. cd clients/desktop-ui && npm run dev     http://localhost:5173, and she still remembers

Only after that, remove what is left of the old name:
  docker volume rm jarvis_ollama_models jarvis_qdrant_index
  docker image rm jarvis/app:2.0.0
  rm -rf data/certs.jarvis-backup
If you set SECOND_BACKUP_DIR, delete the old jarvis-*.db files there by hand.
END
