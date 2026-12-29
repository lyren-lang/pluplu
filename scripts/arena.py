"""Compare independently executed checkers. Never treat decline as rejection."""
import collections
import csv
import pathlib
import subprocess
import time
import sys

root = pathlib.Path(".vendor/arena")
commands = {
    "lyren": ["build/check", "--ref"],
    "fast": ["build/check", "--fast"],
    "dual": ["build/check", "--dual"],
    "both": ["build/check", "--both"],
    "pluplu": [".vendor/pluplu/pluplu", "-j", "1"],
}
counts = collections.defaultdict(collections.Counter)
with open("results/arena.tsv", "w") as summary:
    out = csv.writer(summary, delimiter="\t", lineterminator="\n")
    out.writerow(["case", "expected", "checker", "status", "wall_ns"])
    for group, expected in [("good", 0), ("bad", 1)]:
        files = sorted((root / group).rglob("*.ndjson"))
        assert files, group
        for path in files:
            for name, cmd in commands.items():
                args = cmd + [path] if name == "pluplu" else [cmd[0], path, cmd[1]]
                start = time.perf_counter_ns()
                try:
                    code = subprocess.run(args, timeout=10, capture_output=True).returncode
                except subprocess.TimeoutExpired:
                    code = "timeout"
                out.writerow([path.relative_to(root), expected, name, code, time.perf_counter_ns()-start])
                counts[name, group][code] += 1
for key, counts_by_exit in counts.items():
    print(key, counts_by_exit)

failed = False
for (name, group), outcomes in counts.items():
    allowed = {0 if group == "good" else 1}
    if "--strict" not in sys.argv and name != "pluplu":
        allowed.add(2)
    if set(outcomes) - allowed:
        failed = True
sys.exit(int(failed))
