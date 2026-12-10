# 15. Stack for the API and the web application

Status: accepted

## Context

ADR 0011 puts code that needs dependencies under `apps/` and leaves the
choice of framework and front-end tools to a later ADR, made once the tool
versions are known and a first slice exists. Both now hold. The machine has
Node 26.13.1, npm 11.20.0 and Python 3.13.12. Docker is not installed.

## Decision

API (`apps/api`):

- FastAPI 0.166.0 with Pydantic 2.14.4 and Uvicorn 0.56.0, every package
  pinned to an exact version in the folder's requirement files.
- Litestar was not tried. FastAPI is chosen on what the first slice showed,
  not on a comparison.

Web application (`apps/web`):

- TypeScript 7.0.2, React 19.3.1, Vite 8.3.8.
- `skipLibCheck` stays off. Turning it on needs a recorded reason.
- Separate TypeScript configurations for the browser code and for the
  Node-side files (tool configuration and end-to-end tests).
- Tests: Vitest 5.1.1 with jsdom and Testing Library for `src/`; Playwright
  1.65.1 with Chromium headless shell for end-to-end tests. Each runner is
  meant to be limited to its own folder; so far only the failure without
  that limit was observed (Linux replica), not the fix.
- Accessibility: `@axe-core/playwright` 4.14.1 with all default rules, plus
  manual keyboard, screen reader and right-to-left checks. A passing scan is
  never reported as "accessible" or "WCAG compliant".
- No further libraries until a measured need.

API contract:

- For now the v1 types are written by hand. `openapi.json` is committed and
  a test fails when the served document differs from it. This is a
  stopgap with an exit condition (see Consequences).

Dependencies of `apps/web`:

- Exact versions, a committed `package-lock.json`, `min-release-age=14` in
  the folder's `.npmrc`, and `npm ci --ignore-scripts`.

Not decided here: the database, routing, CI for `apps/`, packaging, how
numbers and fonts are shown in Arabic, and the TypeScript linter
(typescript-eslint needs the TypeScript 6 API, so under TypeScript 7.0 it
needs an npm alias to `@typescript/typescript6`).

## Consequences

- The drift test shows that the API changed. It does not show that the
  hand-written types match it. `openapi-typescript` 7.13.0 declares
  `typescript ^5.x` as a peer, and TypeScript 7.0 has no programmatic API.
- Exit condition for the hand-written types: when the first v1 route with
  a request or response model exists, run a spike that generates the
  types from `openapi.json` in an isolated folder with its own
  TypeScript 5.x lock, and record the result in a new ADR. TypeScript 7.1
  (release candidate published 2026-12-04) ships a programmatic API; no
  generator support for it has been checked.
- The drift test needs a control: change a route on purpose and see the
  test fail.
- The age gate also delays a fresh security fix. In that case
  `npm audit fix` keeps the old version and exits non-zero. Taking the fix
  early is a decision to record, not a silent override.
- The age gate does not cover browser binaries, which Playwright downloads
  from a CDN. The download for this version is 131,622,692 bytes and takes
  292M on disk.
- None of this touches the core: it keeps zero runtime dependencies, and the
  benchmark digests of ADR 0004 keep their meaning.

## Acceptance

Measured on one Windows machine:

- `apps/api`: `pip check` clean, 2 tests passed, `mypy` clean on the slice
  (one health route).
- Front-end smoke project: the type check exited 0 with no output, and
  also passed with `skipLibCheck` forced off; 2 Vitest tests passed; production build succeeded
  (JavaScript 219.83 kB, 68.82 kB gzipped).
- End to end: 2 Playwright tests passed on headless shell 159.0.8154.6, one
  scanning the smoke page with the WCAG A and AA rules and one control that
  axe must fail.
- Lockfile of the end-to-end probe: 145 packages, none younger than 14
  days; npm reported 0 known vulnerabilities.
- Lockfile of the smoke project: 140 packages, none younger than 14 days
  with the gate. A lockfile resolved without the gate had 12 younger
  ones, so the gate has an effect.

Measured on a Linux replica of the smoke page, not on that machine:

- With all default rules, axe reports `page-has-heading-one`: the smoke page
  has no `h1`.
- Without a folder limit, Vitest collects the Playwright test file and fails.
- TypeScript 7.0.2 accepts a split configuration (browser code and
  Node-side files); a deliberate type error in an end-to-end file is
  reported. Unit test files were not part of that run.

The 28 pins of `apps/api` have no advisory listed by the PyPI JSON API;
the same query lists two entries for h11 0.14.0. This means no known
advisory, not that the packages are safe.

Not checked: `mypy --strict` on larger FastAPI code, the API under a live
server in this record, CI on `apps/`, another machine, Python 3.11, any
screen reader, whether Node 26.13.1 is the "latest 26.x" that Playwright
documents, whether Vitest's `globals` option defaults to off (inferred
from a test, not read in the docs), whether npm 11.20.0 has the newer
`allowScripts` settings.
