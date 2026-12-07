# 9. Waiting time under a bed stay, and what it does not show

Status: accepted

## Context

ADR 0008 let a bed become free again, so every casualty can be served and
the served share no longer tells two policies apart. It said a comparison
must use waits. The grids could not take a stay, and they had no metric for
total waiting time.

## Decision

Both grids take `--stay-minutes` on `run`. It goes to every ScenarioSpec.
Without it nothing changes: the default is None and every hash is kept.
Cell names do not change with the stay; the spec hash does.

`summarize` takes `--metric`: red_served (the default), red_wait,
black_wait or total_wait. total_wait adds up each category's casualty count
times its mean wait to the horizon. It is a float sum, so it is compared
within a tolerance, not with equality.

## Evidence

Measured for commit 752322f (CI run 41, six jobs green):

- The plain grid with 3 seeds, run after the change, still has sha256
    f63186dadffda2695d5ef8c869f20c6315cecb434d2cf7b2e186e63aece0865c
  and both digests still match.
- Plain grid, no specialty, triage minus first-come in total_wait: the
  largest difference on any seed in any of the 36 cells is 9.1e-13 minutes
  at stays of 30, 60 and 120, and 1.8e-12 at 240. Stay 120 ran 1000 seeds
  (72000 records); the others ran 300 seeds (21600 records each).
- Mean wait per casualty, triage minus first-come, as the mean of the 36
  cell means, not weighted by pairs or by casualties (minutes):

    stay   seeds   RED     YELLOW   GREEN    BLACK
      30     300   -50.1   -19.0    +15.6    +51.9
      60     300   -58.7   -22.8    +18.2    +61.9
     120    1000   -78.4   -31.4    +26.3    +84.5
     240     300  -122.7   -49.3    +40.6   +129.0

- Red wait, plain grid, stay 120, 1000 seeds: triage minus first-come has
  its whole interval below zero in 36 of 36 cells. The cell means run from
  -235.1 to -0.1, with at least 965 pairs per cell.
- Specialty grid, stay 120, 1000 seeds (144000 records), total_wait, cells
  of 36 with the interval above zero / below zero:
    greedy minus greedy_fifo      13 / 1
    optimal minus optimal_fifo    18 / 6
    optimal minus greedy          10 / 9
  Red wait, cells with the interval below zero: 36, 36 and 16.
- Plain grid, no clipping: unserved is 0 in every record at the four
  stays. The largest end_time is 1159.0 (stay 120), 1051.2 (30 and 60) and
  1592.8 (240), against a horizon of 1500. At stay 240 all 21600 runs were
  simulated again: the latest pickup is 1294.7 and none is after 1500, so
  the end_time above 1500 is the last bed being freed.
- Specialty grid, stay 120: with 100 seeds the latest pickup is 1231.7 and
  none is after 1500. With 1000 seeds unserved is 0 and the largest
  end_time is 1871.5. Wait clipped at the horizon (waited above horizon
  minus reported_at) in 36 runs, all of seed 304, one casualty in each.
  Seed 304 has 144 runs in the file. By hand: 36 of 144000 x 12 = 1728000
  casualty runs.
- The generator draws the ambulance bases before the categories from one
  random stream. On seed 0 the plain cells b1_a2_w0, b1_a3_w0 and b1_a6_w0
  hold 2, 3 and 4 red casualties. b1_a2_w0 and b1_a2_w60 hold the same
  casualties on that seed.
- sha256 of the saved runs, one file per line:
  g_s30_300.jsonl
    4d3476df743c9763cef38f42a69685dc8f4db12aa5a3fa04b398121a31a3bbf4
  g_s60_300.jsonl
    f83eefc16800ac6f755face39d86231a9b28ed4a549c6b4dc9858f7d7b6902c3
  g_s120_1000.jsonl
    1de6b959b94cfe4616d315e52cc30b35e5d96992344c1b3c3f4b6a82d0228f7f
  g_s240_300.jsonl
    bc561105e8f64ddc0a54f65b63582e1bb7ef55626242de78b5ae94ba60a1da1b
  s_s120_1000.jsonl
    7079320d7bd478b8e170ffc48603ff7c09de680b235865e84d84855c118109f2

## Not measured

- Why total waiting time is the same under both policies without a
  specialty. It held at four stays; no cause was tested.
- The specialty grid at stays other than 120, and the plain grid with 1000
  seeds at stays 30, 60 and 240.
- The cell means above are not weighted by pairs or casualties.
- A different horizon. The only clipping found is seed 304 of the
  specialty grid at stay 120, and the specialty grid was not simulated
  again at 240.
- Whether adding the drive back to base to the allocation cost lowers the
  waits of optimal. That is a hypothesis, not a result.
- Whether the ambulance count or the stay explains the size of a cell, since
  the casualties change with the ambulance count.
- The stay is an illustrative number, not a clinical length of stay. The
  waits are minutes on a 12-casualty incident, not an estimate for real
  incidents. No time-dependent harm model exists.

## Consequences

- Triage moves waiting between categories; it does not lower the total
  without a specialty. Red waits less and black waits more (+84.5 minutes
  per casualty at stay 120). ADR 0003 still forbids saying triage helps.
- With a specialty the total changes, in both directions depending on the
  cell. Optimal is not better than greedy in total wait: 10 cells above
  zero and 9 below.
- The 36 intervals are not corrected for many comparisons, and the cells
  share seeds. Read each table as a map, not as 36 tests.
- Cells that differ in the ambulance count do not hold the same casualties.
  Compare them with care. Changing the generator would change every hash.
- The share of positive and negative differences of total_wait on the plain
  grid counts float noise of about 1e-12. Do not read it.
- Waits at stay 240 and in seed 304 of the specialty grid sit near the
  horizon of 1500 and must be read with the clipping above.
