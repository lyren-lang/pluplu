#!/usr/bin/env python3
"""The skeleton of the port: one Lyren function for every C++ function of pluplu.

Every source file is compiled with -g and its DWARF is read, so that the list
of functions, their parameters and the global variables come from the compiler
and not from a reading of the source. One rule turns a C++ signature into a
Lyren one (see notes/port-guide.md), which is what lets many hands port bodies
at the same time without agreeing on anything else.

  python3 -I scripts/skeleton.py                 # notes/pluplu/protos.txt, globals.txt
  python3 -I scripts/skeleton.py --write src     # and the module files that are not there yet
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from layouts import (ROOT, SRC, attr_int, attr_ref, attr_text, full_name, in_std,  # noqa: E402
                     name_of, read_dies, read_files, type_info)

ROW = "/ alloc, state, diverge, fail escape"
PART_LINES = {"reader.cpp": 1800, "ref_tc.cpp": 1200}  # Temporary exceptions tracked in notes/compiler-limits.md
GLOBALS_AT = 0x800

# Words that a parameter may not be called in Lyren, or that would read as something else.
RESERVED = set("""match with let when loop next fail mut ref in if else then do of as is not and or true false
type pub env ok err some none attempt alloc state diverge log io bool str string vec slice array option result
div mod quot rem u8 u16 u32 u64 u128 i8 i16 i32 i64 f32 f64 self main unsafe arena scope spawn future await
inl inr box ptr mem list set map exit success failure bug left declined rejected""".split())

# C++ functions that the machine or the language stands in for.
MACHINE = {
    "xmalloc": "machine.xmalloc", "xfree": "machine.xfree", "xrealloc": "machine.xrealloc",
    "leave": "fail (left n), or fail (declined ..) for g_escape",
    "bug": "fail (bug ..)", "kfail": "fail (rejected ..)", "out_of_fuel": "fail out_of_fuel",
    "stack_exhausted": "machine.stack_enter fails with declined",
}
NO_GLOBAL = {"g_pool", "text", "g_escape", "g_decline_msg"}

OPERATORS = {"operator[]": "at", "operator()": "call", "operator==": "eq", "operator<": "lt",
             "operator!=": "ne", "operator=": "assign"}


def chain(dies, d):
    """d, then what it specifies or was copied from, outward."""
    out = [d]
    while True:
        r = out[-1].a.get("DW_AT_specification") or out[-1].a.get("DW_AT_abstract_origin")
        if not r:
            return out
        nd = dies.get(attr_ref(r))
        if nd is None or nd in out:
            return out
        out.append(nd)


def strip(dies, ref, depth=0):
    """The type at ref without typedefs and qualifiers."""
    d = dies.get(ref) if ref is not None else None
    while d is not None and depth < 40 and d.tag in ("DW_TAG_typedef", "DW_TAG_const_type", "DW_TAG_volatile_type",
                                                     "DW_TAG_atomic_type", "DW_TAG_restrict_type"):
        if "DW_AT_type" not in d.a:
            return None
        d = dies.get(attr_ref(d.a["DW_AT_type"]))
        depth += 1
    return d


def lyr_type(dies, ref):
    """(Lyren type, note) for a C++ parameter or result type."""
    if ref is None:
        return ("()", "")
    d = strip(dies, ref)
    if d is None:
        return ("()", "")
    t = d.tag
    if t in ("DW_TAG_pointer_type", "DW_TAG_reference_type", "DW_TAG_rvalue_reference_type",
             "DW_TAG_array_type", "DW_TAG_subroutine_type", "DW_TAG_unspecified_type",
             "DW_TAG_ptr_to_member_type"):
        return ("u64", "")
    if t == "DW_TAG_enumeration_type":
        size = attr_int(d.a.get("DW_AT_byte_size", "4"))
        return ({1: "u8", 2: "u16", 4: "u32", 8: "u64"}.get(size, "u32"), "")
    if t in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_union_type"):
        return ("u64", "by value")
    if t == "DW_TAG_base_type":
        n = name_of(d) or ""
        size = attr_int(d.a.get("DW_AT_byte_size", "0"))
        if n == "bool":
            return ("bool", "")
        if n in ("double", "long double"):
            return ("f64", "")
        if n == "float":
            return ("f32", "")
        if "unsigned" in n or n == "char" or n.startswith("char"):
            return ({1: "u8", 2: "u16", 4: "u32", 8: "u64", 16: "u128"}.get(size, "u64"), "")
        return ({1: "u8", 2: "u16", 4: "i32", 8: "i64", 16: "u128"}.get(size, "i64"), "")
    return ("u64", "?")


def lower(s):
    s = re.sub(r"<.*>", "", s)
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    return s.lower().strip("_")


def scope_parts(d):
    """Names of the classes and namespaces around d, outermost first."""
    parts = []
    u = d.up
    while u is not None and u.tag != "DW_TAG_compile_unit":
        if u.tag in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_union_type", "DW_TAG_namespace"):
            n = name_of(u)
            if n:
                parts.append(n)
        elif u.tag == "DW_TAG_subprogram":
            n = name_of(chain_first_named(u))
            if n:
                parts.append(n + "()")
        u = u.up
    return list(reversed(parts))


def chain_first_named(d):
    return d


class Fn:
    pass


def collect(tmp, jobs, ours):
    fns = {}
    gvars = {}
    for path, stem in jobs:
        obj = os.path.join(tmp, stem + ".o")
        r = subprocess.run(["g++", "-std=c++2b", "-g", "-O0", "-fno-eliminate-unused-debug-types",
                            "-I", SRC, "-c", path, "-o", obj], capture_output=True, text=True)
        if r.returncode != 0:
            print("cannot compile %s:\n%s" % (stem, r.stderr[:600]), file=sys.stderr)
            continue
        dies = read_dies(obj)
        files = read_files(obj)

        def loc_of(ch):
            for x in ch:
                if "DW_AT_decl_line" in x.a and "DW_AT_decl_file" in x.a:
                    return files.get(attr_int(x.a["DW_AT_decl_file"]), "?"), attr_int(x.a["DW_AT_decl_line"])
            return "?", 0

        for d in dies.values():
            if d.tag == "DW_TAG_subprogram":
                ch = chain(dies, d)
                decl = ch[-1]
                name = name_of(decl)
                if not name or in_std(decl) or name.startswith("__"):
                    continue
                if "DW_AT_deleted" in decl.a:
                    continue
                is_def = "DW_AT_low_pc" in d.a or any("DW_AT_inline" in x.a for x in ch)
                fname, line = loc_of(ch)
                if fname not in ours:
                    continue
                scope = scope_parts(decl)
                if any(p.startswith("<lambda") or p.startswith("._anon") for p in scope):
                    continue
                if "DW_AT_artificial" in decl.a and not is_def:
                    continue
                params = []
                for k in d.kids:
                    if k.tag != "DW_TAG_formal_parameter":
                        continue
                    kc = chain(dies, k)
                    pname = None
                    ptype = None
                    art = False
                    for x in kc:
                        pname = pname or name_of(x)
                        if ptype is None and "DW_AT_type" in x.a:
                            ptype = attr_ref(x.a["DW_AT_type"])
                        art = art or "DW_AT_artificial" in x.a
                    if art and params:        # the hidden flag of a destructor
                        continue
                    lt, note = lyr_type(dies, ptype)
                    params.append((pname, lt, note, type_info(dies, ptype)[1], art))
                rref = attr_ref(decl.a["DW_AT_type"]) if "DW_AT_type" in decl.a else None
                rt, rnote = lyr_type(dies, rref)
                link = attr_text(decl.a["DW_AT_linkage_name"]) if "DW_AT_linkage_name" in decl.a else None
                external = "DW_AT_external" in decl.a
                key = link if (external and link) else (stem if not external else "", link or name, fname)
                f = Fn()
                f.name, f.scope, f.params = name, scope, params
                f.ret, f.ret_note, f.ret_cpp = rt, rnote, (type_info(dies, rref)[1] if rref is not None else "void")
                f.file, f.line, f.is_def = fname, line, is_def
                f.named = all(p[0] or p[4] for p in params)
                f.artificial = "DW_AT_artificial" in decl.a
                f.variadic = any(k.tag == "DW_TAG_unspecified_parameters" for k in d.kids)
                old = fns.get(key)
                if old is None or (f.is_def, f.named) > (old.is_def, old.named):
                    fns[key] = f
            elif d.tag == "DW_TAG_variable":
                loc = d.a.get("DW_AT_location", "")
                if "DW_OP_addr" not in loc and "tls" not in loc.lower():
                    continue
                ch = chain(dies, d)
                decl = ch[-1]
                name = name_of(decl)
                if not name or in_std(decl) or name.startswith("_") or name in NO_GLOBAL:
                    continue
                fname, line = loc_of(ch)
                if fname not in ours:
                    continue
                tref = None
                for x in ch:
                    if "DW_AT_type" in x.a:
                        tref = attr_ref(x.a["DW_AT_type"])
                        break
                size, tname = type_info(dies, tref)
                scope = scope_parts(d if d.up is not None and d.up.tag == "DW_TAG_subprogram" else decl)
                owner = None
                u = d.up
                while u is not None:
                    if u.tag == "DW_TAG_subprogram":
                        owner = name_of(chain(dies, u)[-1])
                        break
                    u = u.up
                gkey = (fname, line, name)
                gvars[gkey] = (name, owner, [p for p in scope if not p.endswith("()")], size, tname,
                               "tls" in loc.lower(), fname, line)
    return list(fns.values()), list(gvars.values())


def lyr_fn_name(f):
    n = f.name
    cls = [p for p in f.scope if not p.endswith("()")]
    owner = lower(cls[-1]) if cls else ""
    if n in OPERATORS:
        base = OPERATORS[n]
    elif n.startswith("operator "):
        base = "to_" + lower(n[len("operator "):])
    elif n.startswith("~"):
        base = "dtor"
    elif cls and re.sub(r"<.*>", "", n) == re.sub(r"<.*>", "", cls[-1]):
        base = "ctor"
    else:
        base = lower(n)
    parts = [lower(p) for p in cls] + [base]
    return "_".join(p for p in parts if p)


def module_of(f, long_files):
    # Allocator wrappers and Pool share the machine's memory implementation.
    if f.file == "base.cpp" and f.lyr.startswith("pool_"):
        return "machine"
    # DWARF gives the header declaration within reader.cpp for these methods.
    if f.file == "reader.cpp" and f.lyr in {
        "worker_claim", "worker_look_around", "worker_fast_line", "worker_fast_ids", "worker_fast_decl"
    }:
        return "reader_3"
    stem, ext = f.file.rsplit(".", 1)
    stem = re.sub(r"\W", "_", stem)
    if ext != "cpp":
        return stem + "_h"
    if f.file in long_files:
        return "%s_%d" % (stem, (max(f.line, 1) - 1) // PART_LINES[f.file] + 1)
    return stem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", help="directory for the module files; existing files are kept")
    args = ap.parse_args()

    ours = set(os.listdir(SRC))
    long_files = set(PART_LINES)  # lyren#7673

    with tempfile.TemporaryDirectory() as tmp:
        heads = sorted(f for f in ours if f.endswith(".h"))
        every = os.path.join(tmp, "all_headers.cpp")
        with open(every, "w") as w:
            w.write("#define private public\n")
            for h in heads:
                w.write('#include "%s"\n' % h)
        jobs = [(every, "all_headers")] + [(os.path.join(SRC, u), u[:-4]) for u in sorted(ours) if u.endswith(".cpp")]
        fns, gvars = collect(tmp, jobs, ours)

    # Leave out what the port writes by hand or does not have.
    kept = []
    skipped = []
    for f in fns:
        cls = [p for p in f.scope if not p.endswith("()")]
        top = re.sub(r"<.*>", "", cls[0]) if cls else ""
        why = None
        if top == "Vec":
            why = "Vec<T> is written by hand (base_h)"
        elif f.name in ("make", "attempt") and "<" in f.name + "".join(f.scope):
            why = "template"
        elif f.name.startswith("make<") or f.name.startswith("attempt<"):
            why = "template written by hand"
        elif f.variadic:
            why = "variadic"
        elif not cls and f.name in MACHINE:
            why = MACHINE[f.name]
        elif top == "IdTable" and f.name.startswith(("find", "add")):
            why = "template with a callback: idtable_first/peek/next/add/regrow in base_h, see the guide"
        elif f.name == "main" and not cls:
            why = "the entry is written by hand"
        if why:
            skipped.append((f, why))
        else:
            kept.append(f)

    # One entry for all instances of a template, and for a function seen in many units.
    uniq = {}
    for f in kept:
        k = (f.file, f.line, lyr_fn_name(f))
        old = uniq.get(k)
        if old is None or (f.is_def, f.named) > (old.is_def, old.named):
            uniq[k] = f
    kept = sorted(uniq.values(), key=lambda f: (f.file, f.line, f.name))

    # Names: overloads take the number of their parameters, equal names in two files the file.
    by_name = {}
    for f in kept:
        f.lyr = lyr_fn_name(f)
        f.module = module_of(f, long_files)
        by_name.setdefault(f.lyr, []).append(f)
    for name, group in by_name.items():
        if len(group) == 1:
            continue
        stems = set(g.file.rsplit(".", 1)[0] for g in group)
        if len(stems) > 1:
            for g in group:
                g.lyr = "%s_%s" % (re.sub(r"\W", "_", g.file.rsplit(".", 1)[0]), g.lyr)
        again = {}
        for g in group:
            again.setdefault(g.lyr, []).append(g)
        for n2, g2 in again.items():
            if len(g2) == 1:
                continue
            counts = {}
            for g in g2:
                counts.setdefault(sum(1 for p in g.params if not p[4]), []).append(g)
            for c, g3 in counts.items():
                g3.sort(key=lambda g: g.line)
                for i, g in enumerate(g3):
                    g.lyr = "%s_%d%s" % (n2, c, "" if len(g3) == 1 else "abcdefgh"[i])
    taken = {}
    for f in kept:
        if f.lyr in RESERVED:
            f.lyr += "_"
        if f.lyr in taken:
            print("warning: two functions are called %s (%s:%d and %s:%d)" %
                  (f.lyr, f.file, f.line, taken[f.lyr].file, taken[f.lyr].line), file=sys.stderr)
        taken[f.lyr] = f

    def sig(f):
        types = ["mut ram"]
        names = ["m"]
        notes = []
        used = {"m"}
        i = 0
        for (pname, lt, note, cpp, art) in f.params:
            if art:
                n = "self"
            else:
                n = lower(pname) if pname else "a%d" % i
                i += 1
                if n in RESERVED or not n or n[0].isdigit():
                    n = n + "_"
            while n in used:
                n += "_"
            used.add(n)
            types.append(lt)
            names.append(n)
            if note:
                notes.append("%s is the address of a %s (passed %s in C++)" % (n, cpp, note))
        if f.ret_note:
            # a struct by value comes back through one more parameter, the last
            types.append("u64")
            names.append("ret")
            notes.append("ret is where the result goes, a %s" % f.ret_cpp)
        return types, names, notes

    def cpp_sig(f):
        ps = ", ".join("%s%s" % (cpp, (" " + pname) if pname else "") for (pname, lt, note, cpp, art) in f.params if not art)
        cls = [p for p in f.scope if not p.endswith("()")]
        q = "::".join(cls + [f.name])
        return "%s %s(%s)" % (f.ret_cpp, q, ps)

    protos = os.path.join(ROOT, "notes", "pluplu", "protos.txt")
    with open(protos, "w") as w:
        w.write("# Every function of pluplu and its name and type in the port.\n")
        w.write("# Written by scripts/skeleton.py from the DWARF of a g++ build.\n")
        w.write("# module | Lyren name | Lyren type | C++ | where\n\n")
        for f in kept:
            types, names, notes = sig(f)
            w.write("%s | %s | %s -> %s | %s | %s:%d%s\n" % (
                f.module, f.lyr, " -> ".join(types), "()" if f.ret_note else f.ret, cpp_sig(f), f.file, f.line,
                "" if f.is_def else " (declared only)"))
        w.write("\n# Not in the skeleton\n")
        for f, why in sorted(skipped, key=lambda x: (x[0].file, x[0].line)):
            w.write("%s | %s:%d | %s\n" % (cpp_sig(f), f.file, f.line, why))
    print("%d functions -> %s (%d left out)" % (len(kept), os.path.relpath(protos, ROOT), len(skipped)))

    # Global variables: an address for each.
    gl = os.path.join(ROOT, "notes", "pluplu", "globals.txt")
    at = GLOBALS_AT
    rows = []
    seen = set()
    for (name, owner, scope, size, tname, tls, fname, line) in sorted(gvars, key=lambda g: (g[6], g[7], g[0])):
        base = "_".join([lower(p) for p in scope] + ([lower(owner)] if owner else []) + [lower(name)])
        lyr = "gv_" + base
        if lyr in seen:
            lyr = "gv_%s_%s" % (re.sub(r"\W", "_", fname.rsplit(".", 1)[0]), base)
        seen.add(lyr)
        rows.append((lyr, at, size, tname, tls, fname, line, name, owner))
        at = (at + max(size, 8) + 15) & ~15
    with open(gl, "w") as w:
        w.write("# The variables of pluplu with static storage and their addresses in the port.\n")
        w.write("# Written by scripts/skeleton.py. They end at %d (0x%x).\n" % (at, at))
        w.write("# Lyren name | address | bytes | C++ type | where\n\n")
        for (lyr, a, size, tname, tls, fname, line, name, owner) in rows:
            w.write("%s | %d | %d | %s%s | %s:%d %s%s\n" % (lyr, a, size, "thread_local " if tls else "", tname,
                                                           fname, line, (owner + "()::") if owner else "", name))
    print("%d variables -> %s, ending at 0x%x" % (len(rows), os.path.relpath(gl, ROOT), at))
    if at > 0x10000:
        print("warning: the variables pass machine.globals_end", file=sys.stderr)

    if args.write:
        os.makedirs(args.write, exist_ok=True)
        mods = {}
        for f in kept:
            mods.setdefault(f.module, []).append(f)
        made = 0
        for mod, fs in sorted(mods.items()):
            path = os.path.join(args.write, mod + ".lyr")
            if os.path.exists(path):
                continue
            files = sorted(set(f.file for f in fs))
            lines = sorted(f.line for f in fs)
            out = ["// Port of pluplu's %s%s." % (", ".join(files),
                                                 " (lines %d to %d)" % (lines[0], lines[-1]) if mod[-1].isdigit() else ""),
                   "// A function whose body fails with todo is not ported yet.",
                   "let env.package.machine.(bug, escape, ram)",
                   ""]
            for f in fs:
                types, names, notes = sig(f)
                out.append("// %s  (%s:%d)" % (cpp_sig(f), f.file, f.line))
                for n in notes:
                    out.append("// %s" % n)
                out.append("let {pub} %s : %s -> %s %s :=" % (f.lyr, " -> ".join(types), "()" if f.ret_note else f.ret, ROW))
                out.append('  | %s -> fail (bug "todo: %s")' % (" ".join("_" for _ in names), f.lyr))
                out.append("")
            with open(path, "w") as w:
                w.write("\n".join(out))
            made += 1
        gpath = os.path.join(args.write, "globals.lyr")
        if not os.path.exists(gpath):
            with open(gpath, "w") as w:
                w.write("// Addresses of pluplu's variables with static storage. Written by scripts/skeleton.py.\n")
                w.write("let env.core.num.(u64)\n\n")
                for (lyr, a, size, tname, tls, fname, line, name, owner) in rows:
                    w.write("let {pub} %s : u64 := %d    // %s, %d bytes (%s:%d)\n" % (lyr, a, tname, size, fname, line))
            made += 1
        print("%d files written to %s" % (made, args.write))


if __name__ == "__main__":
    main()
