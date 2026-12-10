#!/usr/bin/env bash
#
# One command between a fresh clone and a working prototype.
#
# Everything here is also written out step by step in the README. This script exists
# because a reviewer's first ten minutes should be spent on the agent, not on finding
# out which of four manual steps silently half-succeeded. It is safe to re-run: every
# step checks for its own result first, so a run that fails at step 4 can be fixed and
# started again from the top.
#
# What it does NOT do: install PostgreSQL, uv or Node. Those are prerequisites, and a
# script that installs system packages behind your back is not a courtesy.

set -euo pipefail

cd "$(dirname "$0")"
ROOT="$PWD"

BOLD=$'\e[1m'; GREEN=$'\e[32m'; RED=$'\e[31m'; YELLOW=$'\e[33m'; OFF=$'\e[0m'
step() { printf '\n%s==> %s%s\n' "$BOLD" "$1" "$OFF"; }
ok()   { printf '%s  ok%s  %s\n' "$GREEN" "$OFF" "$1"; }
warn() { printf '%s  !!%s  %s\n' "$YELLOW" "$OFF" "$1"; }
die()  { printf '\n%s  xx  %s%s\n\n' "$RED" "$1" "$OFF" >&2; exit 1; }

DB_PASSWORD=marico_local
DB_USER="${USER:-$(id -un)}"

# ---------------------------------------------------------------- prerequisites
step "Checking prerequisites"

command -v psql >/dev/null 2>&1 \
  || die "psql not found. Install PostgreSQL 14+ (Ubuntu: sudo apt install postgresql)."
ok "psql $(psql --version | awk '{print $3}')"

if command -v uv >/dev/null 2>&1; then
  UV=uv
elif [ -x "$HOME/.local/bin/uv" ]; then
  UV="$HOME/.local/bin/uv"
else
  die "uv not found. Install it: curl -LsSf https://astral.sh/uv/install.sh | sh"
fi
ok "uv $($UV --version | awk '{print $2}')"

command -v npm >/dev/null 2>&1 \
  || die "npm not found. Install Node 20 or newer (https://nodejs.org)."
ok "node $(node --version), npm $(npm --version)"

pg_isready -q 2>/dev/null \
  || die "PostgreSQL is not accepting connections. Try: sudo systemctl start postgresql"
ok "PostgreSQL is accepting connections"

# ------------------------------------------------------------------- database
#
# Three ways to reach a superuser, tried in order of how little they ask of you. The
# first covers a developer whose own account is a Postgres superuser; the second and
# third cover the ordinary Ubuntu install, where the postgres account owns the cluster.
step "Creating the role and databases"

psql_admin() {
  if psql -d postgres -Atc 'select 1' >/dev/null 2>&1; then
    psql -d postgres -Atc "$1"
  elif sudo -n -u postgres psql -d postgres -Atc 'select 1' >/dev/null 2>&1; then
    sudo -n -u postgres psql -d postgres -Atc "$1"
  elif sudo -u postgres psql -d postgres -Atc 'select 1' >/dev/null 2>&1; then
    sudo -u postgres psql -d postgres -Atc "$1"
  else
    return 1
  fi
}

if ! psql_admin 'select 1' >/dev/null 2>&1; then
  die "Cannot reach PostgreSQL as a superuser. Run these three yourself, then re-run me:

  sudo -u postgres psql -c \"CREATE ROLE \\\"$DB_USER\\\" LOGIN PASSWORD '$DB_PASSWORD' CREATEDB;\"
  sudo -u postgres psql -c 'CREATE DATABASE marico_sales OWNER \"$DB_USER\";'
  sudo -u postgres psql -c 'CREATE DATABASE marico_sales_test OWNER \"$DB_USER\";'"
fi

if [ "$(psql_admin "select count(*) from pg_roles where rolname = '$DB_USER'")" = "0" ]; then
  psql_admin "CREATE ROLE \"$DB_USER\" LOGIN PASSWORD '$DB_PASSWORD' CREATEDB" >/dev/null
  ok "created role $DB_USER"
else
  # The role predates this script, so its password is not ours to change -- someone
  # may be using it for something else. If the password is not the one below, .env
  # needs editing, and the connection check at the end is what will tell you.
  ok "role $DB_USER already exists (password left alone)"
fi

for db in marico_sales marico_sales_test; do
  if [ "$(psql_admin "select count(*) from pg_database where datname = '$db'")" = "0" ]; then
    psql_admin "CREATE DATABASE $db OWNER \"$DB_USER\"" >/dev/null
    ok "created database $db"
  else
    ok "database $db already exists"
  fi
done

# ------------------------------------------------------------------------ .env
step "Writing backend/.env"

if [ -f backend/.env ]; then
  ok "backend/.env already exists, keeping it (delete it to regenerate)"
else
  sed "s|YOUR_USER|$DB_USER|g" backend/.env.example > backend/.env
  ok "wrote backend/.env for role $DB_USER"
fi

# --------------------------------------------------------------- python deps
step "Installing Python dependencies"
( cd backend && "$UV" venv --python 3.12 >/dev/null 2>&1 || true
  # --frozen installs exactly what uv.lock pins, which is the resolution the 855
  # tests were run against rather than whatever resolves today. --all-extras brings
  # in pytest: the test suite is the main evidence this repository offers, and an
  # install that cannot run it is not a working prototype.
  "$UV" sync --frozen --all-extras )
ok "backend/.venv ready"

PY="$ROOT/backend/.venv/bin/python"

step "Checking the database connection"
"$PY" - <<'PYEOF' || die "Could not connect. Edit backend/.env (DATABASE_URL) and re-run."
import asyncio, sys
sys.path.insert(0, ".")
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import get_settings

async def main() -> None:
    engine = create_async_engine(get_settings().database_url)
    async with engine.connect() as connection:
        await connection.exec_driver_sql("select 1")
    await engine.dispose()

asyncio.run(main())
PYEOF
ok "connected"

# ------------------------------------------------------------ schema and data
step "Applying migrations"
( cd backend && .venv/bin/python -m alembic upgrade head 2>&1 | grep -E 'Running upgrade|INFO.*Will assume' | tail -3 || true )
ok "schema up to date"

step "Importing the workbook"
( cd backend && .venv/bin/python -m app.cli import-workbook ../Marico_Synthetic_Data.xlsx )

# -------------------------------------------------------------- front end deps
step "Installing front-end dependencies"
( cd frontend && npm install --no-audit --no-fund >/dev/null 2>&1 )
ok "frontend/node_modules ready"

# -------------------------------------------------------------------- verdict
step "Proving it works"
( cd backend && .venv/bin/python -m pytest tests/unit -q 2>&1 | tail -1 )

cat <<EOF

${BOLD}Ready.${OFF} Two terminals:

  ${BOLD}cd backend && .venv/bin/python -m uvicorn app.main:app${OFF}
  ${BOLD}cd frontend && npm run dev${OFF}

Then open ${BOLD}http://localhost:5173${OFF} and start a call with Sai Kirana Store (R043).
Or try ${BOLD}./run.sh${OFF}, which starts both and waits.

To watch a whole call without a browser:

  cd backend && .venv/bin/python -m app.cli smoke-call R043

To run everything, including the nineteen challenge scenarios (needs no API key):

  cd backend && .venv/bin/python -m pytest -q

EOF
