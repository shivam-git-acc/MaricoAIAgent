#!/usr/bin/env bash
#
# Start both halves and wait, so the prototype is one command rather than two
# terminals. Ctrl-C stops both.
#
# Run ./setup.sh first; this script assumes the database, the virtualenv and
# node_modules already exist, and says so plainly rather than trying to fix it.

set -euo pipefail
cd "$(dirname "$0")"

BOLD=$'\e[1m'; RED=$'\e[31m'; OFF=$'\e[0m'
die() { printf '\n%s%s%s\n\n' "$RED" "$1" "$OFF" >&2; exit 1; }

[ -x backend/.venv/bin/python ] || die "No backend/.venv. Run ./setup.sh first."
[ -d frontend/node_modules ]    || die "No frontend/node_modules. Run ./setup.sh first."
[ -f backend/.env ]             || die "No backend/.env. Run ./setup.sh first."

# Checked here rather than left to fail inside a child, where the message arrives as
# "exec: npm: not found" above a generic complaint that something exited. Worth the
# two lines: with nvm, npm is on the PATH of an interactive shell and absent from a
# non-interactive one, so this is the failure most likely to be hit.
command -v npm >/dev/null 2>&1 \
  || die "npm is not on PATH. With nvm, run: source ~/.nvm/nvm.sh && nvm use --lts"

# Each half runs in its own process group, and the trap signals the *group* rather
# than the process. That distinction is the whole of this block: `npm run dev` is a
# launcher that spawns vite as a child, so killing the pid we started leaves vite
# holding port 5173, and the next run fails with an error about the address rather
# than about anything that matters. Tested by killing this script and checking that
# both ports are free afterwards.
groups=()
start() {
  setsid "$@" &
  groups+=($!)        # setsid makes the child a group leader, so pgid == pid
}

cleanup() {
  trap - INT TERM EXIT
  for group in "${groups[@]:-}"; do
    [ -n "$group" ] && kill -TERM -- "-$group" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

printf '%sStarting the API on :8000%s\n' "$BOLD" "$OFF"
start bash -c 'cd backend && exec .venv/bin/python -m uvicorn app.main:app --port 8000'

printf '%sStarting the console on :5173%s\n' "$BOLD" "$OFF"
start bash -c 'cd frontend && exec npm run dev'

printf '\n%sOpen http://localhost:5173 -- Ctrl-C stops both.%s\n\n' "$BOLD" "$OFF"
wait -n
die "One of the two processes exited. Scroll up for its error."
