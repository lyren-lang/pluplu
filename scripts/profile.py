"""Measure independent programs. No profiler data is used for acceptance."""
import hashlib
import os
import pathlib
import subprocess
import time

perf = os.environ.get("PERF", "perf")
path = pathlib.Path("build/defs-1000.ndjson")
out = pathlib.Path("results/profile")
out.mkdir(exist_ok=True)
commands = {
    "io": ["build/profile", path],
    "stock-lines": ["build/profile-stock", path, "lines"],
    "lines": ["build/profile", path, "lines"],
    "stock-parse": ["build/profile-stock", path, "parse"],
    "parse": ["build/profile", path, "parse"],
    "stock": ["build/stock", path, "--ref"],
    "ref": ["build/check", path, "--ref"],
    "fast": ["build/check", path, "--fast"],
    "dual": ["build/check", path, "--dual"],
    "pluplu": [".vendor/pluplu/pluplu", "-j", "1", path],
}
events = "instructions:u,cycles:u,branch-misses:u,cache-misses:u"
with (out/"environment").open("w") as f:
    for cmd in [["git","rev-parse","HEAD"],[perf,"--version"],["uname","-a"]]:
        subprocess.run(cmd, stdout=f, check=True)
    for item in sorted({v[0] for v in commands.values()} | {str(path)}):
        print(item,hashlib.sha256(pathlib.Path(item).read_bytes()).hexdigest(),file=f)
for name, command in commands.items():
    subprocess.run(command, check=True)
    with (out/(name+".stat")).open("w") as f:
        subprocess.run([perf,"stat","-r","5","-e",events,"--",*command],stderr=f,check=True)
with (out/"times.tsv").open("w") as table, path.open("rb") as source:
    print("condition","trial","program","wall_ns_including_time",sep="\t",file=table)
    for condition in ["warm","eviction-requested"]:
        for i in range(6):
            for name in ["stock","ref","fast","pluplu"][::1 if i%2==0 else -1]:
                if condition == "warm":
                    source.seek(0)
                    source.read()
                else:
                    os.posix_fadvise(source.fileno(),0,0,os.POSIX_FADV_DONTNEED)
                start = time.perf_counter_ns()
                result = subprocess.run(["/usr/bin/time","-v",*commands[name]],stderr=subprocess.PIPE,check=True)
                elapsed = time.perf_counter_ns()-start
                with (out/(condition+"-"+name+".log")).open("wb" if i==0 else "ab") as f:
                    f.write(result.stderr)
                print(condition,i,name,elapsed,sep="\t",file=table)
