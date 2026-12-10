"""Scratch: cost of a small synchronous comparison, and specialty settings.

Not part of the repo. ``tier`` runs greedy and optimal on 100 seeds in this
process and then the paired bootstrap of every metric. ``specialty`` runs one
fresh process per run with a timeout.
"""

import json
import statistics
import subprocess
import sys
import time

TIER = {
    "hospitals": 10,
    "beds_per_hospital": 20,
    "ambulances": 20,
    "junctions": 100,
    "extra_roads": 100,
    "report_window": 20.0,
}
CORNER = {
    "hospitals": 20,
    "beds_per_hospital": 50,
    "ambulances": 60,
    "junctions": 300,
    "extra_roads": 400,
    "report_window": 0.0,
    "casualties": 200,
}
SETTINGS = [(1, 0.3), (4, 0.1), (4, 0.6), (10, 0.3)]
SIZES = [50, 100]
SEEDS = range(100)
SPECIALTY_SEEDS = range(10)
REPEATS = 3
TIMEOUT = 120


def tier() -> None:
    from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
    from ai_intelligence_lab.fairtriage.benchmark.comparison import (
        METRIC_NAMES,
        metric_by_name,
        paired_differences,
    )
    from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
    from ai_intelligence_lab.fairtriage.benchmark.stats import paired_summary
    from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

    policies = grid_specialty.grid_policies()
    first, second = grid_specialty.GREEDY, grid_specialty.OPTIMAL
    for size in SIZES:
        spec = ScenarioSpec(**{**TIER, "casualties": size})
        records = []
        spent = {first: 0.0, second: 0.0}
        for seed in SEEDS:
            for name in (first, second):
                start = time.perf_counter()
                records.append(run_once("tier", spec, seed, policies[name]))
                spent[name] += time.perf_counter() - start
        print(
            f"casualties {size} | runs {first} {spent[first]:.1f}s"
            f" {second} {spent[second]:.1f}s",
            flush=True,
        )
        for metric_name in METRIC_NAMES:
            metric = metric_by_name(metric_name)
            diffs = paired_differences(records, "tier", first, second, metric)
            start = time.perf_counter()
            try:
                summary = paired_summary(diffs)
                text = f"mean {summary.mean:.3f} [{summary.low:.3f}, {summary.high:.3f}]"
            except ValueError as error:
                text = f"refused: {error}"
            took = time.perf_counter() - start
            print(f"  {metric_name} | n {len(diffs)} | {text} | bootstrap {took:.3f}s")
    print("done")


def worker(fields: str, seed: str) -> None:
    from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
    from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
    from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

    spec = ScenarioSpec(**json.loads(fields))
    policy = grid_specialty.grid_policies()[grid_specialty.OPTIMAL]
    start = time.perf_counter()
    run_once("m", spec, int(seed), policy)
    print(json.dumps(time.perf_counter() - start))


def call(fields: dict, seed: int):
    cmd = [sys.executable, __file__, "worker", json.dumps(fields), str(seed)]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        print("FAILED", seed, done.stderr.strip().splitlines()[-1:])
        return None
    return json.loads(done.stdout.strip().splitlines()[-1])


def specialty() -> None:
    for hospitals, share in SETTINGS:
        fields = {**CORNER, "special_hospitals": hospitals, "special_need_share": share}
        label = f"optimal 200 w0 special {hospitals} share {share}"
        times: dict[int, float] = {}
        for seed in SPECIALTY_SEEDS:
            found = call(fields, seed)
            if found is None:
                print(f"{label} | timeout or failure at seed {seed}", flush=True)
                break
            times[seed] = found
        else:
            worst = max(times, key=times.__getitem__)
            again = [call(fields, worst) for _ in range(REPEATS)]
            shown = " ".join("timeout" if t is None else f"{t:.2f}" for t in again)
            print(
                f"{label} | median {statistics.median(times.values()):.2f}"
                f" max {times[worst]:.2f} seed {worst} | again {shown}"
                f" | total {sum(times.values()):.0f}",
                flush=True,
            )
    print("done")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        worker(*sys.argv[2:])
    elif len(sys.argv) > 1 and sys.argv[1] == "tier":
        tier()
    elif len(sys.argv) > 1 and sys.argv[1] == "specialty":
        specialty()
    else:
        sys.exit("usage: measure_tier.py tier|specialty")
