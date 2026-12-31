# Port guide: pluplu (C++) to Lyren, function by function

> 旧手順の記録。廃止したツールへの言及を含む。現在の開発方針とビルド手順はリポジトリ直下の README.md を参照。

This is the only brief for someone who ports one module. Read all of it first.

The task is a **1:1 port**. Every C++ function becomes one Lyren function with the
same name (see the table of names), the same parameters, the same steps in the
same order, the same data at the same offsets. Do not redesign, simplify,
"improve", merge or leave out anything. If something cannot be ported as it
is, port the closest thing and say so in your report.

## 1. Where things are

| What | Where |
| --- | --- |
| C++ source | `.vendor/pluplu/src/` (read only) |
| The port | `src/*.lyr`, one module per C++ file, with two temporary exceptions in [compiler-limits.md](compiler-limits.md) |
| Your module | a skeleton: every function is there with its final name and type, and a body that fails with `todo:` |
| Name and type of every function | `notes/pluplu/protos.txt` (module, Lyren name, type, C++ signature, file:line) |
| Struct offsets | `notes/pluplu/layouts.txt`; as constants in `src/lay_*.lyr` |
| Constants (enumerators, `static const`) | `notes/pluplu/consts.txt`; as constants in `src/const_*.lyr` |
| Global variables | `notes/pluplu/globals.txt`; as addresses `gv_<name>` in `src/globals.lyr` |
| What the C++ does, file by file | `notes/pluplu/{base,reader,ref,fast,driver}.md` (in Japanese) |
| The machine (memory, libc) | `src/machine.lyr` |
| Worked examples | `src/base_h.lyr`, `src/base.lyr` (complete, tested against C++), `src/test/idioms_test.lyr` |
| Lyren itself | `notes/lyren-language.md`, `notes/lyren-std.md` (in Japanese) |

Check your module with

```sh
python3 -I scripts/check.py MODULE        # for example: python3 -I scripts/check.py ref_tc_2
```

It prints the compiler's messages and `ok MODULE: N functions, K still todo`.
This checks only the module. The port also needs a stock build of entry.lyr and end-to-end comparisons.

Rules of the workshop:

- Change **only your module file**. Not the other modules, not `machine.lyr`,
  `lay_*`, `const_*`, `globals.lyr`, not the scripts, nothing under `.vendor/`.
  If something is missing there, say so in your report and work around it in
  your file.
- Do not change the name or the type of a `{pub}` function of the skeleton.
- **Never write a line `let env.package...`**. Name a function, constant or
  offset of another module just by its name; `check.py` writes the imports (and
  `lyr fix` the `env.core` ones). Do not write `let env.core...` lines either.
- Run `check.py` with your module only (not `--all`, not `--build`). Do not run
  `scripts/lyren.sh`, `skeleton.py`, `layouts.py`, `consts.py`.
- No git commands that change anything.
- Someone else may work in this tree at the same time, on other modules. If you
  find that your module changes under you (functions ported that you did not
  write, your edits gone), stop and say so in your report: do not write over it.
- Port in the order of the file. Check often (every few functions): the
  messages are much easier to read while there are few.

## 2. The model: a C machine

pluplu lives on raw pointers. So the port keeps **every C++ object in one flat
memory, at the offsets g++ gives it**, and a pointer is the `u64` address of a
byte. `0` is the null pointer. `m : mut ram` is that memory; every ported
function takes it as its first parameter.

Every ported function has the same effects, whether it needs them or not:

```lyren
let {pub} rk_whnf_core : mut ram -> u64 -> u32 -> u32 / alloc, state, diverge, fail escape :=
```

Use exactly this row (`/ alloc, state, diverge, fail escape`) for your private
helpers too.

### 2.1 Types

| C++ | Lyren |
| --- | --- |
| pointer, reference, array, `FILE*` | `u64` (an address) |
| `u32`, `E`, `Lv`, `V`, `unsigned`, an `enum` of 4 bytes | `u32` |
| `u64`, `size_t`, `uintptr_t` | `u64` |
| `u8`, `char`, an `enum : u8` | `u8` |
| `u16` | `u16` |
| `bool` | `bool` |
| `int` | `i32` |
| `long`, `i64`, `ptrdiff_t` | `i64` |
| `double` | `f64` |
| `u128` | `u128` |
| a struct passed by value | `u64`: the address of the value |
| a struct returned by value | one more parameter at the end, `ret : u64`: where the result goes. The function returns `()` |

A method takes `self : u64` right behind `m`. Names: class path in lower case,
`_`, the function: `RK::whnf_core` is `rk_whnf_core`, a constructor `rk_ctor`, a
destructor `rk_dtor`, `operator[]` is `at`. Overloads have the number of
parameters behind them (`rk_infer_2`). Look the name up in `protos.txt`; do not
guess.

### 2.2 Memory

```lyren
let x := ld32 m (p + node_kind);          // x = p->kind      (ld64 ld32 ld16 ld8, and ldb for a bool)
st32 m (p + node_kind) x;                 // p->kind = x      (st64 st32 st16 st8, stb)
let y := ld32 m (a + u64 i * 4);          // y = a[i]  for u32* a
let q := p + u64 i * row_sizeof;          // &rows[i]
```

- `ld64`/`st64` need an address that is a multiple of 8, `ld32`/`st32` of 4,
  `ld16`/`st16` of 2. All fields of the structs are. For any address:
  `ld64u`, `ld32u` (C++: `load64`, `load32`, `memcpy` into an integer).
- A field offset is the constant `<struct>_<field>`, the size `<struct>_sizeof`,
  all lower case: `rk_fuel`, `row_sizeof`. A struct inside a struct has both
  names run together: `Arena::Blk` is `arenablk_next`. `Vec<T>` is `vec_d`
  (0), `vec_n` (8), `vec_cap` (12), `vec_sizeof` (16). A field that is itself a
  struct: its address is `p + outer_field`, and its fields are at
  `p + outer_field + inner_field`. Look names up in `layouts.txt`.
- Bit fields and unions are in `layouts.txt` with their byte offset; read the
  word and mask it as the compiler would.
- `memcpy m d s n`, `memmove`, `memset m d byte n`, `memcmp m a b n` (an `i32`),
  `strlen m p`, `strcmp m a b`, `strncmp`, `strchr m p c`, `memchr m p c n`.
- `xmalloc m n`, `xfree m p`, `xrealloc m p had n` are pluplu's own functions
  of these names. `malloc`/`free`/`new`/`delete` are the same.
- `ctz64 x`, `clz64 x`, `popcount64 x`, `ctz32`, `clz32`, `bswap32`, `bswap64`
  for the `__builtin_` ones. `__builtin_prefetch`, `LIKELY`, `UNLIKELY`,
  `__builtin_expect`: nothing.

### 2.3 Locals

A C++ local that is a number is a `let`. A local whose **address is taken**, or
that is an **array** or a **struct**, lives on the scratch stack:

```lyren
| m self e -> (
  let top := stack_top m;                 // first line of a function that uses the scratch stack
  let out := stack_alloc m 8;             // E out;   ... &out
  let args := stack_alloc m (24 * 4);     // E args[24];
  let v := stack_alloc m vec_sizeof;      // Vec<E> v;
  vec_ctor m v;
  ...
  let found := rk_quot_reduce_rec m self e out;
  let r := ld32 m out;
  vec_dtor m v;                           // the destructor, where C++ runs it
  stack_release m top;                    // on EVERY way out of the function that returns
  r
)
```

`stack_alloc` gives memory that is not cleared (like a C++ local). Sizes are
rounded up to 16. Compute the result first, then release, then give the result.
A way out by `fail` does not release and runs no destructor; that is right
(pluplu's `leave` is a longjmp, and the places that catch put the stack back).

A struct returned by value: the caller makes room and passes it last.

```lyren
let mk := stack_alloc m arenamark_sizeof;     // Arena::Mark mk = a.mark();
arena_mark m a mk;
```

A struct passed by value: pass the address of a copy if the callee changes it
or the original changes meanwhile, else the address of the original.

### 2.4 Global variables and constants

- A global variable is at the fixed address `gv_<name>`: `ld32 m gv_g_front`.
  A global object (`Store G`) is at `gv_g`; its fields at `gv_g + store_field`.
  `thread_local` is the same (the port has one thread).
- `g_escape` and `g_decline_msg` are `g_escape` and `g_decline_msg` (of the machine).
- An enumerator or a `static const` number is a constant: `T_BVAR` is `t_bvar`,
  `KARATSUBA` is `karatsuba`. A few have a `_` behind or the file in front;
  look in `consts.txt`. `NONE` is `none_`. Mind the type in the table: compare
  a `u8` field with a `u32` constant as `u32 x`.
- A `#define` number, a `constexpr`, or a constant that is not in `consts.txt`:
  write a private constant at the top of your module
  (`let max_depth : u32 := 64`), or `{pub}` if `protos.txt` shows other files
  using it and it is defined in your file.
- A function-local `static const` table, a global array with values, a global
  object with a constructor: the function `<file>_init` at the end of the first
  module of the file stores the values and runs the constructors. If your
  module has this function, write it. Everything starts as zero, so only what
  is not zero needs a store. `main` calls all of them at the start. A string
  in such a table is `lit m "text"`.

### 2.5 Strings

A C++ string literal where a `const char*` is wanted is `lit m "text"`: the
address of the bytes with a zero behind. The same text is the same address
every time and stays for good.

Text for the user:

```lyren
say m "record ${t}: ";                    // fprintf(stderr, "record %u: %s\n", t, n);
say_cstr m n;
say m "\n";
```

| C++ | Lyren |
| --- | --- |
| `fprintf(stderr, …)` | `say m "…"`, `say_cstr m p` (`%s`), `say_bytes m p n` (`%.*s`) |
| `printf(…)` | `tell m "…"`, `tell_cstr m p`, `tell_bytes m p n` |
| a `FILE* f` parameter | a `u64`: `stdout_` (1) or `stderr_` (2); `out m f "…"`, `out_cstr m f p`, `out_bytes m f p n` |
| `%u %llu %d %zu` | `${x}` inside the text (`x` a variable or a simple expression of numbers; bind anything else with `let` first) |
| `%016llx` | `out_hex16 m f x` |
| `%.2f` | `out_f64 m f x 2` |
| `fputc(c, f)` | `out_bytes` of one byte, or `out m f "c"` |
| `fflush` | nothing |
| `snprintf(buf, n, "%s…", p)` | `text_into m buf n p "…"` |

`${…}` does not take an `f64`, a `bool` or a call with `m`.

## 3. Ways out: exceptions, leave, decline, CHECK

All of them are `fail` with a value of the one type `escape`. Since
2026-12-31 it is one word (`let {pub} escape := u64`), its top four bits say
which way out it is, and it carries no text: every call that can fail hands on
the words of every variant, so a wide `escape` costs code and time everywhere.
The message of `leave` stays in the machine and `left_why m` reads it. To look
at one, use guards: `| err e when e = left here -> left_why m`,
`| err e when is_rejected e -> rejected_msg e`, `| err e when e = parse_error -> …`.

| C++ | Lyren |
| --- | --- |
| `kfail("text")`, `throw KernelError{"text"}` | `let msg := lit m "text";` `fail (rejected msg)` |
| `kfail(msg)` | `fail (rejected msg)` |
| `out_of_fuel()`, `throw OutOfFuel{}` | `fail out_of_fuel` |
| `throw NeedNames{}` | `fail need_names` |
| `bad()`, `throw ParseError()` | `fail parse_error` |
| `stop()`, `throw Unknown{}` | `fail unknown` |
| `decline("text")` | `let e := decline m "text";` `fail e` |
| `decline("%s, more", p)` | `let e := decline_cstr m p ", more";` `fail e` |
| `decline("… %u …", x)` | `let e := decline m "… ${x} …";` `fail e` |
| `leave(way, why)` | `let e := leave m way why;` `fail e` (`way` is what the variable holds: `ld64 m g_escape`, `ld64 m (self + fk_run_out)`) |
| `fast_fail(why)` | it is in the skeleton; inside it the line above with `g_escape` |
| `_exit(code)`, `exit(code)` | `fail (quit code)` |
| `CHECK(cond)` | `match cond with \| true -> () \| false -> fail (bug m "ref_tc.cpp:123: cond")` (bind `cond` first if it has calls) |
| `DCHECK(…)`, `assert(…)` | nothing |
| `CHECK_STACK()` | `stack_enter m;` at the start of the function and `stack_leave m;` before **every** return of it |
| `abort()` | `fail (bug m "abort at file:line")` |

`fail …` has any type, so it can stand where a value is wanted. A C++ function
that never returns (`[[noreturn]]`) and is in the skeleton keeps the type the
skeleton gives it.

A place that catches:

```lyren
// try { BODY } catch (KernelError& e) { A } catch (OutOfFuel&) { B }
let mark := try_begin m;
let got := match with attempt (body_of_this m self x) with      // BODY is a private function
  | ok _ -> 0
  | err e when is_rejected e -> (… A; rejected_msg e is e.msg …)
  | err e when e = out_of_fuel -> (… B …)
  | err e -> fail e;                                           // every other kind goes on
try_end m mark;

// const char* why = attempt(g_escape, [&] { BODY });
let here := attempt_begin m g_escape;          // or (self + fk_run_out) for attempt(run_out, …)
let why := match with attempt (body_of_this m self x) with
  | ok _ -> 0
  | err e when e = left here -> left_why m
  | err e -> fail e;
attempt_end m here;
```

- `try_end`/`attempt_end` put the scratch stack and the count of `stack_enter`
  back, so take `stack_top` for your own `stack_release` **before** `try_begin`.
- Call `try_end`/`attempt_end` on the ways that stay in the function. On
  `| err e -> fail e` nothing is put back, as in C++.
- A C++ exception that is caught has run the destructors of every object
  between the `throw` and the `catch`; `fail` runs none. In the handler (or
  right after the `attempt`, on both ways), call the destructors of the objects
  that the catching function itself owns (keep them on the scratch stack,
  allocated before `try_begin`, and pass their address to the body). Objects of
  deeper frames that C++ would free on the way are left as they are: name each
  such `try` in your report with the objects it leaves, so that it can be
  dealt with in one place later.
- The body of a `try` or of a lambda is a private function. What the lambda
  changes in the enclosing function (`[&]`) is passed as an address (a local on
  the scratch stack), or returned as the value of `ok`.
- A handler that only wants to know "was it left?": `| ok _ -> false`,
  `| err (rejected _) -> true`.

## 4. Lyren, as far as the port needs it

The language is strict in ways that are easy to trip over. These rules all come
from things that failed.

**One call with `m` in one expression.** `m` is lent to a call; a second call in
the same expression is refused ("A loan of this place is still in use"). Give
every call its own `let`:

```lyren
let a := ld64 m p;                       // not: st64 m q (ld64 m p + 1)
st64 m q (a + 1);
```

The same for a call in an argument, in a condition, in `${…}`, in a `match`
head with a second call. Arithmetic without calls can be as long as you like.

**Conditions.** `<` and `≤` give a `bool`: `match a < b with | true -> … | false -> …`.
There is no `>` and `>=` in the port: turn the operands around. `=` gives no
`bool`: write `decide_bool (a = b)`, or match on the value
(`match x with | 0 -> … | _ -> …`). Not equal is the `false` arm. A call is not
allowed inside `decide_bool (…)` or in a guard: bind it first.

```lyren
let k := ld8 m (p + node_kind);
match k with
  | 3 -> …                               // case T_APP: (a literal, not the constant's name)
  | 4 -> …
  | _ -> …
```

A pattern is a literal or a new name, never a constant's name (`| t_app ->`
would match everything). So a `switch` over enumerators uses the numbers with
the name in a comment, or `decide_bool (k = t_app)` in a chain.

**`&&` and `||`** with a call on the right: nested `match`, so that the right
side runs only when C++ would run it.

```lyren
let a := rk_is_prop m self e;            // if (is_prop(e) && is_closed(x)) A else B
let c := match a with
  | false -> false
  | true -> rk_is_closed m self x;
match c with
  | true -> A
  | false -> B
```

Pure parts can use `∧` and `∨` between parenthesised comparisons in a guard:
`| m a b when (a < b) ∧ (b ≤ 10) -> …`.

`decide_bool` takes one `=` between two values and nothing else. These all end
in `warning[N31] Not checked yet: unsupported expression` (and the module shows
`FAILED`):

```lyren
decide_bool (a < b)                      // a < b is a bool already: match a < b with …
decide_bool ((lo ≤ v) ∧ (v ≤ hi))        // a guard: match true with | _ when (lo ≤ v) ∧ (v ≤ hi) -> … | _ -> …
decide_bool (¬(a = b))                   // there is no != and no ¬ here: take the false arm
```

A literal with an operator on it in a comparison or as an argument is refused
the same way (`(0xffffffffffffffff >> (d & 63)) < n`, `f m x (1 << 13)`): give
the literal a type by a `let` first, or write the number out.

```lyren
let all : u64 := 0xffffffffffffffff;
match (all >> (d & 63)) < n with …
f m x 8192                               // 1 << 13
```

**Parentheses.** A `match` that is not the last thing in its block needs
parentheses around it. So does a `match` that is the body of an arm when
another arm of the outer `match` follows: without them the next arm reads as an
arm of the inner one (`error[N17] This arm of match … reads as an arm of
match …`).

```lyren
match a with
  | 0 -> (match b with
    | 0 -> 1
    | _ -> 2)
  | _ -> 3
```

When in doubt, put the parentheses. An arm with more than one statement is a block
`( …; …; value )`. A `|` (bitwise or) at the top of an arm needs parentheses
around the whole expression: `| true -> (a | b)`. A function clause after a
clause that ends in a `match` needs the `match` in parentheses.

**Statements.** In a block, `;` after every statement but the last; the last
expression is the value. A block whose last thing is an assignment to a field
or a `mut` local ends `(x := 1;)`.

**Numbers.**

- `+ - *` wrap around like unsigned C. Division by a literal: `div a 10`,
  `mod a 10`. By anything else Lyren wants proof that it is not zero, so use
  `div64 a b`, `mod64 a b` (`u64`) and `div32 a b`, `mod32 a b` (`u32`); they
  call nothing with `m`, so they can stand inside an expression. `/` is for
  `f64` only. `%` and `/` do not exist for integers.
- No implicit conversion. Widen with `u64 x`; narrow with a mask:
  `u32 (x & 0xffffffff)`, `u8 (x & 0xff)`, `u16 (x & 0xffff)`. A conversion
  that could lose something is refused ("Nothing shows that the number fits
  the new type").
- Signed and unsigned of the same width, keeping the bits as a C cast does:
  `u32_of_i32 x`, `i32_of_u32 x`, `u64_of_i64 x`, `i64_of_u64 x`. They call
  nothing with `m`. Write `0 - 1` for `-1`. `<` and `≤` on `i32`/`i64` are
  signed.
- A shift count must be seen to be below the width: a literal, or masked
  (`x >> (s & 63)`, `x << ((i & 7) << 3)`). C++ leaves a shift by the width
  undefined, so pluplu never does one; the mask changes nothing.
- `~x` of a literal is refused: write the mask out (`0xfffffffffffffff8` for
  `~7`), or `~(u64 0xff << s)`.
- A literal that could be several types sometimes needs one: `u32 0`, `u64 1`.
- `u128 a * u128 b` for `(u128)a * b`; `u64 (r >> 64)`, `u64 (r & 0xffffffffffffffff)`.

**Loops** are private functions that call themselves as their last step, with
everything the loop changes as parameters (see `genmap_find_from` in
`base_h.lyr`, `arena_take_spare` in `base.lyr`):

```lyren
// for (u32 i = 0; i < n; i++) s += a[i];
let sum_from : mut ram -> u64 -> u32 -> u32 -> u64 -> u64 / alloc, state, diverge, fail escape :=
  | m a n i s -> match i < n with
    | false -> s
    | true -> (
      let x := ld32 m (a + u64 i * 4);
      sum_from m a n (i + 1) (s + u64 x)
    )
```

An imported `loop … with` still falls back to the generator (lyren#7902).
Track temporary loop helpers and their removal in compiler-limits.md. `mut` locals without `loop` are fine
(`let a := mut x; … a := y;`).

Everything the loop changes is a parameter of the helper, and what is alive
after the loop is its result (a tuple for several: `-> (u32, u64)`, taken
apart with `let (a, b) := helper …;`). `break` and `return` inside the loop:
the helper gives its result there. `continue`: call the helper with the next
index there. If a loop changes many locals, or a lambda changes locals of its
function, keep those locals on the scratch stack (`stack_alloc`) and pass the
address: that is always possible and stays close to the C++.

A call that is the last step of a function costs no stack, so a loop of a
million rounds is fine. Recursion that C++ has stays recursion.

**Templates with a value.** `template <bool CHK>` or `template <Kind K>`: the
skeleton has one name for each instance that the program has, named in the
comment (`type_lam<false>`). Port the body once as a function that takes the
value as a parameter (`<name>_k`, `{pub}` if another module needs the other
instance) and let the skeleton names call it. Before you write an instance that
the skeleton does not have, look for it in the modules that are finished
(`fk_typed_true` of `fast_tc`, `fk_type_row_chk`, `fk_cached_k`, `fk_mark_k`
of `fast_h`).

**A closure between two modules.** A lambda that one module makes and another
calls is a block on the scratch stack: `u32 which` first (which lambda: the
callee has a `match` on it and the body written out), then what it captured.
Write the layout in a comment at both ends, and name it in the report.

**No functions as values.** A function pointer or a callback parameter becomes
a number that says which, and a `match` that calls (a `selector`); a template
with a callback (`IdTable::find`, `IdTable::add`, `std::sort` with a lambda) is
written out at each use. For `IdTable` the pieces are in `base_h.lyr`
(`idtable_first`, `idtable_peek`, `idtable_next`, `idtable_add`,
`idtable_regrow` …); the comment there and `src/test/base_test.lyr`
(`id_probe`, `id_add`) show the loop.

A template of the skeleton that takes a callback (`in_parallel(threads, n,
step, f)` of order.h) is not called at all: its caller writes out what it does.
With the one thread of the port `in_parallel` is this loop, with the lambda as
a private function of the caller:

```lyren
// for (lo = 0; lo < n; lo += step) f(lo, lo + step < n ? lo + step : n);
```

**Names.** Lower case, digits, `_`. A parameter or local may not be a word of
Lyren or a name the module imports: when C++ calls it `where`, `type`, `match`,
`ref`, `mut`, `next`, `loop`, `in`, `len`, `left`, `none`, `some`, `ok`, `err`,
`str`, `vec`, `div`, `mod`, `out`, `say`, `lit`, `m`, write a `_` behind it
(`where_`, `m_`). A capital letter is not allowed (`A` becomes `ar`). Do not
name a local like a function or constant of the port that you also use.

The check tool takes every word of your module that is public somewhere else
for a use of it. So a local called `spare`, `big`, `num`, `stop` or `ki` makes
it import the constant of that name. That is harmless: leave the import lines
alone (the tool writes them again on every run), or give the local another
name if it bothers you.

**Order.** Functions may be used above their definition, and modules may use
each other in a circle.

**Size and depth.** Preserve the C++ function boundaries. If the stock compiler
reports a limit, first reproduce it and report it upstream. Record the issue,
the affected functions, and the condition for undoing any temporary split in
[compiler-limits.md](compiler-limits.md). Do not preemptively split at a line
count. Recheck historical N24 and N32 diagnostics against the current compiler.

**Two constants, one name.** Where two files of C++ have a constant of the
same name, the port has them with the file in front (`notes/pluplu/consts.txt`
shows it): `OP_ADD` of prelude.h is `prelude_h_op_add` (0), and `op_add` is
that of fast.h (1). Look the name up before you use it; the wrong one still
type-checks.

## 5. `Vec<T>`

`Vec<T>` is 16 bytes (`d`, `n`, `cap`). `esize` is `sizeof(T)`.

| C++ | Lyren |
| --- | --- |
| `Vec<E> v;` (a local) | `let v := stack_alloc m vec_sizeof;` `vec_ctor m v;` … `vec_dtor m v;` |
| a `Vec` field of a struct | its address is `p + struct_field`; the struct's constructor runs `vec_ctor` on it |
| `v.push(x)` | `vec_push32 m v x` (4 bytes), `vec_push64`, `vec_push8`; a struct: `vec_push m v esize p` (the bytes at `p`) or `let e := vec_new m v esize;` and store the fields at `e` |
| `v[i]` | `vec_get32 m v i`, `vec_get64`, `vec_get8`; a struct: `let e := vec_at m v esize i;` |
| `v[i] = x` | `vec_set32 m v i x`, `vec_set64`, `vec_set8` |
| `&v[i]`, `v.d + i` | `vec_at m v esize i` |
| `v.n`, `v.size()` | `vec_len m v` |
| `v.d`, `v.begin()` | `vec_data m v`;  `v.end()`: `vec_end m v esize` |
| `v.back()` | `vec_back32 m v`, `vec_back64`; a struct: `vec_at m v esize (n - 1)` |
| `v.pop()` | `vec_pop32 m v`, `vec_pop64`; a struct: `vec_pop m v esize` (address of what was popped) |
| `v.clear()`, `v.empty()` | `vec_clear m v`, `vec_empty m v` |
| `v.reserve(n)`, `v.resize(n)`, `v.resize_zero(n)` | `vec_reserve m v esize n`, `vec_resize m v esize n`, `vec_resize_zero m v esize n` |
| `v.append(src, count)` | `vec_append m v esize src count` |
| `v.release()` | `vec_release m v` |
| `v.n = k`, `v.n--` | `st32 m (v + vec_n) k` |
| `for (E x : v)` | a loop over `0 .. vec_len m v` |

`i` is a `u32`. The bytes of an element stay where they are until the `Vec`
grows, exactly as in C++; do not keep an address from `vec_at` over a `push`
where C++ does not.

`GenMap`: `genmap_find m g k` gives the **address** of the value or `0`;
`genmap_slot m g k found` (`found` the address of a `bool`), `genmap_put`,
`genmap_has`, `genmap_clear`. `Arena`: `arena_alloc m a n`;
`a.make<T>(count)` is `arena_alloc m a (t_sizeof * count)`.

## 6. Things of the world outside

- **One thread.** Where C++ starts threads, the port has one: the number of
  workers is 1, the function a thread would run is called directly at
  `pthread_create`, `pthread_join` is nothing, a mutex and a condition are
  nothing, `std::atomic` loads, stores, `fetch_add`, `compare_exchange` are
  plain loads and stores (`compare_exchange` still compares). A wait for a
  condition that only another thread could make true cannot happen with one
  thread; port the surrounding code as it is and say in your report where that
  is. Keep every counter and every decision that C++ makes with one worker.
- The CLI reads release-build environment settings once in `options.lyr`. The cached settings start at 0x500, after the allocator lists.
- `now_seconds m` reads the monotonic host clock. Per-thread CPU time and getrusage counters remain unavailable.
- The file: `file_base m` is what `mmap` returned, `file_size m` its length;
  4096 zero bytes follow. `open`/`fstat`/`mmap`/`close` of the export file
  become these two. `small_file` reads Linux proc statistics through `fs.read`.
- Large pages, `madvise`, `mprotect`: nothing (see `base.lyr`).
  `reserve_pages`, `renew_pages`, `release_pages` are in `base.lyr`.
- SIMD (`_mm_…`): write what the instructions compute, byte by byte, in a
  private helper for each group of them. If the source has a scalar version
  under `#else`, port that one.
- `std::sort(a, b, less)`: a private sort written out for that element type and
  that `less` (insertion sort below 16 elements, else heap sort). Say so in the
  report.
- `#ifdef PLU_DEBUG`, `PLU_ASAN`, `PLU_SANITIZED`: not defined. Port the other branch.
  `vec.h` is ported without AVX2 and NEON; `VEC_TEXT` is not defined.
- `std::vector<T>` is 24 bytes: begin (0), end (8), end of storage (16), all
  addresses; empty is three zeros; storage from `xmalloc`, twice the size when
  it grows. `level.lyr` has private helpers `stdvec_*`
  for it; copy what you need into your module (private). A
  `std::vector<T> v(n)` that is only used as an array of `n` zeros can be an
  `xmalloc` of `n * sizeof(T)`, `memset` to 0, and `xfree` where it goes out of
  scope. `std::vector<std::thread>`: nothing.
- A member that C++ makes by itself (copy constructor, assignment, destructor
  of a struct with members that have one) is not in `protos.txt`. Write it as
  a private function `<struct>_copy_ctor`, `<struct>_assign`, `<struct>_dtor`
  in the module that needs it, member by member.
- Where C++ leaves the order of two calls open (two calls among the arguments
  of one call, `f(g(), h())`, or the two sides of `+`), g++ takes the arguments
  of a call from right to left and the sides of an operator from left to
  right. Do the same and name the place in the report.

## 7. How to work

1. Read the C++ for your module: the functions listed in your `.lyr` file (each
   has its C++ signature and `file:line` above it), the lambdas and macros they
   use, and the structs in the headers. `notes/pluplu/*.md` tells what the
   part is for.
2. Port function by function in file order. Keep the comment line above each
   function. A lambda or a macro body becomes a private function
   `<function>_<what>` just above the function that uses it, with a comment
   that says which C++ lines it is.
3. Translate statement by statement. Keep C++ names for locals. Keep the
   comments of the C++ that explain why.
4. `python3 -I scripts/check.py MODULE` every few functions. Read the first
   message, fix, repeat.
5. When all is `ok` with `0 still todo`, read your port once against the C++
   for the classic slips: a swapped comparison (`>` turned around), a wrong
   width (`ld32` for a `u64` field), `i` and `i + 1`, a missed `stack_release`
   or `stack_leave` on an early return, an `&&` whose right side now always
   runs, signed and unsigned.

If a function of another module that you call has a name or type you did not
expect, trust `protos.txt`. If you need something that does not exist anywhere
(a libc function, an offset that `layouts.txt` lacks), write a private helper
or a private constant in your module and list it in the report.

Your report at the end (short):

- `ok MODULE: N functions, K still todo` as the tool printed it last.
- Every place where the port is not the C++ line for line, and why.
- What you had to define privately that belongs elsewhere.
- What you are not sure about.

## 8. Building and running

`check.py MODULE` only type-checks. Two more tools build:

```sh
python3 -I scripts/reach.py MODULE        # the module whole, every {pub} function reachable
python3 -I scripts/check.py --build build/NAME --real a,b,c test/NAME    # a test program
```

**The direct compiler.** `lyr build` asks the direct compiler (Coda) first, and the
answer of a good build ends with `through Coda`. If Coda refuses the unit, the
build goes on with the generator **without a word**, and the generator has limits
that Coda has not: about 14 live values of 64 bits in a function (`N39 … frame
words`, lyren#7649), 524,288 bytes of generated code, 1,024 declarations. Its
messages then name functions that are fine. So: a build that does not say
`through Coda` is a failed build, whatever else it prints.
`python3 -I scripts/why.py --real a,b,c test/NAME` shows what Coda refused and
where. What sends a unit to the generator, as far as known:

- `--memory` or `--stack` on the command line (`check.py --build` passes none
  unless asked);
- a call of `vec.fill` (lyren#7671): it is a set of clauses that the type of the
  first input chooses from. `machine.lyr` has `zeros64`/`zeros32` in its place.
  Expect the same of other library functions of that kind; `vec.push`,
  `vec.append`, `vec.pop`, `vec.len`, `vec.truncate` and indexing are fine.

A function with many clauses, guards, recursion that is not in tail position
(since lyren#7401), `attempt` and records with `vec`s are all taken. On
2026-12-30 every module built `through Coda` with `reach.py` (1,297 public
functions reached).

**Whole-program acceptance.** Run `make -B all` with the stock compiler.
[compiler-limits.md](compiler-limits.md) tracks lyren#7673 and the temporary
module checks. The latter can only test operations whose dependencies are
present in full.

**A test against the C++.** `tests/ref/NAME_ref.cpp` uses pluplu's own sources
and prints lines; `src/test/NAME_test.lyr` makes the same calls on the port and
prints the same lines; the two outputs are compared with `cmp`. The pair
`bignum_ref.cpp` / `bignum_test.lyr` is the example (622 lines, equal):

```sh
g++ -std=c++2b -O1 -I .vendor/pluplu/src tests/ref/bignum_ref.cpp \
    .vendor/pluplu/src/bignum.cpp .vendor/pluplu/src/base.cpp -o build/bignum_ref -lpthread
./build/bignum_ref > build/bignum_ref.out
python3 -I scripts/check.py --build build/bignum_test \
    --real bignum,bignum_h,base,base_h,lay_base_h,lay_bignum_h test/bignum_test
./build/bignum_test | cmp - build/bignum_ref.out
```

Rules for such a pair:

- Both programs are deterministic: inputs from a fixed table and from the same
  generator (`seed += 0x9e3779b97f4a7c15; mix64(seed)`), no addresses, no time.
- Print what can differ: results as numbers, and a digest (`hash2` folded over
  the words of a structure) where a result is large. One line per case, with
  the name of the operation and the index first, so that a difference names
  the case.
- The Lyren side ends in a `main` like that of `bignum_test.lyr`: it prints
  `FAILED: …` and gives status 1 when an escape arrives.
- The test file must be directly in `src/test/`. Its `env.std` imports are
  written by hand; `check.py` writes the others.
- When the outputs differ, the C++ is right. Find the first line that differs,
  cut the case down, and fix the port.
