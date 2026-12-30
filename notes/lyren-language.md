# Lyren full dialect 移植チートシート（pluplu 移植用）

検証対象: Lyren `ad36c02b79`（作業ツリーは無変更、`.vendor/lyr-path` の `lyr`、Linux x86-64）。`patches/*.patch` は当てていない。

```text
LYR=$(cat .vendor/lyr-path)
$LYR fix   --dialect full --write FILE.lyr        # env.core の import を追記する。env.std の import は自分で書く
$LYR check --dialect full FILE.lyr
$LYR build --dialect full [--memory MIB] FILES... --out BIN
```

以下の `lyren` ブロックは、`env.core` の import を省いてある。`fix` をかけてから build して実行し、`// =>` の出力を確認した。`text` ブロックは否定例と断片。

## 0. 最初に読むこと（移植を左右する制約）

1. **1 プログラム = 1 ユニットで、上限が小さい。** import した全ファイルの合計で、宣言 1,024、65,536 トークン、262,143 バイトまで。実測では 1,100 関数で宣言上限、トークンの多いコードは約 5,200 行 / 150KB でトークン上限に達した。**22k 行の C++ を 1 バイナリに 1:1 で移すことはできない。** 分割コンパイルしてリンクする手段は見つからなかった。
2. **ネイティブ生成には 2 経路あり、制限が大きく違う。** ビルド出力に `through Coda` と出れば直接経路、出なければ generator 経路。**ファイルや stdin を読むプログラム（`fs`、`gather_input`）は generator 経路になる**。`--memory` を付けた場合も同じ。

| | Coda 経路 | generator 経路（pluplu は実質こちら） |
|---|---|---|
| 非末尾再帰の深さ（実測） | **`vec` や `mut` 局所値などフレームを使うモジュールでは非末尾再帰が一切通らず、generator 経路に落ちる（§14）。** フレームのないモジュールだけ 100 万段は成功、200 万で `Out of stack` exit 2 | 小さい関数で 1,500 は成功、1,900 で失敗。局所変数の多い関数は 500〜800 の間。`Not completed: the call stack is full` exit 3 |
| メモリ | 256 MiB 固定。vec 1 本は 64 MiB まで（§14） | 既定 256、`--memory` は 16/32/64/128/256/512/1024 のみ |
| 領域不足の `vec.push` | `err` を返す | プログラムが exit 3 で終了（実測） |

3. `lyr check` が通っても build が失敗することがある（§13）。早い段階から build まで回すこと。
4. 旧コンパイラで動いた 2,865 行の実プログラム（このリポジトリの `6b9c58b`）は、今の版では `check` は通るが build が `lyr: The tool next_generate stopped early.` で失敗する（`--memory 1024` でも同じ）。原因は未調査。

## 1. プログラムの骨格

```lyren
let env.std.(fs, host.(argument, exit, failure, success, reason, warn, write_output))

// main が exit を返せば、それが終了状態になる。exit 以外を返すと "value ..." が stdout に出る
let main : () -> exit / alloc, fail oom, fs.read, io, log, state, diverge :=
  | () -> (
    match argument 0 with
      | none -> (
        warn "usage: prog FILE";            // stderr に 1 行
        failure 2
      )
      | some path -> (
        let data : vec u8 := mut (vec.empty ());
        match fs.read_into path data with   // ファイル全体を vec u8 へ
          | err cause -> (
            warn "${path}: ${reason cause}";
            failure 1
          )
          | ok _ -> (
            println "bytes ${vec.len data}";            // stdout。effect は log
            let _ := write_output (vec.view data);      // 生バイト。effect は io
            success
          )
      )
  )
```

- `argument i : option string`（0 が最初の引数）。出力は `print` / `println`（`log`）、`write_output` / `write_error` / `print_error` / `warn`（`io`）。
- 読み込みの実測: 100MB は既定メモリで成功。300MB は既定では `the array space is full`（exit 3）、`--memory 1024` なら成功し、500MB も成功。`vec` は倍々で伸びるので、入力全体を持つと残りのメモリがほとんどなくなる。**NDJSON は分割して読むこと。**

```lyren
let env.std.(fs, host.(argument, io_error, reason))
let env.std.vec

let st := (lines : u32, bytes : u64)

let scan : ref (vec u8) -> u32 -> mut st -> () / state, diverge :=
  | b i s when i < vec.len b -> (
    match b[i] with
      | 10 -> (s.lines := s.lines + 1;)
      | _ -> ();
    scan b (i + 1) s
  )
  | _ _ _ -> ()

let pump : ref fs.handle -> mut (vec u8) -> mut st ->
    result () io_error / alloc, fail oom, fs.read, state, diverge :=
  | h buf s -> (
    vec.truncate 0 buf;
    match fs.read_from h 65536 buf with
      | err e -> err e
      | ok 0 -> ok ()
      | ok n -> (
        s.bytes := s.bytes + u64 n;
        scan buf 0 s;
        pump h buf s
      )
  )

let main : () -> () / alloc, fail oom, fs.read, io, log, state, diverge :=
  | () -> (
    match argument 0 with
      | none -> println "usage"
      | some path -> (
        let s := mut (st (lines := 0, bytes := 0));
        let buf : vec u8 := mut (vec.empty ());
        let r := fs.open path (| h -> pump h buf s);   // クロージャは外の mut を書ける
        (match r with
          | ok _ -> println "lines ${s.lines} bytes ${s.bytes}"
          | err e -> println "${reason e}")
      )
  )
// => 300MB の入力で lines 37500000 bytes 300000000（0.36 秒）
```

チャンク境界をまたぐ行は自分で持ち越す（上の例は改行を数えるだけ）。

### ファイルとモジュール

1 ファイルが 1 モジュール。`{pub}` のない宣言は外から見えない。`env.package.util` は `util.lyr`、`env.package.sub.deep` は `sub/deep.lyr`（`env.util` の形でも通った）。build には `main` のあるファイルを渡せば import を辿る。**循環 import（a と b の相互再帰）も動いた。**

```lyren file=.config.lyr
let env.std.build.(full, package)
let {pub} project := package (dialect := full,)
```

```lyren file=util.lyr
let {pub} limit : u32 := 10
let {pub} item := (key : u32, val : u32)
let {pub} shape := (
  | dot
  | line u32
)
let {pub} twice : u32 -> u32 :=
  | n -> n * 2
```

```lyren file=main.lyr
let env.package.util
let env.package.util.(limit, item, shape, dot, line)

let size : shape -> u32 :=
  | dot -> 1
  | line n -> n

let main :=
  | () -> (
    let it := item (key := 1, val := util.twice limit);
    (it.val, size (line 3), util.limit)
  )
// => value (20, 3, 10)
```

## 2. 整数

型は `u8 u16 u32 u64 u128`、`i8`〜`i64`（任意幅も可）。**u128 はある。** リテラルは 10 進と `0x`。型は文脈か `u64 5` で決まる（既定は u32）。

```lyren
let h : u64 := 15486071421004775827

let mix64 : u64 -> u64 :=
  | x -> (
    let a := (x ^ (x >> 32)) * 0xd6e8feb86659fd93;   // + - * は常に wrap する
    let b := (a ^ (a >> 32)) * h;
    b ^ (b >> 32)
  )

let main :=
  | () -> (
    println "${u8 200 + 100} ${i32 2147483647 + 1}";
    println "${u64 (u8 200)} ${u32 (u64 5000000000 & 0xffffffff)}";
    println "${u32 12 & 10} ${(u32 12 | u32 10)} ${u32 12 ^ 10} ${~(u32 0)}";
    println "${div (u32 17) 5} ${mod (u32 17) 5} ${quot (i32 0 - 7) 2} ${rem (i32 0 - 7) 2}";
    let p := u128 (u64 18446744073709551615) * u128 (u64 3);
    println "${p} hi=${u64 (p >> 64)}";
    println "${overflowing.add (u32 4000000000) 4000000000} ${saturating.sub (u32 1) 5}";
    (match checked.add (u32 4000000000) 4000000000 with
      | some v -> println "${v}"
      | none -> println "none");
    println "${mix64 1}"
  )
// => 44 -2147483648
// => 200 705032704
// => 8 14 6 4294967295
// => 3 2 -3 -1
// => 55340232221128654845 hi=2
// => true 0
// => none
```

- `overflowing.add` が返すのは**桁あふれの bool だけ**。値は `a + b` で得る。
- `/` は整数にない（`div` `mod` `quot` `rem`）。
- **ビット OR は括弧が要る**: `(a | b)`。`(x >> n) | (x << m)` はそのままでは構文エラーで、`((x >> n) | (x << m))` と書く。
- `if`/`else` はない。節のガード `when` か `match` を使う。
- `a = b` は「ガードの条件」で値ではない。値にするときは `decide_bool (a = b)`。`!=` は `!decide_bool (a = b)` かガードの `!(a = b)`。`||` と混ぜるときは `(n = 7)` と括弧を付ける（付けないと型エラー）。

### 証明義務と、実行時チェックに回す方法

| 操作 | 静的に通す方法 | 実行時チェックに回す方法（シグネチャに書く） | 失敗が main まで届くと |
|---|---|---|---|
| 縮小変換 `u32 x` | マスク `x & 0xffffffff`、ガード `x < ...` | `/ fail out_of_range` | exit 1 |
| `div a b` / `mod` | 非 0 の定数、ガード `0 < b` | `/ fail zero_divisor` | exit 1 |
| `x << n` / `>>` | `n & 63` | `/ fail invalid_shift` | exit 1 |
| `xs[i]` (vec) | ガード `when i < vec.len xs` | `/ fail bounds` | exit 1 |
| 範囲 `xs[a..b]` | ガード | `/ fail bounds` | exit 1 |

```lyren
let narrow : u64 -> u32 / fail out_of_range :=
  | x -> u32 x                        // 一番安い書き方

let dv : u64 -> u64 -> u64 :=
  | a b when 0 < b -> div a b
  | _ _ -> 0

let sh : u64 -> u64 -> u64 :=
  | x n -> x << (n & 63)

let main : () -> () / log, fail out_of_range :=
  | () -> (
    println "${dv 10 0} ${sh 1 65} ${narrow 12}";
    let _ := narrow 4294967296;
    ()
  )
// => 0 2 12
// => (stderr) main failed with out_of_range   exit 1
```

**注意: 未捕捉の失敗は exit 1 で、Lean Kernel Arena の REJECT と衝突する。** `main` で必ず `with attempt` して exit 2 に落とすこと（§6）。

## 3. データとパターン

```lyren
let row := (tag : u8, a : u32, b : u32, h : u64)

let term := (
  | tvar u32
  | tapp (u32, u32)
  | tq (u32, u32, u32, u64)
  | tsort
)

let show : term -> u32 :=
  | tvar n -> n
  | tapp (f, a) when f = a -> f * 2        // ガード
  | tapp (0, a) -> a                       // 数値パターン
  | tapp (f, a) -> f + a
  | _ -> 99

let nested : option (u32, term) -> u32 :=
  | some (3, tapp (x, 0)) -> x             // 入れ子
  | some (n, t) -> n + show t
  | none -> 0

let two : term -> u32 -> u32 :=            // 複数引数でコンストラクタは括弧で囲む
  | (tvar n) k -> n + k
  | _ k -> k

let res : u32 -> result u32 string :=
  | 0 -> err "zero"
  | n -> ok (n - 1)

let main :=
  | () -> (
    let r := row (tag := 1, a := 2, b := 3, h := 4);
    let r2 := (..r, b := 10);              // 関数的更新
    let r3 := mut r2;
    r3.a := 100;                           // その場更新
    let (x, y) := (u32 1, u64 2);          // タプル
    println "${r.a} ${r2.b} ${r3.a} ${x} ${y}";
    println "${show (tapp (4, 4))} ${nested (some (3, tapp (8, 0)))} ${two (tvar 1) 5}";
    (match res 0 with
      | ok n -> println "ok ${n}"
      | err e -> println "err ${e}")
  )
// => 2 10 100 1 2
// => 8 8 6
// => err zero
```

- フィールドが 1 個のレコードは、宣言も構築も末尾カンマが要る: `(xs : vec u32,)`、`st (xs := v,)`。
- `==` はなく、レコードや和型の等値比較は自分で書く。
- 文の並びの途中に `match` を置くときは `( match ... )` と括弧で囲む。
- ジェネリックなレコードを文字列と混ぜた `let p := pair (u32 1) "s"` は `N31 unsupported expression` になった。
- vec の要素を `match v[i] with` している腕の中で別の `v[j]` を引数に渡す式は N31 になった。`let x := v[0];` で先に取り出す。

## 4. 可変状態（要点）

**C++ の「大きな構造体をポインタで渡して書き換える」は、`vec` を持つレコードを `mut` 引数で渡す形でそのまま書ける。** 読み書きは O(1)、push は償却 O(1)。

```lyren
let row := (tag : u32, a : u32, b : u32, h : u64)
let store := (ids : vec u32, rows : vec row, count : u32)
let kernel := (st : store, depth : u32)          // ストアを別のレコードに入れる

let new_store : () -> store / alloc :=
  | () -> store (ids := vec.empty (), rows := vec.empty (), count := 0)

// vec.push は result () (t, alloc_error) を返す。捨てると Coda 経路では黙って欠落する
let push : a -> mut (vec a) -> () / alloc, state, fail oom :=
  | x v -> match vec.push x v with
    | ok _ -> ()
    | err _ -> fail (oom ())

// 変更しつつ、計算した値を返す
let add_row : mut store -> u32 -> u32 -> u32 / alloc, state, fail oom :=
  | s a b -> (
    let id := vec.len s.rows;
    push (row (tag := 1, a := a, b := b, h := 0)) s.rows;
    push id s.ids;
    s.count := s.count + 1;
    id
  )

// ストアを持ったまま要素を読み、上書きする
let touch : mut store -> u32 -> u32 / state, fail bounds :=
  | s i when i < vec.len s.rows -> (
    let a := s.rows[i].a;                   // スカラはコピー
    s.rows[i].h := u64 a * 31;              // 要素のフィールドだけ書く
    s.rows[i].a := a + 1;
    a
  )
  | _ _ -> 0

let copy_row : mut store -> u32 -> u32 -> () / state, fail bounds :=
  | s i j -> (
    let r := s.rows[i];                     // 全フィールドがスカラなら行はコピーできる
    s.rows[j] := r;
  )

let bump : mut u32 -> () / state :=
  | p -> (p := p + 1;)

let main : () -> () / alloc, state, log, fail bounds, fail oom :=
  | () -> (
    let k := mut (kernel (st := new_store (), depth := 0));
    let i := add_row k.st 5 10;             // 部分フィールドを排他貸し
    let j := add_row k.st 7 14;
    let _ := touch k.st i;
    println "${j} ${vec.len k.st.rows} ${k.st.rows[0].a} ${k.st.rows[0].h}";
    copy_row k.st 0 1;
    bump k.depth;                           // スカラフィールドや要素も mut で渡せる
    bump k.st.ids[0];
    mem.swap k.st.ids[0] k.st.ids[1];       // 添字が定数なら swap できる
    println "${k.st.rows[1].a} ${k.depth} ${k.st.ids[0]} ${k.st.ids[1]}";
    (match vec.pop k.st.ids with
      | some v -> println "pop ${v} ${vec.len k.st.ids}"
      | none -> println "none")
  )
// => 1 2 6 155
// => 6 1 1 1
// => pop 1 1
```

`vec (vec u32)`、`vec (option u32)`、タプルの vec、和型の vec、vec を持つレコードの vec（`v[0].xs` への push と `bump v[0]`）はすべて動いた。

### 値の入れ替え、再確保、mark/release、初期化

```lyren
let env.std.vec
let env.std.vec.fill.(fill)

let st := (xs : vec u32, o : option (vec u32))

let main :=
  | () -> (
    let s := mut (st (xs := vec.empty (), o := none));
    let _ := vec.push 1 s.xs;
    let old := mem.replace s.xs (vec.empty ());   // フィールドから vec を取り出す
    let t := mut old;
    let _ := vec.push 2 t;
    let n := vec.len s.xs;
    s.xs := t;                                    // 戻す
    let mark := vec.len s.xs;
    let _ := vec.push 3 s.xs;
    vec.truncate mark s.xs;                       // arena の release_to 相当
    let z : vec u32 := mut (vec.empty ());
    fill (u32 0) 1000 z;                          // ゼロ埋め（型を明示する）
    let w : vec u32 := mut (vec.empty ());
    vec.grow 10 (| (i : u32) -> i * i) w;         // レコード要素の grow は N31
    let _ := vec.append (vec.view s.xs) w;        // vec の複製と連結
    (n, vec.len s.xs, vec.len z, w[9], vec.len w)
  )
// => value (0, 2, 1000, 81, 12)
```

`reserve` は `let env.std.vec` が必要で、結果を使う形は未検証。`vec.resize` はない。

### できないこと

| やりたいこと | 結果 | 回避策 |
|---|---|---|
| 同じ vec への 2 つの `mut`（`f s.xs s.xs`） | `N30 A loan of this place is still in use` | 1 つだけ渡して添字で指す |
| 全体と部分の同時貸し（`g s s.xs`） | 同上 | 部分だけ渡す。別フィールド同士（`f s.xs s.ys`）は可 |
| 要素の参照を持ったまま push（`let p := ref v[0]; vec.push x v; p.k`） | 同上 | **添字を持つ** |
| `let y := mut v[0]` の後に元の参照を使う | 同上 | 関数の `mut` 引数に `v[i]` を渡す |
| `mem.swap v[i] v[j]`（i≠j を示せない） | `N31` | `let a := v[i]; let b := v[j]; v[i] := b; v[j] := a;` |
| レコードに loan を入れる `holder (p := mut v,)` | 作れるし読めるが、`vec.push x h.p` は `N31` | **loan を保持しない。** 所有させるか添字にする |
| `ref {r} (vec row) -> ref {r} row` で `v[0]` を返す | ガードなし（`fail bounds`）の形は `N31` | `option (ref {r} row)` で返す（ガード付きなら可）か添字を返す |
| move 済みの値を使う | `N30 An earlier use moved s ...` | 読むだけなら `ref` 引数にする |
| 可変グローバル `let c := mut 0`（トップレベル） | `N31 unsupported type` | 全部 1 つのコンテキストレコードに入れて引き回す |
| 引数への代入 `n := n + 1` | `N30 This place never changes` | `let n := mut n;` |

**レコードの大きさに上限がある（generator 経路、実測）**: 入れ子を展開した合計が 40 ワード（u64 は 2 ワード）まで。スカラ 41 個は `N38 unsupported field`、vec フィールドは 30 個まで成功し 32 個で `The generated program is not valid: E16`。サブレコードに分けても合算される。**回避策はサブストアを長さ 1 の vec に入れること**（vec フィールド 28 個 × 10 = 280 個で成功）:

```lyren
let hot := (xs : vec u32, ys : vec u32)
let ctx := (sub : vec hot, n : u32)           // sub[0] に実体を置く

let add : mut ctx -> u32 -> () / alloc, state, fail bounds :=
  | c v -> (
    let _ := vec.push v c.sub[0].xs;
    c.n := c.n + 1;
  )

let main :=
  | () -> (
    let sub := mut (vec.empty ());
    let _ := vec.push (hot (xs := vec.empty (), ys := vec.empty ())) sub;
    let c := mut (ctx (sub := sub, n := 0));
    add c 7;
    (c.n, c.sub[0].xs[0])
  )
// => value (1, 7)
```

### arena と box

`arena n` はバイト数ではなく**確保要求の回数**の上限を持つ provider。`vec.empty_in desk ()`（`let desk := arena 100000`）で使う。vec を伸ばすと古いバッファ分の回数は戻らない。`Arena` の mark/reset は「1 本の vec と `vec.truncate`」で作るのが素直。

## 5. 制御

ループは `loop 初期値 with` と `next 状態` がある。それ以外は再帰。**末尾呼び出しは定数スタック**で、相互再帰、`mut` 引数を持つもの、`fail` effect を持つものを含めて 10^6〜10^7 回を両経路で確認した。

```lyren
let st := (xs : vec u32, n : u32)

let go : mut st -> u32 -> () / alloc, state, diverge :=
  | s lim -> loop (u32 0) with
    | i when i < lim -> (
      let _ := vec.push i s.xs;
      s.n := s.n + 1;
      next (i + 1)
    )
    | _ -> ()

let even : u32 -> bool / diverge :=
  | 0 -> true
  | n -> odd (n - 1)

let odd : u32 -> bool / diverge :=
  | 0 -> false
  | n -> even (n - 1)

let main :=
  | () -> (
    let s := mut (st (xs := vec.empty (), n := 0));
    go s 10000000;
    (s.n, even 10000000)
  )
// => value (10000000, true)
```

- 再帰する関数はシグネチャと `diverge` が必要。非再帰なら `main` のように型も effect も推論させられる。
- **末尾呼び出しが壊れる落とし穴**: 呼び出し元で作った局所 vec を自己呼び出しに貸す（`let t := ...; use t (n - 1)`）と、末尾位置でもフレームが残り、10 万回で `call stack is full` になった。作業バッファは呼び出し元から `mut` で受け取るか、コンテキストに置く。
- **深い再帰（項の走査）は明示スタックに書き換える。** 両経路で必須（§14）。`loop` は直接経路では使えないので、経路を問わず動かすなら末尾再帰で書く。

```lyren
let node := (lhs : u32, rhs : u32)
let NONE : u32 := 0xFFFFFFFF

let walk : ref (vec node) -> mut (vec u32) -> u32 -> u32 / alloc, state, diverge, fail bounds :=
  | ns stack count -> match vec.pop stack with
    | none -> count
    | some i when i = NONE -> walk ns stack count
    | some i -> (
      let x := ns[i];
      let _ := vec.push x.lhs stack;
      let _ := vec.push x.rhs stack;
      walk ns stack (count + 1)
    )

let chain : mut (vec node) -> u32 -> u32 -> () / alloc, state, diverge :=
  | ns n i when i < n -> (
    let _ := vec.push (node (lhs := i - 1, rhs := NONE)) ns;
    chain ns n (i + 1)
  )
  | _ _ _ -> ()

let main :=
  | () -> (
    let ns := mut (vec.empty ());
    let _ := vec.push (node (lhs := NONE, rhs := NONE)) ns;
    chain ns 1000000 1;
    let stack := mut (vec.empty ());
    let _ := vec.push (u32 999999) stack;
    walk ns stack 0
  )
// => value 1000000
```

クロージャと高階関数は使える。局所 clause は外の値をキャプチャでき、外の `mut` を書ける。**局所 clause は自分の名前で再帰できない**（`N30 Nothing here has the name go`）ので、再帰関数はトップレベルに置く。

```lyren
let st := (xs : vec u32,)

// 関数型の引数の effect は変数 e で書く（"(a -> b / alloc, state)" は構文エラーになる）
let each : u32 -> u32 -> (u32 -> mut st -> () / e) -> mut st -> () / state, diverge, e :=
  | i n f s when i < n -> (
    f i s;
    each (i + 1) n f s
  )
  | _ _ _ _ -> ()

let add : u32 -> mut st -> () / alloc, state :=
  | x s -> (
    let _ := vec.push x s.xs;
  )

let main :=
  | () -> (
    let s := mut (st (xs := vec.empty (),));
    each 0 10 add s;
    let k := u32 5;
    let times := | (n : u32) -> n * k;
    (vec.len s.xs, times 4)
  )
// => value (10, 20)
```

## 6. 非局所脱出（decline / Reject）

`fail e` と `with attempt (式)` を使う。**longjmp と同じく深い所から抜けられ、それまでの変更は残る。** 経路上の全関数のシグネチャに `fail T` が要る（伝播は自動で、呼び出し側に記法は要らない）。

```lyren
let env.std.(host.(argument, exit, failure, success, warn))

let problem := (
  | decline string
  | reject u32
)

let work : mut (vec u32) -> u32 -> u32 / alloc, state, diverge, fail problem, fail oom :=
  | v n when n < 100 -> (
    (match vec.push n v with
      | ok _ -> ()
      | err _ -> fail (oom ()));
    work v (n + 1)
  )
  | v n when vec.len v < 50 -> fail (reject n)
  | v n -> fail (decline "too deep at ${n}")

let main : () -> exit / alloc, io, state, diverge :=
  | () -> (
    let v := mut (vec.empty ());
    let r := with attempt (work v 0);
    match r with
      | ok _ -> success
      | err _ -> (                         // 複数種類の失敗もまとめて受けられる
        warn "gave up after ${vec.len v}";
        failure 2
      )
  )
// => (stderr) gave up after 100   exit 2
```

失敗が 1 型なら `err (decline why)` / `err (reject i)` と直接パターンで分けられる。`fail oom` や `fail bounds` が混ざると `inl`/`inr` の入れ子和になるので、独自の型は内側の関数で `attempt` して分け、外側は `err _` でまとめるのが簡単（独自型 1 つの分岐と、混在時の `err _` を確認。`fail string, fail u32` では `err (inl s)` / `err (inr k)`）。

- コスト: 失敗し得る呼び出しごとに状態の検査が入る。
- effect 行の書き方: `-> 戻り値 / alloc, state, diverge, log, io, fs.read, fail oom, fail problem`。

| 操作 | effect |
|---|---|
| `vec.empty ()`、`vec.push` | `alloc` |
| 借りた物への書き込み・push・pop | `state` |
| 停止性を示せない再帰、`loop` | `diverge` |
| `println` / `print` | `log` |
| `argument`、`write_output`、`warn` | `io` |
| `fs.read_into` / `open` | `fs.read`（と `fail oom`） |
| §2 の未証明操作 | `fail bounds` など |

足りないと `N30 The body has effects that its type does not name. Write / ... behind the result type` が書くべき内容を教えてくれる。

## 7. 文字列とバイト

| 型 | 意味 |
|---|---|
| `str` | 借りた UTF-8（リテラル、`string.view s`、`str.from_utf8 b`） |
| `string` | 所有文字列。`"n=${x}"` で作る。`string.copy v` |
| `bytes` = `slice u8` | 借りたバイト列。`str.bytes s`、`vec.view v`、`v[a..b]`（コピーなし） |
| `vec u8` | 可変バッファ |

```lyren
let env.std.text

let sum : bytes -> u32 -> u32 -> u32 / diverge :=
  | b i acc -> match slice.get i b with
    | some c -> sum b (i + 1) (acc + u32 c)
    | none -> acc

let kw : str -> u32 :=
  | "def" -> 1                          // 文字列パターン
  | "thm" -> 2
  | _ -> 0

let main :=
  | () -> (
    let s : str := "hello, world";
    let v := mut (vec.empty ());
    let _ := vec.append (str.bytes s) v;
    let _ := vec.push 33 v;
    let part := v[7..12];               // 範囲はガードか fail bounds が要る（main は推論される）
    println "${str.len s} ${slice.len part} ${sum part 0 0}";
    (match str.from_utf8 part with      // UTF-8 検査付きで str にする
      | ok t -> println "${t} ${decide_bool (t = "world")} ${text.starts "wo" t} ${kw t}"
      | err _ -> println "bad");
    (match str.slice 0 5 s with         // str の部分列。境界が不正なら err
      | ok t -> println "${t}"
      | err _ -> println "bad")
  )
// => 12 5 552
// => world true true 0
// => hello
```

- **スライス同士の `=` は `N31`。** バイト比較はループを自分で書く。
- `bytes` に対する直接の範囲（`str.bytes s` の結果を `[0..5]`）は `N31`。vec の範囲は使える。
- 文字リテラル `'b'` は `char` 型で、`u8` にならない。バイトは数値で書く。
- 文字列の組み立ては `env.std.text.builder`。`builder.empty_in desk`、`builder.add "x=" b`、`builder.add_u64 n b`、`builder.view b`。

## 8. ジェネリクス

小文字の未宣言の文字が型変数。自前のジェネリック容器、ユーザーレコードの容器、再帰和型はネイティブでも動いた。

```lyren
let row := (a : u32, b : u32)
let pool := | a -> (items : vec a, live : u32)

let pool_add : a -> mut (pool a) -> u32 / alloc, state :=
  | x p -> (
    let id := vec.len p.items;
    let _ := vec.push x p.items;
    p.live := p.live + 1;
    id
  )

let lst := | a -> (
  | lnil
  | lcons (a, lst a)
)

let len : ref (lst a) -> u32 / diverge :=
  | lnil -> 0
  | (lcons (_, t)) -> 1 + len t

let main :=
  | () -> (
    let p := mut (pool (items := vec.empty (), live := 0));
    let q := mut (pool (items := vec.empty (), live := 0));
    let _ := pool_add (row (a := 1, b := 2)) p;
    let _ := pool_add (u64 9) q;
    (p.items[0].b, p.live, q.items[0], len (lcons (1, lcons (2, lnil))))
  )
// => value (2, 1, 9, 2)
```

標準の `env.std.hash_map` / `hash_set` はライブラリ担当の範囲（未検証）。

## 9. 定数と静的テーブル

```lyren
let k : array u32 8 := [0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5,
                        0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5]
let NONE : u32 := 0xFFFFFFFF

let at : u32 -> u32 :=
  | i when i < 8 -> k[i]               // ガードかマスク k[i & 7] で添字が通る
  | _ -> NONE

let main :=
  | () -> (at 1, at 8)
// => value (1899447441, 4294967295)
```

64 要素の表も確認した。定数として使うのは `array t n`（vec の定数はない）。

## 10. 所有権

- スカラだけのレコード、タプル、和型はコピーされる。`vec`、`string`、vec を持つレコードは **move** で、move 後の使用は `N30`。
- 読むだけなら `ref T`、書くなら `mut T`、引き取るなら `T`。呼び出し側の記法はどれも同じ `f x`。
- 可変にするのは束縛側の `let x := mut 式;`。`let s := add s 1;`（値で受けて返す形）も動く。
- vec の複製は `vec.append (vec.view src) dst`。取り出しは `mem.replace`、交換は `mem.swap`。
- 借用を返すには領域を書く: `mut {r} store -> mut {r} (vec u32)`（`| s -> s.xs`）は動いた。ただし結果をレコードに貯めず、すぐ使う。
- スコープを出た所有値は自動で解放される。

## 11. ネイティブ生成の限界と回避策（実測）

| 制限 | 実測 | エラー | 回避 |
|---|---|---|---|
| 宣言数 | 900 関数は可、1,100 は不可（仕様 1,024） | `N32 declarations limit` / `N39` | 関数を統合。根本的には分割不能 |
| ソース量 | 65,536 トークン / 262,143 バイト | `N22` / `N21` | 同上 |
| Coda 経路の大きなユニット | 900 関数で build 失敗（700〜800 は成功） | `next_coda: Out of fuel` exit 1 | `--memory` を付けて generator にする |
| 同時に生きる局所値 | u32 で 28 は可、30 は不可。呼び出し結果 40 個は可、60 は不可 | `N39 limit on frame words` | 関数を分ける、レコードにまとめて vec に置く |
| 1 式中の失敗し得る操作 | `v[0]+...+v[29]` は不可（8 個は可） | `N39 bindings and open groups` | `let` に分ける |
| 式の木の深さ | 60 項の `+` 連鎖は不可 | `N27 deeper than 64 levels` | `let` に分ける |
| 括弧・match の入れ子、引数の `->` 連鎖 | 32 段まで（40 引数は不可、20 は可） | `N24 32 levels` | 入れ子は関数に切り出し、引数はレコードにする |
| レコードの大きさ | 40 ワード（§4） | `N38 unsupported field` / `E16` | サブストアを vec に入れる |
| 非末尾再帰 | §0 | `call stack is full` | 明示スタック |

問題なかったもの: 1 関数内の 200 回の `push` と書き込みの逐次実行（自動で分割される）、100 回の逐次 `match`、33 コンストラクタ、33 節、300 腕の数値 match、`mut (vec u32)` 引数 15 個。和型は 1 型 256 コンストラクタまで（仕様値。257 は宣言上限に先に当たった）。

`patches/lyren-limits.patch` は checker と generator の一部の上限を上げるが、**宣言数・トークン数・バイト数は変えない**（内容を読んだだけで、適用した版は未検証）。

## 12. 性能

`bench/vecb`: 10^7 回の push、10^7 回の擬似乱数位置の加算、全件合計。`bench/mapb`: 2^22 スロットの開番地法（`vec (k u64, v u32)`）に 10^7 回の find-or-insert。ソースは `/tmp/pluplu-progress.11CI66/lang/bench/`。`g++ -O2` と同じ出力になることを確認した。

| 秒（複数回） | C++ | Lyren Coda | Lyren generator |
|---|---|---|---|
| vec | 0.21–0.22 | 0.16–0.17 | 0.19–0.20 |
| map | 0.63–1.17（ばらつき大） | 0.45–0.69 | 0.56–0.69 |

**比は約 0.75〜1.1 倍で、この 2 種のループでは C++ と同等。** 呼び出しの多いコードやレコードの受け渡しは測っていない。

ハッシュ表の中核（上で測った形）:

```lyren
let slot := (k : u64, v : u32)
let map := (slots : vec slot, mask : u32, count : u32)

let fill : mut (vec slot) -> u32 -> () / alloc, state, diverge :=
  | v n when 0 < n -> (
    let _ := vec.push (slot (k := 0, v := 0)) v;
    fill v (n - 1)
  )
  | _ _ -> ()

let bump : mut map -> u64 -> u32 -> () / state, diverge, fail bounds :=
  | m k i -> (
    let found := m.slots[i].k;
    match decide_bool (found = k) with
      | true -> (m.slots[i].v := m.slots[i].v + 1;)
      | false -> match decide_bool (found = 0) with
        | true -> (
          m.slots[i].k := k;
          m.slots[i].v := 1;
          m.count := m.count + 1;
        )
        | false -> bump m k ((i + 1) & m.mask)
  )

let main : () -> (u32, u32) / alloc, state, diverge, fail bounds :=
  | () -> (
    let m := mut (map (slots := vec.empty (), mask := 7, count := 0));
    fill m.slots 8;
    bump m 42 2;
    bump m 42 2;
    bump m 50 2;
    (m.count, m.slots[2].v)
  )
// => value (2, 2)
```

容量の実測: 24 バイト行は Coda 経路で 2^21 行で頭打ち（push が `err` を返す）。`--memory 1024` では 16,000,000 行は可、17,000,000 行は `array space is full`。

## 13. 診断

`lyr check` は `file:line:col  error[Nxx] 説明` を出す（build では同じエラーが複数回出ることがある）。

| 終了コード | 意味 | コード例 |
|---|---|---|
| 1 | 拒否 | N2/N3/N12/N14（構文）、N30（型・所有権・effect）、N42（import 不足） |
| 2 | 未対応 | N31（checker: `Not checked yet`）、N38（generator: `Not compiled yet`） |
| 3 | 上限 | N21–N28（parser）、N32（checker）、N39（generator） |

- **`check` は N38/N39/E16 を検出しない**（`check` 0、`build` 2/3/1 を確認）。
- 次はコンパイラ内部の失敗で、N コードがなく位置も出ない（exit 1）: `The generated program is not valid: E16@...`、`The tool next_generate stopped early.`、`next_coda: Out of fuel`。二分探索で原因を探すしかない。
- N31 は位置だけで理由が出ないことが多い。
- 実行時の終了コード: `main failed with X` は **1**。generator の `Not completed: ...` は **3**。Coda の `Out of stack` は **2**。pluplu の 0/1/2 と揃えるには、失敗を `attempt` で捕まえ、スタックは自前で深さを数える必要がある。

## C++ → Lyren 対応表

| C++ (base.h) | Lyren | 状態 |
|---|---|---|
| `Vec<T>` | `vec t`（`push` `pop` `truncate` `len` `v[i]` `append` `view`） | 可。push の結果は必ず検査する |
| `resize` / `resize_zero` | `vec.truncate`、`fill`、`vec.grow` | 可（`grow` のレコード要素は不可、手書きの push ループにする） |
| `release` | `mem.replace s.xs (vec.empty ())` で捨てる | 可 |
| `Map64` / `GenMap` / `IdTable` | `vec slot` と末尾再帰の探索（§12）。世代は slot に `gen` フィールドを持たせる | `Map64` は確認済み。世代付きは同じ構文だが未検証。`eq`/`rehash` コールバックは型ごとに手書きが安全 |
| `u32* slot(k,&found)`（内部ポインタを返す） | **不可。** スロット添字を返し、`m.slots[i].v := x` | 添字方式は可 |
| `Arena`（バイト単位の bump と生ポインタ） | **相当物なし。** 型ごとの `vec` と `u32` 添字。mark/release は `len` / `truncate` | 代替は可。`arena n` は別物 |
| 配列内へのポインタ `T*` | `u32` 添字（`NONE = 0xFFFFFFFF`）。一時的には `mut`/`ref` 引数に `v[i]` | 保持するポインタは**不可** |
| `Str { len; s[] }` | 1 本の `vec u8` に (offset, len)、読むときは `v[a..b]`（ガードか `fail bounds`） | 範囲は確認済み |
| `Escape` / `attempt` / `leave` | `fail T` と `with attempt (..)` | 可 |
| `decline(fmt, ...)` / Reject | `fail (decline "..${x}")` / `fail (reject ..)`、`main` で受けて `exit` | 可 |
| `CHECK` / `bug` | `fail` で独自の `bug` を作り、`main` で受ける。abort はない | 可（代替） |
| `CHECK_STACK` / `set_stack_limit` | 深さカウンタを持って `fail`。スタック量は問い合わせも拡大もできない | 代替のみ。深い再帰は明示スタック |
| `mix64` / `hash2` | そのまま（`*` `+` は wrap） | 可 |
| `u128` 乗算 | `u128` | 可 |
| `load32` / `load64` | バイトをシフトで合成 | 未検証 |
| `thread_local` グローバル | コンテキストレコードを引数で渡す（40 ワード制限に注意） | グローバルは**不可** |
| `memcpy` / `memset` | `vec.append` / `fill` | 可 |
| `xmalloc` / `reserve_pages` / huge pages | なし（上限 1,024 MiB） | **不可** |
| スレッド / `atomic` | `spawn` / `scope (n)` がある | **未検証** |

未検証: `env.std` のコレクション、`box` の再帰型を大量に使う場合、生ポインタ `ptr`（`with unsafe`）、並列実行、WASI 出力、パッチ適用版の上限。

## 14. 直接 Coda 経路でのファイル入力

### 結論

**直接経路には、今のところファイルも stdin も読む手段がない。** 入力に使えるのはコマンドライン引数だけで、合計約 6 MB が上限。

さらに、直接経路は**フレームを使うモジュールの非末尾再帰を拒否する**。「直接経路なら 50 万段再帰できる」が成り立つのは、`vec` も `mut` 局所値も配列も使わないプログラムだけである。

### 落ちる理由の調べ方

`lyr build` は理由を出さない（出力に `through Coda` がないだけ）。`workspace-tools` をまるごと作業ディレクトリにコピーし、`next_coda` をシェルスクリプトで包んで標準出力を保存すると読める（`/tmp/pluplu-progress.11CI66/lang/direct/probe.sh`）。`@N` は import を結合した後の位置で、自分のファイルの行には対応しない。

| プログラムが使うもの | `next_coda` の応答 |
|---|---|
| `fs.read_into` / `fs.open` + `read_from` / `fs.read_to_string` | `unsupported effects` |
| `host.gather_input` / `read_input_into`（stdin、パイプも同じ） | `unsupported expression` |
| `host.variable` / `now` / `random_bytes_into` / `process.output` | `unsupported effects` |
| `host.arguments`（list を作る）、再帰和型 | `unsupported memory` |
| フレームを使うモジュール内の非末尾再帰 | `unsupported memory` |
| `loop` / `next` | `unsupported expression` |
| `u128` の乗算 | `unsupported expression` |
| `env.std.vec.fill` | `unsupported clauses` |

通ったもの: `argument`、`print` / `println` / `print_error` / `warn`、`write_output` / `write_error`、`exit` の状態、末尾再帰（相互再帰も）、`with attempt`。

該当箇所のコード:

- `lyren/coda/host.lyr` の `lower_operation` は、`give_bytes`、`give_text`、`argument` 以外を WASI command のときだけ `files.lyr` の `lower_command_operation` に回し、それ以外は `unsupported missing_expression`。
- `lyren/coda/failures.lyr` の `eff_is_silent` は、`fs.read` などを command のときだけ受け付ける。
- `lyren/coda/frame_graph.lyr` の `fr_compute_room` / `fr_close_scc` は、モジュールのどこかがフレームを使い、かつ Program モードのとき、非末尾の呼び出しを含む再帰の輪を `missing_memory` にする（`fr_refuses_recursion`）。
- `lyren/cli/program.lyr` の `coda_refusal` は、`unsupported ...` / `limit ...` なら黙って generator に回し、それ以外の失敗はビルドを止める。

### 非末尾再帰の拒否

次は再帰関数自身が vec を触らなくても拒否され、generator 経路になって 10 万段で `call stack is full`（exit 3）になった。

```text
let down : u32 -> u32 / diverge :=
  | 0 -> 0
  | n -> down (n - 1) + 1
let main :=
  | () -> (
    let v := mut (vec.empty ());
    let _ := vec.push 100000 v;
    println "${down v[0]}"
  )
```

すべて末尾呼び出しにすれば直接経路に残る。

```lyren
let env.std.io.(println)

let fill : mut (vec u32) -> u32 -> () / alloc, state, diverge :=
  | s 0 -> ()
  | s n -> (
    let _ := vec.push n s;
    fill s (n - 1)
  )

let drain : mut (vec u32) -> u32 -> u32 / state, diverge :=
  | s acc -> match vec.pop s with
    | some x -> drain s (acc + 1)
    | none -> acc

let main :=
  | () -> (
    let v := mut (vec.empty ());
    fill v 1000000;
    println "${drain v 0}"
  )
// => 1000000（through Coda）
```

### 唯一の入力手段: 引数

```lyren
let env.std.(host.(argument), io.(println))

let pour : mut (vec u8) -> u32 -> () / alloc, state, diverge, io, fail oom :=
  | buf i -> match argument i with
    | none -> ()
    | some a -> (
      (match vec.append (str.bytes (string.view a)) buf with
        | ok _ -> ()
        | err _ -> fail (oom ()));
      pour buf (i + 1)
    )

let count : ref (vec u8) -> u32 -> u32 -> u32 / diverge :=
  | b i n when i < vec.len b -> (
    match b[i] with
      | 10 -> count b (i + 1) (n + 1)
      | _ -> count b (i + 1) n
  )
  | _ _ n -> n

let main : () -> () / alloc, state, diverge, io, log, fail oom :=
  | () -> (
    let buf : vec u8 := mut (vec.empty ());
    pour buf 0;
    println "bytes ${vec.len buf} lines ${count buf 0 0}"
  )
// => 引数なしなら bytes 0 lines 0（through Coda）
```

10 万バイトずつの引数に分けて渡した実測:

- `ulimit -s` が 8192（既定）: 2 MB は成功、3 MB は exec が `Argument list too long`。
- `ulimit -s unlimited`: 5.9 MB が成功（約 0.05 秒）、6.3 MB は失敗。これは Linux の制限。
- 引数は UTF-8 でなければならない。**100 MB は渡せないので、100 MB の読み込みは測れなかった。**

### メモリの大きさが決まる場所

- ページ数: `lyren/coda/requests.lyr` の `req_prog_default_pages := 4096`（64 KiB × 4096 = 256 MiB）。`req_compute_pages` が使う。`next_coda` の要求には 1〜64 ページを指定するバイトがあるが、増やすのには使えない。`lyr build` の `--memory` は generator を選ぶ。
- **1 ブロックの上限**: 同じファイルの `req_max_bytes := 67108864`（64 MiB）と `req_class_count := 24`（8 B × 2^k の 24 段）。vec のバッファは 1 ブロックなので 64 MiB が上限になる。実測でも `vec u8` は 67,108,864 要素で `push` が `err` を返し、別の 40,000,000 要素の vec 2 本は同時に確保できた。§12 の「24 バイト行が 2^21 で止まる」の原因はこれ。
- 引き上げる場合: どちらも定数。ページは 4 GiB（65,536、`coda/arch/x64/layout.lyr` の "pages of the module"）まで仕様上は持てる。ただしアドレスが 32 ビットで、終端は `pages * 65536` を u32 で持つので実際には 65,535 以下。ブロック上限は段数を増やす必要があり、ヘッダの段の表（+4..+100）の直後に別の値（+100）があるので配置も直す。どちらも未検証（ツールの再ビルドが必要）。

### ファイル読み込みを足す見積もり（未実装）

道具はかなり揃っている。

- generator 経路は `generate/program_files.lyr` と `program_host.lyr` が S0 の `host_open` / `host_read` を呼び、`coda/lift` が Linux のシステムコール import（`openat` は 257）にする。x64 の lowerer はそれを処理できる（このプログラムは同じ後段を通っている）。
- `next_coda` には WASI command 向けのファイル入力がすでにある。`files.lyr` の `lower_filled` は vec を伸ばして読む処理で、プラットフォームに依存するのは `file_fill` の読み込み呼び出しだけ。
- 既存の操作の配線例（`argument`）: `elaborate` の操作一覧 → `host.lyr` の `lower_operation`（`op_argument`）→ `rt_argument` の呼び出し → `host_rt.lyr` の本体 → `host_origin_of` が import の出所を決める → `wire2_tables.lyr` / `wire2_write.lyr` が import を書く。`write_output` は `lower_give` → `rt_give` → `send`。

| 範囲 | 主な変更 | 目安 |
|---|---|---|
| stdin のみ（`prog < file`） | `host.lyr` に Linux システムコールという出所と `read` の import、`op_pour_input` の振り分け、`wire2_*.lyr` の出力、`lower_filled` の共用 | 100〜200 行 |
| パスからの読み込み（`fs.read_into`） | 上に加えて `openat` / `close`、`rt_pour` 相当の Linux 版、`failures.lyr` で `fs.read` を許可 | さらに 150〜300 行 |

行数はコードを読んでの概算で、試作はしていない。

リスク:

- Lyren 本体への変更なので、パッチとして持ち続け、上流の更新に追従する必要がある。
- `lyren/coda` を変えると `next_coda` の再ビルドが要る。このツール自体がコンパイラの容量上限に近いかどうかは調べていない。
- Wire v2 の書き出しに Linux システムコールの出所を足す必要があり、形式を間違えると後段が受け付けない。
- 1 GB 級の入力は入力だけ直しても持てない（vec 64 MiB、全体 256 MiB）。チャンク読みにし、保持するデータの大きさも見積もること。
- **入力が読めても、非末尾再帰の拒否と `loop` 非対応は残る。** 移植コードは全部末尾再帰と明示スタックで書く必要がある。
- 直接経路は 900 個の小さい関数のユニットで `next_coda: Out of fuel` になり、ビルドが止まった（§11、700〜800 は成功）。generator 経路は同じユニットを通した。**「この規模では直接経路しか通らない」という別の調査とは食い違うので、実際のコードで突き合わせること。**

代わりの道として WASI の command にすると、同じ `next_coda` でファイル、stdin、非末尾再帰が使える。ただしネイティブではなく、メモリは 1,023 ページ（約 64 MiB）固定（ソースを読んだだけで未検証）。
