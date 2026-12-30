#!/usr/bin/env python3
"""Compare the port's verdicts with pluplu's on the same inputs.

The port is a 1:1 translation, so the bar is not "right on the Arena" but "the
same exit code as pluplu on every file": 0 accept, 1 reject, 2 decline. A file
where the two differ is a bug of the port even when the port's answer happens
to be the expected one.

    python3 scripts/verdicts.py                    # the Arena and tests/found
    python3 scripts/verdicts.py --only tutorial    # names with this in them
    python3 scripts/verdicts.py --env PLU_FAST=0   # the reference kernel alone

Exit 0 only if every file agrees. Writes results/verdicts.tsv.
"""
import argparse
import collections
import concurrent.futures
import csv
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(cmd, path, timeout, env):
    start = time.perf_counter()
    try:
        p = subprocess.run(cmd + [str(path)], capture_output=True, timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "timeout", time.perf_counter() - start, ""
    last = p.stderr.decode(errors="replace").strip().splitlines()[-1:]
    return p.returncode, time.perf_counter() - start, last[0][:200] if last else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bin", default=str(ROOT / "build/pluplu"))
    ap.add_argument("--ref", default=str(ROOT / ".vendor/pluplu/pluplu"))
    ap.add_argument("--dirs", nargs="*", default=[str(ROOT / ".vendor/arena"), str(ROOT / ".vendor/pluplu/tests/found")])
    ap.add_argument("--only", default="")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--env", action="append", default=[], help="NAME=VALUE for both checkers")
    ap.add_argument("--out", default=str(ROOT / "results/verdicts.tsv"))
    a = ap.parse_args()

    env = {**os.environ, **dict(e.split("=", 1) for e in a.env)}
    files = []
    for d in a.dirs:
        base = pathlib.Path(d)
        files += [(str(f.relative_to(base.parent)), f) for f in sorted(base.rglob("*.ndjson"))]
    files = [(n, f) for n, f in files if a.only in n]
    if not files:
        print("no inputs found", file=sys.stderr)
        return 2

    def both(item):
        name, path = item
        want = run([a.ref, "-j", "1"], path, a.timeout, env)
        got = run([a.bin, "-j", "1"], path, a.timeout, env)
        return name, want, got

    tally = collections.Counter()
    rows = []
    with concurrent.futures.ThreadPoolExecutor(a.parallel) as pool:
        for name, want, got in pool.map(both, files):
            same = want[0] in (0, 1, 2) and want[0] == got[0]
            tally["same" if same else "DIFFERENT"] += 1
            tally[f"pluplu {want[0]} / port {got[0]}"] += 1
            rows.append([name, want[0], got[0], f"{want[1]:.3f}", f"{got[1]:.3f}", want[2], got[2]])
            if not same:
                print(f"DIFFERENT {name}: pluplu {want[0]}, port {got[0]}  {got[2]}")
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["case", "pluplu", "port", "pluplu_sec", "port_sec", "pluplu_last_line", "port_last_line"])
        w.writerows(rows)
    for key in sorted(tally):
        print(f"{tally[key]:5d}  {key}")
    return 0 if tally["DIFFERENT"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
