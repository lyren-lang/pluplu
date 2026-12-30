#!/usr/bin/env python3
"""The constants of pluplu: enumerators, and const scalars with their values.

The values are not read from the source text. Enumerators come from the DWARF
of a g++ build. A `static const` scalar is printed by a small program that
includes the file it is in, so the C++ compiler evaluates it.

  python3 -I scripts/consts.py                # writes notes/pluplu/consts.txt
  python3 -I scripts/consts.py --write src    # and src/const_<file>.lyr; takes the
                                              # constants out of src/globals.lyr (they stay
                                              # in notes/pluplu/globals.txt, which this reads)

T_BVAR becomes  t_bvar,  KARATSUBA  karatsuba.  A name that Lyren or a function
of the port has already gets a _ behind it; one that two files have gets the
file in front in the second (as in globals.txt).
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layouts as L      # noqa: E402
import skeleton as S     # noqa: E402

ROOT = L.ROOT
SRC = L.SRC
SCALAR = {"u8": "u8", "u16": "u16", "u32": "u32", "u64": "u64", "size_t": "u64", "V": "u32", "E": "u32", "Lv": "u32",
          "bool": "bool", "int": "i32", "long": "i64", "double": "f64", "unsigned": "u32", "char": "u8",
          "long unsigned int": "u64", "unsigned int": "u32", "long int": "i64"}
TAKEN = set("""none some ok err true false open close read write len push pop next loop match with when let
fail mut ref div mod max min not and or in out left bug quit unknown rejected declined""".split())


def compile_all(tmp):
    """Objects with DWARF for the headers and for each .cpp: [(stem, object)]."""
    ours = set(os.listdir(SRC))
    heads = sorted(f for f in ours if f.endswith(".h"))
    units = sorted(f for f in ours if f.endswith(".cpp"))
    every = os.path.join(tmp, "all_headers.cpp")
    with open(every, "w") as w:
        w.write("#define private public\n")
        for h in heads:
            w.write('#include "%s"\n' % h)
    out = []
    for path, stem in [(every, "all_headers")] + [(os.path.join(SRC, u), u[:-4]) for u in units]:
        obj = os.path.join(tmp, stem + ".g.o")
        r = subprocess.run(["g++", "-std=c++2b", "-g", "-O0", "-fno-eliminate-unused-debug-types", "-I", SRC,
                            "-c", path, "-o", obj], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("cannot compile %s:\n%s" % (stem, r.stderr[:800]))
        out.append((stem, obj))
    return out, ours, heads, units


def enumerators(objs, ours):
    """[(file, line, C++ name, value, lyren type)] without repeats."""
    seen = {}
    for stem, obj in objs:
        dies = L.read_dies(obj)
        files = L.read_files(obj)
        for d in dies.values():
            if d.tag != "DW_TAG_enumeration_type":
                continue
            fname = files.get(L.attr_int(d.a.get("DW_AT_decl_file", "-1")), "?")
            if fname not in ours:
                continue
            size = L.attr_int(d.a.get("DW_AT_byte_size", "4")) or 4
            ty = {1: "u8", 2: "u16", 4: "u32", 8: "u64"}[size]
            for k in d.kids:
                if k.tag != "DW_TAG_enumerator":
                    continue
                name = L.attr_text(k.a.get("DW_AT_name", ""))
                val = L.attr_int(k.a.get("DW_AT_const_value", "0"))
                line = L.attr_int(k.a.get("DW_AT_decl_line", d.a.get("DW_AT_decl_line", "0"))) or 0
                if val is not None and val < 0:
                    val &= (1 << (8 * size)) - 1
                seen.setdefault((fname, name), (fname, line, name, val, ty))
    return sorted(seen.values())


def scalar_of(dies, ref):
    """The C++ scalar type of a const variable as a Lyren type, or None: follows const and typedef."""
    const = False
    for _ in range(12):
        d = dies.get(ref)
        if d is None:
            return None
        if d.tag == "DW_TAG_const_type":
            const = True
        elif d.tag in ("DW_TAG_typedef", "DW_TAG_volatile_type"):
            pass
        elif d.tag == "DW_TAG_base_type":
            if not const:
                return None
            name = L.attr_text(d.a.get("DW_AT_name", ""))
            size = L.attr_int(d.a.get("DW_AT_byte_size", "0")) or 0
            if name == "bool":
                return "bool"
            if name == "double":
                return "f64"
            if "float" in name:
                return None
            signed = "unsigned" not in name and name not in ("char", "char8_t")
            if signed and size in (4, 8):
                return {4: "i32", 8: "i64"}[size]
            return {1: "u8", 2: "u16", 4: "u32", 8: "u64"}.get(size)
        else:
            return None
        ref = L.attr_ref(d.a.get("DW_AT_type", ""))
        if ref is None:
            return None
    return None


def scoped_consts(objs, ours):
    """Const scalars that are members of a struct or of a named namespace:
    [(file, line, qualified C++ name, lyren name, lyren type)] without repeats."""
    seen = {}
    for stem, obj in objs:
        dies = L.read_dies(obj)
        files = L.read_files(obj)
        for d in dies.values():
            if d.tag != "DW_TAG_variable" or d.up is None:
                continue
            up = d.up
            if up.tag not in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_namespace"):
                continue
            fname = files.get(L.attr_int(d.a.get("DW_AT_decl_file", "-1")), "?")
            if fname not in ours:
                continue
            name = L.attr_text(d.a.get("DW_AT_name", ""))
            if not name:
                continue
            ty = scalar_of(dies, L.attr_ref(d.a.get("DW_AT_type", "")))
            if ty is None:
                continue
            parts = []
            q = up
            while q is not None and q.tag in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_namespace"):
                n = L.attr_text(q.a.get("DW_AT_name", ""))
                if n:
                    parts.append(n)
                q = q.up
            if not parts or any("<" in x for x in parts):
                continue      # an unnamed namespace is the file's own scope; a template has no one value
            parts.reverse()
            qual = "::".join(parts + [name])
            lyr = "".join(x.lower() for x in parts) + "_" + name.lower()
            line = L.attr_int(d.a.get("DW_AT_decl_line", "0")) or 0
            seen.setdefault((fname, qual), (fname, line, qual, lyr, ty))
    return sorted(seen.values())


def const_scalars():
    """From globals.txt: [(gv name, C++ name, C++ type, file, line)] of const scalars at file scope."""
    out = []
    path = os.path.join(ROOT, "notes", "pluplu", "globals.txt")
    for l in open(path, encoding="utf-8"):
        if l.startswith("#") or "|" not in l:
            continue
        gv, addr, size, ty, where = [x.strip() for x in l.split("|")]
        if not ty.startswith("const ") or "[" in ty or "*" in ty or "::" in where:
            continue
        base = ty[len("const "):].strip()
        if base not in SCALAR:
            continue
        loc, cname = where.split(" ", 1)
        f, line = loc.split(":")
        out.append((gv, cname.strip(), base, f, int(line)))
    return out


def values(tmp, scalars, scoped, heads, units):
    """Runs one small program for each file that has const scalars: {(file, C++ name): text of the value}."""
    plain = {}
    for u in units:
        obj = os.path.join(tmp, u[:-4] + ".o")
        extra = ["-Dmain=plu_main"] if u == "main.cpp" else []
        r = subprocess.run(["g++", "-std=c++2b", "-O0", "-I", SRC, "-c", os.path.join(SRC, u), "-o", obj] + extra,
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("cannot compile %s:\n%s" % (u, r.stderr[:800]))
        plain[u] = obj
    by_file = {}
    for gv, cname, base, f, line in scalars:
        by_file.setdefault(f, []).append((cname, base))
    for f, line, qual, lyr, ty in scoped:
        by_file.setdefault(f, []).append((qual, "double" if ty == "f64" else "int"))
    got = {}
    for f, items in sorted(by_file.items()):
        w = os.path.join(tmp, "dump_" + f.replace(".", "_") + ".cpp")
        with open(w, "w") as o:
            o.write("#include <cstdio>\n")
            if f.endswith(".h"):
                o.write("#define private public\n")
                for h in heads:
                    o.write('#include "%s"\n' % h)
            else:
                if f == "main.cpp":
                    o.write("#define main plu_main\n")
                o.write('#include "%s"\n' % f)
                if f == "main.cpp":
                    o.write("#undef main\n")
            o.write("int main() {\n")
            for cname, base in items:
                if base == "double":
                    o.write('  printf("%s %%.17g\\n", (double)%s);\n' % (cname, cname))
                else:
                    o.write('  printf("%s %%llu\\n", (unsigned long long)%s);\n' % (cname, cname))
            o.write("  return 0;\n}\n")
        exe = w[:-4]
        others = [plain[u] for u in units if u != f]
        r = subprocess.run(["g++", "-std=c++2b", "-O0", "-I", SRC, w, "-o", exe] + others + ["-lpthread"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("cannot build the program for %s:\n%s" % (f, r.stderr[:1500]))
        env = {k: v for k, v in os.environ.items() if not k.startswith("PLU_")}
        for l in subprocess.run([exe], capture_output=True, text=True, env=env).stdout.split("\n"):
            if " " in l:
                k, v = l.split(" ", 1)
                got[(f, k)] = v
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", help="directory of the port (src)")
    args = ap.parse_args()

    functions = set()
    for l in open(os.path.join(ROOT, "notes", "pluplu", "protos.txt"), encoding="utf-8"):
        if "|" in l and not l.startswith("#"):
            functions.add(l.split("|")[1].strip())
    taken = set(S.RESERVED) | TAKEN | functions

    rows = []        # (file, line, lyren name, lyren type, value text, C++ name)
    used = {}
    with tempfile.TemporaryDirectory() as tmp:
        objs, ours, heads, units = compile_all(tmp)
        for fname, line, name, val, ty in enumerators(objs, ours):
            rows.append([fname, line, name.lower(), ty, str(val), name])
        scalars = const_scalars()
        scoped = scoped_consts(objs, ours)
        vals = values(tmp, scalars, scoped, heads, units)
        for f, line, qual, lyr, ty in scoped:
            v = vals.get((f, qual))
            if v is None:
                print("no value for %s (%s:%d)" % (qual, f, line), file=sys.stderr)
                continue
            if ty == "bool":
                v = "true" if v != "0" else "false"
            elif ty == "f64" and "." not in v and "e" not in v:
                v += ".0"
            elif ty in ("i32", "i64") and int(v) >= 1 << 63:
                v = "0 - %d" % ((1 << 64) - int(v))
            rows.append([f, line, lyr, ty, v, qual])
        gone = []
        for gv, cname, base, f, line in scalars:
            v = vals.get((f, cname))
            if v is None:
                print("no value for %s (%s:%d)" % (cname, f, line), file=sys.stderr)
                continue
            ty = SCALAR[base]
            if ty == "bool":
                v = "true" if v != "0" else "false"
            elif ty == "f64" and "." not in v and "e" not in v:
                v += ".0"
            rows.append([f, line, gv[3:], ty, v, cname])
            gone.append(gv)
    rows.sort(key=lambda r: (r[0], r[1], r[5]))
    for r in rows:
        n = "pool_capacity" if r[5] == "Pool::ROOM" else r[2]
        if n in taken:
            n += "_"
        if n in used and used[n] != (r[0], r[5]):
            n = r[0].replace(".", "_").replace("_cpp", "") + "_" + n
        used[n] = (r[0], r[5])
        r[2] = n

    out = os.path.join(ROOT, "notes", "pluplu", "consts.txt")
    with open(out, "w", encoding="utf-8") as o:
        o.write("# The constants of pluplu: enumerators and const scalars. Written by scripts/consts.py.\n")
        o.write("# Lyren name | type | value | C++ name | where | module\n\n")
        for f, line, n, ty, v, cname in rows:
            o.write("%s | %s | %s | %s | %s:%d | const_%s\n" % (n, ty, v, cname, f, line, f.replace(".", "_").replace("_cpp", "")))
    print("%d constants in %s" % (len(rows), out))

    if args.write:
        by_mod = {}
        for f, line, n, ty, v, cname in rows:
            by_mod.setdefault("const_" + f.replace(".", "_").replace("_cpp", ""), []).append((f, line, n, ty, v, cname))
        for mod, items in by_mod.items():
            with open(os.path.join(args.write, mod + ".lyr"), "w", encoding="utf-8") as o:
                o.write("// Constants of pluplu's %s, with the values that g++ gives them.\n" % items[0][0])
                o.write("// Written by scripts/consts.py. Do not change by hand.\n\n")
                for f, line, n, ty, v, cname in items:
                    if ty != "bool" and ty != "f64" and v.isdigit() and int(v) > 0xffff:
                        v = hex(int(v))
                    o.write("let {pub} %s : %s := %s    // %s (%s:%d)\n" % (n, ty, v, cname, f, line))
        for name in ("globals.lyr",):
            p = os.path.join(args.write, name)
            text = open(p, encoding="utf-8").read().split("\n")
            kept = [l for l in text if not any(l.startswith("let {pub} %s " % g) for g in gone)]
            open(p, "w", encoding="utf-8").write("\n".join(kept))
        print("%d modules written, %d variables taken out of globals" % (len(by_mod), len(gone)))


if __name__ == "__main__":
    main()
