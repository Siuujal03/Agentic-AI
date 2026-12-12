# Agentic AI for Multi-Project Workforce Orchestration

Neuro-symbolic multi-project workforce orchestration system combining LLM-based PRD parsing, vector skill matching (`sentence-transformers/all-MiniLM-L6-v2`), deterministic MILP scheduling (Google OR-Tools CBC), LangGraph human-approval workflows, event-driven dynamic replanning, and research evaluation benchmarks.

---

## 1. Prerequisites

- **Python** `>= 3.11` and **[uv](https://docs.astral.sh/uv/)** (for backend dependencies and Alembic/Uvicorn)
- **Node.js** `>= 18` and **npm** (for the React/Vite frontend in `frontend/`)
- **PostgreSQL 16 with `pgvector`** — either via **Docker** (`docker-compose.yml` uses `pgvector/pgvector:pg16`) or a local/external PostgreSQL instance with the `vector` extension enabled
- **One LLM Provider** (configured at startup; the backend initializes **only one** provider):
  - **Google Gemini API** (cloud API key required), **or**
  - **Ollama** (free local model server, no API key required)
- *(Optional)* **Chrome/Chromium** if exporting experiment `format=zip` PNG charts via Kaleido (`GET /api/experiments/{id}/export?format=zip`).

---

## 2. Environment Variables (`.env`) Configuration

Create the root `.env` file from `.env.example` before starting the backend:

```powershell
Copy-Item .env.example .env
```

*(On Linux/macOS: `cp .env.example .env`)*

### A. Backend `.env` Variables (Root `.env`)

All backend settings are defined in `backend/app/core/config.py` and loaded from `.env` or environment variables:

| Variable | Required? | Default (`.env.example`) | What You Should Change |
|---|---|---|---|
| `DATABASE_URL` | **Yes** | `postgresql+psycopg://workforce:workforce@localhost:5432/workforce` | Change if using an external/managed PostgreSQL database, custom username/password, host, port, or database name. Format: `postgresql+psycopg://<user>:<password>@<host>:<port>/<dbname>`. **Must be PostgreSQL with `pgvector` installed** (SQLite is for tests only). |
| `LLM_PROVIDER` | **Yes** | `gemini` | Set to `gemini` or `ollama`. Only this selected provider is initialized at startup. |
| `GEMINI_API_KEY` | **If `LLM_PROVIDER=gemini`** | *(empty)* | Set to your Google Gemini API key from Google AI Studio. Leave empty if using `ollama`. **Never commit `.env` or share this key.** |
| `GEMINI_MODEL` | **If `LLM_PROVIDER=gemini`** | *(empty)* | Set to a valid Gemini model name (e.g., `gemini-2.5-flash`). Leave empty if using `ollama`. |
| `OLLAMA_BASE_URL` | **If `LLM_PROVIDER=ollama`** | `http://localhost:11434` | Keep `http://localhost:11434` when running the backend locally. If running the API inside Docker and Ollama on your host machine, set `http://host.docker.internal:11434`. If using a remote Ollama host, set its `http(s)://...` URL. |
| `OLLAMA_MODEL` | **If `LLM_PROVIDER=ollama`** | *(empty)* | Set to a model pulled in Ollama (e.g., `llama3.1`, `qwen2.5:7b`). Make sure you ran `ollama pull <model>` first. |
| `LLM_TIMEOUT_SECONDS` | Optional | `60` | Positive number (seconds) bounding LLM API requests. Increase if local Ollama models take longer on large PRDs. |
| `APP_ENV` | Optional | `development` | Environment label exposed by `GET /api/health` (e.g., `development`, `staging`, `production`). |
| `APP_NAME` | Optional | `Agentic Workforce Orchestration API` | FastAPI application title. |

#### Example `.env` for Gemini (Cloud API)
```env
DATABASE_URL=postgresql+psycopg://workforce:workforce@localhost:5432/workforce
APP_ENV=development
APP_NAME=Agentic Workforce Orchestration API
LLM_PROVIDER=gemini
GEMINI_API_KEY=your-real-gemini-api-key
GEMINI_MODEL=gemini-2.5-flash
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=
LLM_TIMEOUT_SECONDS=60
```

#### Example `.env` for Ollama (Local, Free)
```env
DATABASE_URL=postgresql+psycopg://workforce:workforce@localhost:5432/workforce
APP_ENV=development
APP_NAME=Agentic Workforce Orchestration API
LLM_PROVIDER=ollama
GEMINI_API_KEY=
GEMINI_MODEL=
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5:7b
LLM_TIMEOUT_SECONDS=120
```

#### Example `.env` for an External / Managed PostgreSQL Database
```env
DATABASE_URL=postgresql+psycopg://myuser:mypassword@db.example.com:5432/workforce_prod?sslmode=require
APP_ENV=production
LLM_PROVIDER=gemini
GEMINI_API_KEY=your-real-gemini-api-key
GEMINI_MODEL=gemini-2.5-flash
LLM_TIMEOUT_SECONDS=60
```
> **Note for external PostgreSQL:** The database user must have permission to run `CREATE EXTENSION IF NOT EXISTS vector` (executed by the initial Alembic migration `1787f5e0eb6e`), and `LangGraph` will create its own checkpoint tables on startup.

---

### B. Frontend `.env` Variables (`frontend/.env`)

Create `frontend/.env` from `frontend/.env.example` only if your backend is NOT running on `http://127.0.0.1:8000`:

```powershell
Copy-Item frontend\.env.example frontend\.env
```

| Variable | Default | When to Change |
|---|---|---|
| `VITE_API_PROXY_TARGET` | `http://127.0.0.1:8000` | Used by the Vite dev server (`npm run dev`) to proxy `/api/*` requests. Change if your FastAPI backend runs on another local port/host. |
| `VITE_API_BASE_URL` | `/api` | Set only if the built frontend is served on a different origin than the backend API (e.g., `https://api.example.com/api`). |

---

## 3. How to Run the Project

### Option A: Local Backend + Docker PostgreSQL (Recommended for Development)

#### 1. Start PostgreSQL (`pgvector`) via Docker
```powershell
docker compose up -d db
```

#### 2. Install backend dependencies & apply database migrations
```powershell
uv sync --group dev
uv run alembic upgrade head
```

#### 3. Start the FastAPI backend
```powershell
uv run uvicorn app.main:app --app-dir backend --reload
```
- Backend API runs at `http://127.0.0.1:8000`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`
- Health check: `http://127.0.0.1:8000/api/health`
- Sanitized runtime settings check: `http://127.0.0.1:8000/api/settings`

> **First-run note:** The first time skill matching runs (`POST /api/matching/run`), `sentence-transformers` will download `sentence-transformers/all-MiniLM-L6-v2` (pinned revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, 384 dimensions) into the local Hugging Face cache. Internet access is required for that first download unless the model is already cached.

#### 4. Start the React frontend (in a second terminal)
On Windows PowerShell (use `npm.cmd` if PowerShell script execution policy blocks `npm.ps1`):
```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```
*(On Linux/macOS use `npm ci` and `npm run dev`.)*
- Frontend UI runs at `http://localhost:5173` (Vite proxies `/api` to `http://127.0.0.1:8000`).

---

### Option B: Run Database + Backend Together with Docker Compose

`docker-compose.yml` builds the backend container, waits for `pgvector/pgvector:pg16`, runs `alembic upgrade head`, and starts Uvicorn on port `8000`.

1. Configure your root `.env` (`LLM_PROVIDER`, `GEMINI_API_KEY` / `GEMINI_MODEL`, or `OLLAMA_MODEL`).
   - Note: `docker-compose.yml` overrides `DATABASE_URL` inside the `api` container to `postgresql+psycopg://workforce:workforce@db:5432/workforce`, and defaults `OLLAMA_BASE_URL` to `http://host.docker.internal:11434`.
2. Start database and API:
   ```powershell
   docker compose up --build
   ```
3. In another terminal, start the frontend (`frontend/` is not inside `docker-compose.yml`):
   ```powershell
   cd frontend
   npm.cmd ci
   npm.cmd run dev
   ```

To stop Docker services:
```powershell
docker compose down
```
*(Add `-v` only if you want to delete the `workforce-postgres` database volume.)*

---

### Option C: Fully Local Without Docker

1. Install PostgreSQL 16+ locally and install the **`pgvector`** extension.
2. Create the database and user matching your `DATABASE_URL` in `.env`, e.g.:
   ```sql
   CREATE USER workforce WITH PASSWORD 'workforce';
   CREATE DATABASE workforce OWNER workforce;
   \c workforce
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
3. If using Ollama, install Ollama, start it (`ollama serve`), and pull your model (`ollama pull <OLLAMA_MODEL>`).
4. Run migrations, backend, and frontend:
   ```powershell
   uv sync --group dev
   uv run alembic upgrade head
   uv run uvicorn app.main:app --app-dir backend --reload
   ```
   And in `frontend/`:
   ```powershell
   npm.cmd ci
   npm.cmd run dev
   ```

---

## 4. Running Tests and Checks

### Backend Tests & Linter
Tests use an isolated in-memory SQLite database and mocked LLM/encoder test doubles (no external database or API key required):
```powershell
uv run pytest
uv run ruff check backend
```
*(On Windows, if running inside a restricted sandbox where `asyncio.run` loopback sockets are blocked, run `.venv\Scripts\pytest.exe` outside the restricted network sandbox.)*

### Frontend Tests & Production Build
```powershell
cd frontend
npm.cmd test -- --run
npm.cmd run build
```

---

## 5. Security & Operational Notes

- **Protect `.env`:** Never commit `.env` or `GEMINI_API_KEY` to Git. Only `.env.example` should be tracked.
- **No Built-In Authentication:** Mutating endpoints require the `X-Actor` header for audit logging, which is **caller-supplied and unauthenticated** in this research prototype. Do not expose the backend or frontend publicly without adding authentication, RBAC authorization, and rate limiting.
- **Documentation Index:** See [docs/API_CONTRACT.md](docs/API_CONTRACT.md), [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md), [docs/FRONTEND_GUIDE.md](docs/FRONTEND_GUIDE.md), [docs/RESEARCH_TRACEABILITY.md](docs/RESEARCH_TRACEABILITY.md), and [docs/VERIFICATION_REPORT.md](docs/VERIFICATION_REPORT.md).
