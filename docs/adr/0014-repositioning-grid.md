# 14. The repositioning grid

Status: accepted

## Context

After an ambulance leaves a casualty at a hospital, a repositioning policy
chooses where it waits. `return_to_base` drives back to its base, `stay_at_hospital`
stays where it is, and `adaptive` stays while `pending` is above zero and
otherwise returns to base. `pending` is the number of casualties who have
already reported and have not yet been assigned an ambulance; a policy never sees casualties who have not
reported. The question: does the choice change the benchmark metrics?

## Decision

One new module, no change to an existing one:

- `benchmark/grid_repositioning.py`: the 36 cells of `grid_specs()` (beds 1-4,
  ambulances 2/3/6, window 0/60/240), three policies that all use
  `greedy_allocate` and the default priority, and differ only in repositioning:
  `greedy` (return to base, the same name as in `grid.py`), `greedy_stay`,
  `greedy_adaptive`. Comparisons, each first minus second: stay-base,
  adaptive-base, adaptive-stay. A test checks that the records of the base
  policy equal the official ones for 8 seeds.

Metrics are those of `comparison.py`: `red_served`, `red_wait`, `total_wait`.
A wait is in minutes since the incident began (docstring of
`waits_to_horizon`). A casualty never served counts as `horizon - reported_at`,
with `DEFAULT_HORIZON = 1500.0`.
The grid calls `grid_specs()` without `stay_minutes`, so it is None and,
by the docstring of `simulate`, a bed stays taken once a casualty is admitted.

## Evidence

One full run on one Windows machine, Python 3.13.12, seeds 0 to 999, 108000
records. It took 229.9 s and 212.4 s on two runs. The two saved files
(157320529 bytes each) have the same sha256:
`9cdd24a49ac1219b6579dfe16c22c6783c7527c5fc0ab3b327d88e141753380e`.
The summaries were made with `summarize --metric ...` and saved in
`runs/repositioning_red_served.txt`, `runs/repositioning_red_wait.txt` and
`runs/repositioning_total_wait.txt` (`runs/` is gitignored).

Seeds without a RED casualty, the same set under all three policies in all 36
cells (checked): 35 with 2 ambulances, 33 with 3, 32 with 6. So `n` is 965,
967 (1000 minus 33) and 968 for the RED metrics, and 1000 for `total_wait`.

Mean difference with its 95% bootstrap interval, in four cells. For
`red_served` the unit is a share, for the others minutes.

red_served:

| comparison | b1_a2_w0 | b1_a2_w60 | b1_a2_w240 | b4_a6_w240 |
|---|---|---|---|---|
| stay - base | 0.000 | -0.066 [-0.079, -0.054] | -0.028 [-0.036, -0.021] | 0.000 |
| adaptive - base | 0.000 | -0.063 [-0.075, -0.051] | -0.019 [-0.025, -0.013] | 0.000 |
| adaptive - stay | 0.000 | +0.003 [0.001, 0.006] | +0.009 [0.006, 0.013] | 0.000 |

total_wait:

| comparison | b1_a2_w0 | b1_a2_w60 | b1_a2_w240 | b4_a6_w240 |
|---|---|---|---|---|
| stay - base | -16.385 [-17.501, -15.266] | -16.181 [-17.350, -15.042] | -11.319 [-12.509, -10.173] | +34.791 [31.413, 38.386] |
| adaptive - base | -16.385 [-17.501, -15.266] | -16.119 [-17.278, -14.990] | -8.249 [-9.219, -7.284] | -0.833 [-1.810, -0.109] |
| adaptive - stay | 0.000 | +0.062 [-0.068, 0.197] | +3.070 [2.280, 3.814] | -35.624 [-38.960, -32.438] |

red_wait, the cells read so far:

| comparison | cell | mean [interval] |
|---|---|---|
| stay - base | b1_a2_w0 | -3.049 [-3.358, -2.746] |
| stay - base | b1_a2_w60 | +90.647 [73.698, 108.863] |
| stay - base | b1_a2_w240 | +38.041 [28.440, 48.795] |
| stay - base | b4_a6_w240 | +2.859 [2.437, 3.294] |
| adaptive - stay | b1_a2_w0 | 0.000 [0, 0] |
| adaptive - stay | b1_a2_w60 | -4.837 [-8.198, -2.019] |
| adaptive - stay | b1_a2_w240 | -13.040 [-18.864, -7.681] |

`adaptive - stay` in `total_wait` is exactly 0.000, with no positive or
negative seed, in all 12 cells with window 0.

The tail of `red_wait`, stay minus base, cell `b1_a2_w60` (965 seeds):
quantiles 5% -18.35, 25% -6.85, median 0.0, 75% 0.0, 95% +712.45, 99%
+1449.5, maximum +1477.3. In 130 seeds stay served fewer RED casualties than
base; the mean difference there is +706.9. In the 835 seeds with equal RED
served it is -5.29. The ten largest differences all have RED served 0.0 under
stay and 1.0 under base, with a stay wait between 1458 and 1485 and a base wait
between 2 and 17.

## Consequences

- No policy is better everywhere. The sign changes between cells and between
  metrics: stay has a lower `total_wait` than base in `b1_a2_*` and a higher one
  in `b4_a6_w240`, while it serves fewer RED in `b1_a2_w60` and `b1_a2_w240`.
- In `b1_a2_w60` the mean of `red_wait` comes from 130 seeds in which a RED
  casualty went unserved and was charged the horizon. The median is 0. Read
  there, `red_wait` mostly repeats `red_served` and depends on the horizon
  1500. Not tested: another horizon.
- Window 0: `adaptive` and `stay` give the same `total_wait` on every seed.
  The code is consistent with this, since every casualty reports at time 0, but
  that reason was not tested.
- The number of usable seeds changes with the number of ambulances because the
  generator draws the ambulance bases from the main stream before the
  categories. The same seed therefore gives different categories for
  different ambulance counts, so cells with different counts are not paired on
  the same casualties. Pairing inside a cell is not affected.
- Not tested: why stay leaves RED unserved in `b1_a2_w60`; the cells and
  metrics not listed above; another machine or Python 3.11.
- The sizes are illustrative and there is no harm model, so this says nothing
  about patient outcomes.
