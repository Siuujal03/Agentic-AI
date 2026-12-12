# Frontend Guide

The React/TypeScript dashboard is in `frontend/`. It calls the FastAPI backend through the shared client in `src/api.ts`; it does not fabricate business data or compute research metrics in the browser.

## Local development

### Windows PowerShell

From the repository root, create a local environment file and configure the provider you intend to run. Ollama mode does not require a Gemini key:

```powershell
Copy-Item .env.example .env
# Edit .env: set LLM_PROVIDER=ollama and OLLAMA_MODEL to a model available in your Ollama installation.
docker compose up -d db
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --app-dir backend --reload
```

For Ollama parsing, start the Ollama service separately and pull the configured model if needed. To use Gemini instead, set `LLM_PROVIDER=gemini`, `GEMINI_MODEL`, and `GEMINI_API_KEY`; Ollama is not needed. The backend initializes only the selected provider.

In a second PowerShell window:

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Vite proxies relative `/api` requests to `http://127.0.0.1:8000`. Set `VITE_API_PROXY_TARGET` in the frontend environment to use a different backend address. For a separately hosted API origin, set `VITE_API_BASE_URL`. `frontend/.env.example` contains the supported variables. To stop PostgreSQL, run `docker compose down` (use `-v` only if you intend to delete its persisted data).

Build and test:

```powershell
npm.cmd run build
npm.cmd test
```

`npm run build` runs the TypeScript project build before producing the Vite bundle. `npm test` executes the Vitest suite.

## Routes

The application shell preserves the existing route structure and provides:

| Route | Purpose |
|---|---|
| `/` | Portfolio dashboard and recent operational activity. |
| `/projects`, `/projects/:projectId` | Project listing, create/edit, deadlines/priorities, and project task details. |
| `/prd` | PRD text/PDF intake, parser output, corrections, backend graph validation, and corrected-graph workflow submission. A graph may be attached to a selected empty planned/active project; project details are preserved. |
| `/task-graph` | Task dependency graph and task metadata. |
| `/workforce`, `/workforce/:workerId` | Worker profiles, skills, availability, capacity, and workload. |
| `/matching` | Eligibility/compatibility matrices and per-worker explanations. |
| `/scheduling`, `/schedules` | Optimizer controls, results, validation, and schedule timelines/workload views. |
| `/approvals` | Proposed schedule validation and human approval/rejection. |
| `/monitoring` | Operational/simulated events, replanning outcomes, and schedule changes. |
| `/agents` | Workflow status, node logs, provider/model metadata, and human checkpoints. |
| `/evaluation` | Experiment history, backend-returned metrics/comparisons, charts, and exports. |
| `/settings` | Active provider/model, solver metadata, and database connection status. |

## Deterministic integration verification

From the repository root, run `uv run pytest backend\tests\test_end_to_end_integration.py -q`. This API-level test uses deterministic parser/provider and embedding fakes, creates two projects sharing three workers, validates and approves a combined schedule, proves simulated absence does not mutate live data, performs and approves a live absence replan with frozen completed/active tasks, and evaluates the linked schedule versions. It does not require Gemini or Ollama credentials and is not an evaluation of real LLM output. PostgreSQL runtime/checkpointer verification remains a separate deployment gate; the migration test uses SQLite.

## API and safety boundaries

- The API client centralizes URL construction, pagination, JSON parsing, typed errors, and the `X-Actor` header.
- `X-Actor` is a caller-provided audit label, not authentication or authorization.
- The backend has no global workflow-list endpoint. The workflow and agent pages retain recently used run UUIDs in this browser and support direct UUID lookup.
- Runtime settings never expose credentials or database connection strings. The UI displays only sanitized backend metadata and connection status.
- PRD corrections are submitted as a graph override after server validation. The workflow revalidates the graph and bypasses a second parser/LLM call.
- Charts use backend-provided data. Evaluation formulas and schedule validation are not reimplemented in TypeScript.
- The scheduling evaluation runner currently exercises structured scheduling inputs; it does not benchmark the PRD parser or LangGraph/LLM end to end.
