# Database Schema

**Status:** backend schema, schedule history, event processing, replanning metadata, and experiment trial persistence implemented with SQLAlchemy and Alembic.  
**Primary database:** PostgreSQL. `DATABASE_URL` selects the connection. SQLite is used only for isolated tests.  
**Migrations:** `1787f5e0eb6e` (initial schema), `4f2c91a6b730` (PRD parsing metadata), `6a31c9d4e820` (skill matching storage), `7b4e2d9c1a60` (schedule/experiment objective and solver results), `9c2d4e6f8a10` (workflow runs and node logs), `c2a8f4d1e670` (event processing and replanning history), `a41e8b6d2c90` (experiment trials), `d34a9f8c1b27` (experiment schedule-source provenance).

## Shared conventions

- UUID primary keys for aggregate/resource entities. `WorkerSkill`, `TaskSkillRequirement`, `TaskDependency`, and `ScheduleProject` use composite keys.
- All persisted datetimes use a timezone-aware SQLAlchemy type that rejects naive inputs, normalizes values to UTC on write, and restores UTC awareness on dialects such as SQLite that return naive timestamps.
- JSON fields use PostgreSQL `JSONB` with generic JSON behavior for SQLite tests.
- Foreign keys and unique/check constraints protect references, proficiency levels, positive durations/intervals, schedule versions, capacities, and assignment uniqueness.
- Historical references use `RESTRICT`; selected dependent association rows (worker skills, task skill requirements, task dependencies, worker availability) are removed only with their parent as explicitly configured.
- The initial migration creates tables and indexes; it does not drop existing tables. Its downgrade deliberately raises an error to prevent destructive removal of stored data. Future schema changes must use reviewed, additive/backfilled migrations.

## Implemented tables

| Table | Columns and relationships |
|---|---|
| `projects` | `id`, `name`, `description`, timezone-aware `start_date`, `deadline`, nonnegative `priority`, `status`, `created_at`, `updated_at`. Referenced by tasks and schedule-project links. |
| `workers` | `id`, `name`, `role`, nonnegative `capacity`, `availability_status`, JSON `working_hours`, `created_at`. |
| `skills` | `id`, unique `name`, `description`. |
| `worker_skills` | Composite key `(worker_id, skill_id)`, `proficiency_level` constrained to 1–5. |
| `tasks` | `id`, `project_id`, `title`, `description`, positive `duration`, timezone-aware `release_time`, `priority`, `status`, `source`, `created_at`. |
| `task_skill_requirements` | Composite key `(task_id, skill_id)`, required proficiency level constrained to 1–5. This normalizes the API's `required_skills` array. |
| `task_dependencies` | Composite key `(predecessor_task_id, successor_task_id)`, self-edge check, and successor index. DAG acyclicity is additionally checked by the dependency service under a task-row lock. |
| `worker_availability` | `id`, `worker_id`, timezone-aware interval, `availability_type`, and interval index/check. |
| `schedules` | `id`, `series_id`, positive `version`, `status`, `objective_value`, `created_at`, `approved_at`, `approved_by`, optional self-reference `superseded_by_schedule_id`, `objective_formulation`, JSON `objective_weights`, `solver_name`, `solver_version`, `solver_status`, `solver_wall_time_ms`, JSON `objective_breakdown`, JSON `validation_result`, `infeasibility_explanation`, JSON `input_snapshot`, JSON `solver_configuration`, and JSON `result_payload`; unique `(series_id, version)`. New metadata columns are nullable for backward-compatible existing rows. |
| `schedule_projects` | Composite key `(schedule_id, project_id)`. Gives a single schedule/version a shared workforce scope across several projects. |
| `assignments` | `id`, `schedule_id`, `task_id`, `worker_id`, timezone-aware start/end, `assignment_status`; unique `(schedule_id, task_id)`. This schedule-scoped FK is required to preserve assignments across versions. |
| `schedule_events` | `id`, optional schedule/task/worker references, `event_type`, timezone-aware `event_timestamp`, JSON payload, `is_simulated`, `processing_status`, optional error/result JSON. Indexed by schedule, timestamp, task, worker, and processing status. |
| `replanning_runs` | `id`, previous and optional candidate schedule IDs, optional workflow run, triggering event IDs, status/simulation flag, affected/unaffected task IDs, separate assignment and start-time change JSON, before/after/delta objective, independent validation result, latency, approval status, optional scenario result/error, and timestamps. Indexed by status/time and schedule references. |
| `agent_executions` | `id`, `agent_name`, input/output references, status/error, execution time, provider/model, prompt version, structured output, validation result, timestamp. PRD parsing stores a SHA-256 input reference, not the raw source text. |
| `skill_embedding_cache` | Skill-description text SHA-256, normalized text, pinned embedding model/revision, encoder package version, embedding vector, created timestamp. PostgreSQL uses `vector(384)`; SQLite tests use JSON. A unique key prevents duplicate cached embeddings per model version/text. |
| `matching_runs` | `id`, `project_id`, embedding model/revision/library version/dimension, execution time, task/worker axis IDs, eligibility and compatibility matrices, per-pair explanations, created timestamp. Runs are append-only and preserve the model version used. |
| `workflow_runs` | `id`, status/current node, optional project/schedule references, hashed input reference, selected provider/model, actor, sanitized JSON state, error, human decision/approver/time, lifecycle timestamps. |
| `workflow_node_logs` | `id`, workflow run, unique sequence, node name, optional provider/model, hashed input/output references, execution status/error, optional human decision, start/completion timestamps. Workflow run deletion is restricted to preserve decision history. |
| `experiments` | `id`, experiment name, selected provider/model, dataset, JSON configuration, seed, status, start/completion times, nullable `objective_formulation` for reproducibility. |
| `experiment_metrics` | `id`, `experiment_id`, metric name/value/unit; unique `(experiment_id, metric_name)`. |
| `experiment_trials` | Append-only trial row with `experiment_id`, stable `instance_id`, scenario, baseline, repetition, solver status, feasibility/manual-override state, JSON metric results (including missing/undefined reasons), JSON assignment/validation payload, error, and UTC creation time. Unique `(experiment_id, instance_id, baseline, repetition)`; indexed by experiment/baseline and scenario. |
| `experiment_schedule_sources` | Composite key `(experiment_id, schedule_id)` with `RESTRICT` foreign keys to experiment and immutable schedule history. Records input-snapshot and result-payload SHA-256 hashes, schedule status at experiment start, objective formulation/weights, solver configuration/status, and creation time. Keeps each evaluation linked to the exact persisted schedule versions it imported. |
| `audit_logs` | `id`, actor, action, entity type/ID, JSON previous/new values, timestamp; indexed by entity and time. CRUD service writes are committed with their corresponding mutation. |

## Schedule transaction and history

`ScheduleService.create_schedule_with_assignments` creates a new schedule version, links all selected projects, adds schedule-scoped assignments, stores objective/solver/validation/input/result metadata, and writes the audit record in one SQLAlchemy transaction. The scheduling API derives a stable series UUID from the sorted selected project IDs, so repeated solves of the same project set increment the version; a different project set has a different default series. The database enforces unique schedule versions and one assignment per task per schedule. The solver API only inserts a new schedule version; it does not overwrite prior or approved rows. The revalidation API writes an audit entry but leaves the saved schedule/result unchanged. No API route updates or deletes schedules; project/worker/task foreign keys prevent deletion of data referenced by schedules or assignments.

Scheduling metadata stores formulation `paper_eq20_v1`, normalized objective weights, the CBC and OR-Tools versions/status/runtime, objective breakdown, independent validation, and an input snapshot containing the exact projects, tasks, workers, skill levels, availability, releases, deadlines, matching-derived compatibility values, frozen actuals, and previous assignments. The result payload stores the returned assignments and metrics. Credentials and raw PRD text are not part of this snapshot.

Workflow graph materialization writes the new project, tasks, normalized skill requirements, dependency edges, and their audit records in one transaction. Approval/rejection writes the schedule status transition, workflow decision, assignment statuses (approval only), replan event outcome, and audit record together. A replanning candidate remains separate from the active schedule until approved; approval supersedes and links the previous version, while rejection retains it unchanged. Event mutations use transactions and preserve the original schedule/event history. Simulation event mutations and solver inputs run against a temporary in-memory SQLite copy; only explicitly simulated event/run records and their scenario result are retained in the operational database. New workflow runs create new schedule versions through the scheduler rather than overwriting prior schedules. Date-only parser deadlines are operationally interpreted as 23:59:59 UTC. Parsed durations are stored in hours at `Numeric(12,2)` precision; materialization rejects higher precision rather than allowing SQL rounding.

The LangGraph PostgreSQL checkpointer owns its checkpoint tables and initializes them during application startup; these are not part of the application Alembic migration. PostgreSQL checkpoints support resuming at human approval after restart. SQLite test runs use the in-memory saver and are not restart-durable.

## pgvector status

The initial PostgreSQL migration runs `CREATE EXTENSION IF NOT EXISTS vector`. The matching migration adds a `vector(384)` column for the pinned `sentence-transformers/all-MiniLM-L6-v2` revision. Embeddings are looked up by normalized text hash/model revision/library version; cosine scoring currently runs locally with scikit-learn rather than issuing pgvector similarity queries.

## Migration and local setup

- Apply schema: `uv run alembic upgrade head`.
- `.env.example` contains a local PostgreSQL URL; Docker Compose uses the free `pgvector/pgvector:pg16` image and runs Alembic before starting FastAPI.
- Without Docker, install PostgreSQL/pgvector locally, create a local `.env` from `.env.example`, then run `uv sync --group dev`, `uv run alembic upgrade head`, and `uv run uvicorn app.main:app --app-dir backend --reload`. Sentence Transformers runs on CPU and downloads its pinned model revision on first use if it is not already cached.
- Local non-Docker use requires a running PostgreSQL server with permission to enable pgvector. SQLite is not a supported application database fallback.
- Migration tests upgrade an isolated temporary SQLite database containing a pre-existing table and verify that table and row remain intact; they also check the source-association columns and foreign keys. PostgreSQL runtime behavior remains a separate verification gate.

## Implementation boundaries

Experiment-level metadata/means remain in `experiments` and `experiment_metrics`; per-instance/baseline/repetition results are stored in the additive `experiment_trials` table so raw data and validation/error status remain queryable. Trial JSON contains the metric status/reason and assignment payload, not credentials or raw PRD text. The additive `experiment_schedule_sources` association preserves exact schedule provenance and blocks deletion of either referenced history row. Experiment results are retained with `RESTRICT` foreign keys; the trial and schedule-source migration downgrades deliberately refuse to drop history.

The schema does not include event idempotency/source identifiers. Human decisions are stored on `workflow_runs` and in audit records; there is no publish endpoint or separate approval-decision entity. Event ingestion and automatic replanning are implemented. Structured evaluation runs are implemented, but parser/agentic-orchestration ablations are recorded as not applicable because those components are not invoked by the benchmark runner. PostgreSQL execution of the latest migration and persistent-checkpointer resume remain deployment verification gates.
