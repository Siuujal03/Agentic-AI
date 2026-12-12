# Decisions and Assumptions

**Status:** implementation decision register; resolved operational choices and remaining questions are separated below.  
**Scope:** reconcile the two research PDFs with the requested technology direction without silently changing the source formulation.

## Decisions fixed by the current project brief

| Topic | Contract |
|---|---|
| Current implementation | Backend foundation, database/API CRUD, selected Gemini/Ollama provider adapters, PRD parsing, skill matching, baseline optimizer, LangGraph orchestration, human approval/rejection, event monitoring, and replanning are implemented; frontend, publishing, and evaluation are not implemented. |
| Target backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic. |
| Target frontend | React, TypeScript, Vite, Tailwind CSS. |
| Persistence | PostgreSQL with pgvector extension; skill embedding cache uses the pinned 384-dimensional model, while cosine scoring currently runs locally rather than through pgvector queries. |
| Optimization | Google OR-Tools CBC MIP backend. Preserve the paper MILP formulation; the baseline is versioned `paper_eq20_v1`. |
| Workflow | LangGraph. |
| LLM | Select exactly one provider at backend startup via `LLM_PROVIDER=gemini` or `LLM_PROVIDER=ollama`; initialize only the selected provider. Gemini is optional; Ollama must operate independently. |
| Embeddings / visualization / tests | Local Sentence Transformers; Plotly; Pytest and HTTPX plus suitable frontend tests. |
| Deployment and cost | Docker Compose and local development without Docker. No mandatory paid API, database, hosting, vector database, or monitoring service. Compose configuration validates; local Docker daemon was unavailable for runtime verification. |
| Current parser boundary | The standalone PRD parse API does not persist extracted projects/tasks or call matching/scheduling. LangGraph materializes a validated, complete task graph transactionally before matching; missing scheduling inputs return clarification questions, while invalid task IDs/references/cycles are rejected before materialization. |
| Matching model | Use the CPU `sentence-transformers/all-MiniLM-L6-v2` model pinned to revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` (384 dimensions). Record model revision and Sentence Transformers package version with every run; reject version changes after matching history exists. LLM provider selection does not affect embeddings. |
| Matching score semantics | Eligibility requires normalized exact skill-name matches and all proficiency thresholds. Soft compatibility is the mean of per-requirement best worker-profile cosine similarities. Similarity never grants eligibility; zero vectors/empty comparisons produce `null`. |
| PRD retention | Raw PRD/document text is not persisted in parsing records, workflow rows, or graph checkpoints. Parsing records retain a SHA-256 input reference and credential-redacted structured result; workflow checkpoints retain redacted structured output and hashed references. PDF/text extraction is local and does not OCR scanned pages. |
| Workflow checkpointing | PostgreSQL uses the LangGraph PostgreSQL checkpointer for restartable human-approval pauses. SQLite test runs use an in-memory saver and are not restart-durable. Node logs store hashes/references and execution metadata, not raw prompt input. |
| Workflow policy and review | No organization-specific policy thresholds are configured. The policy node verifies mathematical validation and mandatory human approval, reports that limitation, and routes any policy violation to human review. Human approval/rejection is not authentication; `X-Actor` remains caller-supplied. |
| PRD graph materialization | Date-only project deadlines are interpreted as 23:59:59 UTC. Task durations are stored in hours at `Numeric(12,2)`; higher-precision values are rejected rather than rounded. These are explicit operational choices. |
| Scheduling interpretation | Task durations and worker capacities are hours converted exactly to integer seconds; planning start is the UTC time origin; nonnegative objective weights must sum to one; raw cosine `c∈[-1,1]` maps to `(c+1)/2`, with undefined scores mapped to zero; deadlines are soft tardiness. These are explicit operational interpretations. |
| Event processing and simulation | Operational events are validated, recorded, and applied transactionally. Scenario events are marked simulated and run against an isolated in-memory copy; they do not mutate canonical project, worker, assignment, or schedule state. |
| Replanning and history | Live event impact enters the existing LangGraph match/schedule/validate/approval path. Completed and active tasks require actual worker/start snapshots and remain frozen. Candidate schedules do not replace the previous approved version until approval; rejection preserves the previous version. |
| Reassignment extension | The original `paper_eq20_v1` objective remains unchanged. A separately named `paper_eq20_v1_with_reassignment_penalty_v1` extension adds a configurable nonnegative weight times the existing assignment-vector change variables. The default weight is zero. |

## Implemented backend details

- Database access is configured with `DATABASE_URL`; application startup does not create tables automatically. Alembic applies the initial schema.
- API base path is `/api`. CRUD mutation audit attribution uses `X-Actor`, which is not authenticated and must not be used for authorization. Matching-run creation persists a run without an audit actor.
- IDs are UUIDs; task skill requirements are normalized; schedule-project and schedule-assignment links preserve a shared project portfolio per schedule version.
- The initial migration is intentionally irreversible to honor the no-data-drop requirement. Later migrations must be reviewed and additive/backfilled.
- API tests use isolated SQLite. Production is configured for PostgreSQL; a PostgreSQL-backed migration/API test remains outstanding because Docker could not start.
- Scheduling persists `paper_eq20_v1`, normalized weights, solver metadata, objective breakdown, validation, exact input snapshot, and returned result. Every solve creates a new schedule version.
- Schedule series are keyed by a deterministic UUID derived from the sorted selected project IDs, so repeated solves of the same portfolio increment the historical version without overwriting earlier schedules.
- Shared-workforce constraints are enforced within a single portfolio solve. Independently approved schedule series are not reconciled against each other; include all projects competing for the same workforce in one portfolio.
- Completed and in-progress tasks require explicit actual start, assigned worker, and status in the solve request. The model fixes these values but keeps the task's original full duration because actual remaining-work duration is not modeled.
- Previous-assignment variables are constructed only when supplied and do not enter the baseline objective.
- Event records include a simulation flag and processing outcome. Idempotency/source identifiers and authenticated event sources are not implemented.

## Implemented mathematical interpretation

1. Tasks are non-preemptive and fixed-duration; each task receives exactly one worker.
2. Hard qualification compares each worker's stored proficiency against every required skill level.
3. Selected projects share the same workforce and are optimized together.
4. An assigned task must fit entirely inside one available worker interval. Capacity is a separate aggregate workload cap from calendar availability.
5. Deadlines are soft: `T_p` captures lateness; there is no hard `C_p <= D_p` constraint.
6. A validated schedule remains proposed until human approval; no publish endpoint is implemented.
7. Parser uncertainty or missing required attributes requires human clarification; it must not be silently defaulted.
8. Pair-specific non-overlap big-M values are derived from valid start bounds and durations. The solver uses CBC and records its OR-Tools/backend version and status.
9. Weights summing to one is the requested operational policy, not proof that objective terms have commensurate units. Exact weights must be interpreted and recorded for each experiment.
10. Project/task priority metadata is not part of Equation (20) and therefore does not influence this baseline schedule.

## Remaining mathematical and operational questions

| Question | Evidence / risk | Required resolution |
|---|---|---|
| How should the stability extension be evaluated? | Paper objective (20) omits `v_iw`; equations (23)–(24) define change variables only. The preliminary report adds a penalty in prose. The application now exposes an optional, separately versioned extension `Z_stable = Z + λ Σv_iw`; a worker switch changes two binary-vector entries. | Keep the baseline unchanged. Record the extension identifier and λ for every schedule, compare it against the baseline as an ablation, and distinguish vector-change count from task-switch fraction and start-time movement. |
| Are objective units/scales sufficiently comparable? | The requested normalized weights sum to one, but makespan/tardiness/workload use seconds while mismatch is unitless. | Current contract stores exact weights and labels this limitation. Any additional scaling must be a separately versioned formulation, not a silent baseline change. |
| What does the schedule stability metric mean operationally? | Equation (28) counts changed worker-task binary variables; one task switch flips two values, and an empty remaining-task set needs a defined behavior. | Evaluation must report the paper metric precisely; an additional task-switch fraction must use a different name. |
| What is tardiness ratio (27)? | Extracted equation layout is ambiguous between sum of project tardiness ratios and ratio of sums. | Confirm formula and zero-deadline behavior; version the metric. |
| What is the actual remaining duration of an active task? | Event-driven replanning freezes completed/active assignments and actual starts, but the paper does not describe remaining durations, interruptions, or partial work. The current model keeps the task's original full duration. | Define an explicit authorized remaining-work update before treating replanned active-task finish times as operational forecasts. |
| Which constraints can be relaxed? | Report says “soft-constraint relaxation” but does not identify which constraints or penalty policy. | Do not relax skill, non-overlap, availability, precedence, or capacity silently. Define any relaxable business preferences and escalation path explicitly. |
| What fairness is guaranteed? | Report says fairness is a concern/limitation; no fairness constraint/objective is formulated. | Do not claim fairness guarantees. Any fairness policy is a separately approved, measurable extension. |

## Other operational choices to make

- Authentication, roles/authorization, audit retention, personal-data minimization, webhook signatures, retry policy, and secret-management approach.
- Access control, retention, and deletion policy for structured parser outputs and execution records.
- Whether to add a pgvector similarity index/distance query path; the current matcher performs local scikit-learn cosine comparisons and records its model/library version.
- Event idempotency scope, authenticated source identity, source project mapping, and publication rollback behavior. Typed event schemas and isolated simulation are implemented.
- Benchmark data provenance/licensing, baseline implementations, random seeds, solver limits, and repeat count.
- Human workflow for submitting clarification answers and resuming a parse; current API returns questions but does not store or apply answers, so users resubmit a corrected request as a new run.

## Explicit non-decisions

The PDFs' conceptual ERD, SRS, figures, COCOMO estimate, and proposed milestones are not existing code or validated implementation choices. No default objective weights or benchmark results are claimed. CBC is the implemented solver backend. Provider and embedding-model configuration exist, but no live provider call or model inference has been verified; PostgreSQL execution also remains unverified.
