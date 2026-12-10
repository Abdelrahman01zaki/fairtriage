# 17. Comparison table, presets and verdict states

Status: proposed

## Context

The stored workbench summary (ADR 0010) holds one metric (red_served) and was built by an older
builder than the one in the repository: it records the sha256 of its input but not the builder's
code. A planner needs all four metrics per cell, because policies trade off against each other.
No new simulation is needed: the benchmark records already exist in runs/.

## Decision

1. A builder in tools/ reads runs/*.jsonl, calls the core summarize functions unchanged, and
   writes apps/api/fairtriage_api/data/comparison_table.json.
2. The file has two sections: cells (every comparison, cell and metric) and presets (five named
   entry points that reference cells by id). A preset is a starting point, never a typical
   result.
3. The manifest records: schema version; input file names, sha256, record counts and seeds;
   builder git commit when git is available; dirty flag; Python version; platform; min_pairs;
   resamples; search size (144 cells x 4 metrics); and, for comparison.py, stats.py, grid.py and
   grid_specialty.py, the path and the sha256 of the bytes after line endings are turned into LF
   (the rule is written in the manifest).
4. The dirty flag is computed from the working tree and ignores the output file and its sidecar.
   The committed table must say it was built from a clean tree.
5. The sha256 of the table is stored in a sidecar file next to it, never inside the table. A test
   checks that the table matches the sidecar.
6. Source guard: when the API loads the table it recomputes the four source hashes from the files
   it runs with and refuses to serve a table whose hashes differ. This needs no git. It is a
   tripwire for a stale builder; it does not cover the other modules the summarize code imports.
7. Every build re-checks red_served against the stored workbench JSON and fails on any mismatch.
8. Verdict states per metric, with no threshold: "no difference in these seeds" (both counts are
   exactly zero); "k favour A and none favour B" (and the mirror); "k favour A and m favour B".
   The interval and the mean are secondary. The direction (higher or lower is better) is stored
   per metric. A "mean and majority disagree" flag is computed by the builder.
9. The API reads only this file. It never imports the workbench.

## Tests

- Unit layer: the test generates its own records into a temporary directory with the core runner:
  a tiny spec, two cheap policies and 100 seeds, so that min_pairs stays at 100 and no test-only
  switch exists. It checks the builder, the verdict states, the flag and the manifest.
- Full layer: builds from runs/ and checks the input sha256 values, the red_served control and
  the five presets' numbers. It skips when runs/ is absent (it is ignored by git).
- A test checks the table against its sidecar, the source guard, and that the committed table was
  built from a clean tree.
- The builder is not part of the default test run when it takes about a minute (measured: about
  72 s for the four-metric table); it runs on request.

## Consequences

New files: the builder in tools/, its tests, the data file and its sidecar. The core and the
digests are unchanged. Any edit of the four guarded files makes the table stale until it is
rebuilt; that is intended.

## Not decided

- Median and quantiles of the paired difference (metrics layer, feature A).
- File size limits and schema evolution.
- The HTTP status when the source guard refuses to serve.
- Where the builder's tests live (pytest collects only tests/).
