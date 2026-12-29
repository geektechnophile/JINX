#!/usr/bin/env bash
# One time only: moves an installation made under the old name (JARVIS) to this one (JINX).
#
#   scripts/migrate_to_jinx.sh --dry-run        show every step, change nothing
#   scripts/migrate_to_jinx.sh                  migrate; keeps memory, backups, models and the index
#   scripts/migrate_to_jinx.sh --link-volumes   clone the model volumes by hardlink (instant, no extra space)
#   scripts/migrate_to_jinx.sh --copy-volumes   force a real byte copy
#   scripts/migrate_to_jinx.sh --skip-volumes   leave the volumes to setup (it downloads the models again)
#
# The volumes are cloned by hardlink automatically when a real copy would not fit. Where even that
# is impossible (Docker Desktop gives every volume its own filesystem, so a hardlink says
# 'Invalid cross-device link'), .env is pointed at the old volume instead: OLLAMA_VOLUME and
# QDRANT_VOLUME in docker-compose.yml take that name, and nothing has to be copied at all.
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
# Three ways to give the volumes the new name, tried in this order:
#   copy   - a real copy, when there is room
#   link   - hardlinks, when both volumes are on one filesystem (instant, no extra space)
#   share  - last resort: .env keeps the old name, so the stack uses the volume it already has.
#            A volume on Docker Desktop is its own mount, so 'Invalid cross-device link' is common.
clone_volume() {
  local source=$1 target=$2 mode=$3
  if [ "$mode" = link ]; then
    docker run --rm --pull never --user 0 -v "$source:/from:ro" -v "$target:/to" "$image" \
      sh -c 'cp -al /from/. /to/'
  else
    docker run --rm --pull never --user 0 -v "$source:/from:ro" -v "$target:/to" "$image" \
      sh -c 'cp -a /from/. /to/'
  fi
}
count_files() {                        # how many files a volume holds (0 when it does not exist)
  local n
  n=$(docker run --rm --pull never -v "$1:/v:ro" --entrypoint find "$image" /v -type f 2>/dev/null |
      wc -l | tr -dc 0-9) || n=0
  echo "${n:-0}"
}
share_volume() {                       # keep the old volume, and say so in .env
  local source=$1 target=$2 key=$3
  echo "  $source -> kept as it is: $key=$source goes into .env"
  echo "    the volumes are on different filesystems, so no hardlink, and a copy does not fit."
  [ -n "$dry" ] && return 0
  docker volume rm "$target" >/dev/null 2>&1 || true          # the empty one just made
  if grep -q "^$key=" .env 2>/dev/null; then
    sed -i "s|^$key=.*|$key=$source|" .env
  else
    printf '\n# migrate_to_jinx.sh: the new volume could not be made, so the stack uses this one.\n# Read section 5 of docs/RUN-AND-UPDATE.md before deleting it.\n%s=%s\n' \
      "$key" "$source" >>.env
  fi
  echo "    .env: $key=$source"
  echo "    never 'docker compose down -v' while this is set: -v would delete them"
}
clear_share() {                        # the volumes are real copies now: back to the default names
  local key=$1
  grep -q "^$key=" .env 2>/dev/null || return 0
  if [ -n "$dry" ]; then echo "  .env: $key would be removed (the new volume is in place)"; return 0; fi
  sed -i "/^# migrate_to_jinx.sh: the new volume could not be made, so the stack uses this one\./d;/^# Read section 5 of docs\/RUN-AND-UPDATE\.md before deleting it\./d;/^$key=/d" .env
  sed -i '/^$/N;/^\n$/D' .env
  echo "  .env: $key removed, the new volume is used"
}
if [ -n "$volumes" ]; then
  for pair in ollama_models:OLLAMA_VOLUME:"the models" qdrant_index:QDRANT_VOLUME:"the search index"; do
    name=${pair%%:*}; rest=${pair#*:}; key=${rest%%:*}; what=${rest#*:}
    source=jarvis_$name; target=jinx_$name
    docker volume inspect "$source" >/dev/null 2>&1 || continue
    from_count=$(count_files "$source")
    if docker volume inspect "$target" >/dev/null 2>&1; then
      to_count=$(count_files "$target")
      if [ "$to_count" = "$from_count" ]; then
        echo "  $target already there with the same $to_count files: left alone"
        clear_share "$key"
        continue
      fi
      if [ "$to_count" = 0 ]; then
        echo "  $target is empty: left over from a run that stopped halfway, so it goes"
        [ -z "$dry" ] && docker volume rm "$target" >/dev/null 2>&1 || true
      else
        echo "  $target has $to_count of $from_count files: a copy stopped halfway. Nothing was deleted."
        echo "  remove that volume and run this script again:   docker volume rm $target"
        exit 1
      fi
    fi
    # Both numbers in MB, so they can be compared: df asks for MB, du reports MB.
    free=$(df -BM --output=avail . | tail -1 | tr -dc 0-9)
    need=$(docker run --rm --pull never -v "$source:/from:ro" --entrypoint du "$image" -sm /from 2>/dev/null |
           awk 'END {print $1}' | tr -dc 0-9)
    need=$(( ${need:-0} + 1024 ))                       # a little headroom, in MB
    mode=$clone
    if [ "$mode" = auto ]; then
      if [ "${free:-0}" -lt "$need" ]; then mode=link; else mode=copy; fi
    fi
    if [ "$mode" = copy ] && [ "${free:-0}" -lt "$need" ]; then
      echo "  $source -> $target ($what): a copy needs about ${need} MB and only ${free} MB is free"
      mode=link
    fi
    if [ "$mode" = link ]; then
      echo "  $source -> $target ($what): hardlinking, which needs no extra space"
    else
      echo "  $source -> $target ($what): copying, about ${need} MB"
    fi
    if [ -n "$dry" ]; then
      if [ "$mode" = link ]; then
        echo "    the new name would share the same blocks as $source"
      else
        echo "    a real copy of ${need} MB, then the old volume stays for you to delete"
      fi
      continue
    fi
    docker volume create "$target" >/dev/null
    if clone_volume "$source" "$target" "$mode"; then
      to_count=$(count_files "$target")
      if [ "$from_count" = "$to_count" ]; then
        echo "    checked: $to_count files in both"
        clear_share "$key"
        continue
      fi
      echo "    $target has $to_count of $from_count files: not trusted"
    else
      echo "    cp refused (Invalid cross-device link): the two volumes are separate mounts"
    fi
    share_volume "$source" "$target" "$key"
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
  docker image rm jarvis/app:2.0.0
  rm -rf data/certs.jarvis-backup
END
if grep -q "^OLLAMA_VOLUME=\|^QDRANT_VOLUME=" .env 2>/dev/null; then
  cat <<END

The volumes keep their old names for now, because .env says so (a volume on Docker Desktop is its
own filesystem, and a copy of the models does not fit on this disk). Two things follow:
  * do NOT run 'docker volume rm jarvis_ollama_models jarvis_qdrant_index' — they are in use;
  * when there is room, convert them and this note goes away by itself:
        scripts/migrate_to_jinx.sh --copy-volumes
END
else
  cat <<END
  docker volume rm jarvis_ollama_models jarvis_qdrant_index
END
fi
if [ -n "$(sed -n 's/^SECOND_BACKUP_DIR=//p' .env 2>/dev/null)" ]; then
  echo "If you set SECOND_BACKUP_DIR, delete the old jarvis-*.db files there by hand."
fi
