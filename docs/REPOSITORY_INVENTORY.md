# Repository Implementation Inventory

**Updated:** 2026-12-09  
**Workspace:** `D:\BE_Project`  
**Repository status:** no `.git` directory; Git status/diff is unavailable.

## Existing files and implementation

The inventory reflects the existing application and completed implementation phases. The research PDFs are unchanged; the frontend was added without replacing any pre-existing pages.

| Area | Current contents |
|---|---|
| Research sources | `Agentic_AI_Workforce_Orchestration_Preliminary_Report.pdf`; `Conference_Paper.pdf`. |
| Contract documentation | `docs/REPOSITORY_INVENTORY.md`, `SYSTEM_ARCHITECTURE.md`, `IMPLEMENTATION_ROADMAP.md`, `API_CONTRACT.md`, `DATABASE_SCHEMA.md`, `EQUATION_TRACEABILITY.md`, `DECISIONS_AND_ASSUMPTIONS.md`, `FRONTEND_GUIDE.md`. |
| Python/configuration | `pyproject.toml`, `uv.lock`, `.gitignore`, `.env.example`, `alembic.ini`. |
| Local deployment | `Dockerfile`, `docker-compose.yml` (PostgreSQL/pgvector and API services). |
| FastAPI app | `backend/app/main.py`; routers in `backend/app/api/`; configuration and error handling in `core/`. `GET /api/settings` exposes sanitized provider/solver metadata and a database connection probe. |
| Persistence | `backend/app/db/` (base, session, UTC datetime type); `models/entities.py` defines projects, workers, skills, task graph, availability, schedules/assignments/events, replanning runs, agent execution, experiments/metrics, audit logs, embedding cache, matching runs, workflow runs, and workflow node logs. |
| Data access and domain services | `repositories/base.py`; CRUD, audit, task/dependency, workforce, project, schedule, workflow graph, materialization, and checkpoint services under `backend/app/services/`. |
| API schemas / future ports | Pydantic schemas under `backend/app/schemas/`, including validated PRD graphs; `backend/app/ports.py` defines parser/workflow/optimizer protocols. |
| LLM integration | `backend/app/llm/` contains the provider protocol, selected-provider factory, Gemini and Ollama adapters. Only one selected provider client is initialized by FastAPI lifespan. |
| PRD parsing | `backend/app/services/prd_parser.py`, local PDF/text extraction in `document_extraction.py`, `POST /api/prd/parse`, and `POST /api/prd/validate`. Graph IDs/references/DAGs and evidence/provenance are validated; incomplete inputs return clarification questions. Workflow start accepts an optional human-corrected graph and skips a duplicate LLM parse. |
| Skill matching | `backend/app/matching/` contains fixed-model CPU embedding, normalization and cosine scoring; `backend/app/services/matching.py` applies strict eligibility, builds matrices, persists run history/cache, and supports the matching API routes. |
| Scheduling | `backend/app/scheduling/optimizer.py` builds the OR-Tools CBC MILP; `validator.py` independently checks assignments and recomputes metrics. `backend/app/services/scheduling.py` prepares data, validates and persists schedules. |
| Migrations | `backend/alembic/env.py`, initial migration `1787f5e0eb6e`, additive execution-metadata migration `4f2c91a6b730`, matching cache/history migration `6a31c9d4e820`, scheduling-results migration `7b4e2d9c1a60`, workflow persistence migration `9c2d4e6f8a10`, event/replanning migration `c2a8f4d1e670`, experiment-trial migration `a41e8b6d2c90`, and experiment schedule-source migration `d34a9f8c1b27`. |
| Tests | `backend/tests/` covers API, migrations, mocked provider adapters, PRD graph validation, parsing, retries, persistence, local document extraction, skill matching, solver constraints, objective extensions, independent validation, schedule APIs, workflow success/failure/approval paths, event/replanning scenarios, and a deterministic two-project/three-worker API integration flow through approval, replan, and evaluation. |
| Frontend | `frontend/` contains the React/TypeScript/Vite/Tailwind dashboard, shared typed API client, responsive route shell, Plotly Basic charts, reusable loading/error/empty states, and Vitest tests. It consumes actual `/api` endpoints through the Vite development proxy. |
| Agent workflow | Typed LangGraph state/nodes, PostgreSQL checkpoints, conditional orchestration, human approval/rejection APIs, and monitoring handoff are implemented. Event processing and approval-gated replanning reuse this workflow. |

## Implemented behavior

- Paginated project, worker, skill, task, worker-skill, and availability CRUD.
- Task dependency CRUD with self-edge and cycle validation.
- Audit entries for mutations in the same transaction as the corresponding data change.
- Read-only paginated schedule and audit-log endpoints.
- The scheduling API commits each new schedule version, selected project links, assignments, solver/validation metadata, input/result snapshots, and audit record together; historical versions are not edited.
- SQLAlchemy foreign keys, indexes, checks, UTC-aware timestamps, and additive Alembic migrations. PostgreSQL enables pgvector and stores cached 384-dimensional skill embeddings.
- FastAPI validation/error envelopes and OpenAPI docs.
- Skill matching with strict normalized skill/proficiency eligibility separated from a soft cosine score; the pinned Sentence Transformers model is independent of the selected Gemini/Ollama LLM provider.
- Matching cache and append-only matching-run records with aligned eligibility/compatibility matrices and explanations.
- Research-baseline multi-project scheduling using OR-Tools CBC, exact-one assignments, strict eligibility, precedence, releases, availability, non-overlap, capacity, workload deviations, completion/tardiness, and frozen-task constraints.
- A separate validator recomputes hard constraints, project/worker metrics, and the Equation (20) objective before a solver candidate can be marked validated.
- Schedule solve/get/revalidate APIs persist immutable schedule versions, solver metadata, objective formulation/weights, reproducible input and output snapshots, validation results, and infeasibility explanations.
- Scheduling records use baseline objective formulation `paper_eq20_v1`; Equations (23)–(24) change variables are constrained when prior assignments are supplied. A separate, optional `paper_eq20_v1_with_reassignment_penalty_v1` operational extension applies a configured weight without changing the baseline.
- LangGraph coordinates parser, graph validation/materialization, matching, scheduler, independent validation, policy review, conflict explanation, and human decisions without creating assignments through LLM output.
- Workflow runs/node logs persist lifecycle status, selected provider/model, hashed references, sanitized state, and human decisions. Project/task/skill/dependency materialization and human schedule decisions are transactional.
- PostgreSQL workflows use the LangGraph PostgreSQL checkpointer; SQLite tests use in-memory checkpoints and cannot resume after restart.
- The event service validates, stores, and applies operational events, assesses no-op/impact cases, and starts the existing workflow for replanning. Completed/active assignments are frozen; a candidate supersedes the prior schedule only after approval.
- Simulated events remain explicitly marked and run on an isolated in-memory copy; their results do not commit canonical schedule or workforce/project mutations.
- Replanning history records affected/unaffected tasks, separate assignment and start-time changes, objective deltas, validation, approval, and latency.
- PRD workflows can optionally attach a human-reviewed graph to an existing empty planned/active project without overwriting its project details; legacy graph materialization still creates a project when no target is supplied.
- Experiments can import one persisted schedule or an approved non-simulated replan pair. `experiment_schedule_sources` retains schedule IDs, input/result hashes, and the exact schedule objective/solver metadata.
- Local isolated SQLite tests; SQLite is not the application database fallback.

## Not implemented / not verified

- Login/authorization, project-level access controls, or authenticated `X-Actor` identity. The UI describes the browser actor value as an audit label only.
- A global workflow-list API or schedule publication endpoint. Approval and agent-activity pages list runs known to the browser and allow direct UUID lookup.
- Live PostgreSQL migration/checkpointer resume and actual model download/inference. SQLite migration/API tests and Docker Compose syntax are verified; PostgreSQL and external model hosting were not exercised.
- Global contention management across independently approved schedule series; projects competing for shared workers must be included in the same portfolio solve.
- Event idempotency/source identifiers, authenticated event sources, authorized active-task overrides, and active-task remaining-duration semantics.

## Validation status

The backend tests cover CRUD, foreign-key relationships, validation, cycle rejection, shared-project schedule versions, transactional rollback, additive migrations, provider adapter behavior, PRD parsing/validation and corrected-graph workflow behavior, document extraction, matching eligibility/scoring/cache behavior, matching APIs, mathematical solver examples and objective extensions, independent validator constraints, infeasible instances, schedule persistence/revalidation APIs, workflow approval/failure paths, all supported event mutations, simulation isolation, frozen tasks, replanning escalation, approval/rejection history, and end-to-end schedule provenance/evaluation. Frontend tests cover navigation, project form/API use, PRD graph attachment to an existing project, structured validation errors, approvals, schedule filters/chart rendering, responsive navigation state, and API error/header behavior. PostgreSQL execution/checkpointer resume, Docker runtime, external provider calls, and model download/inference remain unverified.
