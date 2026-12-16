#!/usr/bin/env bash
# Update the UTM station on this machine: pull, rebuild and restart the console and the inference worker.
# Safe to run again at any time. Volumes (station database, worker models) are kept.
#
#   ./update.sh
#
# Run it without options. It checks the state and, only when a choice is really needed, shows a numbered menu.
# When it is not run from a terminal it uses safe defaults.
#
# Options kept for scripts (not needed by hand):
#   --cpu      worker without the GPU (CPU torch)
#   --console  console only
#   --worker   worker only
#   --force    update the worker even though a training run is in progress (this stops that run)
#   --rebuild  build the images again, ignoring the build cache
#
# TORCH_INDEX overrides the torch wheel index. The default is CUDA 12.8, which RTX 50 series GPUs (sm_120) need.

set -euo pipefail
export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1
cd "$(dirname "${BASH_SOURCE[0]}")"

do_console=1
do_worker=1
gpu=1
force=0
rebuild=0
cancel_training=0
flags=0
for arg in "$@"; do
  flags=1
  case "$arg" in
    --cpu) gpu=0 ;;
    --console) do_worker=0 ;;
    --worker) do_console=0 ;;
    --force) force=1 ;;
    --rebuild) rebuild=1 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg (see ./update.sh --help)" >&2; exit 2 ;;
  esac
done

WORKER_URL="${WORKER_URL:-http://localhost:8095}"

step() { printf '\n==> %s\n' "$*"; }

interactive=0
if [ "$flags" = 0 ] && [ -t 0 ]; then
  interactive=1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed or not on PATH." >&2
  exit 1
fi

# NVIDIA GPU on this machine?
have_gpu=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L 2>/dev/null | grep -q '^GPU '; then
  have_gpu=1
fi

# Training state on the worker: idle, queued, running, or stuck (running with no output for a while).
train_state="none"
train_idle=""
train_stall=""
status_json="$(curl -fsS --max-time 3 "$WORKER_URL/train/status" 2>/dev/null || true)"
if [ -n "$status_json" ]; then
  train_state="$(printf '%s' "$status_json" | sed -n 's/.*"status": *"\([a-z]*\)".*/\1/p' | head -n1)"
  train_idle="$(printf '%s' "$status_json" | sed -n 's/.*"idle_s": *\([0-9.]*\).*/\1/p' | head -n1)"
  train_stall="$(printf '%s' "$status_json" | sed -n 's/.*"stall_after_s": *\([0-9.]*\).*/\1/p' | head -n1)"
fi
training=0
stuck=0
if [ "$train_state" = "running" ] || [ "$train_state" = "queued" ]; then
  training=1
  if [ "$train_state" = "running" ] && [ -n "$train_idle" ] && [ -n "$train_stall" ] \
     && awk -v i="$train_idle" -v s="$train_stall" 'BEGIN { exit !(s > 0 && i >= s / 2) }'; then
    stuck=1
  fi
fi

# Ask a numbered menu. Options are passed as "label|description". Prints the chosen number.
ask_menu() {
  local title="$1"; shift
  local i=1 opt label desc answer
  printf '\n%s\n' "$title" >&2
  for opt in "$@"; do
    label="${opt%%|*}"
    desc="${opt#*|}"
    printf '  %d) %s\n     %s\n' "$i" "$label" "$desc" >&2
    i=$((i + 1))
  done
  while true; do
    printf 'Choice [1]: ' >&2
    if ! IFS= read -r answer; then
      answer=""
    fi
    [ -n "$answer" ] || answer=1
    if [[ "$answer" =~ ^[0-9]+$ ]] && [ "$answer" -ge 1 ] && [ "$answer" -lt "$i" ]; then
      printf '%s\n' "$answer"
      return 0
    fi
    printf 'Please type a number from 1 to %d.\n' "$((i - 1))" >&2
  done
}

if [ "$flags" = 0 ]; then
  need_menu=0
  reasons=()
  if [ "$training" = 1 ]; then
    need_menu=1
    if [ "$stuck" = 1 ]; then
      reasons+=("A training run is in progress on the worker but has printed nothing for ${train_idle%.*} s, so it may be stuck. Updating the worker would stop it.")
    else
      reasons+=("A training run is in progress on the worker. Updating the worker would stop it.")
    fi
  fi
  if [ "$have_gpu" = 0 ]; then
    need_menu=1
    reasons+=("No NVIDIA GPU was detected on this machine.")
  fi

  if [ "$interactive" = 1 ] && [ "$need_menu" = 1 ]; then
    for line in "${reasons[@]}"; do
      printf '%s\n' "$line"
    done
    if [ "$training" = 1 ] && [ "$have_gpu" = 1 ]; then
      choice="$(ask_menu "What should the update do?" \
        "Cancel the training run and update everything|Stops the run, then updates the console and the worker (recommended; also if the run is stuck)" \
        "Update the console only|Fast, for UI changes. The training run keeps going, the worker is left alone" \
        "Cancel the training run and update the worker only|Stops the run and updates the worker. The console is left alone" \
        "Cancel the training run and rebuild everything from scratch|Stops the run and rebuilds both images without the build cache (slow)" \
        "Wait and exit|Changes nothing. Run ./update.sh again when training has finished")"
      case "$choice" in
        1) cancel_training=1 ;;
        2) do_worker=0 ;;
        3) cancel_training=1; do_console=0 ;;
        4) cancel_training=1; rebuild=1 ;;
        5) echo "Nothing was changed."; exit 0 ;;
      esac
    elif [ "$training" = 1 ]; then
      choice="$(ask_menu "What should the update do?" \
        "Cancel the training run and update everything, worker on the CPU|Stops the run, then updates the console and a CPU-only worker (no NVIDIA GPU found)" \
        "Update the console only|Fast. The training run keeps going, the worker is left alone" \
        "Wait and exit|Changes nothing. Run ./update.sh again when training has finished")"
      case "$choice" in
        1) cancel_training=1; gpu=0 ;;
        2) do_worker=0 ;;
        3) echo "Nothing was changed."; exit 0 ;;
      esac
    else
      choice="$(ask_menu "No NVIDIA GPU was detected. What should the update do?" \
        "Update everything, worker on the CPU|Console and a CPU-only worker (recommended without a GPU)" \
        "Update the console only|Fast, for UI changes. The worker is left alone" \
        "Update the worker only, on the CPU|Leaves the console as it is" \
        "Update everything with the GPU worker|Only if this machine has an NVIDIA GPU that was not detected" \
        "Rebuild everything from scratch, worker on the CPU|Ignores the build cache (slow)" \
        "Exit|Changes nothing")"
      case "$choice" in
        1) gpu=0 ;;
        2) do_worker=0 ;;
        3) gpu=0; do_console=0 ;;
        4) gpu=1 ;;
        5) gpu=0; rebuild=1 ;;
        6) echo "Nothing was changed."; exit 0 ;;
      esac
    fi
  elif [ "$interactive" = 0 ]; then
    if [ "$training" = 1 ] && [ "$do_worker" = 1 ]; then
      echo "A training run is in progress on the worker. Updating the worker now would stop it." >&2
      echo "Wait for it to finish, or run ./update.sh from a terminal to choose." >&2
      exit 1
    fi
    if [ "$have_gpu" = 0 ] && [ "$gpu" = 1 ]; then
      gpu=0
      echo "No NVIDIA GPU detected. Building the worker for the CPU."
    fi
  fi
else
  if [ "$do_worker" = 1 ] && [ "$force" = 0 ] && [ "$training" = 1 ]; then
    echo "A training run is in progress on the worker. Updating the worker now would stop it." >&2
    echo "Wait for it to finish, or run ./update.sh --force to go ahead anyway." >&2
    exit 1
  fi
fi

if [ "$cancel_training" = 1 ]; then
  step "Cancelling the training run"
  curl -fsS --max-time 20 -X POST -H 'Content-Type: application/json' -d '{}' "$WORKER_URL/train/cancel" >/dev/null \
    || echo "The worker did not confirm the cancel. Continuing." >&2
fi

if [ "$gpu" = 1 ]; then
  TORCH_INDEX="${TORCH_INDEX-https://download.pytorch.org/whl/cu128}"
else
  TORCH_INDEX="${TORCH_INDEX-https://download.pytorch.org/whl/cpu}"
fi
export TORCH_INDEX

step "Pulling the latest code"
git pull --ff-only

build_opts=()
if [ "$rebuild" = 1 ]; then
  build_opts+=(--no-cache)
fi

if [ "$do_console" = 1 ]; then
  step "Rebuilding and restarting the console"
  if [ "$rebuild" = 1 ]; then
    docker compose build --no-cache
    docker compose up -d
  else
    docker compose up -d --build
  fi
fi

if [ "$do_worker" = 1 ]; then
  step "Rebuilding the worker (torch from $TORCH_INDEX)"
  cd inference-worker
  files=(-f docker-compose.worker.yml)
  if [ "$gpu" = 1 ]; then
    files+=(-f docker-compose.gpu.yml)
  fi
  # Skip the build when the image exists, was built with this TORCH_INDEX, and nothing under inference-worker/
  # changed since the commit that image was built from. A full rebuild forces it.
  image="$(docker compose "${files[@]}" images -q inference-worker 2>/dev/null | head -n1 || true)"
  [ -n "$image" ] || image="$(docker compose "${files[@]}" config --images 2>/dev/null | head -n1 || true)"
  built_from="$(git rev-parse --verify -q refs/utm/worker-built || true)"
  built_index=""
  if [ -n "$image" ]; then
    built_index="$(docker image inspect --format '{{index .Config.Labels "torch.index"}}' "$image" 2>/dev/null || true)"
  fi
  if [ "$rebuild" = 0 ] && [ -n "$image" ] && [ -n "$built_from" ] && [ "$built_index" = "$TORCH_INDEX" ] \
     && git cat-file -e "${built_from}^{commit}" 2>/dev/null \
     && git diff --quiet "$built_from" HEAD -- . \
     && [ -z "$(git status --porcelain -- .)" ]; then
    echo "Nothing under inference-worker/ changed since the last build, and the image uses this torch index. Skipping the build."
  else
    docker compose "${files[@]}" build "${build_opts[@]}" --build-arg "TORCH_INDEX=$TORCH_INDEX"
    mkdir -p "$(git rev-parse --git-dir)/refs/utm"
    git rev-parse HEAD > "$(git rev-parse --git-dir)/refs/utm/worker-built-pending"
  fi
  step "Restarting the worker"
  docker compose "${files[@]}" up -d
  pending="$(git rev-parse --git-dir)/refs/utm/worker-built-pending"
  if [ -f "$pending" ]; then
    git update-ref refs/utm/worker-built "$(cat "$pending")"
    rm -f "$pending"
  fi
  cd ..

  step "Waiting for the worker"
  health=""
  for _ in $(seq 1 60); do
    health="$(curl -fsS --max-time 3 "$WORKER_URL/health" 2>/dev/null || true)"
    [ -n "$health" ] && break
    sleep 2
  done
  if [ -z "$health" ]; then
    echo "The worker did not answer on $WORKER_URL/health within two minutes." >&2
    echo "See: docker compose -f inference-worker/docker-compose.worker.yml logs --tail 50" >&2
    exit 1
  fi
  echo "$health"
  if [ "$gpu" = 1 ] && ! printf '%s' "$health" | grep -q '"cuda_available": *true'; then
    echo
    echo "WARNING: the worker is running, but torch inside it cannot see the GPU." >&2
    echo "Check that the NVIDIA driver (570 or newer for RTX 50 series) and the NVIDIA container toolkit are installed." >&2
  fi
  if printf '%s' "$health" | grep -q '"arch_supported": *false'; then
    echo "WARNING: this torch build has no kernels for the GPU. Rebuild with a newer CUDA index (TORCH_INDEX)." >&2
  fi
fi

printf '\nDone. '
[ "$do_console" = 1 ] && printf 'Console: http://localhost:8080  '
[ "$do_worker" = 1 ] && printf 'Worker: %s' "$WORKER_URL"
printf '\n'
