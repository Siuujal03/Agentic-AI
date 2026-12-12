# Independent Research Software Audit & Verification Report

**Audit Date:** 2026-12-09  
**Scope:** Full-stack audit of `backend/` and `frontend/` against `Conference_Paper.pdf` and `Agentic_AI_Workforce_Orchestration_Preliminary_Report.pdf`.  
**Companion Traceability Document:** [RESEARCH_TRACEABILITY.md](./RESEARCH_TRACEABILITY.md)

---

## Executive Summary

An independent audit was performed across all seven requested dimensions: mathematical correctness, paper-faithfulness, AI & agents, security, dynamic replanning, evaluation, and frontend integration.

The core neuro-symbolic scheduling formulation (`ScheduleOptimizer` + `validate_schedule`) is mathematically sound and faithfully implements Equations (1)–(24) of `Conference_Paper.pdf` and the evaluation metrics of Section 5.1.3 of the preliminary report. However, the audit uncovered **10 concrete defects** across schedule ordering, replanning timestamps/latency, simulation history resolution, parser retry handling, credential redaction in pre-validated workflow state, synthetic stability scenario construction, and frontend metric/confidence-interval rendering. All 10 defects were fixed and covered by new regression tests.

Significant **architectural and security limitations** remain unimplemented by design in the current research prototype (notably unauthenticated `X-Actor` headers, lack of RBAC/authorization for approvals, no outbound webhook publisher, no soft-constraint relaxation on MILP infeasibility, and no live LLM/PostgreSQL runtime verification in this offline test environment). These are reported explicitly below.

---

## Findings by Audit Area

### Audit 1: Mathematical Correctness
- **Verified (`backend/app/scheduling/optimizer.py`, `backend/app/scheduling/validator.py`, `backend/app/services/scheduling.py`):**
  - Binary domain `x_iw ∈ {0, 1}`, ordering binaries `z_ijw ∈ {0, 1}`, availability selectors `y_iwb ∈ {0, 1}`, continuous workload deviations `u_w ≥ 0`, continuous stability variables `v_iw ∈ [0, 1]`, and integer-second start/completion/tardiness variables `s_i, C_p, C_max, T_p ≥ 0`.
  - Pair-specific non-overlap Big-M (`max(0, left_upper + d_left - right_lower, right_upper + d_right - left_lower)`) and availability window-specific Big-M (`start_m`, `end_m`) are mathematically tight and verified against all assignment cases.
  - Skill eligibility `e_iw` is strictly enforced (`x_iw ≤ e_iw`); soft cosine compatibility `q_iw` never overrides ineligibility.
  - Independent validator (`validate_schedule`) re-checks all 10 constraint categories and recomputes `C_p`, `C_max`, `T_p`, `L_w`, `u_w`, `v_iw`, and objective breakdown independently of CBC slack variables.
  - **Limitation observed:** Because Eqs. (14)–(16) apply to `∀ i ∈ T`, completed or active frozen tasks fail `_preflight` if the worker's later availability changes remove the historical interval or set `availability_status="unavailable"`. Preserved as-is to stay faithful to the paper's `∀ i ∈ T` formulation.

### Audit 2: Paper-Faithfulness
- Detailed equation-by-equation and feature-by-feature classification—including all 7 unreconciled differences between `Conference_Paper.pdf` and `Preliminary_Report.pdf`—is documented in [RESEARCH_TRACEABILITY.md](./RESEARCH_TRACEABILITY.md).

### Audit 3: AI and Agents
- **Provider Selection & One-Model-at-a-Time (`app/core/config.py`, `app/llm/factory.py`, `app/main.py`):** Startup validates `LLM_PROVIDER ∈ {"gemini", "ollama"}` and initializes exactly one provider instance stored on `app.state.llm_provider`. Neither secondary client nor fallback provider is initialized.
- **Structured Output Validation & Bounded Retries (`app/services/prd_parser.py`):** Uses `ExtractedTaskGraph` + `ParsedTaskGraph` with strict `extra="forbid"`, provenance validation, and `MAX_STRUCTURED_OUTPUT_RETRIES = 2` (max 3 total attempts).
  - **Defect Fixed:** `PRDParser.parse()` previously retried only `StructuredOutputError` and exited immediately on direct `ValidationError`. Updated to retry `ValidationError` within the same bounded retry budget (`prd_parser.py`).
- **Task Graph Validation (`app/schemas/prd.py`):** Validates unique well-formed `task_id`s, valid predecessor references, no self-dependencies, and Kahn's topological sort cycle detection before persistence or materialization.
- **Agent Boundaries & Human Approval (`app/services/workflow_graph.py`, `workflow_nodes.py`):** LLM nodes only parse requirements (`requirement_parser`) and explain conflicts (`conflict_resolution`); the LLM cannot assign workers, modify solver results, or approve schedules. `human_approval` uses LangGraph `interrupt(...)` and `commit_approval` requires `schedule.status == "validated"`.
- **Audit Logging (`app/services/audit.py`, `AgentExecution`, `WorkflowNodeLog`):** Persists SHA-256 input/output references, `model_provider`, `model_name`, `prompt_version`, timestamps, and human decisions without storing raw PRD text.

### Audit 4: Security
- **API Keys & Configuration (`app/core/config.py`, `app/api/routes/system.py`):** Keys use Pydantic `SecretStr` loaded from environment / `.env`. `GET /api/settings` exposes only provider/model/timeout metadata and DB probe status—never credentials or `DATABASE_URL`.
- **Input Validation & Safe Error Handling (`app/main.py`, `app/services/document_extraction.py`):** Strict Pydantic schemas (`extra="forbid"`), bounded input sizes (`100,000` chars, `10 MiB` file, `500` PDF pages), structured `ApplicationError` / `REQUEST_VALIDATION` JSON envelopes without raw stack traces.
- **Credential Redaction (`app/services/prd_parser.py`, `app/services/workflows.py`):**
  - **Defect Fixed:** `WorkflowService.start()` stored caller-supplied `corrected_task_graph` in `WorkflowRun.state_json` before `_redact_credentials()` ran in `workflow_nodes.py`. Applied `_redact_credentials()` directly when initializing `state["corrected_task_graph"]` (`workflows.py`).
- **Critical Unresolved Security Gaps:**
  1. **No Authentication / Authorization:** There is no user authentication, session/JWT verification, or RBAC. `X-Actor` (`1..200` chars) is caller-supplied and accepted at face value on `/api/workflows/{run_id}/approve`, `/reject`, `/scheduling/solve`, `/events`, and CRUD mutations.
  2. **Unauthenticated LLM/Experiment Endpoints:** `/api/prd/parse`, `/api/workflows/start`, and `/api/experiments/run` have no authentication or rate limiting.
  3. **No Outbound Publishing Endpoint:** Because no Jira/GitHub publishing route exists, accidental external publication without human approval is impossible in the current codebase, though unauthenticated callers can still call `/approve` on a paused workflow.

### Audit 5: Dynamic Replanning
- **Completed & Active Task Freezing (`replanning.py`, `scheduling.py`, `optimizer.py`, `validator.py`):** `completed` and `in_progress` tasks require actual `(worker_id, actual_start_time)` snapshots and are frozen via `start_bounds = (s, s)` and `x_iw == 1`. Active-task worker overrides are rejected (`EXECUTION_WORKER_ASSIGNMENT_MISMATCH` / `ACTIVE_TASK_OVERRIDE_UNAUTHORIZED`).
- **Schedule Retention & Supersession:** Replanned candidates create new `Schedule` versions; prior approved schedules remain `approved` until human `/approve`, which transactionally transitions the prior version to `superseded`. Rejection leaves the prior approved version active.
- **Defects Found & Fixed:**
  1. **Wall-Clock `replanning_at` Bug (`replanning.py`):** `replanning_at` used `max(datetime.now(UTC), latest_event_time, planning_start)`, which pushed remaining tasks past historical availability windows whenever `planning_start` / `event_timestamp` preceded wall-clock time. Fixed to `max(latest_event_time.astimezone(UTC), planning_start)`.
  2. **Replanning Latency Measurement (`monitoring.py`, `replanning.py`, `workflow_nodes.py`):** Latency was started only in `replanning.trigger()` (after webhook ingestion/mutation/impact check), used wall-clock `datetime` in `workflow_nodes.py`, and recorded non-null latency even when validation failed (`needs_intervention`). Fixed to start monotonic `time.perf_counter_ns()` at `MonitoringService.ingest()` entry and record `replanning_latency_ms` only when `validation_status is True` (`None` otherwise).
  3. **Simulation `task_completed` History Lookup (`replanning.py`):** In-memory scenario clones did not copy prior live `task_started` events, breaking simulated `TaskCompletedEvent`s that omitted explicit `worker_id`/`actual_start_time`. Fixed by copying prior live `task_started` events (`schedule_id=None`) into `scenario_db`.
  4. **ISO Timestamp String Comparison (`replanning.py`, `workflow_nodes.py`):** `_compare_assignments` and `_record_replanning_validation` compared timestamp strings rather than parsed UTC `datetime`s, risking false `start_time_changes` for `+00:00` vs `Z`. Fixed via `_timestamps_differ()`.

### Audit 6: Evaluation
- **Hand-Calculated Verification (`backend/app/evaluation/metrics.py`):** Verified all 5 metrics against hand-calculated examples (`test_hand_calculated_research_metric_values` and `test_metric_edge_cases_are_explicitly_undefined_or_missing`), including pooled numerator/denominator feasibility aggregation, `hours` conversion for `U_bar`, per-project ratio sum for `Θ_tard`, vector Hamming normalization for `η_replan`, and monotonic ns-to-ms `L_r`.
- **Reproducibility & Baseline Fairness (`evaluation/datasets.py`, `baselines.py`, `services/experiments.py`):**
  - Seeds deterministically drive synthetic instances; repetitions re-execute identical instances; all baselines pass through the identical `validate_schedule` independent checker.
  - Persists `model_provider`, `model_name`, `embedding_model`, `model_revision`, `sentence_transformers_version`, `prompt_version`, `solver` (`name`, `time_limit_seconds`, `ortools_version`), `seed`, `dataset_fingerprint`, `objective_formulation`, `objective_weights`, `reassignment_penalty_weight`, and `ExperimentScheduleSource` SHA-256 hashes.
  - **Defect Found & Fixed (`evaluation/datasets.py`):** The synthetic `replanning_with_stability` scenario previously set `event_type = "task_delayed"` without modifying `revised_tasks`, making `replanning_problem` identical to the baseline problem. Added `release_seconds = 4 * HOUR` on `revised_tasks[0]` so the scenario actually exercises replanning under a task delay.
  - **Scope Limitation:** Structured evaluation benchmarks do not invoke the LLM parser or LangGraph; `without_llm_parsing` and `without_agentic_orchestration` trials are recorded as `NOT_APPLICABLE`, and `model_provider`/`model_name` represent configured metadata rather than measured LLM calls.

### Audit 7: Frontend
- **API Backing (`frontend/src/api.ts`, `frontend/src/pages/*.tsx`):** All dashboard, project, task graph, workforce, matching, scheduling, schedule visualization, approval, monitoring, agent activity, evaluation, and settings values are fetched from live backend `/api/*` endpoints with no mock/demo fixtures.
- **Defects Found & Fixed:**
  1. **Random Schedule Ordering (`backend/app/services/schedules.py`):** `GET /api/schedules` ordered rows by `Schedule.id` (random UUID), causing `DashboardPage`, `WorkerDetailPage`, and `SchedulesPage` to treat an arbitrary historical schedule as the latest version. Fixed to order by `created_at DESC, version DESC, id DESC`.
  2. **Confidence Interval Percentage Scaling (`frontend/src/pages/evaluation.tsx`):** Rendered `summary.confidence_level` (`0.95`) directly as `0.95%` instead of `95%`. Fixed to `Math.round((summary.confidence_level ?? 0) * 100)%`.
  3. **Evaluation Summary Card Baseline Selection (`frontend/src/pages/evaluation.tsx`):** Top summary cards picked the first matching summary item without preferring `proposed_hybrid` or displaying the baseline name, and failed to show newly created experiments when the experiment list was initially empty. Updated to prefer `proposed_hybrid`, display the baseline name on each card, and fall back to the newly returned experiment.

---

## Summary of Code & Test Changes

| Area | File | Change | Regression Test |
|---|---|---|---|
| Schedule ordering | `backend/app/services/schedules.py` | Order `ScheduleService.list` by `created_at DESC, version DESC, id DESC` | `backend/tests/test_api.py::test_schedule_commit_preserves_versions_and_shared_project_scope` |
| Historical replanning time | `backend/app/services/replanning.py` | Remove `datetime.now(UTC)` from `replanning_at` | `backend/tests/test_monitoring.py::test_replanning_uses_event_timestamp_on_historical_schedule_and_compares_utc_timestamps` |
| Replanning latency | `backend/app/services/monitoring.py`, `replanning.py`, `workflow_nodes.py` | Start `perf_counter_ns()` in `ingest()`; set `None` when validation fails | `backend/tests/test_monitoring.py::test_worker_unavailable_infeasibility_escalates_without_replacing_schedule` & historical replan test |
| Simulation start-event lookup | `backend/app/services/replanning.py` | Copy prior live `task_started` events into `scenario_db` | `backend/tests/test_monitoring.py::test_simulated_task_completed_resolves_prior_live_task_started_event` |
| Replanning timestamp diff | `backend/app/services/replanning.py`, `workflow_nodes.py` | Compare parsed UTC `datetime`s via `_timestamps_differ` | `backend/tests/test_monitoring.py::test_replanning_uses_event_timestamp_on_historical_schedule_and_compares_utc_timestamps` |
| Parser retry handling | `backend/app/services/prd_parser.py` | Retry direct `ValidationError` within bounded retry budget | `backend/tests/test_prd_parser.py::test_parser_retries_on_direct_validation_error` |
| Workflow state redaction | `backend/app/services/workflows.py` | Redact credentials in `corrected_task_graph` before persisting `state_json` | `backend/tests/test_workflows.py::test_workflow_redacts_credentials_in_corrected_task_graph_state` |
| Stability synthetic disruption | `backend/app/evaluation/datasets.py` | Apply `release_seconds = 4 * HOUR` delay in `replanning_with_stability` | `backend/tests/test_evaluation.py::test_synthetic_dataset_includes_all_replanning_scenarios` |
| Evaluation UI CI & cards | `frontend/src/pages/evaluation.tsx` | Scale CI level to `%`, prefer `proposed_hybrid`, label baseline, show `latestRun` | `frontend/src/App.test.tsx::renders backend evaluation metrics and percentage confidence intervals accurately` |

---

## Unresolved Limitations & Research Deviations

1. **No Authentication / RBAC:** `X-Actor` is unauthenticated; production deployment requires real authentication, authorization, and rate limiting.
2. **No Enterprise Webhook Publishing:** Jira/GitHub publishing is not implemented.
3. **No Soft-Constraint Relaxation:** MILP infeasibility escalates to human intervention rather than relaxing constraints.
4. **No Algorithmic Fairness Constraints:** Overtime/stress repetition is not constrained in Eq. (20).
5. **Active Task Duration Freezing:** Frozen `in_progress` tasks keep their original duration `d_i` rather than remaining-work duration.
6. **Frozen Task Availability Consistency:** Removing past availability or marking a worker `unavailable` invalidates historical frozen tasks under Eqs. (14)–(16).
7. **Evaluation Scope:** Structured evaluation exercises only the OR-Tools optimizer, heuristic baselines, and independent validator (`without_llm_parsing` and `without_agentic_orchestration` are `NOT_APPLICABLE`).
8. **Environment Verification Gaps:** Automated tests ran against SQLite (`InMemorySaver`) with mocked LLM/encoder implementations; live PostgreSQL/pgvector migrations, `AsyncPostgresSaver` restart durability, live Gemini/Ollama calls, and Kaleido browser-backed PNG export in production environments remain unverified in this run (note `test_experiment_api_run_metrics_compare_and_json_export` did exercise ZIP/PNG export locally).

---

## Final Verification Results

All checks below were executed after the final code and test edits:

1. **Backend Test Suite (`uv` venv `.venv\Scripts\pytest.exe -v --tb=short`, run unsandboxed on Windows due to sandbox blocking Python `asyncio.run` loopback `socketpair`):**
   - **Result:** `109 passed, 3 warnings in 15.04s` (0 failed, 0 skipped; 3 OR-Tools SWIG `DeprecationWarning`s).
2. **Backend Linter (`.venv\Scripts\ruff.exe check backend`):**
   - **Result:** `All checks passed!` (exit code 0).
3. **Frontend Unit & Component Tests (`cd frontend; npm.cmd test -- --run`):**
   - **Result:** `Test Files 2 passed (2)`, `Tests 9 passed (9)` in 3.95s (`src/api.test.ts` 2/2, `src/App.test.tsx` 7/7).
4. **Frontend Type Check & Production Build (`cd frontend; npm.cmd run build`):**
   - **Result:** `tsc -b && vite build` exited with code 0 (`built in 4.37s`).
