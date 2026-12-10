#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "[MACC] preparing backend..."
cd "$ROOT/backend"
need_install=0
if [ ! -d .venv ]; then
  python3 -m venv .venv
  need_install=1
fi
# shellcheck disable=SC1091
source .venv/bin/activate
if [ "$need_install" = "1" ]; then
  python -m pip install --upgrade pip
fi
pip install -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
fi

uvicorn app.main:app --host 0.0.0.0 --port 8000 &
BACKEND_PID=$!
trap 'kill $BACKEND_PID ${FRONTEND_PID:-} 2>/dev/null || true' EXIT

echo "[MACC] preparing UniApp/Vue frontend..."
cd "$ROOT/frontend-uniapp"
if [ ! -d node_modules ]; then
  npm ci
fi
npm run dev:h5 -- --host 0.0.0.0 --port 5173 &
FRONTEND_PID=$!

echo ""
echo "[MACC] Demo running:"
echo "  Frontend: http://localhost:5173/#/"
echo "  Backend API docs: http://localhost:8000/docs"
echo ""
echo "Optional real vector backends: cd backend && source .venv/bin/activate && pip install -r requirements-vector.txt"
echo "Press Ctrl+C to stop both services."

wait
