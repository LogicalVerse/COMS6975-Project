#!/bin/bash
# One-command setup for a fresh clone. Safe to run again. Spends no API credits.
#   ./setup.sh                    uses python3.11
#   PYTHON=python3.12 ./setup.sh  uses another Python 3.10+
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3.11}

command -v "$PY" >/dev/null || { echo "Python not found: $PY. Install Python 3.10+ or set PYTHON=..."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running. Start Docker Desktop, then run this again."; exit 1; }

echo "1/5 Python environment"
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r MetaAgent/requirements.txt
.venv/bin/pip install -q -e MetaAgent
# recover's own dependencies (pyproject.toml), installed without installing recover itself (see the note below)
.venv/bin/pip install -q numpy pandas scipy scikit-learn "sqlalchemy>=2" "psycopg[binary]" mcp matplotlib requests pytest \
    hypothesis
# recover is not installed into .venv: agents' code runs with this interpreter, and an installed recover would let it
# import the hidden checker (third-pass audit, "evaluator separated"). Commands run from the repo root find it anyway.
.venv/bin/pip uninstall -q -y recover >/dev/null 2>&1 || true

echo "2/5 Settings"
[ -f .env ] || { cp .env.example .env; echo "    Created .env. Add your OPENAI_API_KEY before any real run."; }

echo "3/5 PostgreSQL"
docker compose up -d
until docker exec recover-pg pg_isready -U recover >/dev/null 2>&1; do sleep 1; done
for db in recover2 recover_live; do
  docker exec recover-pg psql -U recover -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 \
    || docker exec recover-pg createdb -U recover "$db"
done

echo "4/5 TravelPlanner data"
.venv/bin/python -c "from recover.data import travelplanner as tp; tp.download(); tp.download_database()"

echo "5/5 Offline tests"
.venv/bin/python -m pytest -q | tail -1

echo "Done. Next: add OPENAI_API_KEY to .env, then see GETTING_STARTED.md"
