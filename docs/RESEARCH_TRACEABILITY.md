# Research Traceability Matrix

**Audit Basis:** Independent audit of the existing codebase against:
1. **Conference Paper:** `Conference_Paper.pdf` (*"Agentic AI for Multi-Project Workforce Orchestration: A Survey of Resource Allocation, Scheduling, and Multi-Agent Coordination"*, Sections I–IX, Eqs. (1)–(28), Figs. 1–2, Tables I–III).
2. **Preliminary Report:** `Agentic_AI_Workforce_Orchestration_Preliminary_Report.pdf` (Chapters 1–7, Section 5.1.3 Eqs. (1)–(14), Section 5.1.4 Algorithm, Section 5.5 Evaluation Plan, Appendix A).

This document separates exact implementations, operational assumptions, operational extensions, unimplemented features, and unresolved differences between the two source documents without silently reconciling them.

---

## 1. Mathematical Model Traceability (Audit 1)

| Paper Eq. | Report Eq. | Mathematical Definition | Code Location | Domain, Units & Bounds Verification | Status |
|---|---|---|---|---|---|
| (1)–(3) | §5.1.3 preamble | `x_iw ∈ {0, 1}`, `s_i ≥ 0`, `C_max ≥ 0` | `backend/app/scheduling/optimizer.py` (`BoolVar` for `x_iw`, `IntVar` for `s_i` and `C_max`) | `x_iw` is binary; `s_i` is integer seconds ≥ 0 (discretized from continuous `s_i ≥ 0` to 1-second resolution); `C_max` is integer seconds in `[0, horizon_end]`. | Implemented (with 1-second discretization) |
| (4)–(5) | (1) | `e_iw = 1` iff `A_wk ≥ r_ik ∀ k ∈ S_i`; `x_iw ≤ e_iw` | `optimizer.py:_is_eligible`, L228–230; `validator.py` L145–156; `matching.py` L355–371 | Exact integer proficiency check (`1..5`); if `e_iw = 0`, `x_iw == 0` is enforced. Empty `S_i` yields `e_iw = 1`. | Exact |
| (6) | (2) | `q_iw = (r_i · A_w) / (||r_i||_2 ||A_w||_2) ∈ [0, 1]` | `matching.py:_match_pair`, `scoring.py:cosine_similarity`, `scheduling.py` L482–485 | Paper defines `r_i, A_w ∈ R^q` directly. Code embeds normalized skill text via `all-MiniLM-L6-v2` (384-d), averages per-requirement max cosine `c ∈ [-1, 1]`, and maps `q = (c+1)/2` (`null → 0.0`). | Implemented with assumption |
| (7) | (3) | `∑_{w ∈ W} x_iw = 1, ∀ i ∈ T` | `optimizer.py` L258–260; `validator.py` L64–93 | Non-cancelled tasks must receive exactly one worker. | Exact |
| (8)–(9) | (4) | `s_j ≥ s_i + d_i ∀ (i,j) ∈ E`; `s_i ≥ a_i ∀ i ∈ T` | `optimizer.py` L225, L262–269; `validator.py` L126–134, L187–211 | Enforced in integer seconds; absent release time defaults to `0` (planning origin). Replanning sets `release_seconds ≥ replanning_at` for non-frozen tasks. | Exact (+ replan lower bound) |
| (10)–(11) | (5) | `C_p ≥ s_i + d_i ∀ i ∈ T_p`; `C_max ≥ C_p`; `T_p ≥ C_p - D_p, T_p ≥ 0` | `optimizer.py` L320–335; `validator.py` L238–258 | Soft deadline tardiness; empty project has `C_p = 0`. `validator.py` computes tight `C_p = max(s_i + d_i)`, `C_max = max(C_p)`, `T_p = max(0, C_p - D_p)`. | Exact |
| (12)–(13) | (6)–(7) | Worker non-overlap with `z_ijw ∈ {0,1}` and Big-M (`i < j`) | `optimizer.py` L271–298; `validator.py` L213–224 | Pair-specific tight `M = max(0, u_i + d_i - l_j, u_j + d_j - l_i)` derived from task start bounds; variables skipped only when `x_iw` or `x_jw` is forced 0 by empty candidate windows. | Exact |
| (14)–(16) | (8) | `∑_{b ∈ B_w} y_iwb = x_iw`; `s_i ≥ l_wb - M(1 - y_iwb)`; `s_i + d_i ≤ u_wb + M(1 - y_iwb)` | `optimizer.py` L236–256; `validator.py` L157–168 | Window-specific tight `start_m`, `end_m` bounds. Half-open interval semantics allow consecutive tasks to share boundary instant. | Exact (note on frozen tasks below) |
| (17) | (9) | `L_w = ∑_{i ∈ T} d_i x_iw ≤ H_w, ∀ w ∈ W` | `optimizer.py` L300–310; `validator.py` L225–236 | `d_i` and `H_w` converted from hours (`Numeric(12,2)`) to exact integer seconds. | Exact |
| (18)–(19) | (9) | `u_w ≥ L_w - L_bar`, `u_w ≥ L_bar - L_w`, `L_bar = (1/|W|) ∑_{i ∈ T} d_i` | `optimizer.py` L311–316; `validator.py` L267–270 | `u_w` continuous in `[0, ∑ d_i]`; `|W|` is total shared workforce size. | Exact |
| (20) | (10) | `min Z = α C_max + β ∑_w u_w + γ ∑_{i,w} (1 - q_iw) x_iw + δ ∑_p T_p` | `optimizer.py` L352–368; `validator.py` L285–312 | Baseline versioned `paper_eq20_v1`. Normalized weights (`α,β,γ,δ ≥ 0, ∑ = 1`) enforced by schema; mixed units (seconds vs unitless mismatch) documented. | Exact (`paper_eq20_v1`) |
| (21)–(22) | (11) | `s_i = s_i^actual`, `x_iw = x_iw^actual ∀ i ∈ T^done ∪ T^active` at `t_0` | `optimizer.py` L199–202, L231–234; `scheduling.py` L299–328, L487–505; `replanning.py` L483–560 | Completed/active tasks require explicit `actual_start_time` and `worker_id`. Original duration `d_i` retained (remaining work duration not modeled). | Implemented with assumption |
| (23)–(24) | (12) | `v_iw ≥ x_iw - x_iw^prev`, `v_iw ≥ x_iw^prev - x_iw`, `v_iw ≥ 0 ∀ i ∈ T^rem` | `optimizer.py` L337–350; `validator.py` L279–284 | Variables created when `previous_assignments` supplied; absent from `paper_eq20_v1` objective (`λ = 0`), weighted by `λ` in `paper_eq20_v1_with_reassignment_penalty_v1`. | Exact (+ optional extension) |
| (25) | (13) | `Φ_feas = (N_feasible / N_total) × 100%` | `evaluation/metrics.py:feasibility_rate` | Excludes manual overrides; solver infeasible runs with no incumbent have no candidate (`undefined` when `N_total = 0`). | Exact |
| (26) | (13) | `U_bar = (1/|W|) ∑_{w ∈ W} u_w` | `evaluation/metrics.py:workload_imbalance_deviation` | Computed in integer seconds and divided by `3600` to return hours; `|W|` includes all workers in snapshot. | Exact |
| (27) | (14) | `Θ_tard = ∑_{p ∈ P} (T_p / D_p)` | `evaluation/metrics.py:portfolio_tardiness_ratio` | Sum of per-project ratios (`τ_p / D_p`); nonpositive `D_p` returns `undefined`. | Exact |
| (28) | (14) | `η_replan = (1 / (|T^rem| · |W|)) ∑_{i ∈ T^rem} ∑_{w ∈ W} v_iw` | `evaluation/metrics.py:reassignment_nervousness` | Assignment-vector Hamming distance over `T^rem × W`; a single task worker-switch flips 2 entries. Empty `T^rem` or `W` returns `undefined`. | Exact |
| Text §VIII-C-5 | Text §5.1.3 | `L_r`: elapsed time from webhook detection to validated schedule | `evaluation/metrics.py:replanning_latency`; `monitoring.py` + `replanning.py` | Monotonic `perf_counter_ns()` from event/revision detection through independent validation; `None` / `missing` if no validated schedule is produced. | Exact |

---

## 2. Paper-Faithfulness Classification (Audit 2)

### A. Features Implemented Exactly as Specified
- Single-worker non-preemptive task assignment, hard skill proficiency threshold (`A_wk ≥ r_ik`), strict precedence DAG + cycle detection, release times, worker non-overlap, discrete worker availability intervals, aggregate capacity bounds `L_w ≤ H_w`, linearized workload deviation `u_w = |L_w - L_bar|`, soft project tardiness `T_p = max(0, C_p - D_p)`, and portfolio makespan `C_max`.
- Multi-objective baseline `paper_eq20_v1` solved deterministically with Google OR-Tools CBC.
- Single active LLM provider selected at startup (`LLM_PROVIDER=gemini` or `ollama`); only that provider is initialized.
- Structured JSON extraction from unstructured PRD text / PDFs with strict Pydantic validation, provenance (`explicit`, `inferred`, `unknown`), bounded retries, and human clarification questions on missing attributes.
- Stateful LangGraph orchestration pausing at `human_approval` before any schedule becomes approved, plus conflict escalation (`needs_intervention`) on infeasibility or validation failure.
- Event-driven dynamic replanning freezing `T^done ∪ T^active` to `(x_iw^actual, s_i^actual)` while retaining prior schedule versions until approval.
- All five evaluation metrics (`Φ_feas`, `U_bar`, `Θ_tard`, `η_replan`, `L_r`) and heuristic/ablation baselines (`fcfs`, `earliest_deadline_first`, `greedy_skill_based`, `without_workload_balancing`, `without_skill_compatibility`, `without_stability_extension`).

### B. Features Implemented with Explicit Assumptions
1. **Cosine Compatibility Domain (`q_iw`)**: Paper Eq. (6) expects `q_iw ∈ [0, 1]` from vector cosine over `R^q`. Implementation computes `c ∈ [-1, 1]` as the mean of per-requirement max cosine similarity over 384-d `all-MiniLM-L6-v2` skill embeddings (`matching.py`), then applies `q_iw = (c + 1) / 2` (`null → 0.0`) in `scheduling.py`.
2. **Time Discretization & Units**: Task durations (`Numeric(12,2)` hours) and worker capacities are converted to exact integer seconds; `s_i`, `C_p`, `C_max`, `T_p` are `IntVar` seconds relative to UTC `planning_start`. Date-only PRD deadlines map to `23:59:59 UTC`.
3. **Normalized Objective Weights**: Weights `α, β, γ, δ ≥ 0` are constrained to sum to `1.0` (`±1e-9`), though seconds (`C_max`, `u_w`, `T_p`) and unitless mismatch (`1 - q_iw`) are not dimensionally rescaled.
4. **Active Task Duration Retention**: Frozen active (`in_progress`) tasks retain their full original `d_i` because remaining-work duration is not modeled in the papers.
5. **Availability of Frozen Tasks**: Eqs. (14)–(16) apply to all `i ∈ T` including frozen tasks; therefore a worker whose past availability interval is later deleted or marked globally `unavailable` makes completed/active frozen tasks infeasible in `_preflight`.
6. **Evaluation Metrics Edge Cases**: `U_bar` divides by all workers `|W|` in the snapshot; `Θ_tard` is undefined if any `D_p ≤ 0`; `η_replan` measures binary vector Hamming distance (`2` per switched task).

### C. Features Implemented as Operational Extensions
1. **Optional Stability Penalty Extension (`paper_eq20_v1_with_reassignment_penalty_v1`)**: Adds `λ ∑ v_iw` to Eq. (20) (`λ = 0` by default) to preserve baseline faithfulness while supporting Report §5.1.3 stability ablations.
2. **Isolated Scenario Simulation**: `is_simulated=true` events run in an isolated in-memory SQLite clone (`replanning.py:_run_simulation`) without mutating canonical DB state.
3. **Human-Corrected PRD Graph Workflow**: `/api/prd/validate` and `corrected_task_graph` + `target_project_id` on `/api/workflows/start` allow human review/editing without re-invoking the LLM.
4. **Deterministic Schedule Series Versioning & Audit Log**: Series keyed by sorted project UUIDs, append-only versions, `AuditLog` entries, SHA-256 hashed references in `AgentExecution` / `WorkflowNodeLog`, and credential redaction.
5. **Cluster Bootstrap & Paired Permutation Statistics**: Deterministic instance-cluster confidence intervals and opt-in (`assume_independent_instances`) paired sign-flip permutation tests + Cohen's `dz`.

### D. Features Not Implemented
- **Enterprise Webhook Publishing**: No Jira/GitHub outbound publish endpoint or webhook client exists (`API_CONTRACT.md` deliberately omits a publish route; approval stops at `monitoring_handoff`).
- **Authentication & Authorization (RBAC)**: No auth tokens, user identity verification, or role permissions; `X-Actor` is caller-supplied and unauthenticated.
- **Soft-Constraint Relaxation on Infeasibility**: MILP infeasibility escalates directly to `needs_intervention` instead of silently relaxing constraints.
- **Algorithmic Fairness Constraints**: No overtime/stress repetition constraints beyond `∑ u_w`.
- **pgvector Similarity Query Execution**: `SkillEmbeddingCache` uses `Vector(384)` on PostgreSQL, but cosine similarity runs locally via `scikit-learn` rather than SQL `<=>` queries.
- **End-to-End LLM / Agentic Benchmark Runner**: Structured evaluation bypasses PRD parsing and LangGraph (`without_llm_parsing` and `without_agentic_orchestration` are recorded as `NOT_APPLICABLE`).
- **PSPLIB File Importer**: External instances must be converted by callers to `BenchmarkInstanceInput` JSON.
- **Live PostgreSQL & Live LLM Runtime Verification**: Automated test suite runs against SQLite (`InMemorySaver`) and mocked LLM/encoder providers (though `SentenceTransformerEncoder` and `AsyncPostgresSaver` implementations exist).

---

## 3. Unreconciled Differences Between `Conference_Paper.pdf` and `Preliminary_Report.pdf`

| Topic | `Conference_Paper.pdf` | `Preliminary_Report.pdf` | Codebase Resolution |
|---|---|---|---|
| **Reassignment penalty in objective** | Eq. (20) has **no** `v_iw` term, even though §III-F prose says reassignment changes are penalized via `v_iw` in (23)–(24). | §5.1.3 Eq. (10) matches Eq. (20), and prose after Eq. (12) explicitly introduces a weighted sum of `v_iw` as notation for the paper's penalty. | Keeps `paper_eq20_v1` exact (no `v_iw` term) and exposes `paper_eq20_v1_with_reassignment_penalty_v1` separately (`λ ≥ 0`, default `0`). |
| **Algorithm Fig. 2 vs Eq. (20)** | Fig. 2 line 11 writes `min α C_max + β ∑ u_w - γ ∑ Sim(r_i, A_w) x_iw` (omits `δ ∑ T_p` and uses `-Sim` instead of `1 - q_iw`, differing by constant `γ|T|`). | §5.1.4 Algorithm line 5 references Eq. (10) directly (`+ γ ∑ (1 - q_iw) x_iw + δ ∑ τ_p`). | Implements full Eq. (20) / Report Eq. (10) including `δ ∑ T_p`. |
| **Tardiness notation** | Uses `T_p` (Eqs. 10–11, 20, 27). | Uses `τ_p` (Eqs. 5, 10, 14), noting `T_p` in the paper. | Backend uses `tardiness_seconds`. |
| **`U_bar` denominator** | Eq. (26) writes `(1/|W|) ∑ u_w`, text says "all active workers". | Eq. (13) writes `(1/|W|) ∑ u_w`, Table 4.1 says "all active workers". | Uses full workforce `|W|` matching the algebraic formula; documented in `EQUATION_TRACEABILITY.md`. |
| **Parser cycle/failure handling** | §VIII-A: parser failure leads to a question from a human. | §5.1.2: parser output is rejected and a question is sent to a person. | Cycles route to `rejected` (`TASK_GRAPH_CYCLE`); missing attributes route to `awaiting_clarification` with human questions. |
| **Soft-constraint relaxation** | §VIII-A mentions soft-constraint relaxation policy for MILP infeasibility. | §5.1.2 & §5.1.4 line 10: relax soft constraints and re-solve, then escalate if still infeasible. Neither document defines which constraints or penalties. | Not implemented; hard constraints are never silently relaxed. Infeasibility escalates directly to `needs_intervention`. |
| **Experimental claims** | §IX states empirical benchmarking is future work. | Abstract & §5.5 explicitly claim no experimental results; specify ablations (`without_llm_parsing`, `without_agentic_orchestration`, stability, policy). | Structured scheduler evaluation is implemented; LLM/LangGraph ablations are marked `NOT_APPLICABLE`. |
