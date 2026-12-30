#!/usr/bin/env python3
"""Type-check, or build, modules of the port on their own.

A Lyren program is one unit: a file and everything it imports, and a unit
has a 262,143-byte parser limit (lyren#7673). The port exceeds it, so a
module cannot be checked together with the real modules it calls. This tool
checks it against a cut of them instead: of every other module only the
declarations that are used, and of a function only its type, with a body that
fails.

  python3 -I scripts/check.py ref_tc_2            # check src/ref_tc_2.lyr
  python3 -I scripts/check.py level level_h     # each on its own
  python3 -I scripts/check.py --all               # every module, a line for each
  python3 -I scripts/check.py --build build/t --real bignum,bignum_h,base,base_h test/bignum_test
        # a program: the named modules whole, the rest cut

It also keeps the imports: a module names what it uses from other modules of
the port without saying where it is from, and the tool writes the lines
`let env.package.X.(...)` at the top of the file (and `lyr fix` the env.core
ones). Do not write those by hand.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
DECL = re.compile(r"^let (\{pub\} )?([A-Za-z_][A-Za-z0-9_]*)\b")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ALWAYS_WHOLE = {"machine"}


def lyr():
    with open(os.path.join(ROOT, ".vendor", "lyr-path")) as f:
        return f.read().strip()


def code_only(text):
    """The text without comments and without the letters of strings (holes stay)."""
    out = []
    i, n = 0, len(text)
    depth = []          # for each open string: depth of braces inside a hole, or -1 in plain text
    while i < n:
        c = text[i]
        if depth and depth[-1] == -1:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                depth.pop()
                i += 1
                continue
            if c == "$" and i + 1 < n and text[i + 1] == "{":
                depth[-1] = 1
                i += 2
                out.append(" ")
                continue
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == '"':
            depth.append(-1)
            i += 1
            out.append(' "" ')
            continue
        if depth:
            if c == "{":
                depth[-1] += 1
            elif c == "}":
                depth[-1] -= 1
                if depth[-1] == 0:
                    depth[-1] = -1
                    i += 1
                    out.append(" ")
                    continue
        out.append(c)
        i += 1
    return "".join(out)


class Module:
    def __init__(self, name, path):
        self.name, self.path = name, path
        with open(path, encoding="utf-8") as f:
            self.text = f.read()
        self.lines = self.text.split("\n")
        self.decls = {}       # name -> (is_pub, first line, end line)
        starts = []
        for i, line in enumerate(self.lines):
            m = DECL.match(line)
            if m and not line.startswith("let env."):
                starts.append((i, m.group(2), bool(m.group(1))))
        for k, (i, name_, pub) in enumerate(starts):
            end = len(self.lines)
            for j in range(i + 1, len(self.lines)):
                l = self.lines[j]
                if l.startswith("let ") or l.startswith("//"):
                    end = j
                    break
            self.decls[name_] = (pub, i, end)
        # the constructors of a sum type are names of the module too
        self.ctors = {}
        for name_, (pub, i, end) in self.decls.items():
            if not self.lines[i].rstrip().endswith(":= ("):
                continue
            for j in range(i + 1, end):
                mm = re.match(r"^\s+\| ([a-z_][a-z0-9_]*)", self.lines[j])
                if mm:
                    self.ctors[mm.group(1)] = name_

    def decl_text(self, name):
        pub, i, end = self.decls[name]
        return "\n".join(self.lines[i:end]).rstrip()

    def is_function(self, name):
        head = self.decl_text(name).split(":=", 1)[0]
        return "->" in head

    def stub(self, name):
        text = self.decl_text(name)
        head = text.split(":=", 1)[0]
        ty = head.split(":", 1)[1]
        ty = ty.split(" / ")[0] if " / " in ty else ty.rsplit("/", 1)[0] if "/" in ty else ty
        depth = 0
        arrows = 0
        k = 0
        while k < len(ty):
            c = ty[k]
            if c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
            elif c == "-" and ty[k:k + 2] == "->" and depth == 0:
                arrows += 1
                k += 1
            k += 1
        if "fail escape" not in head:
            return text          # a function that cannot fail is small: take it whole
        return "%s:=\n  | %s -> fail (bug \"stub\")" % (head, " ".join("_" for _ in range(arrows)))


def load():
    mods = {}
    for f in sorted(os.listdir(SRC)):
        if f.endswith(".lyr") and not f.startswith("."):
            mods[f[:-4]] = Module(f[:-4], os.path.join(SRC, f))
    tdir = os.path.join(SRC, "test")
    if os.path.isdir(tdir):
        for f in sorted(os.listdir(tdir)):
            if f.endswith(".lyr"):
                mods["test/" + f[:-4]] = Module("test/" + f[:-4], os.path.join(tdir, f))
    return mods


def index(mods):
    where = {}
    twice = []
    for name, m in mods.items():
        if name.startswith("test/"):
            continue
        for d, (pub, i, end) in m.decls.items():
            if not pub:
                continue
            if d in where and where[d] != name:
                twice.append((d, where[d], name))
            where.setdefault(d, name)
        for c, parent in m.ctors.items():
            if m.decls[parent][0]:
                where.setdefault(c, name)
    return where, twice


def without_imports(lines):
    """The lines that are not part of a `let env. ...` import, which may go over several lines."""
    out = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("let env."):
            if "(" in lines[i] and lines[i].count("(") > lines[i].count(")"):
                while i < len(lines) and not lines[i].startswith(")"):
                    i += 1
            i += 1
            continue
        out.append(lines[i])
        i += 1
    return out


def uses(m, where):
    """What module m needs from the others: module -> set of names."""
    code = code_only("\n".join(without_imports(m.lines)))
    need = {}
    for tok in set(IDENT.findall(code)):
        if tok in m.decls:
            continue
        owner = where.get(tok)
        if owner and owner != m.name:
            need.setdefault(owner, set()).add(tok)
    return need


def write_imports(m, need):
    """Replaces the env.package lines of the file; True when the file changed."""
    kept = []
    i = 0
    lines = m.lines
    while i < len(lines):
        if lines[i].startswith("let env.package."):
            if "(" in lines[i] and ")" not in lines[i]:
                while i < len(lines) and ")" not in lines[i]:
                    i += 1
            i += 1
            continue
        kept.append(lines[i])
        i += 1
    block = []
    for owner in sorted(need):
        names = sorted(need[owner])
        one = "let env.package.%s.(%s)" % (owner, ", ".join(names))
        if len(one) <= 110:
            block.append(one)
        else:
            block.append("let env.package.%s.(" % owner)
            row = " "
            for n in names:
                if len(row) + len(n) + 2 > 108:
                    block.append(row.rstrip())
                    row = " "
                row += " %s," % n
            block.append(row.rstrip())
            block.append(")")
    at = 0
    while at < len(kept) and kept[at].startswith("//"):
        at += 1
    new = kept[:at] + block + kept[at:]
    text = "\n".join(new)
    if text != m.text:
        with open(m.path, "w", encoding="utf-8") as f:
            f.write(text)
        return True
    return False


def refresh(name):
    """Imports of one file, by this tool and by lyr fix. Returns the module as it is now."""
    mods = load()
    where, twice = index(mods)
    m = mods[name]
    write_imports(m, uses(m, where))
    return twice


def fix_core(tmp, name, mods):
    """`lyr fix` for the env.core imports, on the copy in the cut unit (among the real modules
    the unit is too large for it); the fixed file goes back to src."""
    path = os.path.join(tmp, name + ".lyr")
    before = open(path, encoding="utf-8").read()
    subprocess.run([lyr(), "fix", "--dialect", "full", "--write", name + ".lyr"], capture_output=True, text=True, cwd=tmp)
    after = open(path, encoding="utf-8").read()
    if after != before and after.strip():
        with open(mods[name].path, "w", encoding="utf-8") as f:
            f.write(after)


def cut(tmp, whole, mods, where):
    """Writes the unit into tmp: the modules of `whole` as they are, of the others what is used."""
    shutil.copy(os.path.join(SRC, ".config.lyr"), os.path.join(tmp, ".config.lyr"))
    need = {}
    todo = list(whole)
    done = set()
    while todo:
        w = todo.pop()
        if w in done:
            continue
        done.add(w)
        m = mods[w]
        dst = os.path.join(tmp, w + ".lyr")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(m.path, dst)
        for owner, names in uses(m, where).items():
            if owner in ALWAYS_WHOLE:
                todo.append(owner)
            elif owner not in whole:
                need.setdefault(owner, set()).update(names)
    # what the copied declarations name in turn
    changed = True
    while changed:
        changed = False
        for owner in list(need):
            for n in list(need[owner]):
                m = mods[owner]
                if n in m.ctors:
                    continue
                text = m.decl_text(n) if not (m.is_function(n) and "fail escape" in m.decl_text(n).split(":=", 1)[0]) \
                    else m.decl_text(n).split(":=", 1)[0]
                for tok in set(IDENT.findall(code_only(text))):
                    o2 = where.get(tok)
                    if not o2 or tok == n:
                        continue
                    if o2 in whole or o2 in ALWAYS_WHOLE:
                        if o2 not in done:
                            done.add(o2)
                            shutil.copy(mods[o2].path, os.path.join(tmp, o2 + ".lyr"))
                        continue
                    if tok not in need.setdefault(o2, set()):
                        need[o2].add(tok)
                        changed = True
    for owner, names in need.items():
        m = mods[owner]
        for n in list(names):
            if n in m.ctors:
                names.discard(n)
                names.add(m.ctors[n])
        parts = []
        for n in sorted(names, key=lambda x: m.decls[x][1]):
            parts.append(m.stub(n) if m.is_function(n) else m.decl_text(n))
        body = "\n\n".join(parts) + "\n"
        inner = {}
        for tok in set(IDENT.findall(code_only(body))):
            o2 = where.get(tok)
            if o2 and o2 != owner and tok not in names:
                inner.setdefault(o2, set()).add(tok)
        head = ["let env.package.%s.(%s)" % (o2, ", ".join(sorted(ns))) for o2, ns in sorted(inner.items())]
        dst = os.path.join(tmp, owner + ".lyr")
        with open(dst, "w", encoding="utf-8") as f:
            f.write("\n".join(head) + "\n\n" + body)
        subprocess.run([lyr(), "fix", "--dialect", "full", "--write", dst], capture_output=True, text=True, cwd=tmp)


def run_check(name, quiet=False, frozen=False):
    twice = [] if frozen else refresh(name)
    mods = load()
    where, _ = index(mods)
    with tempfile.TemporaryDirectory() as tmp:
        cut(tmp, [name], mods, where)
        if not frozen:
            fix_core(tmp, name, mods)
        r = subprocess.run([lyr(), "check", "--dialect", "full", name + ".lyr"], capture_output=True, text=True, cwd=tmp)
    out = (r.stdout + r.stderr).strip()
    left = mods[name].text.count('fail (bug "todo:')
    total = sum(1 for d in mods[name].decls if mods[name].is_function(d))
    passed = r.returncode == 0 and not out and not left
    status = "ok" if passed else "FAILED"
    if quiet:
        first = out.split("\n")[0] if out else ""
        print("%-6s %-14s %3d functions, %3d todo  %s" % (status, name, total, left, first[:110]))
    else:
        if out:
            print(out)
        for d, a, b in twice:
            if a == name or b == name:
                print("warning: %s is public in %s and in %s" % (d, a, b))
        print("%s %s: %d functions, %d still todo" % (status, name, total, left))
    return passed


def run_build(main, whole, out, memory):
    # Only the program gets its imports written here. A module that is taken whole has
    # them from its own check, so two builds at the same time do not write the same file.
    refresh(main)
    mods = load()
    where, _ = index(mods)
    keep = os.environ.get("CHECK_KEEP")      # a directory to leave the unit in, to look at it
    with tempfile.TemporaryDirectory() as tmp:
        if keep:
            shutil.rmtree(keep, ignore_errors=True)
            os.makedirs(keep)
            tmp = keep
        cut(tmp, whole + [main], mods, where)
        fix_core(tmp, main, mods)
        dst = os.path.abspath(out)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        # --memory (and --stack) send the unit to the generator, whose limits are low
        # (62 frame words, 524,288 bytes of S0, 1,024 declarations). Without them the
        # direct compiler takes it: the answer then ends with "through Coda".
        size = ["--memory", str(memory)] if memory else []
        r = subprocess.run([lyr(), "build", "--dialect", "full"] + size + [main + ".lyr", "--out", dst],
                           capture_output=True, text=True, cwd=tmp)
    print((r.stdout + r.stderr).strip())
    return r.returncode == 0


def check_port_map(mods):
    """Check the function inventory independently of which calls are reachable."""
    count = 0
    missing = []
    with open(os.path.join(ROOT, "notes", "pluplu", "protos.txt")) as source:
        for line in source:
            if line.startswith("# Not in the skeleton"):
                break
            if not line.strip() or line.startswith("#"):
                continue
            owner, name, _ = line.split(" | ", 2)
            count += 1
            mod = mods.get(owner)
            if not mod or name not in mod.decls or not mod.is_function(name):
                missing.append(f"{owner}.{name}")
    print(f"port map: {count} functions, {len(missing)} missing")
    for name in missing:
        print(f"missing function: {name}", file=sys.stderr)
    return count > 0 and not missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modules", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--build", help="build the one given module (a program) to this file")
    ap.add_argument("--real", default="", help="with --build: modules to take whole, separated by commas")
    ap.add_argument("--memory", type=int, default=0, help="with --build: MiB for the generator; 0 (default) leaves the unit to the direct compiler")
    ap.add_argument("--frozen", action="store_true", help="change no file: the imports stay as they are")
    args = ap.parse_args()
    if args.build:
        if len(args.modules) != 1:
            sys.exit("--build takes one program")
        whole = [w for w in args.real.split(",") if w]
        sys.exit(0 if run_build(args.modules[0], whole, args.build, args.memory) else 1)
    names = args.modules
    good = True
    if args.all:
        mods = load()
        good = check_port_map(mods)
        names = [n for n in mods if not n.startswith("test/")]
    for n in names:
        n = n[:-4] if n.endswith(".lyr") else n
        n = n[4:] if n.startswith("src/") else n
        good = run_check(n, quiet=args.all or len(names) > 1, frozen=args.frozen) and good
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()
