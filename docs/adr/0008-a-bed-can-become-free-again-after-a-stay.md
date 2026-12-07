# 8. A bed can become free again after a stay

Status: accepted

## Context

Until now a bed stayed taken for the rest of the run. In the specialty cell
b3_a2_w240, seed 131, nine beds served nine casualties and C1, C8 and C6
were never served (optimal allocator). That comes from the model, not from
the allocator, and it hides what happens when beds turn over.

## Decision

`simulate` takes an optional `stay_minutes`. When it is set, a bed is free
again that many minutes after its casualty is delivered, through a BedFreed
event and `WorldState.with_discharge`. The run ends after the last bed is
freed. The value must be positive and finite, or `simulate` raises
ValueError. One number applies to every casualty and every hospital.
Without it nothing changes: the default is None.

## Evidence

Measured for commit ed6667e:

- The specialty grid with 100 seeds (14400 records) is byte for byte the
  same as before. Its sha256 is
    cab6659cf9c1514bebf36fce76e8171cf06888841fc939b28f1aefaf308d9cd5
- The plain grid with 3 seeds is unchanged. Its sha256 is
    f63186dadffda2695d5ef8c869f20c6315cecb434d2cf7b2e186e63aece0865c
- Both digests still match.
- Cell b3_a2_w240, seed 131, optimal allocator: with no stay C1, C8 and C6
  are unserved. With a stay of 30, 120 or 240 everyone is served.
- The wait of C1 is 24.9, 15.9 and 100.3 for a stay of 30, 120 and 240.
- For a stay of 30 and of 120, in all 20 consecutive trips of one ambulance,
  the time between a delivery and its next dispatch equals the drive from
  that hospital back to the ambulance base.
- C1 is dispatched at 187.2 with a stay of 30, after its ambulance
  delivered at H1 (8.9 back to base). It is dispatched at 178.2 with a stay
  of 120, after its ambulance delivered at H3 (5.5 back to base).

## Not measured

- Only seed 131 was traced. The grids with 1000 seeds were not run again
  with a stay.
- Why casualties went to other hospitals under another stay was not
  compared, only the effect on the times.
- The stay of 240 was not traced.
- The stay is an illustrative number, not a clinical length of stay. There
  is no loading or unloading time and no stay per hospital.

## Consequences

- With a stay everyone can be served, so the share of red served can be
  100% for every policy. A comparison must use waits, for example
  `category_horizon_wait`, not the served share.
- `end_time` includes the last bed being freed. It cannot be compared with
  the `end_time` of a run without a stay.
- The wait of one casualty does not follow the length of the stay (24.9,
  15.9, 100.3). It depends on earlier hospital choices and on the drive of
  each ambulance back to its base. Do not read a trend from one seed.
- The allocation cost is the drive from the scene to the hospital and
  leaves out the drive back to base. Whether adding it lowers late waits is
  a hypothesis, not a result.
