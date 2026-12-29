"""Construct small well-typed controls and mutate a single edge of each DAG."""
import json
import pathlib
import subprocess
import tempfile

meta = {"meta":{"exporter":{"name":"lean4export","version":"3.2.0"},
                "format":{"version":"3.2.0"},"lean":{"version":"4.38.0-rc1","githash":"0"*40}}}
start = [meta, {"in":1,"str":{"pre":0,"str":"example"}},
         {"il":1,"succ":0}, {"ie":0,"sort":1}, {"ie":1,"sort":0}]
def declare(i, t=0):
    return {"def":{"all":[1],"levelParams":[],"name":1,"safety":"safe",
                   "hints":"opaque","type":t,"value":i}}

def binder(domain, body):
    return {"name":0,"binderInfo":"default","type":domain,"body":body}

def beta(arg):
    return start + [{"ie":2,"lam":binder(0,1)}, {"ie":3,"app":{"fn":2,"arg":arg}}, declare(3)]

def zeta(value):
    return start + [{"ie":2,"letE":{"name":0,"nondep":False,"type":0,"value":value,"body":1}},
                    declare(2)]

def identity(index):
    return start + [{"ie":2,"bvar":index},{"ie":3,"forallE":binder(0,0)},
                    {"ie":4,"lam":binder(0,2)}, declare(4,3)]

def run(name, rows, expected, oracle=True):
    data = "".join(json.dumps(row, separators=(",",":"))+"\n" for row in rows)
    with tempfile.NamedTemporaryFile(suffix=".ndjson") as f:
        f.write(data.encode())
        f.flush()
        for mode in ["--ref","--fast","--dual","--both"]:
            code = subprocess.run(["build/check",f.name,mode],timeout=3).returncode
            if code != expected:
                raise AssertionError((name,mode,code,expected))
        if oracle:
            code = subprocess.run([".vendor/pluplu/pluplu","-j","1",f.name],timeout=3).returncode
            if code != expected:
                raise AssertionError((name,"pluplu",code,expected))
    print("ok",name)

run("well-typed let",zeta(1),0)
run("erased ill-typed let value",zeta(0),1)
run("well-typed unused argument",beta(1),0)
run("erased ill-typed argument",beta(0),1)
run("bound occurrence",identity(0),0)
run("loose occurrence",identity(1),1)
run("sort mismatch",start+[declare(0)],1)
run("duplicate declaration",start+[declare(1),declare(1)],1)
run("out of range expression",start+[declare(999)],2,False)
run("ambiguous row",start+[{"ie":2,"sort":0,"bvar":0},declare(2)],2,False)
run("unknown format",start+[declare(1),{"unknown":{}}],2,False)
run("self reference",start+[{"ie":2,"const":{"name":1,"us":[]}},declare(2)],1)
shared = [{"ie":i,"app":{"fn":i-1,"arg":i-1}} for i in range(2,50)]
run("exponential DAG budget",start+shared+[declare(49)],2,False)
