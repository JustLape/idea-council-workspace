#!/bin/bash
# Idea Council - start backend (127.0.0.1:8001) and frontend (127.0.0.1:5173) on macOS/Linux.
# On Windows use start.bat or start.ps1. Ctrl+C stops both.

cd "$(dirname "$0")" || exit 1
[ -d frontend/node_modules ] || (cd frontend && npm install)
[ -f .env ] || echo "Note: no .env file. Real runs need OPENROUTER_API_KEY=... in .env (demo mode works without it)."

echo "Starting backend on http://127.0.0.1:8001 ..."
uv run python -m backend.main &
BACKEND_PID=$!
sleep 2

echo "Starting frontend on http://127.0.0.1:5173 ..."
(cd frontend && npm run dev) &
FRONTEND_PID=$!

echo ""
echo "Idea Council is running: http://127.0.0.1:5173   (Ctrl+C stops both)"
trap 'kill $BACKEND_PID $FRONTEND_PID 2>/dev/null; exit' SIGINT SIGTERM
wait
