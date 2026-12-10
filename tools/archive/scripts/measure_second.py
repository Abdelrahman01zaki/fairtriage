"""Scratch: run time of the policies and cases the corner run did not cover.

Not part of the repo. One fresh process per measurement, with a timeout. The
slowest seed of each case is run again to tell the seed apart from noise.
"""

import json
import statistics
import subprocess
import sys
import time

CORNER = {
    "hospitals": 20,
    "beds_per_hospital": 50,
    "ambulances": 60,
    "junctions": 300,
    "extra_roads": 400,
    "report_window": 0.0,
}
SPECIALTY = {"special_hospitals": 4, "special_need_share": 0.3}
FEW5 = {"beds_per_hospital": 5}
FEW10 = {"beds_per_hospital": 10}
STAY10 = {"stay_minutes": 10.0}
SEEDS = range(10)
REPEATS = 3
TIMEOUT = 120

# (label, grid module, policy constant, casualties, spec changes)
CASES = [
    ("greedy_fifo 1000 w0", "specialty", "GREEDY_FIFO", 1000, {}),
    ("greedy_stay 1000 w0", "repositioning", "STAY", 1000, {}),
    ("greedy_adaptive 1000 w0", "repositioning", "ADAPTIVE", 1000, {}),
    ("optimal_fifo 200 w0", "specialty", "OPTIMAL_FIFO", 200, {}),
    ("optimal 200 w0 beds5", "specialty", "OPTIMAL", 200, FEW5),
    ("optimal 200 w0 beds5 stay10", "specialty", "OPTIMAL", 200, {**FEW5, **STAY10}),
    ("optimal 200 w0 beds10", "specialty", "OPTIMAL", 200, FEW10),
    ("optimal 200 w0 beds10 stay10", "specialty", "OPTIMAL", 200, {**FEW10, **STAY10}),
    ("greedy 1000 w0 specialty", "specialty", "GREEDY", 1000, SPECIALTY),
    ("optimal 200 w0 specialty", "specialty", "OPTIMAL", 200, SPECIALTY),
]


def worker(fields: str, module: str, constant: str, seed: str) -> None:
    from ai_intelligence_lab.fairtriage.benchmark import grid_repositioning
    from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
    from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
    from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

    grids = {"specialty": grid_specialty, "repositioning": grid_repositioning}
    grid = grids[module]
    spec = ScenarioSpec(**json.loads(fields))
    policy = grid.grid_policies()[getattr(grid, constant)]
    start = time.perf_counter()
    run_once("m", spec, int(seed), policy)
    print(json.dumps(time.perf_counter() - start))


def call(fields: dict, module: str, constant: str, seed: int):
    cmd = [sys.executable, __file__, "worker", json.dumps(fields), module]
    cmd += [constant, str(seed)]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        print("FAILED", constant, seed, done.stderr.strip().splitlines()[-1:])
        return None
    return json.loads(done.stdout.strip().splitlines()[-1])


def measure(label: str, module: str, constant: str, casualties: int, change: dict) -> None:
    fields = {**CORNER, "casualties": casualties, **change}
    times: dict[int, float] = {}
    for seed in SEEDS:
        found = call(fields, module, constant, seed)
        if found is None:
            print(f"{label} | timeout or failure at seed {seed}", flush=True)
            return
        times[seed] = found
    worst = max(times, key=times.__getitem__)
    again = [call(fields, module, constant, worst) for _ in range(REPEATS)]
    repeated = " ".join("timeout" if t is None else f"{t:.2f}" for t in again)
    print(
        f"{label} | median {statistics.median(times.values()):.2f}"
        f" max {times[worst]:.2f} seed {worst} | again {repeated}"
        f" | total {sum(times.values()):.0f}",
        flush=True,
    )


def main() -> None:
    for case in CASES:
        measure(*case)
    print("done")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        worker(*sys.argv[2:])
    else:
        main()
