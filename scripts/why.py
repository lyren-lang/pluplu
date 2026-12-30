#!/usr/bin/env python3
"""Say why a program did not build "through Coda".

  python3 -I scripts/why.py --real a,b,c test/NAME      (the arguments of check.py --build)

`lyr build` asks the direct compiler (next_coda) first. If it refuses the unit, the build
goes on with the generator without a word, and the limits of the generator (62 frame
words, 524,288 bytes of S0, 1,024 declarations) then show at places that are not the cause
(lyren#7672). This runs the build under strace and prints what each of the two answered,
with the source at the offset of the answer.

  next_coda -> unsupported clauses@N     a call of a library function that is a set of
                                         clauses chosen by type, as vec.fill (lyren#7671)
  next_coda -> unsupported recursion@N   not a refusal: the driver asks again, and the
                                         build still ends "through Coda"
"""
import ast, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    args = sys.argv[1:]
    real = ""
    if "--real" in args:
        i = args.index("--real")
        real = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1 or shutil.which("strace") is None:
        sys.exit(__doc__)
    prog = args[0]
    lyr = open(os.path.join(ROOT, ".vendor", "lyr-path")).read().strip()
    with tempfile.TemporaryDirectory() as tmp:
        unit = os.path.join(tmp, "unit")
        env = dict(os.environ, CHECK_KEEP=unit)
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "check.py"), "--build",
                        os.path.join(tmp, "first"), "--real", real, prog], capture_output=True, env=env, cwd=ROOT)
        shutil.rmtree(os.path.join(unit, ".work"), ignore_errors=True)
        trace = os.path.join(tmp, "trace")
        r = subprocess.run(["strace", "-f", "-s", "4000000", "-e", "trace=execve,write", "-o", trace,
                            lyr, "build", "--dialect", "full", prog + ".lyr", "--out", os.path.join(tmp, "out")],
                           cwd=unit, capture_output=True, text=True)
        print((r.stdout + r.stderr).strip()[:600])
        tool_of, run, joined, answers = {}, [], None, []
        for line in open(trace, errors="replace"):
            m = re.match(r'(\d+) +execve\("([^"]+)"', line)
            if m:
                tool = os.path.basename(m.group(2))
                tool_of[m.group(1)] = tool
                # what the driver wrote last before the parser starts is the unit, joined
                if tool == "lsp_parse" and joined is None and run:
                    joined = b"".join(ast.literal_eval('b"' + b + '"') for _, b in run)
                continue
            m = re.match(r'(\d+) +write\((\d+), "((?:[^"\\]|\\.)*)"(\.\.\.)?, (\d+)', line)
            if not m:
                continue
            pid, fd, body = m.group(1), m.group(2), m.group(3)
            tool = tool_of.get(pid, "?")
            if tool == "lyr" and fd not in ("1", "2"):
                if run and run[-1][0] != fd:
                    run = []
                run.append((fd, body))
            if re.match(r"(unsupported|limit|rejected|internal|uncopied) ", body):
                answers.append((tool, body.replace("\\n", "")))
        print("the unit has", len(joined or b""), "bytes (the parser reads 262,143)")
        for tool, body in answers:
            print(tool, "->", body)
            m = re.search(r"@(\d+)", body)
            if m and joined:
                o = int(m.group(1))
                before = joined[max(0, o - 300):o].decode(errors="replace")
                after = joined[o:o + 160].decode(errors="replace")
                print("    ..." + before.replace("\n", "\n    ") + "  <<<HERE>>>  " + after.replace("\n", "\n    "))


if __name__ == "__main__":
    main()
