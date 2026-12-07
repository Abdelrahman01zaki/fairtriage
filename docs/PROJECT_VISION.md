# FairTriage — Project Vision & Charter

## 1. Official Product Identity

**FairTriage is an Explainable, Fairness-Aware Emergency Resource Allocation and Simulation Platform for Mass-Casualty Incidents (MCIs).**

It is a research, simulation, benchmarking, and training platform for investigating how limited emergency resources—ambulances, hospital beds, and clinical specialties—can be allocated under clinical priorities, uncertainty, time constraints, and resource scarcity.

### What FairTriage Is NOT

- **Not an autonomous medical decision-maker:** It never makes or executes clinical triage or dispatch decisions on real patients.
- **Not a replacement for clinicians or emergency commanders:** It is a decision-support, policy-evaluation, and training tool subject to expert medical and operational judgment.
- **Not merely a dashboard or visualization project:** Any future analytical workbench must rest on validated simulation, allocation, and statistical foundations.
- **Not merely a collection of classical AI algorithms:** Foundational search and CSP modules in `src/ai_intelligence_lab/algorithms/` remain preserved as educational origins, while FairTriage's core focus is emergency resource allocation and fairness evaluation.
- **Not clinical proof from synthetic scenarios:** Synthetic benchmark results map where policy behaviors diverge; they do not establish real-world clinical efficacy without a validated harm model, real incident data, and clinical review.

## 2. Intended Users and Stakeholders

- **Primary users (research & evaluation):** Operations research (OR) and AI researchers, EMS policy analysts, and simulation engineers designing, auditing, and stress-testing allocation and dispatch policies.
- **Secondary stakeholders (decision-support & training):** Emergency medical directors, dispatch supervisors, and triage educators inspecting policy trade-offs and counterfactual scenarios.

## 3. Core Decisions Supported

- **Clinical prioritization rules:** Comparing severity-ordered rules (such as START) against resource-aware and baseline rules (such as FIFO).
- **Ambulance dispatch and repositioning:** Evaluating nearest-ambulance routing and post-delivery repositioning (`return_to_base`, `stay_at_hospital`, `adaptive`) under contention.
- **Hospital destination allocation:** Balancing proximity, bed capacity, specialty matching, and preservation of scarce specialty units.
- **Equity-efficiency-safety trade-offs:** Measuring how policies affect served fractions, unserved counts, wait distributions, time to definitive hospital care, and (in later phases) expected clinical harm.

## 4. Engineering Principles

1. **Strict layer separation:** Keep domain models, allocation algorithms, simulation, evaluation, and presentation decoupled.
2. **Lightweight deterministic core:** Keep the core Python engine minimal, explicit, and deterministic given inputs and seeds.
3. **Justified dependencies:** Maintain zero runtime dependencies in the core unless an optional dependency delivers clear, measured value.
4. **Reproducibility by construction:** Track explicit scenario specifications, seeds, policy configurations, schema versions, and experiment digests.
5. **Structured decision traceability:** Record chosen actions, rejected alternatives, active constraints, and human-readable explanations.
6. **Swappable, independently testable policies:** Keep priority rules, allocators, and repositioning policies behind clean interfaces.
7. **Evidence-gated complexity:** Never add simulation or algorithmic complexity without a concrete research question or engineering justification.
8. **Deliberate backward compatibility:** Version serialized records explicitly and document schema or benchmark digest changes in Architecture Decision Records (`docs/adr/`).
9. **No premature restructuring:** Preserve the current `ai_intelligence_lab` package name and stable educational modules until core research capabilities stabilize.
10. **Metric integrity:** Never silently alter the mathematical meaning of existing metrics or override clinical priority semantics.

## 5. Official Development Roadmap

For current module implementation status, see [ARCHITECTURE.md](ARCHITECTURE.md). For research hypotheses, baselines, and evaluation rules, see [RESEARCH_PLAN.md](RESEARCH_PLAN.md).

| Phase | Title | Scope & Gate | Status |
|---|---|---|---|
| **Phase 0** | Project Charter and Research Foundation | Establish authoritative vision, research plan, architecture mapping, and ADRs without altering `src/` or `tests/`. | **Done** |
| **Phase 1** | Fairness Measurement and Benchmarking | Standardize `< 2` observation Gini semantics, add `category_gini` / `category_horizon_gini` extractors and pair-coverage reporting, and record updated benchmark digests in an ADR. | **In progress** |
| **Phase 2** | Decision Traceability and Dispatch Architecture | Pass decision-time wait and pickup context cleanly, capture structured simulation decision traces, diagnose the `optimal < greedy` benchmark cells, and address single-step dispatch myopia. | **In progress** (decision traces and an optional bed stay are in, ADR 0007 to 0009; `optimal < greedy` was diagnosed on one seed only; pickup context and dispatch myopia are open) |
| **Phase 3** | Clinical Harm Modeling and Safety Constraints | Introduce literature-grounded (or explicitly marked experimental) time-dependent harm curves, clinical safety bounds, and `time_to_hospital` outcome evaluation. | **Planned** |
| **Phase 4** | Fairness-Aware Allocation Policies | Design and evaluate priority-preserving fairness-aware allocators (balancing vertical equity, horizontal equity, and efficiency without Goodhart gaming). | **Planned** |
| **Phase 5** | Dynamic Scenarios and Robust Evaluation | Add correlated arrival times, dynamic road closures, multi-incident coordination, published policy baselines, and cross-environment reproducibility locks. | **Planned** |
| **Phase 6** | Analytical Workbench and Product Consolidation | Consolidate CLI/API packaging (including evaluating the `fairtriage` package transition) and build an analytical workbench consuming core simulation traces. | **In progress** (a local workbench exists; packaging is open) |

## 6. Authoritative Documentation Map

- [README.md](../README.md) — Public entry point, medical disclaimer, quickstart, and current prototype results.
- [docs/PROJECT_VISION.md](PROJECT_VISION.md) — Official product identity, principles, and phased roadmap.
- [docs/RESEARCH_PLAN.md](RESEARCH_PLAN.md) — Research questions, equity definitions, hypotheses, evaluation protocol, and literature backlog.
- [docs/ARCHITECTURE.md](ARCHITECTURE.md) — Target layers mapped to repository modules, dependency boundaries, and implementation status.
- [docs/adr/](adr/) — Point-in-time architectural decisions, measured limits, and reproducibility records (`0001`–`0009`).
