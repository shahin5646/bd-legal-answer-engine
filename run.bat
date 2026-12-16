@echo off
setlocal
cd /d "%~dp0"

echo [1/3] Starting Postgres and Redis...
if not defined LEGAL_ANSWER_RO_PASSWORD set "LEGAL_ANSWER_RO_PASSWORD=legal"
docker compose --env-file .env -f deploy/compose.yaml up -d postgres redis
if errorlevel 1 (
    echo Warning: Docker Compose returned an error. Ensure Docker Desktop is running if Postgres/Redis are not already up.
)

echo [2/3] Starting FastAPI backend on http://127.0.0.1:8000 ...
start "BD Legal Backend" cmd /k "cd /d ""%~dp0"" && set PYTHONPATH=src && uv run --no-sync uvicorn legal.api.app:app --port 8000"

echo [3/3] Starting Vite frontend on http://localhost:5173 ...
start "BD Legal Frontend" cmd /k "cd /d ""%~dp0"" && pnpm --dir frontend run dev --port 5173"

timeout /t 3 /nobreak >nul
start "" http://localhost:5173

echo Both servers launched. Close the two server windows to stop them.
endlocal
