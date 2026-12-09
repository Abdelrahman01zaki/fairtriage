# 11. Dependencies live outside the core

Status: proposed

## Context

ADR 0001 keeps the project free of runtime dependencies, and ADR 0010 keeps
the workbench on the standard library, bound to 127.0.0.1 and answering GET
only. That workbench is the demo prepared for the course discussion and is
not to change for it.

A web product with stored experiments, a scenario editor and a richer page
would need a web framework, a database driver and a front-end toolchain.
Adding them to the package would break ADR 0001 and would put outside code
between a seed and its result. ADR 0004 defines what a repeatable result
means for the benchmark, and that definition rests on the core importing
only the standard library and this package.

Not known yet: the Node, npm and Docker versions on the development
machine, and whether any of them is needed. No application code outside the
package exists yet.

## Decision

The core, the package `ai_intelligence_lab`, keeps zero runtime
dependencies. The workbench of ADR 0010 stays as it is.

Code that needs dependencies lives outside the package, in its own folder
under `apps/`. It may import the core. The core never imports it. Each such
folder declares and pins its own dependencies in its own files, so the
pinned development tools of ADR 0001 and the core are not affected.

The choice of framework, database and front-end tools is not made here. It
is made in a later ADR once the tool versions on the machine are known and a
first slice has been built.

Serving anything beyond 127.0.0.1 or answering anything but GET needs its
own ADR with a threat model first.

## Consequences

- Benchmark outputs depend only on the core, so the digests of ADR 0004
  keep their meaning.
- Follow-up, not done: a test that fails when the package imports anything
  under `apps/`, like `tests/unit/test_workbench_isolation.py` does for the
  workbench.
- Follow-up, not done: the CI does not build or test anything under `apps/`,
  because nothing is there yet.
- This ADR becomes accepted when the first application folder exists and the
  isolation test passes.
