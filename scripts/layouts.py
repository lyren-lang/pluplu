#!/usr/bin/env python3
"""Struct layouts of pluplu, as g++ lays them out on x86-64.

The port keeps every C++ object in one flat memory at the same offsets as
the C++ program, so the offsets are taken from the compiler and not written
by hand: each source file is compiled with -g and the DWARF is read back.

  python3 -I scripts/layouts.py                 # writes notes/pluplu/layouts.txt
  python3 -I scripts/layouts.py --lyr DIR       # and DIR/lay_<file>.lyr constants

A field of struct RK named fuel becomes the constant  rk_fuel  (its byte
offset), and  rk_sizeof  is sizeof(RK). A struct inside a struct has both
names run together: Arena::Blk is arenablk.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, ".vendor", "pluplu", "src")

DIE = re.compile(r"^ <(\d+)><([0-9a-f]+)>: Abbrev Number: (\d+)(?: \((DW_TAG_\w+)\))?")
ATTR = re.compile(r"^    <[0-9a-f]+>\s+(DW_AT_\w+)\s*:\s*(.*)$")


def attr_text(v):
    if v.startswith("(indirect"):
        return v.split("): ", 1)[1] if "): " in v else v
    return v


def attr_ref(v):
    m = re.search(r"<0x([0-9a-f]+)>", v)
    return int(m.group(1), 16) if m else None


def attr_int(v):
    v = v.strip()
    m = re.match(r"0x([0-9a-f]+)", v)
    if m:
        return int(m.group(1), 16)
    m = re.match(r"(-?\d+)", v)
    return int(m.group(1)) if m else None


class Die:
    __slots__ = ("off", "tag", "a", "kids", "up")

    def __init__(self, off, tag, up):
        self.off, self.tag, self.up = off, tag, up
        self.a = {}
        self.kids = []


def read_dies(obj):
    out = subprocess.run(["readelf", "--debug-dump=info", obj], capture_output=True, text=True).stdout
    by_off = {}
    stack = []
    cur = None
    for line in out.splitlines():
        m = DIE.match(line)
        if m:
            depth, off, tag = int(m.group(1)), int(m.group(2), 16), m.group(4)
            if tag is None:      # the null entry that ends a list of children
                cur = None
                continue
            del stack[depth:]
            cur = Die(off, tag, stack[-1] if stack else None)
            if stack:
                stack[-1].kids.append(cur)
            stack.append(cur)
            by_off[off] = cur
            continue
        m = ATTR.match(line)
        if m and cur is not None:
            cur.a[m.group(1)] = m.group(2)
    return by_off


def read_files(obj):
    out = subprocess.run(["readelf", "--debug-dump=rawline", obj], capture_output=True, text=True).stdout
    files = {}
    in_files = False
    for line in out.splitlines():
        if "File Name Table" in line:
            in_files = True
            continue
        if in_files:
            m = re.match(r"^\s+(\d+)\s+(\d+)\s+(.*)$", line)
            if m:
                files[int(m.group(1))] = os.path.basename(attr_text(m.group(3).strip()))
            elif line.strip() and not line.strip().startswith("Entry"):
                in_files = False
    return files


def name_of(d):
    return attr_text(d.a["DW_AT_name"]) if "DW_AT_name" in d.a else None


def full_name(d):
    parts = []
    while d is not None and d.tag != "DW_TAG_compile_unit":
        if d.tag in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_union_type", "DW_TAG_namespace"):
            n = name_of(d)
            if n:
                parts.append(n)
        d = d.up
    return "::".join(reversed(parts))


def in_std(d):
    while d is not None:
        if d.tag == "DW_TAG_namespace" and name_of(d) in ("std", "__gnu_cxx", "__cxxabiv1"):
            return True
        d = d.up
    return False


def type_info(dies, ref, depth=0):
    """(size in bytes, readable name) of the type at ref."""
    if ref is None:
        return (0, "void")
    d = dies.get(ref)
    if d is None or depth > 40:
        return (0, "?")
    t = d.tag
    if t == "DW_TAG_base_type":
        return (attr_int(d.a.get("DW_AT_byte_size", "0")), name_of(d))
    if t in ("DW_TAG_pointer_type", "DW_TAG_reference_type", "DW_TAG_rvalue_reference_type",
             "DW_TAG_ptr_to_member_type"):
        inner = type_info(dies, attr_ref(d.a["DW_AT_type"]), depth + 1)[1] if "DW_AT_type" in d.a else "void"
        return (8, inner + "*")
    if t == "DW_TAG_typedef":
        size, _ = type_info(dies, attr_ref(d.a["DW_AT_type"]), depth + 1) if "DW_AT_type" in d.a else (0, "")
        return (size, name_of(d))
    if t in ("DW_TAG_const_type", "DW_TAG_volatile_type", "DW_TAG_atomic_type", "DW_TAG_restrict_type"):
        if "DW_AT_type" not in d.a:
            return (0, "void")
        size, n = type_info(dies, attr_ref(d.a["DW_AT_type"]), depth + 1)
        return (size, ("const " + n) if t == "DW_TAG_const_type" else n)
    if t == "DW_TAG_array_type":
        size, n = type_info(dies, attr_ref(d.a["DW_AT_type"]), depth + 1)
        dims = []
        for k in d.kids:
            if k.tag == "DW_TAG_subrange_type":
                if "DW_AT_upper_bound" in k.a:
                    dims.append(attr_int(k.a["DW_AT_upper_bound"]) + 1)
                elif "DW_AT_count" in k.a:
                    dims.append(attr_int(k.a["DW_AT_count"]))
                else:
                    dims.append(0)
        total = size
        for x in dims:
            total *= x
        return (total, n + "".join("[%d]" % x for x in dims))
    if t == "DW_TAG_enumeration_type":
        return (attr_int(d.a.get("DW_AT_byte_size", "4")), name_of(d) or "enum")
    if t in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_union_type"):
        if "DW_AT_byte_size" not in d.a and "DW_AT_signature" not in d.a and "DW_AT_specification" in d.a:
            return type_info(dies, attr_ref(d.a["DW_AT_specification"]), depth + 1)
        return (attr_int(d.a.get("DW_AT_byte_size", "0")), full_name(d) or "(anonymous)")
    if t == "DW_TAG_subroutine_type":
        return (0, "function")
    if t == "DW_TAG_unspecified_type":
        return (8, name_of(d) or "?")
    return (0, t)


def members(dies, d, base=0, prefix=""):
    """Flattened fields of a struct: (offset, size, name, type)."""
    out = []
    for k in d.kids:
        if k.tag == "DW_TAG_inheritance":
            off = attr_int(k.a.get("DW_AT_data_member_location", "0"))
            b = dies.get(attr_ref(k.a["DW_AT_type"]))
            if b is not None:
                out += members(dies, b, base + off, prefix)
            continue
        if k.tag != "DW_TAG_member":
            continue
        if "DW_AT_data_member_location" not in k.a:
            if d.tag != "DW_TAG_union_type" or "DW_AT_external" in k.a or "DW_AT_declaration" in k.a:
                continue      # a static member
            off = 0
        else:
            off = attr_int(k.a["DW_AT_data_member_location"])
        ref = attr_ref(k.a.get("DW_AT_type", ""))
        size, tname = type_info(dies, ref)
        n = name_of(k)
        if n is None:         # an anonymous struct or union: its fields are ours
            inner = dies.get(ref)
            if inner is not None:
                out += members(dies, inner, base + off, prefix)
            continue
        out.append((base + off, size, prefix + n, tname))
    return out


def lyr_name(s):
    s = re.sub(r"<.*>", "", s)            # Vec<Node> -> Vec
    s = s.replace("(anonymous namespace)::", "")
    s = s.replace("::", "")               # Arena::Blk -> arenablk, so that its size is not Arena's blk_size
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    return s.lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "notes", "pluplu", "layouts.txt"))
    ap.add_argument("--lyr", help="directory for lay_<file>.lyr")
    args = ap.parse_args()

    ours = set(os.listdir(SRC))
    declared = set()
    for f in ours:
        text = open(os.path.join(SRC, f), encoding="utf-8", errors="replace").read()
        declared |= set(re.findall(r"\b(?:struct|class|union)\s+([A-Za-z_]\w*)", text))

    found = {}        # full name -> (file, line, size, fields)
    with tempfile.TemporaryDirectory() as tmp:
        units = sorted(f for f in ours if f.endswith(".cpp"))
        heads = sorted(f for f in ours if f.endswith(".h"))
        every = os.path.join(tmp, "all_headers.cpp")
        with open(every, "w") as w:
            w.write("#define private public\n")
            for h in heads:
                w.write('#include "%s"\n' % h)
        jobs = [(every, "all_headers")] + [(os.path.join(SRC, u), u[:-4]) for u in units]
        for path, stem in jobs:
            obj = os.path.join(tmp, stem + ".o")
            r = subprocess.run(["g++", "-std=c++2b", "-g", "-O0", "-fno-eliminate-unused-debug-types",
                                "-I", SRC, "-c", path, "-o", obj], capture_output=True, text=True)
            if r.returncode != 0:
                print("cannot compile %s:\n%s" % (stem, r.stderr[:600]), file=sys.stderr)
                continue
            dies = read_dies(obj)
            files = read_files(obj)
            for d in dies.values():
                if d.tag not in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_union_type"):
                    continue
                if "DW_AT_byte_size" not in d.a or in_std(d):
                    continue
                n = name_of(d)
                if not n:
                    continue
                if re.sub(r"<.*>", "", n) not in declared:
                    continue
                fname = files.get(attr_int(d.a.get("DW_AT_decl_file", "-1")), "?")
                if fname not in ours:
                    continue
                key = full_name(d)
                fields = sorted(members(dies, d))
                entry = (fname, attr_int(d.a.get("DW_AT_decl_line", "0")), attr_int(d.a["DW_AT_byte_size"]), fields)
                old = found.get(key)
                if old is not None and (old[2] != entry[2] or [x[:3] for x in old[3]] != [x[:3] for x in fields]):
                    if old[0] == fname and old[1] == entry[1]:
                        print("warning: %s differs between units" % key, file=sys.stderr)
                    else:      # two structs of the same name in different files
                        key = "%s@%s" % (key, fname)
                found.setdefault(key, entry)

    order = sorted(found.items(), key=lambda kv: (kv[1][0], kv[1][1], kv[0]))
    with open(args.out, "w") as w:
        w.write("# Layouts of pluplu's structs as g++ (x86-64) lays them out.\n")
        w.write("# Written by scripts/layouts.py. Offsets and sizes are in bytes.\n")
        w.write("# A template is listed once per instance; all Vec<T> have the same layout.\n\n")
        shown = set()
        for key, (fname, line, size, fields) in order:
            if "<" in key:            # one entry for all instances of a template
                base = re.sub(r"<.*>", "<T>", key)
                if base in shown:
                    continue
                shown.add(base)
                key = base
            w.write("%s  size %d  (%s:%d)\n" % (key, size, fname, line))
            for off, fsize, n, t in fields:
                w.write("  +%-5d %-5d %-22s %s\n" % (off, fsize, n, t))
            w.write("\n")
    print("%d structs -> %s" % (len(found), os.path.relpath(args.out, ROOT)))

    if args.lyr:
        os.makedirs(args.lyr, exist_ok=True)
        per_file = {}
        seen = set()
        for key, (fname, line, size, fields) in order:
            base = lyr_name(key.split("@")[0])
            if "@" in key:            # a second struct of this name, in another file
                base = "%s_%s" % (base, lyr_name(fname.rsplit(".", 1)[0]))
            if base in seen:          # a second instance of a template
                continue
            seen.add(base)
            rows = ["// %s  (%s:%d)" % (key, fname, line), "let {pub} %s_sizeof : u64 := %d" % (base, size)]
            for off, fsize, n, t in fields:
                rows.append("let {pub} %s_%s : u64 := %d    // %s, %d" % (base, lyr_name(n), off, t, fsize))
            per_file.setdefault(fname, []).append("\n".join(rows))
        for fname, blocks in per_file.items():
            stem = "lay_" + re.sub(r"\W", "_", fname.rsplit(".", 1)[0]) + ("_h" if fname.endswith(".h") else "")
            path = os.path.join(args.lyr, stem + ".lyr")
            with open(path, "w") as w:
                w.write("// Offsets of the structs of pluplu's %s, in bytes. Written by scripts/layouts.py.\n" % fname)
                w.write("let env.core.num.(u64)\n\n")
                w.write("\n\n".join(blocks) + "\n")
        print("%d layout modules -> %s" % (len(per_file), args.lyr))


if __name__ == "__main__":
    main()
