# FairTriage Web Foundation

This is the read-only, non-executing React and TypeScript frontend foundation.

## Prerequisites

- Node.js 20.19+, 22.12+, or 24+
- npm

The approved Vite 8 stable toolchain requires Node.js compatibility in those ranges.

## Install

```sh
npm ci
```

## Development

```sh
npm run dev
```

The development server binds to `127.0.0.1`. Requests under `/api` are proxied to `http://127.0.0.1:8000`.

## Quality Gates

```sh
npm run test
npm run lint
npm run typecheck
npm run build
```

The production build runs TypeScript checking before Vite bundling.

## Localization

The application supports English in LTR layout and Arabic in RTL layout. Changing language updates the document `lang` and `dir` values.

## Current Limitations

- No experiment execution or cancellation controls are present.
- The dashboard and evidence view display one approved stored synthetic baseline; they do not generate live experiments or represent real-world data.
- Scenario Builder state is local to the browser and is not submitted.
- Production same-origin reverse-proxy configuration is not implemented.
- Playwright browser-level testing is a later gate.
