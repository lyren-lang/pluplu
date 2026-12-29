"""Report paired wall medians and perf stat averages without inferring phase times."""
import csv
import pathlib
import re
import statistics

root = pathlib.Path("results/profile")
with (root/"times.tsv").open() as f:
    data = list(csv.DictReader(f, delimiter="\t"))
for condition in ("warm", "eviction-requested"):
    for program in ("stock","ref","fast","pluplu"):
        times = [int(row["wall_ns_including_time"])/1e6 for row in data
                 if row["program"] == program and row["condition"] == condition]
        log = (root/f"{condition}-{program}.log").read_text()
        timing = [statistics.median(map(float,re.findall(p+r".*?: ([0-9.]+)",log)))
                  for p in ["User time","System time","Maximum resident"]]
        print(condition, program, "wall min/median/max ms",
              *(round(f(times),3) for f in [min,statistics.median,max]),
              "median user s, system s, RSS KiB", *timing)
for file in sorted(root.glob("*.stat")):
    print(file.stem,*re.findall(r"([\d,]+)\s+instructions:u",file.read_text()),"instructions:u")
