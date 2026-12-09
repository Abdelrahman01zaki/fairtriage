# 13. Under-triage and over-triage in the triage error experiment

Status: accepted

## Context

ADR 0012 measured how the triage gap in the share of RED served shrinks as
START readings are misread. It did not say which kind of wrong category does
the damage. A category seen as less urgent than the truth is under-triage.
One seen as more urgent is over-triage.

## Decision

Two new modules, no change to an existing one:

- `benchmark/triage_error_split.py`: `directed_incident` takes the misread
  incident of ADR 0012 and keeps only the errors that go one way. An error
  going the other way keeps the true category. The noise is the same stream
  drawn in the same order, so the three directions `both`, `under` and `over`
  share every draw. `both` is the plain misreading of ADR 0012.
- `benchmark/triage_error_split_run.py`: runs the cells `b1_a2_w0`,
  `b1_a2_w60` and `b2_a2_w60` at error rates 0.05, 0.1 and 0.2 and saves sorted
  JSON with numbers rounded to six places, printing its sha256.

The metric is unchanged: share of true RED served under triage minus under
first come first served, measured against the true categories by casualty id.
A test checks that `both` equals the plain misreading of ADR 0012.

## Evidence

One run on one Windows machine, Python 3.13.12, seeds 1 to 1000, 965 usable
seeds per cell. The saved file has sha256
`4bc1c267c24dd3939d8e851b4d209d58b1bfa88f0e5a77959b9312f0f75be520`. A second
run gave a byte-identical file (`cmp`).

Gap at error rate 0.2, mean with its 95% bootstrap interval:

| cell | both | under only | over only |
|---|---|---|---|
| b1_a2_w0 | 0.288 [0.266, 0.311] | 0.491 [0.470, 0.512] | 0.404 [0.382, 0.424] |
| b1_a2_w60 | 0.087 [0.074, 0.101] | 0.181 [0.165, 0.199] | 0.114 [0.101, 0.128] |
| b2_a2_w60 | 0.271 [0.251, 0.292] | 0.353 [0.332, 0.375] | 0.386 [0.367, 0.406] |

Share of all casualties whose category changed, in the three cells alike:

| error rate | both | under only | over only |
|---|---|---|---|
| 0.05 | 0.106 | 0.033 | 0.072 |
| 0.1 | 0.193 | 0.062 | 0.131 |
| 0.2 | 0.353 | 0.115 | 0.238 |

The rows at error rate 0.1 and 0.2 for `both` equal ADR 0012's saved run. The
other rows, at 0.05 and 0.1, are in the saved file.

## Consequences

- With only one direction of error kept, the gap stays closer to the error-free
  gap than with both together, in all three cells at the rates tried.
- Over-triage is about twice as frequent as under-triage here. Not tested:
  that this comes from how the noise is built (the readings are flipped the
  same way for every category), and it says nothing about real triage.
- Per changed casualty, the two directions do not cost the same in every cell.
  At error rate 0.2 the `under` mean is lower than the `over` mean only in
  `b2_a2_w60`, even though `under` changes about half as many categories. In
  the other two cells it is the other way round. No cause was tested.
- The directions are counted over all four categories, not only RED, so the
  result does not say that RED casualties missed by under-triage are the cause.
- The error rates are invented, and there is no harm model, so this says
  nothing about patient outcomes.
- Not checked: a run on another machine or Python 3.11, the other 33 cells,
  and a split limited to RED.
