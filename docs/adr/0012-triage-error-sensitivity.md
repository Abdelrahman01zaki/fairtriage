# 12. How sensitive the triage gap is to wrong categories

Status: accepted

## Context

The simulation takes each casualty's category as given. The START rules exist
and are tested (`triage/start.py`), but the generator draws categories
directly and nothing in the simulation calls them. The benchmark therefore
assumes every category is right.

The question: does the gap between triage and first come first served in the
share of RED casualties served depend on that assumption? ADR 0003 forbids
saying that triage helps, so this measures a sensitivity and nothing more.

## Decision

Three new modules, no change to an existing one:

- `triage/synthetic.py`: `assessment_for` builds observations that START
  classifies as a given category, and `observe` misreads each reading with
  probability `error_rate` (flipped booleans, resampled breaths and
  capillary refill).
- `benchmark/triage_error.py`: each casualty is observed with errors and
  START classifies what was observed. Triage runs on the observed categories.
  First come first served ignores categories, so it runs on the original
  scenario. Both runs are measured against the true categories, by casualty
  id. `fairness_report` is not used, because it refuses a transport whose
  category differs from the incident's.
- `benchmark/triage_error_run.py`: runs the cells `b1_a2_w0`, `b1_a2_w60`
  and `b2_a2_w60` at error rates 0, 0.05, 0.1 and 0.2, and saves sorted JSON
  with numbers rounded to six places, printing its sha256.

The errors use their own stream, `random.Random(f"{seed}:triage-noise")`,
like the needs stream, so no scenario for an existing seed changes. At error
rate 0 the metric must equal the benchmark's `red_served` from `run_once`;
a test checks this on 15 seeds.

## Evidence

One run on one Windows machine, Python 3.13.12, on seeds 1 to 1000, 965 usable
seeds per cell. Metric: share of true RED served under triage minus under
first come first served, mean with a 95% bootstrap interval.

| cell | e = 0 | e = 0.05 | e = 0.1 | e = 0.2 |
|---|---|---|---|---|
| b1_a2_w0 | 0.637 [0.617, 0.655] | 0.525 [0.504, 0.546] | 0.425 [0.403, 0.446] | 0.288 [0.266, 0.311] |
| b1_a2_w60 | 0.219 [0.202, 0.236] | 0.168 [0.152, 0.185] | 0.137 [0.124, 0.153] | 0.087 [0.074, 0.101] |
| b2_a2_w60 | 0.475 [0.455, 0.494] | 0.417 [0.397, 0.437] | 0.355 [0.335, 0.377] | 0.271 [0.251, 0.292] |

Share of all casualties whose category changed: 0.106, 0.193 and 0.353 at
error rates 0.05, 0.1 and 0.2, the same in the three cells. Of true RED
casualties, 0.079, 0.151 and 0.255 were seen as another category. Of the
others, 0.066, 0.117 and 0.212 were seen as RED.

The saved file has sha256
`d2b8de02b461520d6a65a74d08e448634e521a383f99b6af76a9def6cfc747ae`.

At error rate 0 the means equal the official ones in
`src/ai_intelligence_lab/workbench/data/grid_summary.json`
(0.637, 0.219, 0.475, each with n 965). The official run used seeds 0 to 999
and this one 1 to 1000, so the intervals differ in the third decimal.

## Consequences

- In these three cells the gap shrinks as errors grow and stays above zero at
  error rate 0.2, where about a third of the categories are wrong.
- The error rates are invented. The result is a sensitivity to an assumed
  rate, not an error rate of any real triage, and says nothing about
  patient outcomes (there is no harm model).
- `error_rate` is per reading. The share of changed categories is larger
  than it, because one wrong reading can change the category.
- Checked: a second run on the same machine gave a byte-identical file
  (`cmp`), with the same sha256.
- Checked: in `b1_a2_w60`, 35 seeds have no RED casualty, for seeds 0 to
  999 and for seeds 1 to 1000, which leaves the 965 usable seeds. The count
  was made for that cell only.
- Read in `generate_scenario`, not tested: categories are drawn after the
  ambulance bases, and the report window only changes report times drawn
  later. The three cells all have two ambulances, so they very likely hold
  the same categories for a seed, which would explain their identical
  shares of changed categories.
- Not checked: a run on another machine or Python 3.11, and the other 33
  cells.
- Not done: separating the effect of RED seen as another category from the
  effect of others seen as RED on the share of RED served.
