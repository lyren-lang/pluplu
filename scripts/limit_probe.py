#!/usr/bin/env python3
"""Find the size at which each size limit of `lyr build --dialect full` fires.

Usage: limit_probe.py LYR [--work DIR] [--only NAME,...] [--path coda|gen] [--time]
                          [--emit NAME N DIR] [--list]

Every probe is a generator of a full-dialect unit of size N. The script doubles N
until the build fails, bisects, and prints the last N that builds, the first one
that does not, and what lyr said there. Each build runs in an empty directory, so
no result comes from the cache.

--path coda  (default) the usual build, through next_coda where it can.
--path gen   adds --memory 64, which forces next_collect/next_generate/bind.
--time       build realistic units of growing size and report the time.
Point LYR at a patched compiler to see how far the limits moved.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

HEAD = "let env.core.num.(u32)\n"


def imports(by_module):
    return "".join(
        "let env.%s.(%s)\n" % (m, ", ".join(sorted(ns)))
        for m, ns in sorted(by_module.items())
    )


def fun_body(i, calls):
    """A small function of about 90 bytes."""
    expr = "n + %d" % (i % 97)
    for c in calls:
        expr += " + %s n" % c
    return "let {pub} f%d : u32 -> u32 :=\n  | n -> %s\n\n" % (i, expr)


def funs(n, modules=1):
    """n functions, a binary tree of calls (depth log n), callees first."""
    files = {}
    per = (n + modules - 1) // modules
    owner = lambda i: i // per
    mods = (n - 1) // per + 1
    for m in range(mods):
        ids = range(m * per, min(n, (m + 1) * per))
        need, body = {}, []
        for i in reversed(ids):
            kids = [k for k in (2 * i + 1, 2 * i + 2) if k < n]
            for k in kids:
                if owner(k) != m:
                    need.setdefault("m%d" % owner(k), set()).add("f%d" % k)
            body.append(fun_body(i, ["f%d" % k for k in kids]))
        text = HEAD + imports(need) + "\n" + "".join(body)
        if mods == 1:
            files["main.lyr"] = text + "let main :=\n  | () -> f0 1\n"
        else:
            files["m%d.lyr" % m] = text
    if mods > 1:
        files["main.lyr"] = HEAD + "let env.m0.(f0)\n\nlet main :=\n  | () -> f0 1\n"
    return files


def modules(n):
    """n modules of one function each, a chain of imports."""
    files = {}
    for m in range(n):
        imp = "let env.m%d.(f%d)\n" % (m + 1, m + 1) if m + 1 < n else ""
        call = " + f%d n" % (m + 1) if m + 1 < n and m < 8 else ""
        files["m%d.lyr" % m] = HEAD + imp + "\nlet {pub} f%d : u32 -> u32 :=\n  | n -> n%s\n" % (m, call)
    need = ["let env.m%d.(f%d)\n" % (m, m) for m in range(n)]
    files["main.lyr"] = HEAD + "".join(need) + "\nlet main :=\n  | () -> f0 1\n"
    return files


def one(body):
    return {"main.lyr": HEAD + "\n" + body}


def big_lets(n):
    """One body with n lets in sequence."""
    lines = ["    let x%d := x%d + %d;\n" % (i, i - 1, i % 7) for i in range(1, n)]
    return one("let f : u32 -> u32 :=\n  | x0 -> (\n%s    x%d\n  )\n\nlet main :=\n  | () -> f 1\n"
               % ("".join(lines), n - 1))


def long_match(n):
    """One match with n numeral arms."""
    arms = "".join("    | %d -> %d\n" % (i, i + 1) for i in range(n - 1))
    return one("let f : u32 -> u32 :=\n  | x -> match x with\n%s    | _ -> 0\n\nlet main :=\n  | () -> f 1\n" % arms)


def many_clauses(n):
    cl = "".join("  | %d -> %d\n" % (i, i + 1) for i in range(n - 1))
    return one("let f : u32 -> u32 :=\n%s  | _ -> 0\n\nlet main :=\n  | () -> f 1\n" % cl)


def operator_chain(n):
    return one("let f : u32 -> u32 :=\n  | x -> %s\n\nlet main :=\n  | () -> f 1\n" % " + ".join(["x"] * n))


def nested_parens(n):
    return one("let f : u32 -> u32 :=\n  | x -> %sx%s\n\nlet main :=\n  | () -> f 1\n" % ("(1 + " * n, ")" * n))


def nested_match(n):
    s = "x"
    for _ in range(n):
        s = "(match x with\n | 0 -> 1\n | _ -> %s)" % s
    return one("let f : u32 -> u32 :=\n  | x -> %s\n\nlet main :=\n  | () -> f 1\n" % s)


def chain(n, callees_first):
    fs = []
    for i in range(n):
        body = "n + f%d n" % (i + 1) if i + 1 < n else "n"
        fs.append("let f%d : u32 -> u32 :=\n  | n -> %s\n\n" % (i, body))
    if callees_first:
        fs.reverse()
    return one("".join(fs) + "let main :=\n  | () -> f0 1\n")


def ring(n):
    fs = ["let f%d : u32 -> u32 / diverge :=\n  | n when n = 0 -> 0\n  | n -> f%d (n - 1)\n\n" % (i, (i + 1) % n) for i in range(n)]
    return {"main.lyr": HEAD + "let env.core.effect.(diverge)\n\n" + "".join(fs) + "let main :=\n  | () -> f0 1\n"}


def records(n):
    out = []
    for i in range(n):
        out.append("let r%d := (\n  a%d : u32,\n  b%d : u32,\n)\n\n" % (i, i, i))
        out.append("let g%d : u32 -> u32 :=\n  | n -> (\n    let v : r%d := (a%d := n, b%d := %d);\n    v.a%d + v.b%d\n  )\n\n" % (i, i, i, i, i % 9, i, i))
    return one("".join(out) + tree_main(n, "g"))


def tree_main(n, p):
    """Call p0..p(n-1) from main through helpers, without deep expressions."""
    out, level, k = [], ["%s%d" % (p, i) for i in range(n)], 0
    while len(level) > 1:
        nxt = []
        for j in range(0, len(level), 8):
            name = "t%d" % k
            k += 1
            out.append("let %s : u32 -> u32 :=\n  | n -> %s\n\n" % (name, " + ".join("%s n" % c for c in level[j:j + 8])))
            nxt.append(name)
        level = nxt
    return "".join(out) + "let main :=\n  | () -> %s 1\n" % level[0]


def sums(n):
    out = []
    for i in range(n):
        out.append("let s%d := (\n  | c%d\n  | d%d u32\n)\n\n" % (i, i, i))
        out.append("let g%d : u32 -> u32 :=\n  | n -> (\n    let v : s%d := d%d n;\n    match v with\n    | c%d -> 0\n    | d%d x -> x\n  )\n\n" % (i, i, i, i, i))
    return one("".join(out) + tree_main(n, "g"))


def record_fields(n):
    fields = "".join("  a%d : u32,\n" % i for i in range(n))
    init = ", ".join("a%d := n" % i for i in range(n))
    return one("let r := (\n%s)\n\nlet g : u32 -> u32 :=\n  | n -> (\n    let v : r := (%s);\n    v.a0\n  )\n\nlet main :=\n  | () -> g 1\n" % (fields, init))


def sum_ctors(n):
    cons = "".join("  | c%d\n" % i for i in range(n))
    return one("let s := (\n%s)\n\nlet g : s -> u32 :=\n  | c0 -> 1\n  | _ -> 0\n\nlet main :=\n  | () -> g c%d\n" % (cons, n - 1))


def params(n):
    ty = " -> ".join(["u32"] * (n + 1))
    names = " ".join("a%d" % i for i in range(n))
    return one("let f : %s :=\n  | %s -> a0\n\nlet main :=\n  | () -> f %s\n" % (ty, names, " ".join(["1"] * n)))


def generic_uses(n):
    """One generic function used at n distinct record types."""
    out = ["let pick : a -> a -> u32 -> a :=\n  | x y k -> match k with\n    | 0 -> x\n    | _ -> y\n\n"]
    for i in range(n):
        out.append("let r%d := (\n  a%d : u32,\n)\n\n" % (i, i))
        out.append("let g%d : u32 -> u32 :=\n  | n -> (\n    let v : r%d := (a%d := n,);\n    let w : r%d := (a%d := 1,);\n    let z : r%d := pick v w n;\n    z.a%d\n  )\n\n" % (i, i, i, i, i, i, i))
    return one("".join(out) + tree_main(n, "g"))


def generic_calls(n):
    """n functions that call one generic function at one type."""
    out = ["let pick : a -> a -> u32 -> a :=\n  | x y k -> match k with\n    | 0 -> x\n    | _ -> y\n\n"]
    for i in range(n):
        out.append("let g%d : u32 -> u32 :=\n  | n -> pick n %d n\n\n" % (i, i % 9))
    return one("".join(out) + tree_main(n, "g"))


def generic_decls(n):
    out = []
    for i in range(n):
        out.append("let p%d : a -> a -> u32 -> a :=\n  | x y k -> match k with\n    | 0 -> x\n    | _ -> y\n\nlet g%d : u32 -> u32 :=\n  | n -> p%d n %d n\n\n" % (i, i, i, i % 9))
    return one("".join(out) + tree_main(n, "g"))


def texts(n):
    out = ["let g%d : u32 -> u32 / log :=\n  | n -> (\n    println \"text number %d\";\n    n\n  )\n\n" % (i, i) for i in range(n)]
    body = "".join("    let _ := g%d 1;\n" % i for i in range(n))
    return {"main.lyr": HEAD + "let env.core.effect.(log)\nlet env.std.(io.(println))\n\n" + "".join(out) + "let main :=\n  | () -> (\n%s    0\n  )\n" % body}


def locals_wide(n):
    """n locals alive at once (all used at the end through pairwise lets)."""
    lets = "".join("    let x%d := n + %d;\n" % (i, i) for i in range(n))
    uses = "".join("    let s%d := s%d + x%d;\n" % (i + 1, i, i) for i in range(n))
    return one("let f : u32 -> u32 :=\n  | n -> (\n%s    let s0 := 0;\n%s    s%d\n  )\n\nlet main :=\n  | () -> f 1\n" % (lets, uses, n))


def raw_bytes(n):
    """About n bytes of source in few tokens: long names."""
    k = max(1, n // 800)
    name = "v" * 200
    out = ["let %s%d : u32 -> u32 :=\n  | %s -> %s\n\n" % (name, i, name, name) for i in range(k)]
    return one("".join(out) + "let main :=\n  | () -> %s0 1\n" % name)


def comments(n):
    """n bytes of files that are mostly comment."""
    line = "// " + "x" * 96 + "\n"
    return one(line * (n // 100) + "let main :=\n  | () -> 1\n")


def dense(n):
    """Functions of many tokens and nodes, few declarations (~n tokens)."""
    per = 100  # tokens per line group
    fs = []
    k = max(1, n // 1000)
    for i in range(k):
        lines = "".join("    let x%d := x%d + 1 + x%d * 2 + 3;\n" % (j, j - 1, j - 1) for j in range(1, 70))
        fs.append("let f%d : u32 -> u32 :=\n  | x0 -> (\n%s    x69\n  )\n\n" % (i, lines))
    return one("".join(fs) + tree_main(k, "f"))


def realistic(n, mods=1):
    """n declarations in the mix of an ordinary program, over `mods` modules.

    Each group of 4 has a record, a sum and two functions (~600 bytes)."""
    files = {}
    groups = max(1, n // 4)
    per = (groups + mods - 1) // mods
    used = (groups - 1) // per + 1
    for m in range(used):
        ids = range(m * per, min(groups, (m + 1) * per))
        body, need = [], {}
        for i in reversed(ids):
            kids = [k for k in (2 * i + 1, 2 * i + 2) if k < groups]
            for k in kids:
                if k // per != m:
                    need.setdefault("m%d" % (k // per), set()).add("h%d" % k)
            call = "".join(" + h%d n" % k for k in kids)
            body.append("""let {{pub}} r{i} := (
  left{i}  : u32,
  right{i} : u32,
)

let {{pub}} s{i} := (
  | zero{i}
  | one{i} u32
  | two{i} (u32, u32)
)

let {{pub}} e{i} : s{i} -> u32 :=
  | zero{i} -> 0
  | one{i} a -> a + 1
  | two{i} (a, b) -> a * b + {k}

let {{pub}} h{i} : u32 -> u32 :=
  | n -> (
    let v : r{i} := (left{i} := n, right{i} := n + {k});
    let w : s{i} := two{i} (v.left{i}, v.right{i});
    let total := e{i} w + v.left{i} * 3;
    match total with
    | 0 -> 1
    | _ -> total{call}
  )

""".format(i=i, k=i % 13, call=call))
        text = HEAD + imports(need) + "\n" + "".join(body)
        if used == 1:
            files["main.lyr"] = text + "let main :=\n  | () -> h0 1\n"
        else:
            files["m%d.lyr" % m] = text
    if used > 1:
        files["main.lyr"] = HEAD + "let env.m0.(h0)\n\nlet main :=\n  | () -> h0 1\n"
    return files


def bodies(k, lets):
    """k functions whose bodies are lets sequential lets."""
    fs = []
    for i in range(k):
        ls = "".join("    let v%d := v%d + %d;\n" % (j, j - 1, j) for j in range(1, lets + 1))
        fs.append("let f%d : u32 -> u32 :=\n  | v0 -> (\n%s    v%d\n  )\n\n" % (i, ls, lets))
    return one("".join(fs) + tree_main(k, "f"))


def references(n):
    """n functions that each call up to 22 earlier ones: about 22n references."""
    fs = []
    for i in range(n):
        calls = "".join(" + f%d n" % k for k in range(max(0, i - 22), i))
        fs.append("let f%d : u32 -> u32 :=\n  | n -> n%s\n\n" % (i, calls))
    return one("".join(fs) + "let main :=\n  | () -> f0 1\n")


def generic_heavy(n):
    """n functions of 100 calls of a generic function of four inputs, for the
    checker's step limit."""
    out = ["let first : a -> b -> c -> d -> a :=\n  | x _ _ _ -> x\n\n"]
    for i in range(n):
        lets = "".join("    let x%d := first x%d x%d x%d x%d;\n" % (j, j - 1, j - 1, j - 1, j - 1) for j in range(1, 101))
        out.append("let g%d : u32 -> u32 :=\n  | x0 -> (\n%s    x100\n  )\n\n" % (i, lets))
    return one("".join(out) + tree_main(n, "g"))


# name -> (generator, start, max, meaning of N)
PROBES = {
    "funs_one": (lambda n: funs(n), 64, 40000, "functions in one file"),
    "funs_mod10": (lambda n: funs(n, 10), 64, 40000, "functions over 10 modules"),
    "modules": (modules, 8, 1000, "modules of one function"),
    "big_lets": (big_lets, 8, 40000, "lets in one body"),
    "locals_wide": (locals_wide, 8, 4000, "locals alive at once"),
    "long_match": (long_match, 8, 20000, "numeral arms of one match"),
    "clauses": (many_clauses, 4, 4000, "clauses of one function"),
    "operator_chain": (operator_chain, 4, 4000, "operands of one + chain"),
    "nested_parens": (nested_parens, 2, 1000, "nested parentheses"),
    "nested_match": (nested_match, 2, 1000, "nested match"),
    "chain_callees_first": (lambda n: chain(n, True), 8, 20000, "call chain, callee declared first"),
    "chain_callers_first": (lambda n: chain(n, False), 8, 20000, "call chain, caller declared first"),
    "ring": (ring, 2, 2000, "functions in one recursive ring"),
    "records": (records, 8, 20000, "record types (+1 function each)"),
    "sums": (sums, 8, 20000, "sum types (+1 function each)"),
    "record_fields": (record_fields, 2, 4000, "fields of one record"),
    "sum_ctors": (sum_ctors, 2, 4000, "constructors of one sum"),
    "params": (params, 2, 1000, "parameters of one function"),
    "generic_uses": (generic_uses, 4, 8000, "types one generic function is used at"),
    "generic_calls": (generic_calls, 8, 20000, "callers of one generic function"),
    "generic_decls": (generic_decls, 4, 8000, "generic functions, one use each"),
    "texts": (texts, 8, 8000, "distinct text literals"),
    "raw_bytes": (raw_bytes, 16000, 2000000, "bytes of source (long names)"),
    "comments": (comments, 16000, 2000000, "bytes of files (comments)"),
    "bodies6": (lambda n: bodies(n, 6), 16, 900, "functions of 6 lets (Coda path)"),
    "bodies15": (lambda n: bodies(n, 15), 16, 900, "functions of 15 lets (Coda path)"),
    "references": (references, 16, 1000, "functions with 22 calls each"),
    "generic_heavy": (generic_heavy, 4, 100, "functions of 100 generic calls"),
    "dense": (dense, 2000, 800000, "~tokens in dense bodies"),
    "realistic": (realistic, 16, 20000, "declarations of an ordinary mix"),
    "realistic_mod25": (lambda n: realistic(n, 25), 16, 20000, "same over 25 modules"),
}


def size_of(files):
    return sum(len(v) for v in files.values())


def build(lyr, files, work, extra, timeout):
    d = tempfile.mkdtemp(prefix="p.", dir=work)
    try:
        for name, text in files.items():
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
        t = time.time()
        try:
            p = subprocess.run([lyr, "build", "--dialect", "full", *extra, "main.lyr", "--out", "prog"],
                               cwd=d, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return (False, "timeout", "no answer after %ds" % timeout, timeout, "")
        dt = time.time() - t
        out = (p.stdout + p.stderr).decode("utf-8", "replace")
        ok = p.returncode == 0 and os.path.exists(os.path.join(d, "prog"))
        if ok:
            note = out.strip().splitlines()[-1] if out.strip() else ""
            # A built program has to run as well.
            r = subprocess.run([os.path.join(d, "prog")], capture_output=True, timeout=30)
            if r.returncode != 0:
                return (False, "run:%d" % r.returncode, "built program fails: " + note, dt, note)
            return (True, 0, note, dt, out.strip())
        lines = [l for l in out.splitlines() if l.strip()]
        msg = [l for l in lines if "error[" in l or l.startswith("lyr:")]
        picked = (msg or lines)[:2]
        msg = " / ".join(picked)[:300]
        return (False, p.returncode, msg or "(no output)", dt, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def probe(lyr, name, work, extra, timeout):
    gen, start, top, meaning = PROBES[name]
    good, bad, n, info = 0, None, start, None
    while n <= top:
        files = gen(n)
        r = build(lyr, files, work, extra, timeout)
        if r[0]:
            good, ginfo = n, (size_of(files), r[3], r[2])
            if n == top:
                break
            n = min(top, n * 2)
        else:
            bad, info = n, (size_of(files), r)
            break
    if bad is None:
        print("%-20s no limit up to N=%d (%s, %d bytes, %.2fs) %s" % ((name, good, meaning) + ginfo), flush=True)
        return
    while bad - good > 1:
        mid = (good + bad) // 2
        files = gen(mid)
        r = build(lyr, files, work, extra, timeout)
        if r[0]:
            good = mid
        else:
            bad, info = mid, (size_of(files), r)
    gsize = size_of(gen(good)) if good else 0
    bsize, r = info
    print("%-20s ok N=%d (%d B)  fail N=%d (%d B)  status=%s  %s   [N = %s]"
          % (name, good, gsize, bad, bsize, r[1], r[2], meaning), flush=True)


def sized(target):
    """About target bytes (from 140,000): 700 functions of six lets each, with longer
    names as the target grows."""
    k = 700
    pad = max(1, (target // k - 160) // 12)
    v = "v" * pad
    fs = []
    for i in range(k):
        lets = "".join("    let %s%d := %s%d + %d;\n" % (v, j, v, j - 1, j) for j in range(1, 6))
        fs.append("let f%d : u32 -> u32 :=\n  | %s0 -> (\n%s    %s5\n  )\n\n" % (i, v, lets, v))
    return one("".join(fs) + tree_main(k, "f"))


def timing(lyr, work, extra, timeout):
    print("sized units (about 800 declarations): bytes  result  seconds")
    for target in (100000, 150000, 200000, 250000):
        files = sized(target)
        r = build(lyr, files, work, extra, timeout)
        for _ in range(2):
            if r[0]:
                r2 = build(lyr, files, work, extra, timeout)
                r = r if r[3] < r2[3] else r2
        print("%8d  %s  %.3f  %s" % (size_of(files), "ok" if r[0] else "FAIL", r[3], r[2]), flush=True)
    print("decls  modules  bytes  result  seconds  note")
    for mods in (1, 25):
        for n in (40, 80, 160, 320, 480, 640, 800, 960, 1600, 2400, 4000, 6000):
            files = realistic(n, mods)
            best, r = None, None
            for _ in range(3):
                r = build(lyr, files, work, extra, timeout)
                if not r[0]:
                    break
                best = r[3] if best is None else min(best, r[3])
            if r[0]:
                print("%5d %4d %8d  ok    %.3f  %s" % (n, mods, size_of(files), best, r[2]), flush=True)
            else:
                print("%5d %4d %8d  FAIL  %.3f  status=%s %s" % (n, mods, size_of(files), r[3], r[1], r[2]), flush=True)
                break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lyr", nargs="?")
    ap.add_argument("--work", default=None)
    ap.add_argument("--only", default=None)
    ap.add_argument("--path", choices=["coda", "gen"], default="coda")
    ap.add_argument("--time", action="store_true")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--emit", nargs=3, metavar=("NAME", "N", "DIR"))
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        for k, v in PROBES.items():
            print(k, "-", v[3])
        return
    if a.emit:
        name, n, d = a.emit
        os.makedirs(d, exist_ok=True)
        files = PROBES[name][0](int(n))
        for fname, text in files.items():
            with open(os.path.join(d, fname), "w") as f:
                f.write(text)
        print(len(files), "files", size_of(files), "bytes")
        return
    if not a.lyr:
        ap.error("the path of lyr is required")
    lyr = os.path.abspath(a.lyr)
    work = a.work or tempfile.mkdtemp(prefix="limit_probe.")
    os.makedirs(work, exist_ok=True)
    extra = ["--memory", "64"] if a.path == "gen" else []
    if a.time:
        timing(lyr, work, extra, a.timeout)
        return
    for name in (a.only.split(",") if a.only else PROBES):
        probe(lyr, name, work, extra, a.timeout)


if __name__ == "__main__":
    main()
