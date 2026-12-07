# 10. A local workbench that only shows what the engine produced

Status: accepted

## Context

Results so far were read from JSON lines and terminal tables. Looking at one
incident, at the 36 cells of a grid or at one dispatch step needed a page. A
page can also mislead, by inventing numbers or by letting a picture say more
than the data does. ADR 0003 forbids saying that triage helps, and ADR 0004
defines what a repeatable result means for the benchmark.

## Decision

The workbench is the package `ai_intelligence_lab.workbench`. It uses the
standard library only and adds no runtime dependency.

- Nothing outside the package imports it.
  `tests/unit/test_workbench_isolation.py` checks this.
- `serialize.py` turns a scenario, a result and a decision trace into plain
  dicts. It adds no numbers.
- `api.py` holds `route(target)`, a pure function from a request target to a
  status and a dict. Routes: `/api/scenario`, `/api/simulate` and
  `/api/trace` (grid, cell, seed, policy and an optional `stay_minutes`), and
  `/api/grid`. Every value is checked against a fixed list: the grid is
  `plain` or `specialty`, the cell and the policy are the ones the benchmark
  grids define, the seed is up to six digits, and the stay is 30, 60, 120 or
  240 minutes. A repeated parameter is refused with 400. An unexpected error
  is answered with 500 and the name of its type, without its text.
- A simulation reply carries the sha256 of its own result, taken over JSON
  with sorted keys and no spaces.
- `build_summary.py` reads two saved grid runs and writes
  `data/grid_summary.json`, the paired summary of every cell and comparison.
  It names each run by file, sha256, record count and seed count. `/api/grid`
  serves that file, so the page never reads `runs/`, which is not in the
  repository.
- `server.py` is `http.server` bound to `127.0.0.1`. It answers GET only. It
  serves the page for `/` and `/index.html`, the API for `/api/...` and 404
  for anything else; no part of a request is used as a file path. Every reply
  carries a Content-Security-Policy that allows no outside source, `no-store`
  and `nosniff`.
- The page is one HTML file with its script and style inline, no build step
  and no library. It draws the map, the timelines and the heat map as SVG
  from the replies.
- The page shows a notice that the data is simulated and illustrative, not a
  real incident, and that this is not a medical device. It does not say that
  triage helps.
- `pyproject.toml` declares `static/index.html` and `data/grid_summary.json`
  as package data, and a test checks the declaration.

## Evidence

Measured for commit 62536ab (CI run 46, six jobs green; runs 44 and 45, for
032d070 and b5769de, were green too):

- 678 tests passed locally on that tree, with ruff, ruff format and
  `mypy --strict` clean. The two digests of ADR 0004 were last checked for
  032d070 (800 and MATCH twice). Later commits changed only `pyproject.toml`,
  tests, docs and the page.
- The saved summary names its sources, and was built with min_pairs
  100:
  grid3.jsonl: 72000 records, 1000 seeds
    3bbb2179cee1b055f038d699cf791bfd5b6e9b8a0bcd51acd699293807656313
  spec1000.jsonl: 144000 records, 1000 seeds
    6b14c08df4f5056ab0b3519cbf7a87ff54c16e2e870312a87fb3b38985b71f5d
- The first 300 records of each of those files carry the spec hash of a spec
  without a stay. The sentence on the page that the summary was made with no
  bed stay rests on that check, not on every record.
- Building the summary took 22 to 28 seconds. Two builds from the same files
  gave files that were identical byte for byte (checked for the first version
  of the builder).
- Specialty grid, cell b3_a2_w240, seed 131, optimal: the sha256 of the
  reply is
    28ceaded3ee7feb2e9cdff16dcee6c3a949f4282ea5a11076ec4beddf4c39a01
  and with a stay of 120 minutes
    de5be3769a695fc67a6e0af37a88e2feac38acd1d610c842ec5fdafa247a9d54
  The page showed the same value as the raw reply (compared by eye).
- A wheel built from 032d070 with `pip wheel . --no-deps` had 82 files, 5 of
  them in `workbench/`, and held neither `static/index.html` nor
  `grid_summary.json`. After the package data was declared (the tree later
  committed as 7d050ff) the wheel had 84 files and held both.

## Not measured

- The page in an automated browser test. It was looked at by eye in one
  browser; the tests read the page as text.
- Keyboard use, contrast, a screen reader and a small screen.
- Whether the Content-Security-Policy blocks anything. Only that the header
  is sent is tested. The policy allows inline script and style because the
  page is one file.
- Whether a drawing matches its data. The tests compare `route` with the
  engine and the server with `route`; nothing compares a chart with its
  reply.
- Several users, other computers or a network. The server is for one person
  on one computer.
- Installing the wheel in a clean environment and running the server from it.
  Only its file list was read.
- A summary built from runs made with a bed stay.

## Consequences

- Every number on the page is read from the engine or from the saved
  summary, and the summary names the runs it came from. A new benchmark run
  needs a new summary by hand; until then the page shows the old one with the
  old sha256.
- The heat map describes the simulated data. Its 36 cells are not corrected
  for many comparisons (ADR 0003, ADR 0009).
- The Bed stay setting changes the scenario replies but not the heat map.
- One seed on the page illustrates; it does not support a claim about a
  policy. The decision trace shows what the loop knew and what the allocator
  answered, not why it chose.
- The page and the API are for one person on one computer. Using them on a
  network would need a new decision.
