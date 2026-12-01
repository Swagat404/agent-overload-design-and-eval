#!/usr/bin/env bash
# Run OpenPoke on iMessage: the OpenPoke server and the Photon bridge, together.
# Either one is restarted if it exits; Ctrl-C stops both.
#
#   OPENROUTER_API_KEY=... ./start.sh        (or put OPENROUTER_API_KEY in ../.env)
#
# The server listens on localhost only: its API has no login, and it can act on your email.
set -u
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"

if [ -z "${OPENROUTER_API_KEY:-}" ] && ! grep -qs '^OPENROUTER_API_KEY=.' "$ROOT/.env"; then
  echo "Set OPENROUTER_API_KEY, or put it in $ROOT/.env" >&2
  exit 1
fi
for f in .env bridge.env; do
  [ -f "$f" ] || { echo "Missing imessage/$f (see README.md)" >&2; exit 1; }
done
export OPENPOKE_HOST="${OPENPOKE_HOST:-127.0.0.1}"
export OPENPOKE_PORT="${OPENPOKE_PORT:-8001}"
export OPENPOKE_MODEL="${OPENPOKE_MODEL:-anthropic/claude-haiku-5.5}"

keep() {  # keep NAME CMD...: run CMD, restart it 3s after it exits
  local name=$1; shift
  while true; do
    "$@"
    echo "[$name] exited with $?; restarting in 3s" >&2
    sleep 3
  done
}

trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT
keep server bash -c "cd '$ROOT' && exec .venv/bin/python -m server.server" &
for _ in $(seq 1 30); do  # the bridge starts once the server answers
  curl -fs "http://127.0.0.1:$OPENPOKE_PORT/api/v1/chat/history" >/dev/null && break
  sleep 1
done
keep bridge npm run --silent start &
wait
