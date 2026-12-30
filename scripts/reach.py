#!/usr/bin/env python3
"""Build one module with the direct compiler, with every public function reachable.

  python3 -I scripts/reach.py MODULE...        one line per module
  python3 -I scripts/reach.py a+b+c            the modules a, b and c whole in one unit
  python3 -I scripts/reach.py --all

check.py type-checks a module. The direct compiler (next_coda) can still refuse what the
checker took, and it only looks at what `main` reaches. So this writes a program that
calls every {pub} function of the module (behind a test that is never true), takes the
module whole and every other module cut down to what is used, and builds it without
--memory. The answer must end with "through Coda"; if it does not, the unit went to
the generator, and scripts/why.py says what the direct compiler refused.

The program is src/test/reach_probe.lyr; it is removed afterwards.
"""
import os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
PROBE = os.path.join(SRC, "test", "reach_probe.lyr")
ZERO = {"u64": "0", "u32": "0", "u16": "0", "u8": "0", "i32": "0", "i64": "0", "bool": "false",
        "str": '""', "f64": "0.0", "mut ram": "m", "()": "()"}


def publics(mod):
    """(name, [parameter types]) of the {pub} functions of a module"""
    text = open(os.path.join(SRC, mod + ".lyr")).read()
    out, skipped = [], []
    for m in re.finditer(r"^let \{pub\} (\w+)\s*:\s*([^=]*?):=\s*$", text, re.M):
        name, ty = m.group(1), " ".join(m.group(2).split())
        if "->" not in ty:
            continue
        ty = ty.split(" / ")[0]
        parts = [p.strip() for p in ty.split("->")]
        params = parts[:-1]
        if all(p in ZERO for p in params) and params and params[0] == "mut ram":
            out.append((name, params))
        else:
            skipped.append(name)
    return out, skipped


def probe(mod):
    # a group "a+b+c": the public functions of all of them, and all of them whole
    fns, skipped = [], []
    for one in mod.split("+"):
        f, sk = publics(one)
        fns += f
        skipped += sk
    effects = []
    for one in mod.split("+"):
        with open(os.path.join(SRC, one + ".lyr")) as src:
            for head in re.findall(r"^let \{pub\} \w+\s*:\s*([^=]*?):=", src.read(), re.M):
                for effect in ("clock", "fs.read", "process"):
                    if effect in head and effect not in effects:
                        effects.append(effect)
    extra = "".join(e + ", " for e in effects)
    row = " / " + extra + "alloc, state, diverge, fail escape"
    parts = []
    lines = ["// Written by scripts/reach.py: every public function of %s, never run." % mod,
             "let env.std.(fs, host.(exit, failure, success))", ""]
    for k in range(0, len(fns), 16):
        parts.append("part_%d" % (k // 16))
        lines.append("let part_%d : mut ram -> ()%s :=" % (k // 16, row))
        lines.append("  | m -> (")
        for name, params in fns[k:k + 16]:
            lines.append("    let _ := %s %s;" % (name, " ".join(ZERO[p] for p in params)))
        lines.append("    ()")
        lines.append("  )")
        lines.append("")
    lines.append("let all : mut ram -> ()%s :=" % row)
    lines.append("  | m -> match m.depth with")
    lines.append("    | 4242 -> (")
    for p in parts:
        lines.append("      %s m;" % p)
    lines.append("      ()")
    lines.append("    )")
    lines.append("    | _ -> ()")
    lines.append("")
    lines += ["let main : () -> exit / " + extra + "alloc, io, state, diverge, log :=",
              "  | () -> match with attempt (ram_new ()) with",
              "    | ok fresh -> (",
              "      let m := mut fresh;",
              "      match with attempt (all m) with",
              "        | ok _ -> success",
              "        | err _ -> failure 1",
              "    )",
              "    | err _ -> failure 2", ""]
    open(PROBE, "w").write("\n".join(lines))
    return len(fns), skipped


def run(mod):
    n, skipped = probe(mod)
    out = os.path.join(ROOT, "build", "_reach")
    r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "check.py"), "--build", out,
                        "--real", mod.replace("+", ","), "test/reach_probe"], capture_output=True, text=True, cwd=ROOT)
    text = (r.stdout + r.stderr).strip()
    first = text.split("\n")[0] if text else ""
    if "through Coda" in text:
        verdict = "coda"
    elif text.startswith("Built"):
        verdict = "GENERATOR"
    else:
        verdict = "FAILED"
    extra = "" if verdict == "coda" else "  " + first[:150]
    size = sum(os.path.getsize(os.path.join(SRC, one + ".lyr")) for one in mod.split("+"))
    print("%-10s %-14s %3d public called, %d not, %d bytes%s" % (verdict, mod, n, len(skipped), size, extra), flush=True)
    return verdict == "coda"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--all" in sys.argv:
        args = sorted(f[:-4] for f in os.listdir(SRC) if f.endswith(".lyr") and not f.startswith(".")
                      and not f.startswith(("lay_", "const_")) and f not in ("globals.lyr", "entry.lyr"))
    good = True
    try:
        for mod in args:
            good = run(mod) and good
    finally:
        if os.path.exists(PROBE) and "--keep" not in sys.argv:
            os.remove(PROBE)
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()
