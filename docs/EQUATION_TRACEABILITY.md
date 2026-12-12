# Equation-to-Code Traceability

**Status:** Equations (1)–(24) and the preliminary-report evaluation metrics are implemented for structured scheduling trials. The original Equation (20) remains the baseline; an optional, separately versioned reassignment-penalty extension uses the existing Equations (23)–(24) change variables.  
**Primary source:** `Conference_Paper.pdf`, Section III, equations (1)–(28).  
**Cross-check:** preliminary report Section 5.1.3, equations (1)–(14), and Appendix A.

## Notation used below

`P`: projects; `T`: all portfolio tasks; `W`: workers; `S`: skills; `E`: precedence arcs; `d_i`: task duration; `r_ik`: required skill level; `a_i`: release time; `D_p`: deadline; `A_w`: worker skills; `H_w`: capacity; `x_iw`: binary worker assignment; `s_i`: task start; `C_p`: project completion; `C_max`: portfolio makespan; `T_p`: project tardiness; `q_iw`: soft compatibility; `u_w`: workload deviation.

## Source equation mapping

| Paper equation | Meaning and code responsibility | Status / verification |
|---|---|---|
| (1)–(3) | Binary assignment `x_iw`; nonnegative task start `s_i`; nonnegative portfolio makespan `C_max`. | Implemented as binary/integer CBC variables in `backend/app/scheduling/optimizer.py`. Time is represented as whole seconds from a timezone-aware planning origin. |
| (4)–(5) | Compute hard skill eligibility `e_iw` from all required levels and constrain `x_iw <= e_iw`. | Implemented by required skill-ID/proficiency comparisons in the optimizer; the independent validator repeats the check. No cosine score can make an ineligible worker assignable. |
| (6) | Cosine compatibility `q_iw = (r_i · A_w) / (||r_i|| ||A_w||)`. | The matching subsystem computes raw cosine in `[-1,1]` and aggregates per requirement as documented in [API_CONTRACT.md](./API_CONTRACT.md). The user-approved scheduling interpretation is `q=(c+1)/2`, with undefined/null cosine mapped to `0`, so objective `q` lies in `[0,1]`. This affine conversion is an explicit operational reconciliation because matching's raw cosine domain differs from the paper's stated `q∈[0,1]`; it is not attributed to the paper. |
| (7) | `sum_w x_iw = 1` for every non-cancelled task. | Implemented as an exact-one constraint and independently validated. Tasks are non-preemptive and single-worker. |
| (8)–(9) | Precedence `s_j >= s_i + d_i`; release `s_i >= a_i`. | Implemented in seconds; absent task releases map to the planning origin. The dependency graph is cycle-checked before solving and independently by the validator. |
| (10) | `C_p >= s_i + d_i` for every task in project `p`. | Implemented; projects with no active tasks have completion at the planning origin. |
| (11) | `C_max >= C_p`; nonnegative tardiness `T_p >= C_p-D_p`, `T_p >= 0`. | Implemented, with deadline tardiness as a soft objective term. No hard deadline constraint is added. |
| (12)–(13) | Worker-specific non-overlap disjunction using an ordering binary and big-M, active only when both tasks are assigned to that worker. | Implemented for every relevant task pair/worker. Pair-specific M is derived from each task's bounded start intervals and duration rather than using an arbitrary global constant. Validator independently checks interval overlap. |
| (14)–(16) | Availability interval selectors with `sum_b y_iwb = x_iw`; selected interval bounds the task start and finish. | Implemented; each task must fit wholly in one `available` interval. Intervals are half-open in practice: a task may finish exactly at interval end and consecutive tasks may share an endpoint. |
| (17) | `L_w = sum_i d_i x_iw`, `L_w <= H_w`. | Implemented with duration and capacity converted from hours to exact integer seconds. Calendar availability is an additional independent restriction. |
| (18)–(19) | `u_w >= L_w-L_bar`, `u_w >= L_bar-L_w`, where `L_bar = sum_i d_i / |W|`. | Implemented, and the objective minimizes the weighted sum of `u_w`. The independent validator recomputes the sum of absolute workload differences. The denominator is all workers in the shared workforce, including workers with zero assigned load. |
| (20) | `min Z = α C_max + β Σ_w u_w + γ Σ_i Σ_w (1-q_iw)x_iw + δ Σ_p T_p`. | Implemented as objective identifier `paper_eq20_v1`. API inputs require nonnegative `α,β,γ,δ` summing to one, as the user-selected operational meaning of “normalized.” This requirement does not dimensionally normalize seconds versus a unitless mismatch term; exact weights are stored with each schedule. Independent validator recomputes each objective component. **There is no reassignment/stability term in this objective.** |
| (21)–(22) | During replanning, fix completed/active task start and worker assignment to explicitly supplied actual values. | Implemented using required `frozen_tasks` snapshots containing task, worker, status, and actual start. The existing full task duration is retained; actual remaining-work duration/event semantics are not supplied by the paper and remain an operational limitation. Frozen starts before the planning origin are rejected. |
| (23)–(24) | For remaining tasks, `v_iw >= x_iw-x_iw_prev`; `v_iw >= x_iw_prev-x_iw`; `v_iw >= 0`. | Implemented when previous assignments are supplied. The bounded `[0,1]` continuous variable is sufficient for these differences of binary variables. It is absent from baseline Equation (20). The optional objective extension adds `λ Σ_i,w v_iw`; the validator independently recomputes that contribution and reports the vector-change count. |

## Critical stability finding

The paper's prose says reassignment changes are “penalized,” and later describes low-nervousness replanning, but its explicit objective (20) includes only makespan, workload deviation, skill mismatch, and tardiness. Variables `v_iw` and their lower bounds appear after the objective in (23)–(24), with **no stability term added to (20)**. The preliminary report explicitly introduces a stability weight in its prose as notation for the penalty described in the survey; that is an **operational extension**, not a term in the paper's stated objective. The implementation therefore preserves `paper_eq20_v1` unchanged and optionally exposes `paper_eq20_v1_with_reassignment_penalty_v1`, adding `λ Σ_i,w v_iw`. The weight defaults to zero and the formulation/weight are stored with the schedule. Because a task worker-switch changes two entries in the assignment vector, this extension's vector-change count must not be mislabeled as the number of tasks switched.

## Event-driven operational extension

The event/replanning APIs and their monitoring rules are operational capabilities, not additional equations from the conference paper. Events are persisted and assessed; impacted live events enter matching, the paper scheduler, independent validation, and human approval. Completed and active tasks are frozen to actual worker/start inputs, and a rejected or infeasible candidate cannot supersede the prior approved schedule. Simulated events are explicitly marked and solved against an isolated in-memory copy. Replanning results report assignment changes and start-time changes separately; completion status and worker workload changes are not conflated with either comparison.

## Evaluation equation mapping

| Paper equation | Metric | Implementation contract / caveat |
|---|---|---|
| (13), feasibility: `(N_feasible / N_total) × 100%` | `feasibility_rate` | Pooled numerator/denominator are summed before aggregation. Invalid generated candidates count in `N_total`; manually overridden schedules are excluded. An infeasible solver run with no incumbent has no generated candidate. No candidate means `undefined`, not zero. |
| (13), `Ū = (1/|W|) Σ_w u_w`; report Eq. (9), `L̄ = (1/|W|) Σ_i d_i` and `u_w = |L_w - L̄|` | `workload_imbalance_deviation` | Returns mean absolute deviation in **hours**. Values enter as integer seconds and are divided by 3600 after the formula. `W` is every worker in the problem snapshot, including unavailable or zero-load workers, following the equation's `W`. The metric table's phrase “active workers” is ambiguous, so this population interpretation is explicit. Empty workforce is `undefined`. |
| Table 4.1 and (14), `Θ_tard = Σ_p (τ_p / D_p)` | `portfolio_tardiness_ratio` | Sum of **per-project ratios**, not ratio of sums. `D_p` and `τ_p` are seconds relative to planning start, so the ratio is unitless. Missing project tardiness is `missing`; a nonpositive deadline offset is `undefined`, never zero. |
| (14), `η_replan = [Σ_i∈T_rem Σ_w v_iw] / (|T_rem| |W|)` | `reassignment_nervousness` | Computes assignment-vector Hamming distance divided by the exact paper denominator. A worker switch changes two binary entries; a start-time-only change does not change `v_iw`. Empty remaining-task set or workforce is `undefined`. |
| Text after (14), event detection to independently validated revised schedule | `replanning_latency` | Uses `perf_counter_ns()` and returns milliseconds. The measured interval covers revision-input processing, solving, and independent validation. Synthetic/imported cases do not model network/webhook queueing or live service overhead. A schedule that never validates has no latency value. |

`backend/app/scheduling/validator.py` remains the authority for candidate feasibility; metric functions do not infer feasibility from solver status alone. Trial rows distinguish `computed`, `undefined`, and `missing`, retain reasons, and preserve solver/validation outcomes.

## Statistical and scenario contracts

- Repeated executions reuse the same deterministic test instances and seed; repetition is not a new random sample. Synthetic data is explicitly labeled and never reported as real-world evidence. Imported benchmark instances must be converted to `SchedulingProblemSnapshot` with compatible durations, release/deadline offsets, skills, availability, capacities, and precedence semantics.
- Mean, sample standard deviation, min, and max are returned for computed values. Confidence intervals use deterministic instance-cluster bootstrap resampling and are omitted with fewer than two distinct instance clusters. Feasibility intervals resample pooled numerator/denominator counts.
- A paired sign-flip permutation test and Cohen's `dz` effect size are opt-in through `assume_independent_instances`; they require at least five matched distinct instances with equal dataset fingerprint/seed, objective weights, solver settings, extension settings, embedding metadata, and prompt configuration. Repetitions are averaged within each instance before testing. The opt-in asserts independent sampling units, and the test states its sign-flip-exchangeability assumption. This is not evidence of generalization or causality.
- FCFS, EDF, greedy skill-based, objective ablations, and the proposed OR-Tools scheduling core pass candidates through the same independent hard-constraint validator. `without_workload_balancing` and `without_skill_compatibility` set the selected objective component weight to zero and proportionally renormalize remaining weights; the altered values are stored. The stability baseline sets the extension weight to zero.
- Current instances are structured and include compatibility values. `proposed_hybrid` therefore exercises the OR-Tools scheduling core and independent validator only. Parser and LangGraph orchestration ablation trials are explicitly `NOT_APPLICABLE`; selected provider/model are metadata only, and no Gemini-versus-Ollama performance claim is supported.

## Objective scaling and model fidelity

The objective combines time-valued makespan, workload deviation, unitless mismatch, and time-valued tardiness. The request contract requires weights summing to one but does not define unit normalization or select recommended values. Therefore each experiment must record the exact weights and cannot claim cross-dataset comparability without a justified policy. The solver objective must not silently add fairness, overtime, priority, or stability penalties absent from (20).

## Required mathematical tests

Before calling an implementation research-grade, test: eligibility and assignment; precedence and release; project completion/tardiness; both non-overlap orderings; availability-interval selection; workload capacity; objective-component values; fixed completed/active assignments; and a known infeasible instance. Independently validate every returned schedule and compare small instances with hand-computable expected results.
