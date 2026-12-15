#!/usr/bin/env bash
# Update the UTM station on this machine: pull, rebuild and restart the console and the inference worker.
# Safe to run again at any time. Volumes (station database, worker models) are kept.
#
#   ./update.sh            console and worker, with the GPU
#   ./update.sh --cpu      worker without the GPU (CPU torch)
#   ./update.sh --console  console only
#   ./update.sh --worker   worker only
#   ./update.sh --force    rebuild the worker even though a training run is in progress (this stops that run)
#
# TORCH_INDEX overrides the torch wheel index. The default is CUDA 12.8, which RTX 50 series GPUs (sm_120) need.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

do_console=1
do_worker=1
gpu=1
force=0
for arg in "$@"; do
  case "$arg" in
    --cpu) gpu=0 ;;
    --console) do_worker=0 ;;
    --worker) do_console=0 ;;
    --force) force=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg (see ./update.sh --help)" >&2; exit 2 ;;
  esac
done

if [ "$gpu" = 1 ]; then
  TORCH_INDEX="${TORCH_INDEX-https://download.pytorch.org/whl/cu128}"
else
  TORCH_INDEX="${TORCH_INDEX-https://download.pytorch.org/whl/cpu}"
fi
export TORCH_INDEX
WORKER_URL="${WORKER_URL:-http://localhost:8095}"

step() { printf '\n==> %s\n' "$*"; }

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed or not on PATH." >&2
  exit 1
fi

if [ "$do_worker" = 1 ] && [ "$force" = 0 ]; then
  state="$(curl -fsS --max-time 3 "$WORKER_URL/train/status" 2>/dev/null | sed -n 's/.*"status": *"\([a-z]*\)".*/\1/p' | head -n1 || true)"
  if [ "$state" = "running" ] || [ "$state" = "queued" ]; then
    echo "A training run is in progress on the worker. Updating the worker now would stop it." >&2
    echo "Wait for it to finish, or run ./update.sh --force to go ahead anyway." >&2
    exit 1
  fi
fi

step "Pulling the latest code"
git pull --ff-only

if [ "$do_console" = 1 ]; then
  step "Rebuilding and restarting the console"
  docker compose up -d --build
fi

if [ "$do_worker" = 1 ]; then
  step "Rebuilding the worker (torch from $TORCH_INDEX)"
  cd inference-worker
  files=(-f docker-compose.worker.yml)
  if [ "$gpu" = 1 ]; then
    files+=(-f docker-compose.gpu.yml)
  fi
  docker compose "${files[@]}" build --build-arg "TORCH_INDEX=$TORCH_INDEX"
  step "Restarting the worker"
  docker compose "${files[@]}" up -d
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
