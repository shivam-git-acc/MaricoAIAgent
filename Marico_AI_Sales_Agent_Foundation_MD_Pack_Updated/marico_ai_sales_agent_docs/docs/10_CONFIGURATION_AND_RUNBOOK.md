# 10 — Configuration and Local Runbook

## 1. Environment variables

Backend `.env.example`:

```dotenv
APP_ENV=local
DATABASE_URL=postgresql+psycopg://postgres:change_me@localhost:5432/marico_sales
LLM_PROVIDER=mock
MCP_TRANSPORT=stdio
MCP_SERVER_COMMAND=python -m app.infrastructure.mcp.server
LLM_API_KEY=
LLM_MODEL=
CORS_ORIGINS=http://localhost:5173
LOG_LEVEL=INFO
```

- `LLM_PROVIDER=mock` must work without any API key.
- `MCP_TRANSPORT=stdio` and `MCP_SERVER_COMMAND` configure the local MCP server process for development.
- Create the PostgreSQL database `marico_sales`, install the psycopg driver, and run Alembic migrations before importing data. Keep credentials in the backend `.env`.
- When an API key is supplied, configure it only in the backend environment.
- Do not commit `.env`.
- Do not send API keys to the React application or include them in browser requests.
- Do not assume a ChatGPT subscription includes API usage. API access, free credits and billing depend on the provider/account terms at the time the key is created. Verify the provider's current pricing/limits separately before relying on it.

## 2. Local setup (target)

Backend:
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Frontend:
```bash
cd frontend
npm install
npm run dev
```

Expected local URLs:
- API: `http://localhost:8000`
- API docs: `http://localhost:8000/docs`
- Frontend: `http://localhost:5173`

## 3. Startup responsibilities

On backend startup:
- load configuration;
- initialize database;
- run migrations/schema setup;
- optionally run an explicit workbook import command (prefer explicit CLI over silently importing on every startup);
- wire repositories, services, agent adapter and API routes.

## 4. Health endpoint

Implement `GET /health` returning:
```json
{ "status": "ok", "database": "ok", "agent_provider": "mock" }
```

Do not include secrets or sensitive environment values in health output.

## 5. API key handling

- Store the key in local `.env` for development or a secrets manager in production.
- Read it only in the backend provider adapter.
- Redact authorization headers and key-like values from logs.
- Rotate/revoke a key if it is exposed.
- Never paste the key into this Markdown pack, source code, GitHub or frontend `.env` variables prefixed with `VITE_`.

## 6. Developer workflow

1. Implement domain models and rules first.
2. Write unit tests.
3. Implement repositories and importer.
4. Implement application services.
5. Expose API endpoints.
6. Build the UI against API contracts.
7. Add the LLM adapter after deterministic flows work.
8. Run scenario tests after every significant change.
