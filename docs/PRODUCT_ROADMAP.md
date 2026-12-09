# FairTriage Product Roadmap

Status key: [x] done, [~] in progress, [ ] not started.
Honesty rules from the README (disclaimer, limitations) apply to every phase.

## Track A: course discussion
- [x] Core, CI, workbench, /demo page, README Quick start, fresh-clone test
- [~] Slides (6 to 8), timed rehearsal, fallback screenshots

## Track B: product (branch `product`, master stays demo-safe)
- [ ] M1 Foundation: ADR 0011 (dependencies allowed outside the core), apps/ layout,
      OpenAPI contract, SQLite experiment store, background benchmark jobs
- [ ] M2 Scenario builder: edit hospitals, ambulances, casualties; what-if controls;
      versioned JSON import and export
- [ ] M3 Policy lab: many policies on one scenario, intervals, saved reproducible
      experiments, HTML or PDF report
- [ ] M4 Explainability: trace viewer, "why not" view, timeline, real routes on the map
- [ ] M5 Realism: Phase 5 dynamic scenarios, Phase 3 experimental harm model
      (marked experimental), Phase 4 fairness-aware allocator (measured first)
- [ ] M6 Grounding: real road network for one city, public hospital data,
      expert review, comparison with a published tool
- [ ] M7 Polish: Docker, e2e tests, accessibility, Arabic and English,
      landing page, demo video, competition package

## Rules
- The core stays free of runtime dependencies; the architecture test guards it.
- No medical benefit is claimed without a harm model and clinical review.
- Every claim in a slide or a README comes from a command that was run.
