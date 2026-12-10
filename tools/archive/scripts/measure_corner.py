"""Scratch: run time with all sizes at their candidate maximum, many seeds.

Not part of the repo. One fresh process per measurement, with a timeout. The
slowest seed of each case is run again to tell the seed apart from noise.
"""

import json
import statistics
import subprocess
import sys
import time
import tracemalloc

CORNER = {
    "hospitals": 20,
    "beds_per_hospital": 50,
    "ambulances": 60,
    "junctions": 300,
    "extra_roads": 400,
}
CASES = [
    ("w0", {"report_window": 0.0}),
    ("w0+stay10", {"report_window": 0.0, "stay_minutes": 10.0}),
    ("stay10", {"stay_minutes": 10.0}),
]
RUNS = [("optimal", 100), ("greedy", 500), ("greedy", 1000), ("optimal", 200)]
SEEDS = range(30)
REPEATS = 3
TIMEOUT = 120


def worker(fields: str, name: str, seed: str, mode: str) -> None:
    from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
    from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
    from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

    spec = ScenarioSpec(**json.loads(fields))
    policy = grid_specialty.grid_policies()[name]
    if mode == "mem":
        tracemalloc.start()
        run_once("m", spec, int(seed), policy)
        print(json.dumps(tracemalloc.get_traced_memory()[1] / 1e6))
    else:
        start = time.perf_counter()
        run_once("m", spec, int(seed), policy)
        print(json.dumps(time.perf_counter() - start))


def call(fields: dict, name: str, seed: int, mode: str = "time"):
    cmd = [sys.executable, __file__, "worker", json.dumps(fields), name]
    cmd += [str(seed), mode]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        print("FAILED", name, seed, done.stderr.strip().splitlines()[-1:])
        return None
    return json.loads(done.stdout.strip().splitlines()[-1])


def measure(name: str, casualties: int, label: str, change: dict) -> None:
    fields = {**CORNER, "casualties": casualties, **change}
    times: dict[int, float] = {}
    for seed in SEEDS:
        found = call(fields, name, seed)
        if found is None:
            print(f"{name} {casualties} {label} | timeout or failure at seed {seed}")
            return
        times[seed] = found
    worst = max(times, key=times.__getitem__)
    again = [call(fields, name, worst) for _ in range(REPEATS)]
    repeated = " ".join("timeout" if t is None else f"{t:.2f}" for t in again)
    p95 = statistics.quantiles(times.values(), n=20, method="inclusive")[-1]
    peak = call(fields, name, worst, "mem")
    print(
        f"{name} {casualties} {label} | median {statistics.median(times.values()):.2f}"
        f" p95 {p95:.2f} max {times[worst]:.2f} seed {worst}"
        f" | again {repeated} | total {sum(times.values()):.0f}"
        f" | peak_MB {'n/a' if peak is None else f'{peak:.1f}'}",
        flush=True,
    )


def main() -> None:
    for name, casualties in RUNS:
        for label, change in CASES:
            measure(name, casualties, label, change)
    print("done")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        worker(*sys.argv[2:])
    else:
        main()
