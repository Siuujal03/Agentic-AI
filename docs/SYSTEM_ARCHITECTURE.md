# System Architecture

**Status:** backend foundation, PRD parsing, skill matching, paper-baseline scheduling, LangGraph orchestration, human approval, event monitoring/replanning, structured scheduler evaluation, and an API-backed React frontend are implemented; end-to-end LLM/agentic evaluation remains future work.

## Implemented foundation

1. **HTTP/API:** FastAPI application in `backend/app/main.py`, API routers separated by resource, Pydantic schemas, consistent validation/domain errors, pagination, and generated OpenAPI.
2. **Services and repositories:** routes delegate to services; generic repository operations are isolated from route handlers. Task/dependency, project, workforce, audit, and schedule behavior has domain services.
3. **Persistence:** SQLAlchemy 2 models, PostgreSQL JSONB variants, timezone-normalizing UTC datetime type, foreign keys, indexes, relationship constraints, and Alembic migrations.
4. **Transactional schedule boundary:** schedule version, selected project links, assignments, and audit record are written in one transaction. Each version is a new row; no public schedule update/delete endpoint exists.
5. **Provider and parser boundary:** the startup factory validates configuration and initializes exactly one Gemini or Ollama adapter. `POST /api/prd/parse` extracts optional local PDF/text input, validates structured project/task data and its DAG, and returns clarification questions when schedule-relevant fields are unknown. Parser execution metadata is persisted without raw source text.
6. **Skill matching boundary:** matching uses one CPU Sentence Transformers model pinned to an immutable Hugging Face revision, with normalized skill-description embeddings cached in pgvector. Strict eligibility is separate from soft cosine compatibility; matching runs persist aligned matrices and explanations.
7. **Scheduling boundary:** `ScheduleOptimizer` builds the paper-equation MILP with OR-Tools CBC. The scheduling service loads shared portfolio/workforce data, refreshes matching results, builds and persists a reproducible snapshot, independently validates solver candidates, and stores each result as a new schedule version. `validator.py` recomputes constraints and metrics independently of the solver.
8. **Workflow boundary:** LangGraph coordinates the existing parser, matcher, scheduler, and independent validator through typed state and conditional failure routes. PostgreSQL uses a persistent LangGraph checkpointer; SQLite tests use an in-memory saver. Parsed task graphs are materialized transactionally only after clarification and DAG validation. A policy node checks mathematical validity and mandatory approval without inventing organization-specific thresholds.
9. **Human decision boundary:** schedules remain validated/proposed until approval. Approval/rejection, assignment status changes, workflow decision, replan event outcome, and audit records are committed transactionally. The LLM only explains conflicts; it cannot assign workers or bypass solver/validator constraints.
10. **Monitoring/replanning boundary:** typed events are persisted and applied transactionally. Live events that affect the current approved schedule enter the existing matching, scheduling, independent-validation, and human-approval graph. Completed/active assignments are frozen; the prior schedule remains active until approval. Simulations copy operational entities to an isolated in-memory database and never persist a canonical schedule.
11. **Deployment:** local `.env.example`, `uv` dependency lock, Dockerfile, and Docker Compose PostgreSQL/pgvector and API services. PostgreSQL is the durable application configuration; SQLite is used in tests and has in-memory workflow checkpoints.
12. **Evaluation boundary:** deterministic synthetic scenarios and schema-compatible imported instances are run through FCFS, EDF, greedy skill-based, and OR-Tools objective variants. Every candidate uses the independent schedule validator; metric results, undefined/missing reasons, solver metadata, and raw trial outputs are stored separately from aggregate experiment metadata.
13. **Frontend boundary:** `frontend/` is a responsive React/TypeScript/Vite application with Tailwind styling, React Router navigation, a shared typed API client, and Plotly Basic charts. Pages call the actual project/task/workforce/PRD/matching/scheduling/workflow/event/evaluation APIs; metric values and validation outcomes are rendered from backend responses and are not recalculated in the browser. The browser stores only recently used workflow UUIDs and the caller-provided audit label.

## Persisted domain

Projects and tasks, normalized task skill requirements, task dependencies, workers and worker skills, worker availability, schedule versions/projects/assignments/events, agent execution metadata, experiment configuration/aggregate metrics/per-trial results, experiment-to-schedule source links, workflow runs/node logs, and audit logs are represented by relational models. A `ScheduleProject` association lets one schedule use the same workforce across multiple projects. Assignment history is scoped by schedule version; repeated solves of the same selected project set share a deterministic series and increment its version. Scheduling rows retain objective formulation and weights, solver status/version/time, objective breakdown, validation, input snapshot, configuration, result, and any infeasibility explanation. Workflow rows retain status, provider/model, hashed references, sanitized state, and human decisions.

PostgreSQL's `vector` extension is enabled by the initial migration. The additive matching migration stores cached embeddings in `vector(384)` for the pinned local model; cosine scoring currently runs with scikit-learn and does not use a pgvector similarity index.

## Implemented request flow

CRUD: `HTTP router → Pydantic validation → domain service → repository/SQLAlchemy session → PostgreSQL`.

PRD intake: `multipart API route → local document extraction → selected LLM provider → Pydantic/schema and DAG validation → clarification response + execution record`.

Matching: `matching API → SQLAlchemy task/worker skill profiles → normalized text embedding cache → strict eligibility + cosine compatibility → persisted matrices and per-pair explanations`.

Scheduling: `solve API → validate request → load selected projects/tasks and shared workers → refresh matching scores → convert hours to integer seconds and raw cosine to q∈[0,1] → CBC MILP → independent schedule validation → atomic new schedule version + audit`. The baseline objective is `paper_eq20_v1`; previous-assignment change variables are present only when supplied and are not objective terms. Invalid candidates are not marked validated. Revalidation reads the stored input/output snapshot and adds an audit record without mutating schedule history.

Workflow: `start API → requirement parser → DAG/clarification gate → atomic project/task/skill/dependency materialization → matching → scheduling → independent validation → policy checks → LangGraph interrupt → transactional human approval/rejection`. Materialization either creates a project (legacy behavior) or attaches the graph to a selected empty planned/active project without overwriting its details. Node logs persist execution status/errors and hashes instead of raw PRD text. Infeasibility, ineligible tasks, and invalid schedules escalate to a bounded conflict explanation and manager intervention; policy violations are surfaced at human approval for explicit review.

Event flow: `event API → schema validation → event/history and operational mutation transaction → impact/no-op assessment → (live impact) LangGraph replan entry → skill matching → OR-Tools scheduling with frozen completed/active tasks → independent validation → policy and human approval → atomic candidate approval and prior-version supersession`. Rejected candidates remain in history and do not replace the previous approved schedule. Simulated events run against an isolated in-memory clone and save only scenario results plus explicitly simulated records. Assignment changes and start-time changes are recorded separately.

Evaluation flow: `experiment API → deterministic scenario generation or validated snapshot import → FCFS/EDF/greedy or objective-ablation solver → independent validation → report-defined metrics → instance-cluster statistics → ExperimentTrial + ExperimentMetric persistence → JSON/CSV/Plotly PNG export`. Repetitions reuse the same inputs. Source schedule IDs are persisted in `ExperimentScheduleSource` with immutable input/result hashes and the exact schedule objective/solver metadata; a two-schedule import is restricted to an approved non-simulated operational replan pair. Selected provider/model metadata is recorded, but the current runner makes no LLM calls; its “proposed hybrid” arm exercises the optimizer/validator, not PRD parsing or LangGraph. Those two component ablations are marked not applicable rather than assigned synthetic scores.

Human-corrected PRD flow: `parse API → optionally select an existing empty project → edit graph in browser → PRD graph-validation API → workflow start with corrected_task_graph and optional target_project_id → parser node validates the supplied graph without another LLM call → materialization → matching → scheduling → independent validation → approval interrupt`. Incomplete or invalid graph data is stopped by backend validation before scheduling; existing project metadata is preserved.

Browser flow: `Vite or static frontend → relative /api URL (Vite proxies to FastAPI in development) → typed API client → loading/error/empty states → backend responses`. `GET /api/settings` omits credentials and reports model/solver metadata plus database probe status.

Mutations write audit data in the same transaction. DAG cycle checks are performed in the dependency service and parser; database foreign keys and constraints provide a second integrity layer. Historical foreign-key references restrict destructive deletes. Datetimes are accepted only with timezone information and normalized to UTC.

## Not yet implemented

- Authentication/authorization and trusted audit actor propagation. `X-Actor` is required on mutation requests but is caller-supplied and not an identity proof.
- Authenticated webhooks and event idempotency/source identifiers.
- Full end-to-end experiments that invoke PRD parsing and LangGraph; current evaluation is limited to structured scheduling inputs.
- A global workflow-list endpoint. The frontend shows locally remembered run IDs and supports direct UUID lookup.

The implemented equations, operational interpretations, and separate stability extension are documented in [EQUATION_TRACEABILITY.md](./EQUATION_TRACEABILITY.md). Equation (20) has no reassignment penalty; the optional, separately versioned `paper_eq20_v1_with_reassignment_penalty_v1` operational extension applies a configured weight to the existing assignment-change variables.

## Runtime and operational constraints

- Configure `DATABASE_URL`; `.env.example` targets local PostgreSQL. Apply the migration with `uv run alembic upgrade head`. The LangGraph PostgreSQL checkpointer initializes its own checkpoint tables at startup.
- On Windows, the application selects `WindowsSelectorEventLoopPolicy` because psycopg asynchronous connections are incompatible with the default Proactor event loop.
- Docker Compose starts PostgreSQL with pgvector and runs Alembic before the API.
- `/api/health` is process liveness only and does not check database readiness.
- SQLite migration/API tests are available; PostgreSQL migration, checkpointer startup, and resumed approval must also be verified in a PostgreSQL environment.
