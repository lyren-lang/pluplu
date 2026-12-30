検証対象: Lyren `ad36c02b79`（`lyr build --dialect full`、Linux x86-64、12 CPU / RAM 23 GB、`$LYR` は `.vendor/lyr-path` のビルド。`patches/lyren-limits.patch` は未適用の挙動）

# Lyren full 方言の標準ライブラリ（pluplu 移植用）

「動く」と書いたものは、ネイティブにビルドして実行した。
それ以外は「未検証」と書く。
`lyren` 指定のコードブロックは単体で `build` と実行ができる完全なプログラムで、`text` 指定は抜粋かシグネチャである。
時間は 1 回から数回の実測値で、統計的な値ではない。

## 0. 先に知るべき制約

| 制約 | 実測値 | 影響 |
| --- | --- | --- |
| 1 ユニット（自分のファイルと import 先の合計）の宣言数 | 1,024（`N32 ... declarations limit`） | pluplu 全体は 1 ユニットに入らない見込み |
| 同、ソース | 262,143 バイト（`N21`）、65,536 トークン（`N22`） | pluplu の C++ は 783 KB |
| 生成器の出力（S0 テキスト） | 524,288 バイト（`N39`） | 生成器を通るプログラムはさらに小さくなる |
| 実行時メモリ | 既定 256 MiB、`--memory 1024` が上限（`2048` は拒否） | 4 GB の入力は丸ごと読めない |
| 1 本の vec のバッファ | 1024 MiB 指定で 512 MiB まで | `vec u8` は 536,870,912 要素、`vec u64` は 67,108,864 要素 |
| mmap、SHA-256 | 見つからない | SHA-256 は手書き |

詳しくは項目 3 と 10。

## 0.1 import の解決

| import | 解決先 |
| --- | --- |
| `env.core.…` | 組み込みの語。ファイル不要でサイズにも効かない |
| `env.std.X` | `lyren/std/next/X.lyr` が優先 |
| `env.std.X`（next に無い） | `lyren/std/` 側で `dialect := full` のパッケージ（`fs`、`time`、`checksum`、`random`、`compress`、`regex`、`flags`、`cmp` など） |
| S0 のモジュール | 解決されない |

実際に読まれるのは `$LYR` の隣の `workspace-tools/std/` にあるコピーである。
`thread`、`sync.atomic`、`num.bits`、`artifact.container`、`collections.words` は次のエラーになる。

```text
warning[N31] Not checked yet: unsupported import
  = help: No file of the full dialect has this module. a/b.lyr is env.a.b.
```

import の書き忘れは `$LYR fix --dialect full --write FILE` が足す。
ただし、ほかの型エラーが残っていると直らないことがある。
`ordering` のような型名は手で `cmp.(ordering)` に足した。

書き方で繰り返し引っかかった点を挙げる。

- `%` と `/` は整数に無い。`mod` / `rem`、`div` / `quot` を使う。
- `=` はガード用の条件である。bool 値が要る場所は `decide_bool (x = y)`、複数なら `decide_bool ((a = c) ∧ (b = d))`。
- `ref u64` は自動で値にならない。`k + 0` で読む。
- 呼び出しの入れ子はパーサで 32 段まで（`N24`）。
- `main` が値を返すと末尾に `value ...` が出力される。`main : () -> exit / …` にすると出ない。

## 1. 可変長配列（`env.std.vec`）

| 操作 | 書き方 | 計算量、注意 |
| --- | --- | --- |
| 生成 | `mut (vec.empty ())`、`mut (vec.empty_in r ())` | 容量 0。型は最初の push などで決まる |
| push / pop | `vec.push x xs` / `vec.pop xs : option a` | 償却 O(1)、容量は 2 倍ずつ |
| 読み書き | `xs[i]`、`xs[i] := v;`、`xs[i].f := v;` | O(1) |
| 長さ、容量 | `vec.len xs`、`vec.capacity xs`（`u32`） | O(1) |
| 切り詰め、全消去 | `vec.truncate n xs`、`vec.truncate 0 xs` | 容量は残る |
| 予約 | `vec.reserve n xs` | 追加で n 個分。空の vec には型注釈が必要（無いと `N31`） |
| 0 で埋める | `vec.fill (u32 0) n xs` | n 個を末尾に追加。数値と bool のみ |
| slice を追加 | `let _ := vec.append s xs;` | 要素がコピー可能なもの |
| vec を移す | `vec.extend ys xs` | `ys` は空になる |
| 全体の view | `vec.view xs : slice a` | コピーなし |
| 部分 | `xs[a..b]` | コピーなし。ガードのある関数内で使う |
| 走査 | `vec.look step init xs`、`vec.each` | ほかは再帰と添字 |
| 整列、探索 | `vec.sort ord xs`、`sort_unstable`、`search`、`retain`、`dedup`、`insert`、`remove`、`swap_remove` | `ord` は参照を取る順序 |

添字は「長さ未満」が型検査で示せないと拒否される。
ガード（`when i < vec.len xs`）か、行に `/ fail bounds` を書く。

```lyren
let env.core.array.(array, slice, vec)
let env.core.effect.(diverge)
let env.core.mem.(mut, ref)
let env.core.num.(u8, u32, u64)
let env.core.option.(none, some)
let env.std.vec
let env.std.io.(println)

let pt := (x : u32, y : u32)

let sum : u32 -> u32 -> slice u32 -> u32 / diverge :=
  | i acc s when i < slice.len s -> sum (i + 1) (acc + s[i]) s
  | _ acc _ -> acc

let part : ref (vec u32) -> u32 -> u32 -> u32 / diverge :=
  | xs a b when a ≤ b ∧ b ≤ vec.len xs -> sum 0 0 xs[a..b]
  | _ _ _ -> 0

let main :=
  | () -> (
    let xs : vec u32 := mut (vec.empty ());
    vec.push 10 xs;
    vec.push 20 xs;
    vec.push 30 xs;
    println "pop=${match vec.pop xs with | some v -> v | none -> 0}";
    let a : array u32 3 := [7, 8, 9];
    let _ := vec.append a[0..3] xs;
    println "len=${vec.len xs} part=${part (ref xs) 1 4}";
    vec.truncate 0 xs;
    vec.fill (u32 0) 100 xs;
    vec.reserve 1000 xs;
    println "len=${vec.len xs} cap=${vec.capacity xs}";
    let ts := mut (vec.empty ());
    vec.push (u32 1, u64 2) ts;
    let (p, q) := ts[0];
    let rs := mut (vec.empty ());
    vec.push (pt (x := 5, y := 6)) rs;
    rs[0].y := 60;
    let rows := mut (vec.empty ());
    let row := mut (vec.empty ());
    vec.push (u64 100) row;
    vec.push row rows;
    vec.push (u64 101) rows[0];
    let bs := mut (vec.empty ());
    vec.push (u8 250) bs;
    println "tuple=${p},${q} rec=${rs[0].y} nested=${rows[0][1]} u8=${bs[0]}"
  )
```

出力は次のとおりである（`cap=1100` は、長さ 100 に 1000 個分を予約した容量）。

```text
pop=30
len=5 part=35
len=100 cap=1100
tuple=1,2 rec=60 nested=101 u8=250
value ()
```

次の 2 つは拒否された。

- `main` 内で束縛したローカルへの `xs[1..4]`（`let xs := mut (vec.empty ())`）や、`str.bytes` の結果を束縛した `t[6..11]` は `N31 unsupported expression` になった。ガードのある関数に渡せば通る。
- vec を値で受けて `| v when 0 < vec.len v -> v[0]` とすると `N38 Not compiled yet: unsupported expression` になった。

性能（`vec u32`、生成器）。

| n | push | 順読み | 添字 `(1 + 7919i) mod 10^6` の読み書きを n 回 |
| --- | --- | --- | --- |
| 10^6 | 3.8 ms | 0.63 ms | 2 から 4 ms |
| 10^7 | 51 ms | 5.6 ms | 22 ms |

10 倍の n で時間が約 10 倍なので、push と添字は O(1) である。

大きい要素の実測。

| 内容 | 256 MiB | 1024 MiB |
| --- | --- | --- |
| 16 バイトのレコード 1,000 万件 | `array space is full` | 210 ms |
| 1 要素の vec を 400 万本 | `array space is full` | 127 ms |
| 同 1,000 万本 | 失敗 | 499 ms |

メモリが尽きると、`vec.push` の `err` が返る前にプログラムが終了コード 3 で止まることがある。
生成器では `Not completed: the array space is full` になった。
`--memory` を付けない Coda 経路のプログラムでは `err` が返った。

## 2. ハッシュマップとセット（`hash_map`、`hash_set`、`hash`）

その場で書き換える挿入順保持のマップである。
ポリシー（hash と等値）は呼び出しごとに渡す。

| 関数 | 型（`m : hash_map k v`、`h : ref k -> u64`、`eq : ref k -> ref k -> bool`） |
| --- | --- |
| `empty_in r` | `provider -> hash_map k v` |
| `insert h eq k v m` | 旧値を `option v` で返す |
| `get h eq key m` | `option (ref v)` |
| `contains h eq key m` | `bool` |
| `update h eq act init k m` | `act : mut v -> ()` で値を更新 |
| `push h eq p k item m` | 値が vec のとき末尾に追加 |
| `remove h eq key m` | `option (entry k v)` |
| `reserve n m`、`clear m`、`size m` | |
| `look step init m`、`change act m`、`retain test m` | 挿入順で走査 |

`hash_set` は同じ形で、値が無い。
`env.std.hash` は `start`、`byte b h`、`text s h`（FNV-1a）、`mix n`（SplitMix64）、`join a b` を持つ。

`empty_in` は provider を要求する。
既定ヒープを指す値は見つからなかったので、トップレベルの `let r := arena 4294967295` を使った。
arena の数はバイトではなくスロット（要素）の累計枠で、返却されない。
100 万件の `u64 -> u32` は枠 200 万では `main failed with oom`、800 万では通った。

```lyren
let env.core.effect.(state)
let env.core.mem.(arena, mut, ref)
let env.core.num.(u32, u64)
let env.core.bool.(bool, decide_bool)
let env.core.option.(none, some)
let env.core.text.(string)
let env.std.(hash, hash_map, hash_map.(hash_map), hash_set, hash_set.(hash_set), vec)
let env.std.io.(println)

let r := arena 4294967295

let h64 : ref u64 -> u64 := | k -> hash.mix (k + 0)
let eq64 : ref u64 -> ref u64 -> bool := | x y -> decide_bool (x + 0 = y + 0)
let ht : ref (u32, u32) -> u64 :=
  | (a, b) -> hash.join (hash.mix (u64 a)) (hash.mix (u64 b))
let eqt : ref (u32, u32) -> ref (u32, u32) -> bool :=
  | (a, b) (c, d) -> decide_bool ((a = c) ∧ (b = d))
let hs : ref string -> u64 := | w -> hash.text (string.view w) hash.start
let eqs : ref string -> ref string -> bool :=
  | x y -> decide_bool (string.view x = string.view y)
let inc : mut u32 -> () / state := | n -> (n := n + 1;)

let main :=
  | () -> (
    let m : hash_map u64 u32 := mut (hash_map.empty_in r);
    let _ := hash_map.insert h64 eq64 7 70 m;
    hash_map.update h64 eq64 inc 0 7 m;
    println "u64=${match hash_map.get h64 eq64 7 m with | some v -> v + 0 | none -> 0}";
    let t : hash_map (u32, u32) u32 := mut (hash_map.empty_in r);
    let _ := hash_map.insert ht eqt (u32 1, u32 2) (u32 12) t;
    println "tuple=${hash_map.contains ht eqt (u32 1, u32 2) t}";
    let s : hash_map string u32 := mut (hash_map.empty_in r);
    let _ := hash_map.insert hs eqs "name_${7}" 1 s;
    println "str=${hash_map.size s}";
    let set : hash_set u64 := mut (hash_set.empty_in r);
    let first := hash_set.insert h64 eq64 5 set;
    let again := hash_set.insert h64 eq64 5 set;
    println "set=${first},${again},${hash_set.size set}"
  )
```

`vec u8` もキーにできる（`contains hb eqb (ref q) m` が `true`）。
長さ比較と要素比較の再帰関数を `eqb` として書く。

バイト列をプールに置いて `(offset, length)` をキーにする形も動く。
`vec.view pool` を捕捉したクロージャを hash と等値に渡し、`(6,3)` で `(0,3)` に入れた `"foo"` の値が引けた。

```text
let s := vec.view pool;
let h := | (k : ref (u32, u32)) -> (let (o, n) := k; hsl (o + 0) (o + n) hash.start s);
let e := | (a : ref (u32, u32)) (b : ref (u32, u32)) -> ( ... eqsl (o1 + 0) (o2 + 0) (n1 + 0) s ... );
match hash_map.get h e key m with ...
```

性能（100 万件の `u64 -> u32`、全部ヒット）。

| 実装 | 挿入 | 検索 |
| --- | --- | --- |
| `hash_map`（伸長あり） | 135 から 160 ms | 35 から 48 ms |
| `hash_map`（`reserve` 済み） | 93 から 101 ms | 37 から 42 ms |
| 手書き開番地法（`vec u64` と `vec u32`、2^21 スロット固定） | 57 ms | 36 から 41 ms |

手書きは挿入が約 1.7 倍速く（`reserve` 済み比）、検索はほぼ同じだった。
手書き版はキーを `+1` して 0 を空にし、`slot = u32 (hash.mix k & 2097151)` から線形探索する。

文字列キーを `"name_${i}"` で 20 万件作って挿入すると 39 ms だった。
ネイティブの文字列には本数の上限があり（文書では 16 MiB ごとに 262,144 本。未検証）、大量の名前は `vec u8` のプールに置くのが安全である。

## 3. バイト列、ファイル、プロセス

### ファイル（`env.std.fs`）

| 関数 | 内容 |
| --- | --- |
| `fs.read_into path data : result u32 io_error` | 全体を `mut (vec u8)` の末尾に読む |
| `fs.open path body` | `body : ref fs.handle -> result a io_error` に貸して閉じる |
| `fs.read_from file most data : result u32 io_error` | 次の最大 65,536 バイトを追記。0 が終端 |
| `fs.write path bytes`、`write_text`、`append`、`metadata path`（`size : u64`） | 型は `fs.lyr`。`write` 系と `metadata` は `tests/next/fs/tree.lyr` の実行で確認 |

バイト列の view は `vec.view data`（`slice u8`）で、部分は `s[a..b]` でコピーせずに取る（ガードのある関数内。項目 1）。
seek と mmap は見つからなかった。
長さは `u32` だが、4.5 GB のファイルを逐次読みして合計 4,500,000,000 バイトを数えられた（合計は `u64` で持つ）。

| 計測 | 結果 |
| --- | --- |
| `read_into` 100 MB | 0.11 s（1024 MiB で 500 MB は 0.9 から 1.2 s） |
| `read_into` 536,870,913 バイト | `Not completed: the array space is full` |
| `read_into` 500 MB を既定 256 MiB で | 同上 |
| 逐次読み 4.5 GB（65,536 バイトずつ、改行数え込み） | 4.3 から 7.8 s、RSS 136 kB と表示 |
| バイト走査（1 バイトごとの `match`） | 約 1.1 から 1.3 ns/byte |

```lyren
let env.core.array.(slice, vec)
let env.core.effect.(diverge, fail, log, state)
let env.core.failure.(oom)
let env.core.mem.(alloc, mut, ref)
let env.core.num.(u8, u32, u64)
let env.core.option.(none, some)
let env.core.result.(err, ok, result)
let env.std.(fs, vec)
let env.std.host.(argument, exit, failure, io_error, success)

let count : u32 -> u64 -> slice u8 -> u64 / diverge :=
  | i acc s when i < slice.len s -> (
    match s[i] with
      | 10 -> count (i + 1) (acc + 1) s
      | _ -> count (i + 1) acc s
  )
  | _ acc _ -> acc

let each :
  u64 -> u64 -> ref fs.handle -> mut (vec u8) ->
    result u32 io_error / alloc, fail oom, fs.read, log, state, diverge :=
  | bytes lines file data -> match fs.read_from file 65536 data with
    | err cause -> err cause
    | ok 0 -> (
      log "bytes=${bytes} newlines=${lines}";
      ok 0
    )
    | ok n -> (
      let l := count 0 lines (vec.view data);
      vec.truncate 0 data;
      each (bytes + u64 n) l file data
    )

let streamed :
  ref fs.handle -> result u32 io_error / alloc, fail oom, fs.read, log, state, diverge :=
  | file -> (
    let data := mut (vec.empty ());
    each 0 0 file data
  )

let main : () -> exit / alloc, fail oom, fs.read, io, log, state, diverge :=
  | () -> match argument 0 with
    | none -> failure 2
    | some path -> match fs.open path streamed with
      | ok _ -> success
      | err _ -> failure 3
```

### ホスト（`env.std.host`）

| 関数 | 型と注意 |
| --- | --- |
| `argument i` | `option string / io`。`argument 0` が最初の利用者引数 |
| `arguments ()` | `list string`。合計 355,000 バイトまで（文書。未検証） |
| `variable name` | `result (option string) io_error / process`。ネイティブでは `printenv` を起動する（文書） |
| `write_output bytes`、`write_error bytes` | `result () io_error / io` |
| `print text`、`print_error text` | 同上。改行なし |
| `read_input_into most data`、`gather_input data` | 標準入力を `mut (vec u8)` に読む |
| `now ()` | `u64 / clock`。単調時計のナノ秒。壁時計の関数は見つからなかった |
| `exit` | `success`、`failure n`。`main` が返すと終了コードになる |

```lyren
let env.core.array.(vec)
let env.core.effect.(diverge, fail, log, state)
let env.core.failure.(oom)
let env.core.mem.(alloc, mut)
let env.core.num.(u8, u64)
let env.core.option.(none, some)
let env.core.result.(err, ok)
let env.core.text.(str, string)
let env.std.(vec)
let env.std.host.(argument, arguments, now, exit, failure, write_output, write_error, print, print_error, variable, read_input_into, gather_input)
let env.std.io.(println)
let env.std.list

let main : () -> exit / io, clock, process, alloc, fail oom, state, diverge, log :=
  | () -> (
    let t0 := now ();
    println "arg0=${match argument 0 with | some s -> "${s}" | none -> "-"}";
    println "argc=${list.size (arguments ())}";
    match variable "PLU_X" with
      | ok v -> println "env=${match v with | some s -> "${s}" | none -> "unset"}"
      | err _ -> println "env error";
    let data : vec u8 := mut (vec.empty ());
    let _ := read_input_into 4 data;
    let _ := gather_input data;
    println "stdin=${vec.len data}";
    let _ := write_output (vec.view data);
    let _ := write_error (str.bytes "to-stderr\n");
    let _ := print "p ";
    let _ := print_error "pe\n";
    println "elapsed_ns=${now () - t0}";
    failure 2
  )
```

`printf 'hello stdin' | PLU_X=42 ./host a b` で `arg0=a`、`argc=2`、`env=42`、`stdin=11`、終了コード 2 になった。

`println` は生成器では 1 行ごとに 1 回の書き込みになる（文書）。
大量の出力は builder に溜めて `write_output` でまとめて出す。

## 4. 多倍長整数（`env.std.num.big`）

符号付きの任意精度整数である。
自然数だけが要る場合も同じ型を使う。
`big := (side : sign, digits : vec u64)` で、下位の桁が先である。

| 関数 | 内容（最後の引数が起点。`big.less y x` は `x - y`） |
| --- | --- |
| `of i64`、`of_u64 u64`、`copy x` | 生成 |
| `plus y x`、`less y x`、`times y x` | 加減乗（乗算は 48 桁から Karatsuba） |
| `cut y x`、`over y x` | 0 方向と切り下げの除算。`division (whole, rest)`、0 除算は `fail zero_divisor` |
| `power n x`、`power_in m n x`、`gcd y x`、`root x` | |
| `doubled n x`、`halved n x` | 左右シフト |
| `order x y`（`less` / `equal` / `greater`）、`is_zero`、`width x`（ビット長） | |
| `parse text`、`parse_in base text`、`shown x`、`shown_in base x` | 10 進と 2、8、16 進 |
| `to_i64`、`to_u64`、`near`（f64） | |

and、or、xor、リトルエンディアンのバイト列からの生成、ハッシュは無い。
`x.digits` は読めるので、`env.std.num.limbs` と合わせて手で書く必要がある（未検証）。
桁は 1 つの arena から取り、生涯で 4,294,967,295 桁までである（文書）。
import すると約 1.6 万トークンがユニットに入る（項目 10）。

下の出力は Python の結果と一致した。

```lyren
let env.core.effect.(fail, log)
let env.core.failure.(oom, zero_divisor)
let env.core.mem.(alloc)
let env.core.result.(err, ok)
let env.std.(num.big, num.big.(big))
let env.std.num.(hexadecimal)
let env.std.io.(println)

let go : big -> big -> () / alloc, fail oom, fail zero_divisor, log :=
  | a b -> (
    println "add ${big.shown (big.plus b a)}";
    println "sub ${big.shown (big.less b a)}";
    println "mul ${big.shown (big.times b a)}";
    let d := big.cut b a;
    println "quot ${big.shown d.whole} rem ${big.shown d.rest}";
    println "gcd ${big.shown (big.gcd b a)}";
    println "pow ${big.shown (big.power 5 b)}";
    println "shl ${big.shown (big.doubled 70 b)} shr ${big.shown (big.halved 70 a)}";
    println "width ${big.width a} hex ${big.shown_in hexadecimal a}"
  )

let main :=
  | () -> (
    match big.parse "123456789012345678901234567890123456789" with
      | err _ -> println "bad"
      | ok a -> match big.parse "9876543210987654321" with
        | err _ -> println "bad"
        | ok b -> go a b
  )
```

## 5. ビット演算、整数、ハッシュ、チェックサム

- `u64` の `+`、`*`、`-` は折り返す（`2^64-1` で確認）。`u32` の乗算も折り返す。
- 演算子は `& | ^ ~ << >>`。シフト量は幅未満にする。
- `u128` は使える。`u128 a * u128 b` の上下 64 ビットが取れた。
- `env.std.num.u64`（`u8`、`u16`、`u32` も同形）は `count_ones`、`leading_zeros`、`trailing_zeros`、`width`、`rotate_left`、`rotate_right`、`reverse_bits`、`reverse_bytes`、`bytes_le`、`of_bytes_le` を持つ。
- チェックサムは `env.std.checksum.crc32`（`of bytes`、`add bytes sum`）、`adler32`、`fnv`。CRC32 と Adler-32 は Python の zlib と一致した。
- SHA-256 は full 方言のモジュールに無い。
  `u32` の加算と `rotate_right` で手書きする（未作成）。

```lyren
let env.core.num.(u32, u64, u128)
let env.core.text.(str)
let env.std.(num.u32, num.u64, hash, checksum.crc32)
let env.std.io.(println)

let id : u64 -> u64 := | x -> x

let main :=
  | () -> (
    let m := id 0xffffffffffffffff;
    println "wrap ${m + 2} ${m * m} ${id 1 - 2} ${u32 65536 * u32 65536}";
    println "pop=${u64.count_ones m} clz=${u64.leading_zeros 1} ctz=${u64.trailing_zeros 8}";
    let w := u128 m * u128 m;
    println "hi=${u64 (w >> 64)} lo=${u64 (w & 0xffffffffffffffff)}";
    println "fnv=${hash.text "hello" hash.start} crc=${crc32.of (str.bytes "hello")}"
  )
```

出力は `wrap 1 1 18446744073709551615 0`、`pop=64 clz=63 ctz=3`、`hi=18446744073709551614 lo=1`、`fnv=11831194018420276491 crc=907060870`。

## 6. テキスト

| 目的 | 方法 |
| --- | --- |
| 型 | `str`（借りた UTF-8）、`string`（所有）、`bytes`（`slice u8`）。`string.view s : str`、`str.bytes s : bytes` |
| 長さ | `str.len s` |
| バイト列から文字列 | `str.from_utf8 (vec.view v)`（不正なら `err`） |
| 数値の埋め込み | `"${n}"`。`f64` のホールは `N31 unsupported expression` |
| 連結 | `"${a}${b}"`（毎回コピー）。長い連結は `env.std.text.builder` |
| 検索など | `env.std.text` の `equal`、`starts`、`ends`、`find`、`cut`、`split`、`lines`、`trim`、`replace`、`join`、`repeat` |
| 書式 | `env.std.fmt` の `based`、`grouped`、`zeros`、`right`、`left` |
| UTF-8 | `env.std.text.utf8` の `next`、`fold`、`count`、`cut` |
| パース | `env.std.parse.natural`、`env.std.num.u32.parse (string.view s)` |
| バイト列の比較 | 専用の関数は使っていない。長さを比べて添字の再帰で比較する |

builder は `empty_in r`、`add s b`、`add_char c b`、`add_u64 n b`、`add_i64`、`view b`、`len b`、`clear b` を持つ。

`env.std.text` は Unicode 正規化のモジュールもユニットに引き込む。
宣言数の上限エラーの位置が `std/text/normal.lyr` になった。

```lyren
let env.core.effect.(fail, state)
let env.core.failure.(oom)
let env.core.mem.(alloc, arena, mut)
let env.core.num.(u8, u64)
let env.core.option.(none, some)
let env.core.result.(err, ok)
let env.core.text.(str)
let env.std.(text, text.utf8, text.builder, text.builder.(builder), fmt, num, vec)
let env.std.io.(println)

let r := arena 100000

let add : mut builder -> () / alloc, fail oom, state :=
  | b -> (
    builder.add "x=" b;
    builder.add_u64 42 b;
    builder.add_char 955 b;
  )

let main :=
  | () -> (
    let s := "hello, world";
    println "len=${str.len s} starts=${text.starts "he" s}";
    println "find=${match text.find "o," s with | some i -> i | none -> 99}";
    let v := mut (vec.empty ());
    vec.push (u8 206) v;
    vec.push (u8 187) v;
    println "utf8=${match str.from_utf8 (vec.view v) with | ok t -> t | err _ -> "bad"}";
    println "chars=${utf8.count "aλ€"}";
    let b := mut (builder.empty_in r);
    add b;
    println "${builder.view b} len=${builder.len b}";
    println "${"1234567" |> fmt.grouped ","} ${u64 255 |> fmt.based num.hexadecimal |> fmt.zeros 8}"
  )
```

## 7. 並行性

ネイティブで実際に並列に動く。
書き方は `with scope N` の中で `spawn (future (式))` を使い、`.await` で受ける。
scope の関数は `env.core.task` にある。

| 条件（`generate/turns.md`） | 内容 |
| --- | --- |
| 数 | `scope n` で最大 n-1 個が別ワーカー。全体で 16 スレッドまで |
| effect | `async, diverge, state, alloc, net` まで（ほかは一部例外あり） |
| 結果の型 | 数値、bool、`()`、列挙、`string`、それらの直積（32 ワード以内） |
| メモリ | ワーカーはメモリ全体の**コピー**を持つ。書き込みは親に届かない |
| 条件を満たさないとき | エラーにならず親のスレッドで順に実行される |

| 実測 | `scope 1` | 並列 |
| --- | --- | --- |
| 4 タスクの整数ループ | 1.63 s | 0.41 s（`scope 8`、CPU 395%） |
| 8 MB の `vec u64` を借りる 3 タスク | 0.51 s | 0.21 s（`scope 4`） |
| 結果が `vec u32` の 4 タスク | | 1.59 s、CPU 99%。並列にならない |

ワーカーを使うプログラムは、`--memory` を付けないとメモリが 15 MiB になる。
8 MB の vec を作るだけで `array space is full` になったので、`--memory 256` などを必ず指定する。

```lyren
let env.core.effect.(diverge)
let env.core.num.(u32)
let env.core.task.(future, scope, spawn)

let count : u32 -> u32 -> u32 / diverge :=
  | (n : u32) (s : u32) -> match n with
    | 0 -> s
    | _ -> count (n - 1) (s * 31 + n)

let main :=
  | () -> with scope 8
    let a := spawn (future (count 400000000 1))
    let b := spawn (future (count 400000000 2))
    let c := spawn (future (count 400000000 3))
    let d := spawn (future (count 400000000 4))
    a.await + b.await + c.await + d.await
```

`env.std.channel`（`open`、`send`、`receive`、`ask`、`finish`）はテキストだけを送る。
`tests/next/channel/owner.lyr` と `lines.lyr` はネイティブで動いた。
共有 mutex と共有カウントは文書にあるが未検証である。
`env.std.thread` と `env.std.sync` は S0 のモジュールで import できない。

## 8. その他のコンテナ

provider を取るものは `arena` を渡す。
順序は参照を取る関数で、`words |> by (| (x : ref u32) -> x + 0)` のように作る。
`cmp.words` をそのまま渡すと型エラーになる。

| モジュール | 主な関数 | 確認 |
| --- | --- | --- |
| `deque` | `empty_in`、`push_back`、`push_front`、`pop_front`、`pop_back`、`at`、`size` | 実行 |
| `heap` | `empty_in`、`push ord x h`、`pop ord h`、`first`、`size`、`of_vec`、`update` | 実行（最小が先） |
| `sorted_map`、`sorted_set` | `empty_in`、`insert ord k v m`、`get`、`first`、`last`、`first_from`、`first_after`、`look_between` | 実行 |
| `btree`、`btree_edit` | `sorted_map` の下層 | 直接は未検証 |
| `table` | `hash_map` の下層（`seek`、`add`、`take`） | `hash_map` 経由 |
| `memo` | `empty ()`、`recall ord f use k m` | 実行 |
| `map`、`set`（永続木） | 挿入のたびに新しい値 | 実行（テスト） |
| `list`、`queue`、`tree`、`non_empty` | 不変のリストなど | 実行（テスト） |

```lyren
let env.core.effect.(state)
let env.core.mem.(arena, mut, ref)
let env.core.num.(u32)
let env.core.option.(none, some)
let env.std.(heap, heap.(heap), deque, deque.(deque), sorted_map, sorted_map.(sorted_map), memo, memo.(memo), cmp.(words, by))
let env.std.io.(println)

let r := arena 4294967295
let ord := words |> by (| (x : ref u32) -> x + 0)
let sq : ref u32 -> u32 := | k -> k * k
let get : ref u32 -> u32 := | v -> v + 0

let main :=
  | () -> (
    let h : heap u32 := mut (heap.empty_in r);
    heap.push ord 5 h;
    heap.push ord 2 h;
    println "heap=${match heap.pop ord h with | some v -> v + 0 | none -> 0}";
    let d : deque u32 := mut (deque.empty_in r);
    deque.push_back 1 d;
    deque.push_front 0 d;
    println "deque=${match deque.pop_front d with | some v -> v + 0 | none -> 9}";
    let m : sorted_map u32 u32 := mut (sorted_map.empty_in r);
    sorted_map.insert ord 5 50 m;
    sorted_map.insert ord 1 10 m;
    println "first=${match sorted_map.first m with | some x -> x.key + 0 | none -> 0}";
    let c : memo u32 u32 := mut (memo.empty ());
    println "memo=${memo.recall ord sq get 9 c}"
  )
```

## 9. モジュールごとの状態

(a) は、ビルドして実行し、期待どおり終了した。
多くは `tests/next/` の該当テストを使った。
「実行」は、そのモジュールの全関数を確かめたという意味ではない。

| 分類 | モジュール |
| --- | --- |
| (a) ネイティブで動く | `vec`、`hash_map`、`hash_set`、`hash`、`table`（間接）、`deque`、`heap`、`sorted_map`、`sorted_set`、`map`、`set`、`list`、`queue`、`tree`、`non_empty`、`memo`、`slice`、`option`、`iter`、`iter.pull`、`cmp`、`num.u64` ほか、`num.big`、`num.arithmetic`、`text`、`text.utf8`、`text.builder`、`text.scan`、`fmt`、`parse`、`size`、`stats`、`math.pi`、`io`、`host`、`fs`、`channel`、`process`、`random`、`checksum.crc32` / `adler32`、`time`、`time.clock`、`encoding.json` / `csv` / `hex` / `percent` / `binary` / `base64`、`testing`、`testing.bench`、`reader` / `writer` / `state`（`handlers/prices.lyr`、`full.lyr`） |
| (b) 検査や生成器が拒否する書き方 | 下の表（モジュール全体が拒否される例は見つからなかった） |
| (c) 文書だけ、または存在しない | SHA-256、mmap、full 方言のスレッド API と atomic（S0 のみ）、壁時計 |
| 未検証 | `http`、`html`、`net.*`、`encoding.xml` / `pem` / `mime` / `quote`、`math` のほか、`color`、`pin`、`ptr.*`、`derive`、`function`、`result`、`btree`、`sql`、`regex`、`flags`、`compress`（`members.lyr` は実行） |

| 拒否された書き方 | エラー |
| --- | --- |
| ローカルの vec や `str.bytes` の束縛を範囲で切る | `N31 Not checked yet: unsupported expression` |
| 型の決まっていない vec に `reserve` | `N31 unsupported expression` |
| `"${1.5}"` | `N31 unsupported expression` |
| `vec.pop (mut v)`（値で受けた vec） | `N31 unsupported type` |
| `\| v when 0 < vec.len v -> v[0]`（値で受けた vec） | `N38 Not compiled yet: unsupported expression` |
| `decide_bool (now () > t0)` をホール内に書く | `N31 unsupported expression` |
| `tests/next/fs/glob.lyr`（`main` が `result` を返す） | `N38 unsupported expression`。`fs.glob` 自体は `tree.lyr` で動く |

`lyr build` は対応できる小さいプログラムを Coda で直接コンパイルし（出力に `through Coda`）、残りは S0 の生成器を通す。
`--memory` を付けると常に生成器になる。
両者はヒープの上限と失敗の出方が違う。

## 10. サイズの予算

ユニットは、自分のファイルと import 先を合わせたものである。
ライブラリの宣言は、名前が参照されないものが落とされる。

上限に達する直前の関数の個数を二分探索した。
宣言の上限は 1 行の小さい関数で、トークンの上限は `let` 12 個の関数（約 178 トークン）で測った。

| 測定 | std なし | `vec`、`hash_map`、`hash`、`text`、`io` を使う | 左に `num.big` を追加 |
| --- | --- | --- | --- |
| 宣言の上限（自分の関数の数） | 974（呼び出し用を含め 1,024） | 909（std 側が約 60 宣言） | 未測定 |
| トークンの上限（関数の数） | 368 | 346（約 3,900 トークン） | 257（さらに約 15,800 トークン） |

使った std の関数は少数（`hash_map.insert`、`size`、`vec.push`、`len`、`text.trim`、`println`、big は `of`、`times`、`shown`）なので、使う関数が増えればコストは増える。
ビルド時間はどれも 0.2 秒以下だった。

- 60 KB 前後の 340 関数は、Coda 経路ではビルドできた。
  `--memory 256`（生成器）では `N39 ... 524,288 bytes of generated S0` になった。
- 4 つの import 自体で上限に当たることはなかった。
- コメントは、ファイル合計が 96 KiB を超えるとプログラム側も落とされる（文書）。
- ファイル合計の上限は 600,000 バイト（文書。未検証）。
- `patches/lyren-limits.patch` は生成器の出力を 2,097,152 バイト、検査器の型と手数を増やす。
  パーサのバイト数、トークン数、宣言数は変えていない。
  この文書の数値はパッチなしの値である。

## pluplu の部品 → 使える std

| pluplu の部品 | 判定 | 内容 |
| --- | --- | --- |
| `Vec<T>` | use `env.std.vec` | O(1)。長さは `u32`。`resize_zero` は `truncate` と `fill` で作る |
| `Map64` | use `hash_map u64 v`（arena 必須）か、vec で手書き | 手書きは挿入が約 1.7 倍速い |
| `GenMap` | must hand-write over vec | 世代番号による一括消去は無い。`hash_map.clear` で足りるかは要検討 |
| `IdTable` | must hand-write over vec | プール内のバイト列をキーにするなら `hash_map (u32,u32)` とクロージャも使える |
| `Arena`（bump、`release_to`） | must hand-write over vec | `vec` と `truncate` で実現する。言語の `arena` は枠の上限で、巻き戻しではない |
| `Str`（長さ付きバイト列） | `vec u8` のプールと `(offset, len)` | 比較とハッシュは手書き。小さい固定の文字列は `str` |
| bignum | use `env.std.num.big` | and、or、xor は無い（手書き）。約 1.6 万トークン消費 |
| sha256 | must hand-write over vec | std に無い |
| ファイル読み | use `env.std.fs`（`open` と `read_from`） | 逐次のみ。全体保持は 512 MiB まで。mmap は not possible today |
| threads | `with scope` と `spawn` | 読み取り共有と小さい結果なら並列になる。共有書き込みや大きな結果の受け渡しは not possible today（mutex は未検証） |
| timing | use `env.std.host.now` | 単調時計のみ |
| pluplu 全体を 1 ユニットにすること | not possible today | 宣言 1,024、65,536 トークン、262,143 バイトの上限 |
