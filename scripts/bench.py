"""Warm single-worker microbenchmark. Generate distinct declarations sharing a type."""
import csv
import json
import pathlib
import statistics
import subprocess
import sys
import time

size = int(sys.argv[1])
label = sys.argv[2]
root = pathlib.Path("results") / label
root.mkdir(exist_ok=True)
path = pathlib.Path("build") / f"defs-{size}.ndjson"
with path.open("w") as f:
    def emit(**row):
        print(json.dumps(row, separators=(",", ":")), file=f)
    emit(meta={"exporter":{"name":"lean4export","version":"3.2.0"},
               "format":{"version":"3.2.0"},"lean":{"version":"4.38.0-rc1","githash":"0"*40}})
    emit(il=1,succ=0)
    emit(ie=0,sort=1)
    emit(ie=1,sort=0)
    for i in range(1,size+1):
        emit(**{"in":i,"str":{"pre":0,"str":f"example{i}"}})
        emit(**{"def":{"all":[i],"levelParams":[],"name":i,"safety":"safe","type":0,
                       "value":1,"hints":"opaque"}})

programs = {"lyren":["build/check"],"pluplu":[".vendor/pluplu/pluplu","-j","1"]}
samples = {k:[] for k in programs}
for command in programs.values():
    subprocess.run(command+[path], check=True)
with (root/"times.csv").open("w") as f:
    out = csv.writer(f,lineterminator="\n")
    out.writerow(["count","trial","program","wall_ns_including_time"])
    for i in range(6):
        for name in list(programs)[::1 if i%2==0 else -1]:
            start = time.perf_counter_ns()
            subprocess.run(["/usr/bin/time","-v","-o",root/f"{name}-{i}",*programs[name],path],check=True)
            elapsed = time.perf_counter_ns()-start
            out.writerow([size,i,name,elapsed])
            samples[name].append(elapsed)
for name, values in samples.items():
    print(name, statistics.median(values)/1e6,"ms")
