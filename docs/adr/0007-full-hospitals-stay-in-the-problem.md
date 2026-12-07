# 7. Full hospitals stay in the allocation problem

Status: accepted

## Context

The engine gave the allocator only the hospitals with a free bed. When the
only suitable hospital was full, the allocator could not see it and said that
no resource offered what was needed. This was seen on the workbench page:
specialty cell b3_a2_w240, seed 131, step 4, casualty C5.

## Decision

A `Resource` may have a capacity of 0. The engine passes every hospital with
its free beds, and the optimal allocator builds no pair for a full one. A
`Hospital` still needs a positive number of beds.

## Evidence

Measured for commit 7395ea7:

- The specialty grid with 100 seeds (14400 records) is byte for byte the
  same before and after.
- The plain grid with 3 seeds and both digests are unchanged.

## Not measured

- The grids with 1000 seeds were not run again.
- Byte equality was checked on one machine with Python 3.13.
- The effect on run time is not settled: two runs of each version were too
  few to separate it from the noise.

## Consequences

- Every allocator must accept a resource with no room.
- Routes are also computed to full hospitals. No cache was added.
