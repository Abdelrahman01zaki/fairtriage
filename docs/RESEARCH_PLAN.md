# FairTriage — Research Plan & Evaluation Protocol

## 1. Central Research Question

*How can sequential emergency resource allocation policies reduce unjustified waiting-time inequality within comparable clinical-priority groups while respecting clinical safety constraints, resource suitability, hospital capacity, and overall service outcomes?*

## 2. Fairness & Equity Framework

FairTriage explicitly separates three distinct objectives that must not be conflated:

1. **Vertical equity:** Respecting clinically meaningful differences in urgency and expected benefit (for example, prioritizing `RED` over `GREEN` casualties). Equal treatment of unequal clinical needs—such as pure `fifo` under scarce beds—is **not** fair.
2. **Horizontal equity:** Avoiding unjustified waiting-time or access disparities among casualties with comparable clinical priority and resource needs.
3. **Operational efficiency:** Maximizing effective service delivery (served counts, timely hospital arrival, utilization of scarce specialty capacity) under resource constraints.

### Role and Limits of the Gini Coefficient

- **Gini is descriptive, never a standalone optimization objective.** Optimizing raw Gini directly can produce perverse policies (for example, artificially delaying fast-to-serve casualties to match delayed peers, or achieving `gini = 0.0` at a simulation horizon when *all* casualties in a category remain unserved).
- **Within-category only:** FairTriage measures Gini strictly *within* each START category, because wait differences *between* categories are clinically intended.
- **Multi-metric requirement:** Every Gini comparison must be interpreted alongside `served_fraction`, `unserved` counts, tail waits (`worst_wait`), `time_to_hospital`, valid-pair coverage, and—once introduced in Phase 3—clinical harm.
- **Never sacrifice justified clinical priority:** A higher-acuity patient's clinically justified priority must never be degraded merely to improve a statistical fairness score.

## 3. Current Empirical Baseline (Implemented & Verified)

As documented in [ADR 0003](adr/0003-benchmark-results-scope-and-limits.md) and [ADR 0004](adr/0004-what-reproducible-means-for-the-benchmark.md), the repository currently implements:

- **Paired benchmark grids:** `grid` (2 policies: `greedy`, `greedy_fifo`) and `grid_specialty` (4 policies: `greedy`, `greedy_fifo`, `optimal`, `optimal_fifo`) across 36 synthetic cells (`b{1..4}_a{2,3,6}_w{0,60,240}`) and 1,000 seeds per cell.
- **Wait conservation property (verified in `tests/unit/fairtriage/simulation/test_priority_conservation.py`):** Without specialty needs, changing the priority rule (`by_urgency` vs. `fifo`) moves waiting time between categories without changing total waiting time across all casualties. With specialty needs (`special_need_share > 0`), total waiting time can differ.
- **Known baseline limitations:**
  - `ScenarioSpec` draws casualty `category` independently of `reported_at`, making `fifo` behave like random order with respect to severity.
  - No time-dependent clinical harm model exists yet, so no claim of clinical benefit is made ([ADR 0003](adr/0003-benchmark-results-scope-and-limits.md#L78-L81)).
  - In `runs/spec1000_summary.txt`, `optimal` trailed `greedy` on `RED` served fraction in a small fraction (`0.001`) of seeds in `b3_a2_w240` and `b3_a3_w240`; the cause has not yet been investigated.
  - Fairness metrics are currently computed post-hoc (`fairness_report`, `horizon_fairness`) and are not yet exposed in `benchmark/comparison.py` or used inside any allocator.

## 4. Research Hypotheses (Proposed for Phases 1–5)

- **H1 (Diagnostic measurement, Phase 1–2):** Proposed benchmark extractors—`category_gini` (transported-only waiting-time inequality) and `category_horizon_gini` (waiting-time inequality across all casualties up to a fixed evaluation horizon, including unserved casualties)—together with pair-coverage reporting help expose when transported-only metrics mislead by excluding unserved casualties. Pair-coverage reporting reveals how many paired observations are valid, excluded, or missing, but does not by itself solve informative censoring or eliminate selection bias. `category_horizon_gini` is not a complete or sufficient fairness measure and must be interpreted alongside `served_fraction`, `unserved` counts, and tail waiting times (`worst_wait`).
- **H2 (Dispatch coupling, Phase 2):** Resolving `_plan()`'s single-casualty extraction and incorporating decision-time wait and ambulance travel context may reduce, explain, or help diagnose the observed regressions where `optimal_allocate` underperforms `greedy_allocate` in `runs/spec1000_summary.txt`. Such regressions may have multiple causes, and improved dispatch coupling does not guarantee that `optimal_allocate` will outperform `greedy_allocate` in every scenario. Comparisons must use identical scenario specifications and seeds and be analyzed through decision-level evidence rather than aggregate metrics alone.
- **H3 (Priority vs. specialty delay trade-off, Phase 3):** Under what conditions does preserving specialty capacity justify additional delays for other casualties, while respecting clinical priority and safety? A clinically meaningful delay threshold cannot be inferred or claimed as clinically valid from synthetic simulations alone; any candidate threshold must either be supported by reviewed, applicable literature or be explicitly labeled as an experimental parameter requiring domain-expert review, with sensitivity analysis conducted across plausible experimental values.
- **H4 (Fairness-aware allocation, Phase 4):** Within-tier wait-aging or convex/min-max delay objectives reduce intra-category wait inequality (`category_horizon_gini` and tail waits) while maintaining `RED` `served_fraction`—evaluated either under **strict non-degradation** (no observed reduction in `RED` `served_fraction`) or under **non-inferiority** (any reduction remaining within a pre-specified, justified margin). No numerical margin is assumed here; any margin must be justified before confirmatory experiments, and where no defensible margin exists, observed differences and uncertainty must be reported transparently rather than claiming non-inferiority. Expected clinical harm must be retained as a separate outcome whenever a defensible harm model becomes available.
- **H5 (Dynamic repositioning, Phase 5):** Controlled comparison and ablation experiments can isolate the separate effects of multi-incident arrivals, road closures or network disruptions, and repositioning policy choice across `adaptive`, `return_to_base`, and `stay_at_hospital`. An observed improvement may only be attributed to `adaptive` repositioning when the experimental design isolates those factors, and existing single-incident results do not establish future multi-incident performance.

## 5. Baselines and Evaluation Protocol

### Reference Baselines
- **Implemented:** `greedy` (START urgency + greedy hospital choice), `greedy_fifo` (FIFO + greedy), `optimal` (START urgency + exact min-cost flow), `optimal_fifo`.
- **Planned:** Within-tier wait-aged / Rawlsian min-max baseline (Phase 4); resource-based prioritization baseline inspired by Mills, Argon, & Ziya (2013) (Phase 3/5); offline hindsight upper bound for quantifying the cost of online uncertainty (Phase 5).

### Evaluation Standards
- **Paired comparisons & statistical interpretation:** Policies run on identical `(ScenarioSpec, seed)` pairs via `paired_differences` and percentile bootstrap intervals (`min_pairs >= 100`, implemented in [stats.py](../src/ai_intelligence_lab/fairtriage/benchmark/stats.py)). The `min_pairs >= 100` threshold is an operational minimum used by the current benchmark protocol, not a universal guarantee of statistical power or sufficient evidence; appropriate sample size depends on outcome variability, expected effect size, desired statistical precision or power, and experimental comparison structure.
- **Pair-coverage reporting & four-state value discipline:** Every paired metric comparison can report total expected scenario-seed pairs, record coverage, valid metric pairs, valid-pair coverage, and metric validity given complete records. The three benchmark grids accept an explicit seed manifest through the `--seeds` summarize option or the programmatic `expected_seeds` argument; when no manifest is supplied, expected denominators and ratios remain unavailable. FairTriage distinguishes four states explicitly: **missing** (absent record or `None` metric), **undefined** (`None` for empty-denominator ratios such as `CategoryFairness.served_fraction` with zero total casualties or absent triage-error class denominators), **invalid** (non-finite or non-contract values, rejected on JSON/JSONL I/O and counted separately in `pair_coverage`), and **measured zero** (`0.0` from a valid non-empty observation). Overflowed paired differences mark grid cells `"unavailable"` rather than being silently dropped, and non-representable sums/products raise `OverflowError`. Estimates computed only over valid pairs remain susceptible to selection bias whenever missingness is informative.
- **Time-quantity separation:** Never conflate ambulance pickup wait (`Transport.waited`), hospital delivery time (`Transport.time_to_hospital`), and horizon-capped wait (`waits_to_horizon`).
- **Sensitivity and ablations:** Future studies must vary `horizon`, `report_window`, scarcity ratios, specialty shares, and category-arrival correlation, and ablate priority rules, allocators, dispatch coupling, and repositioning independently.
- **Exploratory vs. confirmatory discipline:** Multi-cell grids remain exploratory maps of effect regions unless multiplicity adjustments or pre-registered confirmatory designs are introduced ([ADR 0003](adr/0003-benchmark-results-scope-and-limits.md#L44-L45)).

## 6. Literature Backlog & Clinical Integrity

> **Important:** The literature areas below form an **explicit research backlog**. Aside from the project's existing citation to Mills, Argon, & Ziya (2013) in `README.md`, these sources have **not yet been systematically reviewed, validated, or adopted** in code. No claim of clinical validity or algorithmic novelty may be made until this review is completed and documented.

### Research Backlog to Survey Before Phase 3–4 Design
1. **Resource-based MCI prioritization:**
   - Mills, A. F., Argon, N. T., & Ziya, S. (2013). *Resource-Based Patient Prioritization in Mass-Casualty Incidents*. Manufacturing & Service Operations Management, 15(3), 361–377 (already cited in `README.md`; formal model assumptions and survival curves remain to be audited for FairTriage).
2. **Equity-efficiency trade-offs in EMS location and dispatch:**
   - Literature on balancing mean/expected response time against worst-case wait, coverage equity, and ambulance repositioning.
3. **Integrated casualty prioritization and hospital selection:**
   - Operations research models coupling triage priority, ambulance routing, and hospital specialty/bed capacity constraints.
4. **Online ambulance routing and dispatch under incomplete information:**
   - Dynamic/stochastic dispatch under evolving arrivals and network disruptions (road closures).
5. **Clinical triage guidance and MCI standards:**
   - World Health Organization (WHO) Mass Casualty Management guidelines and Mass Casualty Incident Initial Triage Tool (MC-IITT) guidance, alongside START limitations.

### Clinical Integrity Rules
- Treat START (implemented in [start.py](../src/ai_intelligence_lab/fairtriage/triage/start.py)) strictly as an **existing baseline**, not as universal clinical truth.
- Any clinical harm curves, survival-probability functions, triage reassessment transitions, or cross-category trade-off weights introduced in later phases must either cite reviewed literature or be labeled explicitly as **experimental assumptions requiring domain-expert review**.
