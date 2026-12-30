# pluplu 移植インベントリ: base グループ

対象: `.vendor/pluplu/src/` の `base.h` `base.cpp` `vec.h` `bignum.h` `bignum.cpp` `level.h` `level.cpp` `store.h` `wk.h` `probe.h` `sha256.h` `sha256.cpp` `pins.inc`。
行番号は `file:開始-終了`。
「他ファイル呼び出し」はプロジェクト内の別ファイルの関数だけを書く(libc は「内容」列に書くか省く)。
「状態」は読み書きするグローバル / thread_local / 長寿命の共有状態(R=読み, W=書き)。

ビルドは `Makefile` が FTLC で `-std=c++23 -O3`(`-march` 指定なし)。
そのため x86-64 の通常ビルドでは `__AVX2__` が定義されず、`vec.h` は plain C++ 経路になる(FTLC の既定ターゲットは未確認)。
移植対象はこの plain 経路である。

---

## 1. ファイル別の目的と依存

| ファイル | 目的 | 依存するもの | 使う側 |
|---|---|---|---|
| `base.h` | 整数型、終了コード、非局所脱出 `Escape`、`decline`、スタック検査、アロケータ、`Arena` / `Vec` / `Map64` / `GenMap` / `IdTable`、ハッシュ | libc のみ | ほぼ全ファイル |
| `base.cpp` | `base.h` の実体。大きなファイル向けのプールアロケータ、large page と計測の補助 | `base.h`, `store.h`(`MemoryCounts`) | 全ファイル |
| `vec.h` | 8 語単位の収集・展開・ハッシュ・キャッシュキー比較と、32 byte 単位のテキスト解析(SIMD のみ) | `base.h` | `fast.h`, `fast_eval.cpp`, `fast_tc.cpp`, `fast_whnf.cpp`, `reader.cpp` |
| `bignum.h` / `bignum.cpp` | 任意精度の自然数 `BN`(不変、arena 上) | `base.h` | `reader.cpp`, `ref_*.cpp`, `fast_*.cpp`, `closed.cpp`, `prelude.cpp`, `store.h` |
| `level.h` / `level.cpp` | ワーカーごとの名前表 `Names` と universe level の hash-consing、代入、`normalize` / `is_equiv` / `geq`。`KernelError` / `kfail` | `store.h`(`G`), `base.h`, `reader.cpp`(`find_name_str`, `find_name_num`) | `ref.h`, `fast.h` 経由で両カーネル、`check.cpp` 等 |
| `store.h` | 読み込み後に凍結される共有ストア(行、名前、level、宣言、タスク)の型 | `base.h`, `bignum.h` | ほぼ全ファイル |
| `wk.h` | 綴りで参照する既知の名前の一覧 | `store.h` | `reader.cpp`(設定), `ref.h`, `fast.h`, `order.cpp`, `prelude.cpp`, `check.cpp` |
| `probe.h` | 「推測」(引数比較)に使う予算管理 | `base.h` | `fast.h`(`FK::probe`), `fast_tc.cpp`, `fast_eval.cpp` |
| `sha256.h` / `sha256.cpp` | SHA-256。prelude 定義の指紋用 | `base.h` | `prelude.cpp` |
| `pins.inc` | 指紋の固定表(39 行) | なし | `prelude.cpp:602-609` の `struct Pin PINS[]` |

---

## 2. 型・定数

### 2.1 base.h

型別名: `u8 u16 u32 u64 i32 i64`、`u128 = unsigned __int128`(`base.h:14-20`)。

定数とオブジェクトマクロ:

| 名前 | 値 / 意味 | 行 |
|---|---|---|
| `NONE` | `0xFFFFFFFF`(u32 の「なし」) | 27 |
| `EXIT_ACCEPT` / `EXIT_REJECT` / `EXIT_DECLINE` | 0 / 1 / 2 | 30 |
| `NOINLINE`, `FORCE_INLINE` | 属性マクロ(移植不要) | 24-25 |
| `PLU_ASAN`, `PLU_SANITIZED` | サニタイザ検出 | 67-80 |
| `PLU_DEBUG` | ビルドフラグ。`DCHECK` と各種毒入れを有効化 | 100 |

型:

- `struct Escape { jmp_buf at; const char* volatile why; }`(37-40)。`attempt` のスタック上に置かれる。脱出時にデストラクタは走らない。残した状態は整合していなければならず、漏れるメモリが少しあるのは許される(32-36 のコメント)。
- `struct Arena`(137-164): bump アロケータ。
  - `Blk { Blk* next; size_t size; }`: `size` はヘッダ込みのブロック長。
  - `u8* cur, *lim`: 現ブロックの空き範囲。
  - `Blk* blks`: 使用中(新しい順)。`Blk* spare`: 再利用待ち。
  - `size_t blk_size`(既定 1 MiB)、`size_t total`: 使用中ブロックの `size` の和。
  - `Mark { Blk* blk; u8* cur; }`: 巻き戻し点。
  - 確保は 8 byte に切り上げる。返したポインタは `reset` / `release_to` まで動かない。
  - 所有: ブロックは `xmalloc`、解放は `free_all` のみ。デストラクタは無い。
- `template<T> struct Vec { T* d; u32 n; u32 cap; }`(168-212): trivially copyable 専用の伸長配列。デストラクタで `xfree`。コピー不可。容量上限 `0xFFFFFFF0`(超えると `decline`)。
- `struct Map64`(231-266): `Slot { u64 k; u32 v; u32 pad; }`、`t`, `mask`, `count`。キー 0 は空き。線形探索。負荷率 3/4 以下。**どのファイルからも使われていない**(grep で `base.*` 以外に出現しない)。
- `struct Str { u32 len; u8 s[4]; }`(269-272): 長さ接頭の byte 列。実体は `len` byte の可変長(`s[4]` は名目)。確保は `reader.cpp` の `keep_str`(arena)。
- `struct GenMap`(279-321): `Slot { u64 k; u32 gen; u32 v; }`、`t, mask, count, gen(初期 1)`。`slot.gen == gen` のときだけ有効。O(1) で全消去。負荷率 1/2 未満。
- `struct IdTable`(325-371): `Slot { u32 gen; u32 v; }`。ハッシュと等値判定を呼び出し側が渡す hash-consing 表。使う前に `clear()`(表が無ければ `init(1024)`)が必要。使うのは `ref.h` の `cons`, `cons_cls`, `lcons`, `litcons`。

### 2.2 base.cpp(無名名前空間)

`struct Pool`(60-109): 256 KiB 以上 16 MiB 以下のブロックを 16 GiB の予約領域から切り出すアロケータ。

- 定数: `LEAST = 1<<18`, `MOST = 1<<24`, `UNIT = LEAST/4`(64 KiB), `ROOM = 1<<34`, `SIZES = 25`。
- サイズクラス: `bytes_of(size) = UNIT * (4 + size%4) << size/4`(2 の冪の間を 4 段階)。
- フィールド: `char* room`(大きいファイルでだけ非 null)、`std::mutex mutex`、`size_t used`、`Block* kept[25]`(解放ブロックの free list。次ポインタは解放ブロック自身の先頭に書く)、`u8 size_of[ROOM/UNIT]`(2^18 byte、ブロック先頭ごとのサイズクラス)。
- 実体: `g_pool`(110)、`g_large_file`(111)。

`LARGE_ENOUGH = 4 MiB`(216)。`give_back_pages` 内の局所型 `struct Job { std::atomic<uintptr_t> next; uintptr_t end; }`(311)。

### 2.3 store.h

`enum Tag : u32`(16-30): `T_BVAR=0`(a=index、飽和), `T_SORT`(a=level id), `T_CONST`(a=name id, (b,c)=level list `[n, l1..ln]` へのポインタ), `T_APP`(a=関数, b=引数。エクスポート行の c は reader が使う), `T_LAM` / `T_PI`(a=型, b=本体, c=binder name | binder info<<30), `T_LET`(a=型, b=値, c=本体; `F_X`=nondep), `T_PROJ`(a=構造体名, b=field index 飽和, c=対象), `T_NAT`(`F_X` 無: (a,b)=u64 値; `F_X` 有: (a,b)=`const BN*`), `T_STR` / `T_BYTES`((a,b)=`const Str*`), `T_MDATA`(a=式), `T_FVAR`(ローカルストアのみ、a=fvar id)。

語 `w` のビット配置:

```
bit 0..3   tag
bit 4      F_READY   (flags と上位フィールドが有効)
bit 5      F_LPARAM  (universe parameter を含む)
bit 6      F_FVAR    (ローカルストアのみ)
bit 7      F_X       (tag 固有)
bit 8      F_COPY    (エクスポート行のみ: Row::rep が最初のコピー)
ローカルストア:   bit 8..31  loose bvar range (LBR_SHIFT=8, LBR_SAT=0xFFFFFF)
エクスポート行:   bit 9..30  変数 0..21 を読むか (SUP_SHIFT=9, SUP_BITS=22)
                  bit 31     (w>>9 の bit 22 = SUP_OVF) Row::hi が非 0
Row::hi:          bit 0..30  変数 22..52 を読むか
                  bit 31     HI_MORE: それより先を読む(かもしれない)
```

`SUP_KNOWN = SUP_BITS + 31 = 53`。落ちているビットは「読まない」が確定。ビットが 1 つも無ければ閉項。

- `struct Node { u32 w, a, b, c; }`(51-53): 参照カーネルの項。
- `struct Row { u32 w, a, b, c, hi, rep; }`(60-66): 24 byte 固定(`static_assert`)。「コピー」= loose 変数の番号と binder 名を除いて同じ項。`F_COPY` なら `rep` が最初のコピー、そうでなければ `rep` は reader の自由領域。
- `NO_LEVELS[1] = {0}`(74): 空の level list。
- 名前種別 `NK_STR=0, NK_NUM=1, NK_BIGNUM=2, NK_PRIVATE=3`(85)。`NK_PRIVATE` はワーカー局所の名前だけ。
- `struct NameEnt { u32 pre; u32 len_kind; union { const u8* str; u64 num; }; }`(86-93): `len_kind` は上位 2 bit が kind、下位 30 bit が byte 長(文字列、または巨大数値の桁数)。`pre=0` は anonymous。
- level 種別 `L_ZERO=0, L_SUCC, L_MAX, L_IMAX, L_PARAM`(97)。`struct LevelEnt { u32 kind, a, b; }`(98-102): a は子、または param の name id。
- `enum DKind : u8`(107): `DK_AXIOM=0, DK_DEF, DK_THM, DK_OPAQUE, DK_QUOT, DK_INDUCT, DK_CTOR, DK_REC`。
- safety `SAFE=0, UNSAFE=1, PARTIAL=2`(108)。hint `HINT_OPAQUE=0, HINT_ABBREV=1, HINT_REGULAR=2`(109)。
- 帰納型 flags `IF_REC=1, IF_REFLEXIVE=2, IF_IMPREDICATIVE=4, IF_K=8, IF_PROJECTIONS=16, IF_ETA=32, IF_LARGE_ELIM=64`、再帰子 `RF_K=1`(110-116)。
- `QK_TYPE=0, QK_CTOR, QK_LIFT, QK_IND`(117)。
- `struct Decl`(119-137): `name, type, value(def/thm/opaque 以外は NONE), nlp, const u32* lps, u8 kind/safety/hint/flags, u32 height(HINT_REGULAR), u32 task(ファイル順のレコード), u32 n1..n4, const u32* ext`。
  - `n1..n4`: induct = numParams, numIndices, numNested, - / ctor = induct name, cidx, numParams, numFields / rec = numParams, numIndices, numMotives, numMinors / quot = kind。
  - `ext`: induct = `[nall, all.., nctors, ctors..]`、rec = `[nall, all.., nrules, (ctor, nfields, rhs)..]`、def/thm/opaque = `[nall, all..]`。
  - `UNSAFE` / `PARTIAL` の宣言は検査も参照もされない。
- `enum TaskKind : u8 { TK_DECL=0, TK_INDUCT=1 }`。`struct Task { u32 first, ntypes, nctors, nrecs, rows_end; u8 kind, careful, large, begun, early; }`(152-164)。`TK_INDUCT` は型、ctor、rec の順に並ぶ。`careful` は `order.cpp`、`large` / `early` は `check.cpp` が書く。
- `CREF_BYTES=0xFFFFFFFC, CREF_NAT=0xFFFFFFFD, CREF_STR=0xFFFFFFFE`(167-169)。
- `ROWS_MAX = 0x7FFFFFFF/3 - 1`(182)。
- **行 id は「8 byte 単位の位置」= 行番号 × 3**(174-178)。`Rows`, `Decl`, カーネルは位置を使い、ファイル順のもの(`Task::rows_end`, `Store::nnodes`, `lets`, `crefs`)は番号を使う。
- `struct Rows { Row* p; }`(186-194)。
- `LV_PARAM=1, LV_READY=2`(197)。
- `struct Store`(199-232): `Rows nodes; u32 nnodes, node_cap; NameEnt* names; u32 nnames(anonymous を含む), name_cap; LevelEnt* levels; u32 nlevels(level 0 を含む), level_cap; u8* level_flags; Decl* decls; u32 ndecls; Task* tasks; u32 ntasks; bool bare_blocks; std::atomic<bool> has_quot; u32 decl_cap; u32* decl_of_name; int format(31 = export 3.1 / Lean 4.37, 32 = 3.2 / 4.38); bool dup_names; u64* name_index(上位 32 bit がハッシュ上半分、下位が id+1); u32 name_index_mask; u64* lets((expr id<<32)|binder name、整列済); u32 nlets; u64* crefs((expr id<<32)|name または CREF_*、整列済); u64 ncrefs; u64 file_size, nlines`。
  - 所有: 配列は `reader.cpp` が `reserve_pages` または Spare 領域から確保し、プロセス終了まで解放しない。`implicit.cpp` が `decls` を作り直すことがある。
  - 不変: ワーカー開始後は一切変化しない(ファイル冒頭コメント)。読み込みと並行する検査(`Meanwhile`)中は容量値が「上限」を表す。
- `struct Meanwhile { void (*run)(u32 n, void (*f)(void*, u32), void* arg); bool (*step)(u32 thread, u32 records, u64 chunks_left); }`(242-248): 関数ポインタ 2 個。
- `LARGE_FILE = 32 MiB`(251)、`HUGE_FILE = 1e9`(252)。
- `struct MemoryCounts { u64 given, refused, searches, reclaims; double user, system; }`(254-259)。
- `struct Times`(263-276): 読み込みの計測値(表示専用。ただし `rows`, `rows_large` は `main.cpp:171` が `give_back_pages` の判断に使う)。

このヘッダで宣言だけされ、定義が別ファイルにある関数(本インベントリの件数に含めない): `find_wellknown_names` `read_export` `store_digest` `find_name_str` `find_name_num` `find_name_path` `name_eq_content` `export_let_name` `name_to_string` `valid_utf8` `is_row`(以上 `reader.cpp`)、`memory_counts` `memory_free`(`base.cpp`、表では base.cpp 側に記載)。

### 2.4 vec.h

- `struct Order { u8 v[256][8]; }`: mask ごとの並べ替え表。定数 `COLLECT`, `SPREAD`。
- `struct Shift { u32 from[9][8], stay[9][8]; }`: 定数 `SHIFT`(AVX2 のみ使用)。
- `AT_ONCE = 4`(193): レコードは常に 4 語(8 byte 語)読める。レコード外は 0。
- `struct Kept { u32 w[16]; }`(241): 保留中のキー。整列なし。
- `Half` / `Key`: plain では `Half { u64 q[4]; }`, `Key { Half lo, hi; }`(384-389)。AVX2 は `__m256i`、NEON は `uint8x16x2_t`。
- キャッシュエントリ: 64 byte 整列の 16 語。語 0..11 = 値(残りは 0)、語 12,13 = `x, y`、語 14,15 = エントリ自身のデータ。キー比較は語 0..13。
- `STEP`: `which` の 1 byte あたりのビット間隔。AVX2/plain = 1、NEON = 4。
- 機能マクロ: `VEC_AVX2`(13), `VEC_NEON`(17), `VEC_TEXT`(451/605), `VEC_LAYOUT`(452)。plain では `VEC_TEXT` / `VEC_LAYOUT` は未定義なので、テキスト節は全部コンパイルされない。
- SIMD 専用型: `ByteOrder`(75)と `COLLECT_BYTES`/`SPREAD_BYTES`、`ByteShift`(314)と `BYTE_SHIFT`、`Text`、`Layout { u8 low[32], room[32], pick[32]; u32 more[8]; }`、`Layouts { Layout v[545]; }`(`APP`, `BINDER`)、`Single { Layout v[33]; }`(`SINGLE`)、`BinderInfo { u8 text[32]; u64 rest, mask; u32 need; u8 len, info; }`、`BinderInfos { alignas(64) BinderInfo v[16]; }`(`BINDER_INFO`)。

### 2.5 bignum.h / bignum.cpp

- `struct BN { u32 n; u32 nz; u64 d[1]; }`: 不変の自然数。limb は下位から、先頭ゼロ limb なし、0 は `n==0`。
  - `nz != 0` なら `d[n .. n+nz)` に非ゼロ limb の位置が昇順で並ぶ(疎な mask 用の任意の索引)。値の意味は `d[0..n)` だけで決まる。
  - 確保サイズは `8 + max(words,1)*8` byte(`bn_new`)。所有者は渡した `Arena`。
  - **返り値が入力そのもの(別 arena かもしれない)ことがある**: `bn_add` `bn_sub` `bn_divmod` `bn_gcd` `bn_pow` `bn_shl` `bn_shr` `bn_index`。
- `KARATSUBA = 28`(121)、`TEN19 = 10^19`(406)、`struct PowTen { u64* d; size_t n; }`(437-440)。
- decline する上限: limb 数 > `0x7FFFFFFF`(`bn_new`, `bn_shl`)、または確保失敗。

### 2.6 level.h / level.cpp

- `struct KernelError { const char* msg; }`: C++ 例外。宣言を reject する。
- `struct Names { Vec<NameEnt> loc; Vec<u32> tab; u32 mask; Arena* arena; }`: id < `G.nnames` はエクスポートの名前、それ以上はローカル(`id - G.nnames` が `loc` の添字)。`tab` は「ローカル添字+1」の open addressing(0 = 空き、負荷率 1/2 以下)。`NK_PRIVATE` は表に入れない。`arena` は所有者(`fast_eval.cpp:1107`, `ref_term.cpp:8`)が設定する。名前数の上限 `0x3FFFFFFE`。
- `typedef u32 Lv`。`struct LEnt { u32 kind, a, b, info; }`: `info` bit0 = parameter を含む、bit 8..31 = depth。
- `struct Levels`: `Vec<LEnt> v; Vec<u32> tab(id+1); u32 mask; Names* names; u32* imp(export level id → local id+1、`reserve_pages` で確保し解放しない); Vec<u32> imp_touched; Vec<u32> norm(id → normalize(id)+1、0 = 未計算); Answer answers[256]; Vec<u32> sub_gen, sub_val; u32 gen; const u32* sub_names; const Lv* sub_vals; u32 sub_n; Lv zero, one`。
  - `Answer { Lv a; u32 b; }`: `b = (bn<<1)|equal`。直接写像キャッシュ。
  - 不変: 同じ id ⇔ 構造が同じ level。`reset` 後は `zero` = id 0、`one` = id 1。
- `MAX_DEPTH = 16777215`(181)。level 数の上限 `0x3FFFFFF0`。
- `struct CVar { u32 var; u64 off; }`、`CNode { u64 cst; std::vector<CVar> vars; }`、`CEntry { std::vector<u32> path; CNode node; }`、`Canon { const Levels& L; const Names& N; std::vector<CEntry> m(path の辞書順); std::vector<Lv> lefts; }`(508-787)。一時オブジェクトで、`is_equiv` / `geq` の中だけに存在する。

### 2.7 wk.h

`WK_NAMES(X)` が (識別子, 綴り) の一覧。展開で `enum { WKI_* ..., WKI_COUNT }` と `struct WellKnown { u32 ...; }` を作る。綴り中の `α` `β` は UTF-8。順序が id の割り当て順になる(`reader.cpp:2824-2866`、ファイルに無い名前は末尾の予約枠を使う)。

### 2.8 probe.h

`struct ProbeBudget`(16-43): `MOST = 1<<24`, `ADVANCE = 8192`、可変の調整値 `START = 8192, SHORT = 128, EARN16 = 32`(`fast_eval.cpp:1149-1152` が環境変数 `PLU_PB` で上書き)、状態 `limit, lost, inside, steps0`。`FK` ごとに 1 個。

### 2.9 sha256 / pins.inc

- `struct Sha256 { u32 h[8]; u8 buf[64]; u64 total; u32 fill; }`。不変: `fill < 64`(満杯のブロックは残さない)。
- `K256[64]`(`sha256.cpp:4-12`)。
- `pins.inc`: `{name, sha256 hex 64 文字, Lean release}` が 39 行(4.34.0-rc2 が 12、4.35.0 が 9、4.37.0 が 5、4.38.0-rc1 が 13)。そのまま転記する。

---

## 3. 関数一覧(移植チェックリスト)

同じ名前が `#if` の分岐ごとに定義されている場合は、定義ごとに 1 行にした(タグ `[AVX2]` `[NEON]` `[plain]`)。
`[AVX2]` `[NEON]` `[SIMD]` の行は移植対象外。
削除された(`= delete`)コンストラクタと、定義の無い宣言は含めない。

### base.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `LIKELY` | base.h:22 | macro `(x)` | 分岐予測ヒント。値は `!!x` | - | - |
| `UNLIKELY` | base.h:23 | macro `(x)` | 同上(偽側) | - | - |
| `attempt` | base.h:44-55 | `template<class F> const char* attempt(Escape*& way, F&& f) noexcept` | `way` を新しい脱出先にして `f` を実行。正常終了なら null、`leave` されたら理由。どちらでも `way` を復元 | - | R/W `way`(`g_escape` か `FK::run_out`) |
| `stack_below` | base.h:81-88 | `bool stack_below(const char* limit)` | 局所変数(ASan ではフレーム)の番地が `limit` 未満か | - | - |
| `CHECK_STACK` | base.h:92-93 | macro `()` | `stack_below(g_stack_limit)` なら `stack_exhausted` | base.cpp `stack_exhausted` | R `g_stack_limit` |
| `CHECK` | base.h:99 | macro `(c)` | 偽なら `bug`(abort) | base.cpp `bug` | - |
| `DCHECK` | base.h:100-104 | macro `(c)` | `PLU_DEBUG` でのみ `CHECK`、通常は空 | - | - |
| `Arena::Arena` | base.h:146 | `explicit Arena(size_t block = 1<<20)` | ブロック長を設定 | - | - |
| `Arena::alloc` | base.h:150-156 | `void* alloc(size_t n)` | 8 byte 切り上げの bump 確保 | base.cpp `alloc_slow` | arena |
| `Arena::make` | base.h:157 | `template<class T> T* make(size_t count=1)` | `sizeof(T)*count` を確保 | - | arena |
| `Arena::mark` | base.h:162 | `Mark mark() const` | 現在位置を返す | - | arena |
| `Vec::Vec` | base.h:172 | `Vec()` | 空配列 | - | - |
| `Vec::~Vec` | base.h:175 | `~Vec()` | `xfree(d)` | base.cpp `xfree` | - |
| `Vec::push` | base.h:177-180 | `void push(T v)` | 末尾追加。引数は値渡し(自分の要素を渡してよい) | - | vec |
| `Vec::operator[]` | base.h:181 | `T& operator[](size_t)` | 要素参照(境界検査なし) | - | - |
| `Vec::operator[] const` | base.h:182 | `const T& operator[](size_t) const` | 同上(const) | - | - |
| `Vec::back` | base.h:183 | `T& back()` | 末尾要素 | - | - |
| `Vec::pop` | base.h:184 | `T pop()` | 末尾を取り除いて返す | - | vec |
| `Vec::clear` | base.h:185 | `void clear()` | `n=0`(容量は保持) | - | vec |
| `Vec::size` | base.h:186 | `u32 size() const` | 長さ | - | - |
| `Vec::empty` | base.h:187 | `bool empty() const` | 長さ 0 か | - | - |
| `Vec::reserve` | base.h:188 | `void reserve(size_t)` | 容量確保 | - | vec |
| `Vec::resize` | base.h:189 | `void resize(size_t)` | 長さ変更。新要素は未初期化 | - | vec |
| `Vec::resize_zero` | base.h:190-194 | `void resize_zero(size_t)` | 長さ変更。増分を 0 埋め | - | vec |
| `Vec::begin` | base.h:195 | `T* begin()` | 先頭ポインタ | - | - |
| `Vec::end` | base.h:196 | `T* end()` | 終端ポインタ | - | - |
| `Vec::begin const` | base.h:197 | `const T* begin() const` | 同上 | - | - |
| `Vec::end const` | base.h:198 | `const T* end() const` | 同上 | - | - |
| `Vec::grow` | base.h:199-205 | `void grow(size_t want)` | 容量を max(2倍か8, want) に。`0xFFFFFFF0` 超は decline | base.cpp `decline` `xrealloc` | vec |
| `Vec::append` | base.h:206-210 | `void append(const T* src, size_t count)` | 末尾に一括コピー。`src` は自分の内部を指してはならない | base.cpp(`grow` 経由) | vec |
| `Vec::release` | base.h:211 | `void release()` | 解放して空に | base.cpp `xfree` | vec |
| `mix64` | base.h:216-223 | `u64 mix64(u64 x)` | xorshift-multiply の攪拌(wrapping) | - | - |
| `hash2` | base.h:224 | `u64 hash2(u64,u64)` | 2 値のハッシュ | - | - |
| `hash3` | base.h:225 | `u64 hash3(u64,u64,u64)` | 3 値のハッシュ | - | - |
| `load64` | base.h:226 | `u64 load64(const void*)` | 非整列の 8 byte 読み(little endian) | - | - |
| `load32` | base.h:227 | `u32 load32(const void*)` | 非整列の 4 byte 読み | - | - |
| `Map64::Map64` | base.h:236 | `Map64()` | 空 | - | - |
| `Map64::~Map64` | base.h:239 | `~Map64()` | `xfree(t)` | base.cpp `xfree` | - |
| `Map64::slot` | base.h:245-254 | `u32* slot(u64 k, bool* found)` | 探索か挿入し値スロットを返す | base.cpp `Map64::grow` | map |
| `Map64::get` | base.h:255-264 | `u32 get(u64 k, u32 dflt=NONE) const` | 参照 | - | map |
| `Map64::put` | base.h:265 | `void put(u64,u32)` | 上書き挿入 | - | map |
| `GenMap::GenMap` | base.h:285 | `GenMap()` | 空(gen=1) | - | - |
| `GenMap::~GenMap` | base.h:288 | `~GenMap()` | `xfree(t)` | base.cpp `xfree` | - |
| `GenMap::find` | base.h:291-300 | `u32* find(u64 k)` | 現世代の値スロットか null | - | map |
| `GenMap::slot` | base.h:303-318 | `u32* slot(u64 k, bool* found)` | 探索か挿入。新規の値は呼び出し側が設定 | base.cpp `GenMap::grow` | map |
| `GenMap::put` | base.h:319 | `void put(u64,u32)` | 上書き挿入 | - | map |
| `GenMap::has` | base.h:320 | `bool has(u64)` | 存在判定 | - | map |
| `IdTable::IdTable` | base.h:331 | `IdTable()` | 空(gen=1) | - | - |
| `IdTable::~IdTable` | base.h:334 | `~IdTable()` | `xfree(t)` | base.cpp `xfree` | - |
| `IdTable::find` | base.h:339-347 | `template<class Eq> u32 find(u64 h, Eq&& eq, u32* where) const` | `eq(id)` が真の id か NONE(挿入位置を `*where`) | 呼び出し側の `eq` | table |
| `IdTable::add` | base.h:350-370 | `template<class Rehash> void add(u32 where, u32 id, Rehash&& rehash)` | 挿入。`count*2 > mask` で 2 倍に再配置(gen=1 に戻す) | 呼び出し側の `rehash`、base.cpp `xmalloc` `xfree` | table |

### base.cpp

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `leave` | base.cpp:15-19 | `void leave(Escape* way, const char* why) noexcept` | `way` が null なら `decline`、else `why` を記録して `_longjmp` | - | W `way->why` |
| `decline` | base.cpp:21-35 | `void decline(const char* fmt, ...) noexcept` | `g_escape` があれば整形して `g_decline_msg`(159 文字まで)に書き `leave(g_escape,"declined")`。無ければ stderr に出して `_exit(2)` | - | R `g_escape`, W `g_decline_msg` |
| `bug` | base.cpp:37-41 | `void bug(const char* file,int line,const char* what)` | 内部エラー表示後 `abort` | - | - |
| `stack_exhausted` | base.cpp:45 | `void stack_exhausted()` | `decline("recursion too deep")` | - | - |
| `set_stack_limit` | base.cpp:47-52 | `void set_stack_limit(size_t stack_size)` | 現フレームから `stack_size-256KiB` 下を限界に。512KiB 以下なら null(無効) | - | W `g_stack_limit` |
| `Pool::bytes_of` | base.cpp:70 | `static size_t bytes_of(u32 size)` | サイズクラスの byte 数 | - | - |
| `Pool::is_for` | base.cpp:71 | `bool is_for(size_t n) const` | プール対象か | - | R `g_pool.room` |
| `Pool::has` | base.cpp:72 | `bool has(const void* p) const` | プール内のポインタか | - | R `g_pool.room` |
| `Pool::spoil` | base.cpp:74-81 | `static void spoil(void* p,u32 size)` | debug のみ 0xEB で塗る | - | - |
| `Pool::take` | base.cpp:83-98 | `void* take(size_t n)` | free list か末尾から確保。尽きたら null | - | R/W `g_pool`(mutex) |
| `Pool::give` | base.cpp:99-108 | `void give(void* p)` | free list に戻す | - | R/W `g_pool`(mutex) |
| `expect_large_file` | base.cpp:114-119 | `void expect_large_file()` | 大ファイルモードを立て、プール領域を予約(ASan 以外) | - | W `g_large_file`, `g_pool.room` |
| `xmalloc` | base.cpp:121-126 | `void* xmalloc(size_t n)` | プールか `malloc`。失敗は decline | - | `g_pool` |
| `xfree` | base.cpp:128-131 | `void xfree(void* p)` | プールか `free` | - | `g_pool` |
| `xrealloc` | base.cpp:133-143 | `void* xrealloc(void* p,size_t had,size_t n)` | 再確保。`had` は保存すべき byte 数 | - | `g_pool` |
| `large_pages_ready` | base.cpp:146-174 | `long large_pages_ready()` | `/proc/buddyinfo` から空き large page 数。不明は -1 | - | - |
| `number_after` | base.cpp:177-186 | `static u64 number_after(const char* text,const char* key)` | 行頭 `key` の後の数値(無ければ 0) | - | - |
| `small_file` | base.cpp:187-195 | `static bool small_file(const char* path,char* text,size_t room)` | 小ファイルを読み NUL 終端 | - | - |
| `memory_counts` | base.cpp:196-209 | `MemoryCounts memory_counts()` | rusage と `/proc/vmstat` の計数 | - | W 関数内 static `text[1<<15]` |
| `memory_free` | base.cpp:210-213 | `u64 memory_free()` | `/proc/meminfo` の MemFree(byte) | - | - |
| `want_large_pages` | base.cpp:217-225 | `void want_large_pages(void* p,size_t bytes)` | 4MiB 以上に `MADV_HUGEPAGE` | - | R 関数内 static `off`(env `PLU_SMALL_PAGES`) |
| `large_pages_to_spare` | base.cpp:227-233 | `size_t large_pages_to_spare(size_t others)` | 余る large page の byte 数。不明は最大値、env 指定時 0 | - | env |
| `page_size` | base.cpp:235-238 | `static size_t page_size()` | `sysconf` のページ長 | - | 関数内 static `n` |
| `whole_pages` | base.cpp:239 | `static size_t whole_pages(size_t)` | ページ単位に切り上げ | - | - |
| `reserve_pages` | base.cpp:243-261 | `void* reserve_pages(size_t bytes, bool large=true)` | **0 埋め**の領域を `mmap`(末尾に余分 1 ページ)。失敗は decline。debug は番兵ページ | - | R `g_large_file` |
| `release_pages` | base.cpp:263-265 | `void release_pages(void* p,size_t bytes)` | `munmap` | - | - |
| `renew_pages` | base.cpp:267-284 | `void renew_pages(void* p,size_t bytes)` | **範囲を全て 0 に戻し**物理メモリを返す | - | - |
| `populate_pages` | base.cpp:292-305 | `void populate_pages(void* p,size_t bytes)` | ページを先に実体化(内容は不変) | - | - |
| `give_back_pages` | base.cpp:309-337 | `void give_back_pages(void* p,size_t bytes,int threads)` | 終了前に複数スレッドで `MADV_DONTNEED` | - | - |
| `work`(lambda) | base.cpp:315-326 | `[](void* arg) -> void*` | `give_back_pages` の 1 スレッド分(CAS で 32MiB ずつ) | - | R/W `Job::next` |
| `now_seconds` | base.cpp:339-343 | `double now_seconds()` | 単調時計(秒) | - | - |
| `lone_read` | base.cpp:345-352 | `double lone_read(const void* from,u64 lines)` | 依存ランダム読み 1000 回の遅延(ns) | - | - |
| `clock_rate` | base.cpp:353-360 | `double clock_rate()` | クロック周波数の概算(GHz) | - | - |
| `Arena::alloc_slow` | base.cpp:362-385 | `void* Arena::alloc_slow(size_t n)` | spare から first-fit か新ブロックを取り確保 | - | arena |
| `Arena::reset` | base.cpp:387-396 | `void Arena::reset()` | 全ブロックを spare へ | - | arena |
| `Arena::free_all` | base.cpp:398-405 | `void Arena::free_all()` | 全ブロック解放 | - | arena |
| `Arena::release_to` | base.cpp:407-421 | `void Arena::release_to(Mark m)` | mark まで巻き戻す | - | arena |
| `mul_fold` | base.cpp:425-428 | `static u64 mul_fold(u64,u64)` | 128 bit 積の上下を xor | - | - |
| `hash_bytes` | base.cpp:429-454 | `u64 hash_bytes(const u8* p,size_t n,u64 seed)` | byte 列ハッシュ(64 byte は 4 レーン) | - | - |
| `Map64::init` | base.cpp:456-463 | `void Map64::init(u32 cap_pow2)` | 表を作り直す(最小 16) | - | map |
| `Map64::clear` | base.cpp:465-468 | `void Map64::clear()` | 全消去 | - | map |
| `Map64::grow` | base.cpp:470-486 | `void Map64::grow()` | 2 倍化(初回 64、`0x40000000` 以上は decline) | - | map |
| `GenMap::clear` | base.cpp:488-495 | `void GenMap::clear()` | 世代を進める(一周したら memset) | - | map |
| `GenMap::grow` | base.cpp:497-515 | `void GenMap::grow()` | 2 倍化(初回 256)。現世代だけ移す | - | map |
| `IdTable::init` | base.cpp:517-524 | `void IdTable::init(u32 cap_pow2)` | 表を作り直す | - | table |
| `IdTable::clear` | base.cpp:526-533 | `void IdTable::clear()` | 世代を進める。表が無ければ `init(1024)` | - | table |

### vec.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `make_collect` | vec.h:28-37 | `constexpr Order make_collect()` | 収集順の表を生成(plain では未使用) | - | - |
| `make_spread` | vec.h:38-48 | `constexpr Order make_spread()` | 展開順の表を生成(plain では未使用) | - | - |
| `make_shift` | vec.h:55-63 | `constexpr Shift make_shift()` | シフト表を生成(plain では未使用) | - | - |
| `count` | vec.h:66 | `u32 count(u64 m)` | popcount | - | - |
| `mum` | vec.h:68-71 | `u64 mum(u64,u64)` | 128 bit 積の上下 xor | - | - |
| `to_bytes` [NEON] | vec.h:76-84 | `constexpr ByteOrder to_bytes(const Order&)` | byte 単位の表に変換 | - | - |
| `collect8` | vec.h:90-105 | `void collect8(const u32* src,u32 m,u32* dst)` | `src[0..8)` の m 選択語を詰め、残り 0(分岐あり。101-103 が plain) | - | - |
| `collect` | vec.h:109-129 | `u32 collect(u64 m,const u32* src,u32* dst)` | m の語を詰めて個数を返し、8 の倍数まで 0 埋め | - | - |
| `collect`(most 付き) | vec.h:132-161 | `u32 collect(u64 m,const u32* src,u32* dst,u32* most)` | 同上 + 最大値を `*most`(m != 0 が前提) | - | - |
| `spread` | vec.h:166-187 | `u32 spread(u64 m,const u32* src,u32* dst)` | `collect` の逆。使った語数を返す | - | - |
| `VEC_CRC` [SIMD] | vec.h:196-200 | macro `(h,x)` | CRC32C(204 で undef) | - | - |
| `hash_words` | vec.h:194-212 | `u32 hash_words(u32 w,const u64* q,u32 k)` | レコードのハッシュ。4 語は常に読む(plain は 207-210) | - | - |
| `same_words` | vec.h:214-223 | `bool same_words(const void* r,const u64* q,u32 k)` | k ≤ 4 語が等しいか(plain は 219-221) | - | - |
| `copy_words` | vec.h:224-230 | `void copy_words(void* to,const u64* q)` | 4 語(32 byte)コピー | - | - |
| `near` | vec.h:244 | `bool near(u64 m)` | 立っているビットが幅 12 以内か(m != 0 が前提) | - | - |
| `pick` [AVX2] | vec.h:251-255 | `__m256i pick(const u32*,u32)` | 8 語の収集 | - | - |
| `own` [AVX2] | vec.h:256 | `__m128i own(u32,u32)` | (x,y) をレジスタに | - | - |
| `near_key` [AVX2] | vec.h:257-270 | `Key near_key(u64,const u32*,u32,u32)` | 近距離キー | - | - |
| `far_key` [AVX2] | vec.h:271-279 | `Key far_key(u64,const u32*,u32,u32)` | 一般キー | - | - |
| `place` [AVX2] | vec.h:284-291 | `u64 place(const Key&)` | キャッシュ位置 | - | - |
| `is_key` [AVX2] | vec.h:292-296 | `bool is_key(const u32*,const Key&)` | キー一致 | - | - |
| `put_key` [AVX2] | vec.h:297-300 | `void put_key(u32*,const Key&)` | キー書き込み | - | - |
| `keep` [AVX2] | vec.h:301-304 | `void keep(const Key&,Kept&)` | 退避 | - | - |
| `kept` [AVX2] | vec.h:305-307 | `Key kept(const Kept&)` | 復元 | - | - |
| `make_byte_shift` [NEON] | vec.h:315-322 | `constexpr ByteShift make_byte_shift()` | 表生成 | - | - |
| `pick` [NEON] | vec.h:324-328 | `uint8x16x2_t pick(const u32*,u32)` | 8 語の収集 | - | - |
| `last` [NEON] | vec.h:329-331 | `uint8x16_t last(u32,u32)` | (x,y,0,0) | - | - |
| `near_key` [NEON] | vec.h:332-349 | 同名 | 近距離キー | - | - |
| `far_key` [NEON] | vec.h:350-359 | 同名 | 一般キー | - | - |
| `place` [NEON] | vec.h:360-367 | 同名 | AES でハッシュ | - | - |
| `is_key` [NEON] | vec.h:368-376 | 同名 | キー一致 | - | - |
| `put_key` [NEON] | vec.h:377-380 | 同名 | キー書き込み | - | - |
| `keep` [NEON] | vec.h:381 | 同名 | 退避 | - | - |
| `kept` [NEON] | vec.h:382 | 同名 | 復元 | - | - |
| `far_key` [plain] | vec.h:390-398 | `Key far_key(u64 m,const u32* src,u32 x,u32 y)` | `b[16]` に収集、`b[12]=x, b[13]=y`、64 byte を Key に | - | - |
| `near_key` [plain] | vec.h:399 | `Key near_key(u64,const u32*,u32,u32)` | `far_key` と同じ | - | - |
| `place` [plain] | vec.h:400-405 | `u64 place(const Key&)` | `mum` 3 回で位置 | - | - |
| `is_key` [plain] | vec.h:406-411 | `bool is_key(const u32* e,const Key&)` | 語 0..13 が一致か | - | - |
| `put_key` [plain] | vec.h:412 | `void put_key(u32* e,const Key&)` | 16 語を書く(語 14,15 は 0 になる) | - | entry |
| `keep` [plain] | vec.h:413 | `void keep(const Key&,Kept&)` | 64 byte コピー | - | - |
| `kept` [plain] | vec.h:414-418 | `Key kept(const Kept&)` | 64 byte コピー | - | - |
| `which` [AVX2] | vec.h:426-428 | `u64 which(const u8* p,u8 t)` | 16 byte 中の t の位置ビット | - | - |
| `which` [NEON] | vec.h:431-434 | 同名 | 同上(4 bit 間隔) | - | - |
| `which` [plain] | vec.h:437-445 | 同名 | SWAR 版。上位の偽陽性あり | - | - |
| `text` [AVX2] | vec.h:454 | `Text text(const u8*)` | 32 byte 読み | - | - |
| `add` [AVX2] | vec.h:455 | `Text add(Text,Text)` | byte 加算 | - | - |
| `same` [AVX2] | vec.h:457 | `u32 same(Text,Text)` | 一致 byte のビット | - | - |
| `after_digits` [AVX2] | vec.h:458 | `u32 after_digits(Text)` | `'9'` より大きい byte | - | - |
| `first` [AVX2/BMI] | vec.h:461 | `u32 first(u32)` | 最下位ビット位置(無ければ 32) | - | - |
| `first` [AVX2/非BMI] | vec.h:463 | `u32 first(u32)` | 同上 | - | - |
| `put_number` [AVX2] | vec.h:477-485 | `constexpr void put_number(Layout&,u32,u32,u32)` | 数値部の layout | - | - |
| `put_words` [AVX2] | vec.h:486-491 | `constexpr void put_words(Layout&,u32,const char*)` | 固定文字列の layout | - | - |
| `blank` [AVX2] | vec.h:492-499 | `constexpr Layout blank(bool)` | 空 layout | - | - |
| `make_app` [AVX2] | vec.h:502-514 | `constexpr Layouts make_app()` | app 行の layout 表 | - | - |
| `make_binder` [AVX2] | vec.h:516-529 | `constexpr Layouts make_binder()` | binder 行の layout 表 | - | - |
| `make_single` [AVX2] | vec.h:532-540 | `constexpr Single make_single()` | 数値 1 個の layout 表 | - | - |
| `wrong` [AVX2] | vec.h:546-548 | `Text wrong(Text,const Layout&)` | 不一致 byte | - | - |
| `either` [AVX2] | vec.h:549 | `Text either(Text,Text)` | OR | - | - |
| `differ` [AVX2] | vec.h:551 | `Text differ(Text,Text,Text)` | 相違 | - | - |
| `top_bits` [AVX2] | vec.h:552 | `u32 top_bits(Text)` | 最上位ビット列 | - | - |
| `numbers` [AVX2] | vec.h:554-563 | `void numbers(Text,const u8*,const Layout&,u32*,u32*)` | 数値 2 個の変換 | - | - |
| `number` [AVX2] | vec.h:564-570 | `u32 number(Text,const Layout&)` | 数値 1 個の変換 | - | - |
| `make_infos` [AVX2] | vec.h:580-602 | `constexpr BinderInfos make_infos()` | binderInfo の照合表 | - | - |
| `put`(lambda) [AVX2] | vec.h:587-592 | `[&](const char* s)` | `make_infos` の文字列追加 | - | - |
| `text` [NEON] | vec.h:607 | `Text text(const u8*)` | 32 byte 読み | - | - |
| `add` [NEON] | vec.h:608 | `Text add(Text,Text)` | byte 加算 | - | - |
| `bits` [NEON] | vec.h:609-614 | `u32 bits(uint8x16_t,uint8x16_t)` | movemask 相当 | - | - |
| `same` [NEON] | vec.h:615 | `u32 same(Text,Text)` | 一致ビット | - | - |
| `digits` [NEON] | vec.h:616-619 | `u32 digits(Text)` | 数字ビット | - | - |
| `number` [NEON] | vec.h:620-626 | `u32 number(const u8*,u32)` | SWAR 数値変換 | - | - |
| `two_numbers` [NEON] | vec.h:627-630 | `void two_numbers(const u8*,u32,const u8*,u32,u32*,u32*)` | 数値 2 個 | - | - |

### store.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `Row::operator Node` | store.h:65 | `operator Node() const` | 先頭 4 語のコピー(c は atomic load) | - | - |
| `node_tag` | store.h:69 | `u32 node_tag(u32 w)` | `w & 15` | - | - |
| `node_lbr` | store.h:70 | `u32 node_lbr(u32 w)` | `w >> 8` | - | - |
| `node_sup` | store.h:71 | `u32 node_sup(u32 w)` | `w >> 9` | - | - |
| `node_u64` | store.h:72 | `template<class N> u64 node_u64(const N&)` | (a,b) を u64 に | - | - |
| `node_ptr` | store.h:73 | `template<class N> const void* node_ptr(const N&)` | (a,b) をポインタに | - | - |
| `const_levels` | store.h:75-77 | `template<class N> const u32* const_levels(const N&)` | (b,c) を level list ポインタに | - | - |
| `binder_name` | store.h:78 | `template<class N> u32 binder_name(const N&)` | c の下位 30 bit | - | - |
| `binder_info` | store.h:79 | `template<class N> u32 binder_info(const N&)` | c の上位 2 bit | - | - |
| `name_kind` | store.h:94 | `u32 name_kind(const NameEnt&)` | 種別 | - | - |
| `name_len` | store.h:95 | `u32 name_len(const NameEnt&)` | byte 長 | - | - |
| `derive_classic_flags` | store.h:142-150 | `void derive_classic_flags(Decl& d)` | format 3.1 の帰納型 flags を導出(`IF_PROJECTIONS`, `IF_ETA`; 他は REC/REFLEXIVE のみ残す) | - | W `d.flags` |
| `row_at` | store.h:180 | `u32 row_at(u32 number)` | `number*3` | - | - |
| `row_number` | store.h:181 | `u32 row_number(u32 row)` | `row/3` | - | - |
| `Rows::operator[]` | store.h:188-191 | `Row& operator[](size_t row) const` | `p + 8*row` byte の行 | `is_row`(reader.cpp, debug) | - |
| `Rows::fetch` | store.h:193 | `void fetch(size_t row) const` | prefetch | - | - |
| `Store::decl_at` | store.h:219 | `u32 decl_at(u32 name) const` | `decl_of_name[name]` の acquire load | - | R `G` |
| `if_flag` | store.h:286 | `u32 if_flag(u32 w,u32 flag,u32 x)` | flag があれば x、無ければ 0 | - | - |
| `first_copy`(2 引数) | store.h:288-293 | `u32 first_copy(u32 row,const Row& n)` | `F_COPY` なら `rep`、無ければ row | - | R `G.nodes` |
| `first_copy`(1 引数) | store.h:294 | `u32 first_copy(u32 row)` | 同上 | - | R `G.nodes` |

### bignum.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `bn_is_zero` | bignum.h:21 | `bool bn_is_zero(const BN*)` | `n==0` | - | - |
| `bn_fits_u64` | bignum.h:22 | `bool bn_fits_u64(const BN*)` | `n<=1` | - | - |
| `bn_low` | bignum.h:23 | `u64 bn_low(const BN*)` | 最下位 limb(0 なら 0) | - | - |
| `bn_eq` | bignum.h:25-27 | `bool bn_eq(const BN*,const BN*)` | 値の等価(索引は見ない) | - | - |
| `bn_bytes` | bignum.h:29 | `size_t bn_bytes(const BN*)` | `n*8` | - | - |

### bignum.cpp

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `bn_new` | bignum.cpp:6-12 | `static BN* bn_new(Arena&,size_t n)` | n limb の BN を確保(中身未初期化、nz=0)。過大は decline | `Arena::alloc`, `decline` | arena |
| `bn_copy` | bignum.cpp:14-19 | `const BN* bn_copy(Arena&,const BN*)` | 索引ごと複製 | - | arena |
| `bn_trim` | bignum.cpp:21-25 | `static void bn_trim(BN*)` | 先頭ゼロ limb を落とす | - | - |
| `add_n` | bignum.cpp:27-35 | `static u64 add_n(u64* r,const u64* a,const u64* b,size_t n)` | r=a+b、carry を返す | - | - |
| `sub_n` | bignum.cpp:37-49 | `static u64 sub_n(u64*,const u64*,const u64*,size_t)` | r=a-b、borrow を返す | - | - |
| `add_1` | bignum.cpp:51-61 | `static u64 add_1(u64* r,const u64* a,size_t n,u64 b)` | 1 limb 加算(残りはコピー) | - | - |
| `sub_1` | bignum.cpp:63-73 | `static u64 sub_1(u64*,const u64*,size_t,u64)` | 1 limb 減算 | - | - |
| `mul_1` | bignum.cpp:75-83 | `static u64 mul_1(u64*,const u64*,size_t,u64)` | r=a*b、上位を返す | - | - |
| `addmul_1` | bignum.cpp:85-93 | `static u64 addmul_1(u64*,const u64*,size_t,u64)` | r+=a*b | - | - |
| `submul_1` | bignum.cpp:95-106 | `static u64 submul_1(u64*,const u64*,size_t,u64)` | r-=a*b | - | - |
| `cmp_n` | bignum.cpp:108-113 | `static int cmp_n(const u64*,const u64*,size_t)` | 上位から比較 | - | - |
| `mul_base` | bignum.cpp:116-119 | `static void mul_base(u64* r,const u64* a,size_t an,const u64* b,size_t bn)` | 筆算乗算(an≥bn≥1) | - | - |
| `kara_scratch` | bignum.cpp:124 | `static size_t kara_scratch(size_t n)` | `8n+256` | - | - |
| `kara` | bignum.cpp:126-153 | `static void kara(u64* r,const u64* a,const u64* b,size_t n,u64* s)` | Karatsuba(n<28 は筆算) | - | - |
| `lshift` | bignum.cpp:155-164 | `static u64 lshift(u64* r,const u64* a,size_t n,unsigned s)` | 左シフト(s<64)、はみ出しを返す | - | - |
| `mul_shifts` | bignum.cpp:170-196 | `static bool mul_shifts(u64*,const u64* a,size_t an,const u64* b,size_t bn,u32 nz)` | a が疎な単ビット列なら b のシフト配置で積。不可なら false(r は汚れてよい) | - | - |
| `nonzero_limbs` | bignum.cpp:198-202 | `static size_t nonzero_limbs(const u64*,size_t)` | 非ゼロ limb 数 | - | - |
| `mul_sparse` | bignum.cpp:205-214 | `static void mul_sparse(u64*,const u64* a,size_t an,const u64* b,size_t bn,u32 nz=0)` | a の非ゼロ limb ごとに addmul | - | - |
| `mul_any` | bignum.cpp:217-255 | `static void mul_any(u64*,const u64* a,size_t an,const u64* b,size_t bn,u32 nz=0)` | 方式選択(shifts / sparse / base / Karatsuba の塊分割、端数は再帰) | `xmalloc`, `xfree` | - |
| `div128` | bignum.cpp:258-278 | `static u64 div128(u64 hi,u64 lo,u64 d,u64* rem)` | 128/64 除算(d 正規化、hi<d) | - | - |
| `invert_limb` | bignum.cpp:281-284 | `static u64 invert_limb(u64 d)` | 逆数 | - | - |
| `div_preinv` | bignum.cpp:287-295 | `static u64 div_preinv(u64 u1,u64 u0,u64 d,u64 v,u64* rem)` | 逆数による 2/1 除算 | - | - |
| `rshift` | bignum.cpp:297-309 | `static void rshift(u64*,const u64*,size_t,unsigned)` | 右シフト(r==a 可) | - | - |
| `divrem_1` | bignum.cpp:312-329 | `static u64 divrem_1(u64* q,const u64* a,size_t an,u64 d)` | 1 limb 除算(q==a 可、an≥1) | - | - |
| `divrem` | bignum.cpp:333-376 | `static void divrem(u64* q,u64* r,const u64* a,size_t an,const u64* b,size_t bn)` | Knuth D(bn≥2) | `xmalloc`, `xfree` | - |
| `bn_from_u64` | bignum.cpp:381-386 | `const BN* bn_from_u64(Arena&,u64)` | u64 から | - | arena |
| `bn_from_limbs` | bignum.cpp:388-393 | `const BN* bn_from_limbs(Arena&,const u64*,size_t)` | 正規化して複製 | - | arena |
| `bn_from_bytes_le` | bignum.cpp:395-404 | `const BN* bn_from_bytes_le(Arena&,const u8*,size_t)` | little endian byte 列から | - | arena |
| `dec_chunk` | bignum.cpp:409-413 | `static u64 dec_chunk(const u8*,size_t)` | 19 桁以下の値 | - | - |
| `dec_simple` | bignum.cpp:417-435 | `static size_t dec_simple(u64* out,const u8* s,size_t len)` | 2 次の 10 進変換 | - | - |
| `dec_split` | bignum.cpp:443-471 | `static size_t dec_split(u64* out,const u8* s,size_t len,PowTen* pows,int level)` | 分割統治の 10 進変換 | `xmalloc`, `xfree` | - |
| `bn_from_decimal` | bignum.cpp:473-506 | `const BN* bn_from_decimal(Arena&,const u8*,size_t)` | 10 進文字列から(19<<7 桁超は分割統治) | `xmalloc`, `xfree` | arena |
| `bn_cmp` | bignum.cpp:511-514 | `int bn_cmp(const BN*,const BN*)` | -1/0/1 | - | - |
| `bn_bits` | bignum.cpp:516-519 | `u64 bn_bits(const BN*)` | ビット長 | - | - |
| `bn_hash` | bignum.cpp:521 | `u64 bn_hash(const BN*)` | limb の byte 列ハッシュ(seed `0x6e61745f6c6974`) | `hash_bytes` | - |
| `bn_add` | bignum.cpp:526-547 | `const BN* bn_add(Arena&,const BN*,const BN*)` | 加算(b=0 なら a をそのまま返す) | - | arena |
| `bn_sub` | bignum.cpp:549-557 | `const BN* bn_sub(Arena&,const BN*,const BN*)` | 切り捨て減算 | - | arena |
| `bn_succ` | bignum.cpp:559-565 | `const BN* bn_succ(Arena&,const BN*)` | +1 | - | arena |
| `bn_pred` | bignum.cpp:567-573 | `const BN* bn_pred(Arena&,const BN*)` | -1(a>0) | `bug`(CHECK) | arena |
| `bn_mul` | bignum.cpp:575-586 | `const BN* bn_mul(Arena&,const BN*,const BN*)` | 乗算(長い方の索引 nz を使う) | - | arena |
| `bn_divmod` | bignum.cpp:588-614 | `void bn_divmod(Arena&,const BN*,const BN*,const BN** q,const BN** r)` | x/0=0, x%0=x。q/r は null 可 | `xmalloc`, `xfree` | arena |
| `bn_div` | bignum.cpp:616-620 | `const BN* bn_div(Arena&,const BN*,const BN*)` | 商 | - | arena |
| `bn_mod` | bignum.cpp:622-626 | `const BN* bn_mod(Arena&,const BN*,const BN*)` | 余り | - | arena |
| `gcd64` | bignum.cpp:628-640 | `static u64 gcd64(u64,u64)` | binary gcd | - | - |
| `bn_gcd` | bignum.cpp:642-684 | `const BN* bn_gcd(Arena&,const BN*,const BN*)` | Euclid。一時 arena 2 個を 64 回ごとに入れ替える | `Arena::reset/free_all`, `xmalloc`, `xfree` | arena |
| `bn_pow` | bignum.cpp:686-703 | `const BN* bn_pow(Arena&,const BN*,u64)` | 冪(0,1,2 は特別扱い) | `Arena::free_all` | arena |
| `bn_shl` | bignum.cpp:705-716 | `const BN* bn_shl(Arena&,const BN*,u64)` | 左シフト。過大は decline | `decline` | arena |
| `bn_shr` | bignum.cpp:718-728 | `const BN* bn_shr(Arena&,const BN*,u64)` | 右シフト | - | arena |
| `combine` | bignum.cpp:731-745 | `template<class F> static void combine(u64* r,const u64* a,const u64* b,size_t n,F f)` | limb ごとの二項演算(8 展開) | - | - |
| `bn_and` | bignum.cpp:747-753 | `const BN* bn_and(Arena&,const BN*,const BN*)` | AND(無名 lambda 750) | - | arena |
| `bn_index` | bignum.cpp:757-767 | `const BN* bn_index(Arena&,const BN* mask)` | 128 limb 以上で非ゼロが 1/8 以下なら索引付き複製 | - | arena |
| `bn_shr_and` | bignum.cpp:770-807 | `const BN* bn_shr_and(Arena&,const BN* a,u64 k,const BN* mask)` | `(a>>k)&mask`。索引があれば疎処理し結果にも索引(無名 lambda 798) | - | arena |
| `bn_or` | bignum.cpp:809-815 | `const BN* bn_or(Arena&,const BN*,const BN*)` | OR(無名 lambda 812) | - | arena |
| `bn_xor` | bignum.cpp:817-824 | `const BN* bn_xor(Arena&,const BN*,const BN*)` | XOR(無名 lambda 820) | - | arena |
| `bn_to_decimal` | bignum.cpp:826-852 | `char* bn_to_decimal(const BN*)` | 10 進 C 文字列(呼び出し側が `xfree`) | `xmalloc`, `xfree` | - |

### level.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `Names::ent` | level.h:25-27 | `const NameEnt& ent(u32 id) const` | export か局所の名前エントリ(参照は `loc` 伸長で無効化) | - | R `G.names` |
| `Names::str`(const char*) | level.h:29 | `u32 str(u32 pre,const char* s)` | C 文字列版 | level.cpp `str` | - |
| `Levels::kind` | level.h:85 | `u32 kind(Lv) const` | 種別 | - | levels |
| `Levels::has_param` | level.h:86 | `bool has_param(Lv) const` | param を含むか | - | levels |
| `Levels::depth` | level.h:87 | `u32 depth(Lv) const` | 深さ | - | levels |
| `Levels::succ` | level.h:90 | `Lv succ(Lv)` | `mk(L_SUCC)` | level.cpp `mk` | levels |
| `Levels::param` | level.h:91 | `Lv param(u32 name)` | `mk(L_PARAM)` | level.cpp `mk` | levels |
| `Levels::base` | level.h:99-102 | `Lv base(Lv) const` | succ を全て剥ぐ | - | levels |
| `Levels::offset` | level.h:103-107 | `u64 offset(Lv) const` | succ の個数 | - | levels |
| `Levels::add_offset` | level.h:108-111 | `Lv add_offset(Lv,u64 k)` | succ を k 回 | level.cpp `mk` | levels |
| `Levels::instantiate` | level.h:117-121 | `Lv instantiate(Lv,const u32*,const Lv*,u32)` | param があれば代入 | level.cpp `begin_subst`, `subst` | levels |

### level.cpp

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `kfail` | level.cpp:6 | `void kfail(const char* msg)` | `throw KernelError{msg}` | - | - |
| `name_hash` | level.cpp:11-14 | `static u64 name_hash(u32 pre,u32 len_kind,const u8* s,u64 v)` | 局所名のハッシュ | `hash3`, `hash_bytes`, `hash2` | - |
| `Names::reset` | level.cpp:16-19 | `void reset()` | 局所名を全消去 | - | names |
| `Names::grow` | level.cpp:21-33 | `void grow()` | 表を 2 倍(初回 64)し再登録 | `Vec::resize` | names |
| `Names::add` | level.cpp:35-62 | `u32 add(u32 pre,u32 len_kind,const u8* s,u64 v,u64 h)` | 局所名の検索か追加(bytes は arena に複製) | `Arena::alloc`, `decline`, `Vec::push` | names, R `G.nnames` |
| `Names::str` | level.cpp:64-72 | `u32 str(u32 pre,const u8* s,size_t n)` | 文字列名を得る(export を優先) | reader.cpp `find_name_str`, `decline` | names, R `G` |
| `Names::num` | level.cpp:74-81 | `u32 num(u32 pre,u64 v)` | 数値名を得る | reader.cpp `find_name_num` | names, R `G` |
| `Names::priv` | level.cpp:83-91 | `u32 priv(const char* s)` | 一意な private 名(表に入れない。`s` のポインタを保持) | `decline` | names |
| `Names::with_prefix` | level.cpp:93-101 | `u32 with_prefix(u32 pre,u32 like)` | like の末尾成分を pre に付ける | - | names |
| `Names::append_after` | level.cpp:103-116 | `u32 append_after(u32 n,const char* suffix)` | 末尾文字列に接尾辞 | `Vec::append` | names |
| `Names::append_index_after` | level.cpp:118-122 | `u32 append_index_after(u32 n,u64 idx)` | `_idx` を付ける | - | names |
| `Names::concat` | level.cpp:124-130 | `u32 concat(u32 a,u32 b)` | a ++ b(再帰) | `CHECK_STACK` | names |
| `Names::replace_prefix` | level.cpp:132-138 | `u32 replace_prefix(u32 n,u32 prefix,u32 new_prefix)` | 接頭辞置換(再帰) | `CHECK_STACK` | names |
| `Names::is_prefix_of` | level.cpp:140-146 | `bool is_prefix_of(u32 a,u32 b) const` | a が b かその祖先 | - | names |
| `Names::cmp` | level.cpp:148-176 | `int cmp(u32 a,u32 b) const` | Lean の `Name.cmp`(private が先頭、次に数値、次に文字列) | `CHECK_STACK` | names |
| `Levels::init` | level.cpp:183-190 | `void init(Names*)` | `imp` を予約し `reset` | `reserve_pages`, `populate_pages` | R `G.nlevels` |
| `Levels::reset` | level.cpp:192-210 | `void reset()` | 全消去し zero/one を作る | - | levels |
| `Levels::grow` | level.cpp:212-223 | `void grow()` | 表を 2 倍にし再登録 | `hash3` | levels |
| `Levels::mk` | level.cpp:225-258 | `Lv mk(u32 kind,u32 a,u32 b)` | 単純化なしの hash-consing。深さ・個数超過は decline | `hash3`, `decline` | levels |
| `Levels::import` | level.cpp:262-282 | `Lv import(u32 gid)` | export level を局所に(再帰、メモ化) | `CHECK_STACK` | R `G.levels`, W `imp` |
| `Levels::is_explicit` | level.cpp:284 | `bool is_explicit(Lv) const` | 数値 level か | - | levels |
| `Levels::is_not_zero` | level.cpp:286-294 | `bool is_not_zero(Lv) const` | どの代入でも非ゼロ | `CHECK_STACK` | levels |
| `Levels::normalizes_to_zero` | level.cpp:296-304 | `bool normalizes_to_zero(Lv) const` | 常にゼロ | `CHECK_STACK` | levels |
| `Levels::mk_max` | level.cpp:306-316 | `Lv mk_max(Lv,Lv)` | kernel の `mk_max` 単純化 | - | levels |
| `Levels::mk_imax` | level.cpp:318-324 | `Lv mk_imax(Lv,Lv)` | kernel の `mk_imax` 単純化 | - | levels |
| `Levels::begin_subst` | level.cpp:329-338 | `void begin_subst(const u32* names_,const Lv* vals,u32 n)` | 代入を開始(世代を進める) | - | W `sub_*`, `gen` |
| `Levels::subst` | level.cpp:340-376 | `Lv subst(Lv)` | 代入(世代付きメモ) | `CHECK_STACK` | R/W `sub_gen`, `sub_val` |
| `Levels::undef_param` | level.cpp:378-392 | `u32 undef_param(Lv,const u32* ps,u32 n) const` | ps に無い param か NONE | `CHECK_STACK` | levels |
| `ctor_rank` | level.cpp:397-406 | `static u32 ctor_rank(u32 kind)` | 順序用の順位 | - | - |
| `Levels::norm_lt` | level.cpp:408-428 | `bool norm_lt(Lv,u64,Lv,u64) const` | `Level.normLt` | `Names::cmp` | levels, names |
| `Levels::max_args` | level.cpp:430-441 | `void max_args(Lv,bool normalized,Vec<Lv>& out)` | max の引数を平坦化(葉は normalize して再展開) | `CHECK_STACK`, `Vec::push` | levels |
| `Levels::normalize` | level.cpp:443-450 | `Lv normalize(Lv)` | メモ付き normalize | `CHECK_STACK` | R/W `norm` |
| `Levels::normalize_core` | level.cpp:452-503 | `Lv normalize_core(Lv)` | `Level.normalize` 本体(ソートの無名比較 lambda 462) | `std::sort` | levels |
| `acc`(lambda) | level.cpp:477-480 | `[&](Lv p,u64 off)` | 結果の max を左結合で積む | - | levels |
| `CNode::empty` | level.cpp:517 | `bool empty() const` | 定数も変数も無い | - | - |
| `Canon::Canon` | level.cpp:529 | `explicit Canon(const Levels&)` | 参照を保持 | - | - |
| `Canon::cmp_path` | level.cpp:531-538 | `int cmp_path(const vector&,const vector&) const` | 名前列の辞書順 | `Names::cmp` | names |
| `Canon::find` | level.cpp:540-551 | `size_t find(const vector& path,bool* found) const` | path の二分探索 | - | - |
| `Canon::subset` | level.cpp:553-563 | `bool subset(const vector&,const vector&) const` | 整列列の包含 | `Names::cmp` | names |
| `Canon::ordered_insert` | level.cpp:565-577 | `bool ordered_insert(u32 var,const vector& path,vector& out) const` | 整列挿入(既存なら false) | `Names::cmp` | names |
| `Canon::add_var_list` | level.cpp:578-589 | `static void add_var_list(vector<CVar>&,const Names&,u32,u64)` | 変数を整列挿入、同じなら max | `Names::cmp` | - |
| `Canon::add_var` | level.cpp:590-594 | `void add_var(u32,u64,const vector& path)` | path が存在する時だけ追加 | - | canon |
| `Canon::add_node` | level.cpp:595-606 | `void add_node(u32,u64,const vector& path)` | path の節に変数追加(無ければ作る) | - | canon |
| `Canon::add_const` | level.cpp:607-619 | `void add_const(u64,const vector& path)` | 定数追加(0、非空 path の 1 は無視) | - | canon |
| `Canon::aux_lefts` | level.cpp:626-629 | `void aux_lefts(size_t from,const vector& path,u64 k)` | `lefts[from..]` を `aux` | - | canon.lefts |
| `Canon::aux_imax` | level.cpp:630-662 | `void aux_imax(size_t from,Lv r,const vector& path,u64 k)` | `imax u r` の処理 | `CHECK_STACK` | canon, R `L.v` |
| `Canon::aux` | level.cpp:663-692 | `void aux(Lv,const vector& path,u64 k)` | `normalizeAux` | `CHECK_STACK` | canon, R `L.v` |
| `Canon::subsume_vars` | level.cpp:694-716 | `static vector<CVar> subsume_vars(const Names&,const vector&,const vector&)` | 覆われる変数を除く | `Names::cmp` | - |
| `Canon::subsume_by` | level.cpp:717-726 | `static CNode subsume_by(const Names&,bool same,CNode n1,const CNode& n2)` | n2 に覆われる部分を n1 から除く | - | - |
| `Canon::minimize` | level.cpp:727-732 | `CNode minimize(const vector& p1,CNode n1) const` | 部分集合 path の節で順に subsume | - | canon |
| `Canon::subsumption` | level.cpp:733-750 | `void subsumption()` | 全節を最小化(`orig` は深いコピー) | - | canon |
| `Canon::normalize` | level.cpp:751-755 | `void normalize(Lv)` | `aux` の後 `subsumption` | - | canon |
| `Canon::equals` | level.cpp:756-769 | `bool equals(const Canon&) const` | 形の一致 | - | - |
| `Canon::le` | level.cpp:771-784 | `bool le(const Canon&) const` | `NormLevel.le` | - | - |
| `Levels::is_equiv` | level.cpp:789-802 | `bool is_equiv(Lv,Lv)` | normalize、直接写像キャッシュ、Canon 比較 | - | R/W `answers`, `norm` |
| `Levels::geq_go` | level.cpp:804-819 | `bool geq_go(Lv u,Lv w)` | `Level.geq` 本体 | `CHECK_STACK` | levels |
| `k`(lambda) | level.cpp:809-813 | `[&]() -> bool` | `geq_go` の最後の場合分け | - | levels |
| `Levels::geq` | level.cpp:821-828 | `bool geq(Lv a,Lv b)` | `geq_go(normalize)`、駄目なら Canon の `le` | - | `norm` |

### wk.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `WK_NAMES` | wk.h:6-26 | macro `(X)` | 既知名の一覧 | - | - |
| `X`(enum 用) | wk.h:29 | macro `(id,s)` | `WKI_##id,` | - | - |
| `X`(struct 用) | wk.h:36 | macro `(id,s)` | `u32 id;` | - | - |

### probe.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `ProbeBudget::begin` | probe.h:24-29 | `void begin(u64 steps)` | 宣言開始時に初期化 | - | budget |
| `ProbeBudget::next` | probe.h:30-33 | `u64 next(u64 steps) const` | 次の推測の予算(`limit` か `SHORT`) | - | budget |
| `ProbeBudget::ended` | probe.h:34-37 | `void ended(u64 spent)` | 成功側。`limit` を半減(`START` 超の時) | - | budget |
| `ProbeBudget::ran_out` | probe.h:38-42 | `void ran_out(u64 spent)` | 失敗側。`lost` 加算、`limit` 倍増(`MOST` 未満の時) | - | budget |

### sha256.h

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `Sha256::Sha256` | sha256.h:11 | `Sha256()` | `reset` | sha256.cpp `reset` | - |
| `Sha256::add_u8` | sha256.h:14 | `void add_u8(u8)` | 1 byte | sha256.cpp `add` | sha |
| `Sha256::add_u32` | sha256.h:15-18 | `void add_u32(u32)` | little endian 4 byte | sha256.cpp `add` | sha |
| `Sha256::add_u64` | sha256.h:19-22 | `void add_u64(u64)` | 下位、上位の順 | - | sha |

### sha256.cpp

| 名前 | 行 | シグネチャ | 内容 | 他ファイル呼び出し | 状態 |
|---|---|---|---|---|---|
| `rotr` | sha256.cpp:14 | `static u32 rotr(u32,u32)` | 右回転 | - | - |
| `compress` | sha256.cpp:16-53 | `static void compress(u32 h[8],const u8* p)` | 1 ブロック圧縮 | - | R `K256` |
| `round`(lambda) | sha256.cpp:30-34 | `[&](u32 a,u32 b,u32 c,u32& d,u32 e,u32 f,u32 g,u32& k,int i)` | 1 ラウンド(`d`, `k` は参照で更新) | - | R `w`, `K256` |
| `Sha256::reset` | sha256.cpp:55-66 | `void reset()` | 初期値 | - | sha |
| `Sha256::add` | sha256.cpp:68-91 | `void add(const void*,size_t)` | ストリーム投入 | - | sha |
| `Sha256::finish` | sha256.cpp:93-108 | `void finish(u8 out[32])` | padding と big endian 出力 | - | sha |

### pins.inc

関数なし(データ 39 行)。

---

## 4. グローバル・thread_local 状態

| 変数 | 定義 | 書く者と時期 | 読む者 |
|---|---|---|---|
| `g_escape` (thread_local) | base.cpp:12 | `attempt(g_escape, …)`(`check.cpp:210,237,821`、`implicit.cpp:163,177`、`prelude.cpp:814`、`fast_tc.cpp:1703`)が設定と復元 | `decline`、`fast_fail` |
| `g_decline_msg[160]` (thread_local) | base.cpp:13 | `decline` | `check.cpp:213` |
| `g_stack_limit` (thread_local) | base.cpp:43 | `set_stack_limit`(各ワーカースレッド開始時、`check.cpp:327,666,1073`) | `CHECK_STACK`、`closed.cpp:510`。`FK` は自前の `stack_limit`(`fast.h`)を持つ |
| `g_pool` | base.cpp:110 | `expect_large_file`(`room`)、`take` / `give`(mutex 下) | `xmalloc` / `xfree` / `xrealloc` |
| `g_large_file` | base.cpp:111 | `expect_large_file`(他スレッド生成前、`reader.cpp:3838`) | `reserve_pages` |
| `off` (関数内 static) | base.cpp:219 | 初回呼び出し(env) | `want_large_pages` |
| `text[1<<15]` (関数内 static) | base.cpp:202 | `memory_counts`(単一スレッド前提) | 同左 |
| `n` (関数内 static) | base.cpp:236 | 初回 `sysconf` | `page_size` |
| `NO_LEVELS` | store.h:74 | 定数 | `reader.cpp`, `fast.h` |
| `Store G` | 宣言 store.h:234、定義 reader.cpp:33 | `reader.cpp`(読み込み中)、`implicit.cpp`(再帰子追加)、`order.cpp`(`Task::careful`, `crefs`)、`check.cpp`(`Task::large/early`)。`has_quot` は atomic | 全体 |
| `Times g_times` | 宣言 store.h:277、定義 reader.cpp:35 | `reader.cpp`、`check.cpp:927` | `main.cpp:52,171` |
| `WellKnown WK` | 宣言 wk.h:40、定義 reader.cpp:34 | `reader.cpp` `name_wellknown`(`find_wellknown_names` / `add_wellknown_names`) | 両カーネル等 |
| `COLLECT`, `SPREAD`, `SHIFT`, `APP` 等, `K256` | vec.h / sha256.cpp | コンパイル時定数 | - |

`level.cpp` と `bignum.cpp` に可変のグローバルは無い(状態は全て `Names` / `Levels` / `Arena` のインスタンス内)。

---

## 5. 移植上の危険箇所

### 5.1 非局所脱出と例外

- `setjmp` / `longjmp`: `base.h:37-55`、`base.cpp:15-19`。意味は「`attempt` の範囲からの脱出。理由文字列を返す」。effect で表現する。
  - 脱出はネストする。`g_escape`(宣言全体)と `FK::run_out`(推測の予算、`fast.h:338`)は別の脱出先で、`decline` は常に `g_escape` へ飛ぶ(内側の `run_out` を飛び越す)。
  - デストラクタは走らない。脱出後に呼び出し側がスタック長などを手で戻している(`fast_tc.cpp:1032-1040`)。キャッシュは「完成した事実だけを書く」ので残してよい。`Levels::norm` / `subst` のメモも再帰の完了後に書く。移植でもこの順序を崩さない。
  - `g_escape == nullptr` での `decline` はプロセス終了(exit 2)。
- C++ 例外: `kfail` の `KernelError`(`level.cpp:6`)。`check.cpp:196,241,825`、`implicit.cpp:167`、`prelude.cpp:817` が捕まえる。reject になる(脱出系の decline とは別の経路)。`attempt` の中からは例外を漏らしてはいけないので、try は `attempt` の内側にある。
- `decline` を起こす箇所(本グループ): `base.h:202`、`base.cpp:124,136,253,282,474,500`、`bignum.cpp:7,710`、`level.cpp:58,65,84,250,253`、`stack_exhausted`。上限値は verdict に効くので同じ値にする。
- メモリ不足は decline(`xmalloc`, `reserve_pages`)。移植先でも確保失敗がプロセス異常終了ではなく exit 2 になる必要がある。

### 5.2 スタック深さ検査

- `base.h:81-93`、`base.cpp:47-52`。番地比較なので移植先では再帰深さ(またはフレーム重み)カウンタが要る。
- 意味: 深すぎる再帰は decline。既定のスレッドスタックは 1 GiB(`check.h:8`、`main.cpp:124`)から 256 KiB を引いた値。
- 閾値は C++ のフレームサイズに依存するので、厳密な一致は不可能。どの値にするかは全体で決める必要がある。
- level.cpp の検査点: 127, 135, 159, 265, 290, 300, 343, 387, 431, 445, 631, 664, 807。これらの再帰は level の深さ(最大 16,777,215)まで潜り得るので、移植先がスタックを伸ばせないなら明示スタックが必要。
- `kara` `mul_any` `dec_split` の再帰は深さが対数的で検査なし。

### 5.3 ポインタと添字化

| 場所 | 対象の配列 | 置き換え |
|---|---|---|
| base.h:139-163, base.cpp:362-421 | arena ブロック内の `u8*`。`Blk` はブロック先頭のヘッダ | arena を「伸びる配列 + オフセット」にする。**確保済みデータは移動しないという保証**に `BN*` `Str*` 名前 bytes が依存している。添字なら伸長しても安全 |
| base.h:195-210 | `Vec::d`。`append` の `src`、`begin/end` | 添字。`push` は値渡しで自己参照に耐える(176) |
| base.h:249, 295, 307, 342 | 表スロットへの参照 | 添字 |
| base.h:247-251, 308-313 | `slot()` が返す `u32*` は次の挿入(`grow`)で無効 | `ref_tc.cpp` / `ref_ind.cpp` / `order.cpp` / `prelude.cpp` / `fast_tc.cpp` の呼び出し側が保持していないか要確認。移植ではスロット添字を返し、直後に書く |
| base.h:353-369 | `IdTable::add` の再配置中に `rehash(id)` が外部配列を読む | クロージャか関数分岐 |
| base.cpp:87-107 | free list の次ポインタを解放ブロックに書く | プール自体を移植しない |
| base.cpp:158-168, 179-183 | `/proc` テキストの走査 | stub |
| bignum.cpp 全体(27-376) | limb 配列の部分ポインタ(`a + h`, `r + 2*h`, `un + j`, `vn = un+an+1`, `t = s + kara_scratch`, `lo = hi + hcap`) | (配列, オフセット) の組を引数にする。`add_n(z1, z1, …)` `divrem_1(t, t, …)` `rshift` `lshift` のように**入出力が同じ配列**の呼び出しがある |
| bignum.cpp:178, 209, 765, 783, 790, 794 | BN の後ろの索引領域 `d[n..n+nz)` | 同じ配列内に保つか、別フィールドの索引配列にする |
| bignum.cpp:156, 298, 794, 850 | `memmove`(重なりあり) | 前向きコピーで良い箇所か確認して実装(いずれも dst ≤ src) |
| level.h:25-27 | `ent()` の返す参照は `loc.push` で無効 | 値コピー(level.cpp:94,106 は既にコピー)。`cmp` 中は push なし |
| level.cpp:42, 230, 287, 297, 381, 410-413, 632, 666 | `Vec` 要素への参照 | どれも保持中に同じ配列を伸ばさない。添字で可 |
| level.cpp:88 | `priv` は渡された `const char*` を保持 | 呼び出しは静的文字列(`fast_eval.cpp:1281` 等)。移植では文字列を値で持つ |
| level.cpp:330-331 | `begin_subst` が呼び出し側の配列ポインタを保持 | (配列, 開始, 長さ) の slice。代入中に元配列が伸びる可能性を呼び出し側で確認 |
| level.cpp:794-800 | `answers` 要素への参照 | 添字 |
| store.h:72-77 | (a,b) / (b,c) の 2 語に**ポインタを詰める**(`BN*`, `Str*`, level list) | arena / pool の添字(u32)に置き換える。`NO_LEVELS` は「空リスト」の固定添字 |
| store.h:124, 136 | `Decl::lps`, `Decl::ext` | u32 プール内の添字 |
| store.h:186-193 | `(char*)p + 8*row` | `rows[row/3]`。ただし row id(×3 の位置)は他ファイルがキーやフィールド値に使うので id の値は変えない |
| store.h:203-217, 224-228 | `Store` の生配列 | 可変長配列。容量 `*_cap` の意味を保つ |

### 5.4 union・型の読み替え・memcpy

- `NameEnt` の union `str` / `num`(store.h:89-92)。`level.cpp:29,71,80,100` は kind に関係なく片方を引数に渡す(`name_hash` が kind で使い分ける)。sum 型か 2 フィールドにする。
- `memcpy` / `memset`: base.h:192,208,226-227,358; base.cpp:76,140,273-277,450,460,466,492,504,520,530; bignum.cpp:17,59,71,156,174,206,237,298,391,400,462,712,764,781,794,813,821,835,850; vec.h:126,228,396,412-416; level.cpp:18,24,44,55,164,174,198,201,207,215,335; sha256.cpp:20,74,88,97,101,102,106。
- `bn_hash` は limb を byte 列として扱う(bignum.cpp:521)。little endian 前提。`bn_from_bytes_le`(400)も同じ。
- `bn_copy` はヘッダごとコピー(bignum.cpp:17)。
- `operator Node()`(store.h:65)は `Row` の先頭 4 語。
- 可変長構造体: `Str::s[4]`、`BN::d[1]`。

### 5.5 整数演算

- 符号なし wraparound に依存: `mix64` `hash2`(base.h:217-224)、`hash_bytes` `mul_fold`(base.cpp:425-453)、`mum` `hash_words`(vec.h:68-71,207-210)、`same_words` の mask(vec.h:220)、`which`(vec.h:438-442)、`place`(vec.h:401-404)、limb 演算全般(bignum.cpp:27-106)、`div128` `invert_limb` `div_preinv`(258-295)、`is_equiv` の索引計算(level.cpp:794)、世代カウンタの一周(base.cpp:491,529; level.cpp:333-336)、SHA-256(sha256.cpp)、`ProbeBudget::next`(probe.h:31)、`lone_read` / `clock_rate`。
- `__int128`: base.cpp:426; vec.h:69; bignum.cpp:30,78,88,98,288,353-354,361。64×64→128 の積と 128 bit の加減・比較が要る。言語に無ければ 32 bit 分割のヘルパを 1 か所に作る。
- builtin: `clzll`(bignum.cpp:172,313,334,518)、`ctzll`/`ctz`(bignum.cpp:187,631-634; vec.h:102,112,125,134,184,244)、`popcountll`(vec.h:66)、`bswap32/64`(sha256.cpp:21,94,105)。`ctz(0)` / `clz(0)` は未定義なので、前提(引数非ゼロ)を移植でも保つ。
- `x >> (64 - s)` は s=0 だと未定義。`lshift` `rshift` `divrem_1` は s=0 を分岐で除いている(bignum.cpp:156,298,317)。`bn_shr_and` も同様(786,798)。
- 符号付き右シフトで全ビット mask を作る: vec.h:220。

### 5.6 テンプレートと lambda 引数

`attempt<F>`(base.h:44)、`Arena::make<T>`、`Vec<T>`(要素型: `u8 u32 u64 NameEnt LEnt Lv` ほか多数。単相化が必要かは言語次第)、`IdTable::find<Eq>` / `add<Rehash>`(base.h:339,350)、`combine<F>`(bignum.cpp:731-832、AND/OR/XOR の 3 種)、`node_u64<N>` 系(store.h:72-79、`Node` と `Row` の両方)、lambda: level.cpp:462,477,809; vec.h:587; sha256.cpp:30(参照引数で 8 変数を回す)、base.cpp:315。

### 5.7 並行性

- `thread_local` 3 個(base.cpp:12,13,43)。単一スレッドならグローバル。
- `std::mutex`(base.cpp:65)、`std::atomic`(base.cpp:311、store.h:215)、`__atomic_load_n`(store.h:65,219,289,291)、`__atomic_fetch_or`(base.cpp:300)、`pthread_create/join`(base.cpp:327-331)。単一スレッドなら全て通常の読み書きにできる。
- `Store::decl_at` の acquire と `first_copy` の relaxed は読み込みと検査の並行(`Meanwhile`)用。単一スレッドで順次実行するなら不要。

### 5.8 OS・ハードウェア依存

- `mmap` / `munmap` / `mprotect` / `madvise`(base.cpp:217-337)、`/proc`(148,203,212)、`getrusage`、`clock_gettime`、`__builtin_prefetch`(store.h:193)、`__builtin_frame_address`(base.cpp:48)、`__builtin_expect`。
- `reserve_pages` の意味は「**0 で初期化された**、動かない大きな配列」。`populate_pages` は内容を変えない。`renew_pages` は「0 に戻す」。呼び出し側は 0 初期化に依存する(`Levels::imp` の 0 = 未 import など)。
- goto, inline asm, `alloca`, bitfield は本グループに無い。

### 5.9 SIMD と plain 経路の正確な仕様(移植するのはこれ)

- `collect8(src,m,dst)`: m(8 bit)の立つ位置の `src` を順に `dst` へ書き、`dst[k..8)` を 0。
- `collect(m,src,dst)`: m の下位ビットから順に `dst[k++]=src[i]`。その後 `dst[k .. k + (8 - k%8))` を 0(k が 8 の倍数でも 8 語書く。m=0 でも 8 語書く)。SIMD 版は m=0 で何も書かないので、呼び出し側は m=0 を別扱いしている(`fast_eval.cpp:442-443`)。`dst` には最大 64+8 語の余裕が要る。
- `collect(..., most)`: 上の後で `dst[0..k)` の最大値(k=0 なら 0)。
- `spread(m,src,dst)`: m の立つ位置 i にだけ `dst[i]=src[k++]`。他の位置は触らない(SIMD 版はゴミを書くので、呼び出し側は値に依存しない)。
- `hash_words(w,q,k)`: `h = mum(q0 ^ 0x243F6A8885A308D3, q1 ^ (w<<32) ^ 0x13198A2E03707344)`; `h = mum(q2 ^ h, q3 ^ 0xA4093822299F31D0)`; i=4..k-1 で `h = mum(q[i]^h, 0xA4093822299F31D0)`; 返り値 `h>>32`。k<4 でも q[0..4) を読むので 0 埋めが必要。
- `same_words(r,q,k)`: `d = r0^q0`; i=1..3 で `d |= (r[i] & (i<k ? ~0 : 0)) ^ q[i]`。`q` の k 以降は 0 である前提。
- `copy_words`: 32 byte コピー。
- `far_key` = `near_key`: 16 語の 0 配列に `collect`、`[12]=x, [13]=y`。`q[i] = b[2i] | b[2i+1]<<32`。**popcount(m) ≤ 12 が前提**(`fast_tc.cpp:978`、`near` で保証)。13 以上だと値が x,y に上書きされる。
- `place(k)`: `h = mum(lo0 ^ hi2 ^ C1, lo1 ^ C2) ^ mum(lo2 ^ C3, lo3 ^ C4)`、`hi0|hi1 != 0` なら `^= mum(hi0 ^ C5, hi1 ^ C6)`; `(h * 0x9E3779B97F4A7C15) >> 32`。定数は vec.h:401-403。
- `is_key`: エントリの語 0..13 を比較。`put_key`: 16 語を書く。
- `which(p,t)`: 16 byte を 8 byte×2 の SWAR。一致 byte のビットは必ず立つ。実際の一致より上位の byte に偽陽性があり得る(呼び出し側 `find_near` は id と内容を再確認する)。`STEP=1`。
- テキスト節(vec.h:448-631)は plain では存在しない。`reader.cpp` は `#if VEC_TEXT` / `VEC_LAYOUT` の外の一般経路だけを移植する。
- `COLLECT` / `SPREAD` / `SHIFT` の表は plain では使われないので移植不要。

---

## 6. 性能専用と意味論の区別

### 6.1 verdict を変えずに stub にできるもの

| 対象 | stub の内容 |
|---|---|
| `LIKELY` `UNLIKELY` `NOINLINE` `FORCE_INLINE` `Rows::fetch` | 何もしない |
| `expect_large_file`、`Pool` 全体 | 何もしない。`xmalloc` / `xfree` / `xrealloc` は普通の確保(失敗は decline) |
| `want_large_pages` | 何もしない |
| `large_pages_ready` | -1 を返す |
| `large_pages_to_spare` | 0 を返す(`reader.cpp:3451` は `want_large_pages` の量を決めるだけ) |
| `give_back_pages` | 何もしない |
| `populate_pages` | 何もしない |
| `release_pages` | 解放のみ |
| `memory_counts`, `memory_free`, `number_after`, `small_file` | 0 を返す(表示専用) |
| `lone_read`, `clock_rate` | 0 を返す(`main.cpp` の報告専用) |
| `Pool::spoil`, `DCHECK`, `is_row` | debug 専用 |
| SIMD 分岐とテキスト節 | 移植しない |
| `Map64` 一式 | 未使用。移植しなくてよい |

### 6.2 stub にしてはいけないもの(意味論、または迷うので意味論扱い)

- `reserve_pages`(0 初期化の確保)、`renew_pages`(0 に戻す)。
- `now_seconds`: `check.cpp` のスケジューリング(`g_alone_until` など)に使う。実時計にする。
- `CHECK_STACK` / `set_stack_limit` / `stack_exhausted`: decline を生む。
- 全ての上限値と `decline`。
- `ProbeBudget`: step 数の使い方を変えるので、step limit 付近の verdict に影響し得る。
- ハッシュ関数(`mix64` `hash*` `place` `hash_words` `which`)と表の容量・成長規則: 正しさには効かないが、直接写像キャッシュの追い出しが step 数を変える。同じ計算にするのが安全。`vec.h` 冒頭は「ハッシュ以外は 3 経路で同じ結果」と述べている。
- `bn_index` `mul_shifts` `mul_sparse` と `bn_shr_and` の疎経路: 値は同じになる高速化。ただし巨大数の実行時間に効くので残すことを勧める(省略しても値は変わらない)。
- `bn_gcd` の arena 入れ替え: メモリ量だけの工夫。残す。
- `Levels::answers`、`norm`、`sub_*` メモ: 結果は不変だが計算量に効く。残す。

---

## 7. 作業パッケージ(依存順)

行数は移植対象の概算。
「前提」は先に存在している必要があるもの。

| id | 範囲 | 行数 | 関数 | 前提 |
|---|---|---|---|---|
| base-1 | 型・定数・脱出・decline・スタック(base.h:14-104、base.cpp:12-52) | 約 140 | `LIKELY` `UNLIKELY` `attempt` `stack_below` `CHECK_STACK` `CHECK` `DCHECK` `leave` `decline` `bug` `stack_exhausted` `set_stack_limit` | なし |
| base-2 | メモリ: アロケータ、`Arena`、`Vec`、ページ配列(base.h:106-212、base.cpp:59-143, 235-337, 362-421) | 約 350 | `Vec::*` 全部、`Arena::*` 全部、`Pool::*` 6 個、`expect_large_file` `xmalloc` `xfree` `xrealloc` `page_size` `whole_pages` `reserve_pages` `release_pages` `renew_pages` `populate_pages` `give_back_pages` `work` `want_large_pages` | base-1 |
| base-3 | ハッシュと表(base.h:214-371、base.cpp:423-533) | 約 270 | `mix64` `hash2` `hash3` `load64` `load32` `mul_fold` `hash_bytes` `Map64::*`(任意) `GenMap::*` `IdTable::*` | base-1, base-2 |
| base-4 | vec plain 経路(vec.h:25-71, 90-245, 383-447) | 約 200 | `count` `mum` `collect8` `collect`×2 `spread` `hash_words` `same_words` `copy_words` `near` plain の `far_key` `near_key` `place` `is_key` `put_key` `keep` `kept` `which`。`make_collect` `make_spread` `make_shift` は不要の確認のみ。SIMD 行は対象外 | base-1, base-3 |
| base-5 | SHA-256 と指紋表(sha256.*、pins.inc) | 約 175 | `Sha256::*` `rotr` `compress` `round` + 表 39 行 | base-1 |
| base-6 | bignum limb 基本(bignum.h、bignum.cpp:1-164) | 約 210 | `bn_is_zero` `bn_fits_u64` `bn_low` `bn_eq` `bn_bytes` `bn_new` `bn_copy` `bn_trim` `add_n` `sub_n` `add_1` `sub_1` `mul_1` `addmul_1` `submul_1` `cmp_n` `mul_base` `kara_scratch` `kara` `lshift` | base-1, base-2 |
| base-7 | bignum 乗算の選択と除算(bignum.cpp:166-376) | 約 210 | `mul_shifts` `nonzero_limbs` `mul_sparse` `mul_any` `div128` `invert_limb` `div_preinv` `rshift` `divrem_1` `divrem` | base-6 |
| base-8 | bignum 構築と 10 進(bignum.cpp:378-521, 826-852) | 約 170 | `bn_from_u64` `bn_from_limbs` `bn_from_bytes_le` `dec_chunk` `dec_simple` `dec_split` `bn_from_decimal` `bn_cmp` `bn_bits` `bn_hash` `bn_to_decimal` | base-6, base-7, base-3 |
| base-9 | bignum 算術とビット演算(bignum.cpp:523-824) | 約 300 | `bn_add` `bn_sub` `bn_succ` `bn_pred` `bn_mul` `bn_divmod` `bn_div` `bn_mod` `gcd64` `bn_gcd` `bn_pow` `bn_shl` `bn_shr` `combine` `bn_and` `bn_index` `bn_shr_and` `bn_or` `bn_xor` | base-6, base-7, base-8 |
| base-10 | ストアの型、既知名、probe(store.h、wk.h、probe.h) | 約 400 | store.h の関数 20 個、`WK_NAMES` `X`×2、`ProbeBudget::*` | base-1, base-2, base-6(`BN` 型)。`G` `WK` の実体と宣言のみの関数は reader グループ |
| base-11 | 性能計測の stub と時計(base.cpp:145-233, 339-360) | 約 110 | `large_pages_ready` `number_after` `small_file` `memory_counts` `memory_free` `large_pages_to_spare` `now_seconds` `lone_read` `clock_rate` | base-1, base-10(`MemoryCounts`) |
| base-12 | 名前表(level.h:1-49、level.cpp:1-176) | 約 220 | `Names::ent` `Names::str`×2 `name_hash` `Names::reset` `grow` `add` `num` `priv` `with_prefix` `append_after` `append_index_after` `concat` `replace_prefix` `is_prefix_of` `cmp` `kfail` | base-1, base-2, base-3, base-10、reader の `find_name_str` `find_name_num` |
| base-13 | level の構築と代入(level.h:51-135、level.cpp:178-392) | 約 300 | `Levels::kind` `has_param` `depth` `succ` `param` `base` `offset` `add_offset` `instantiate` `init` `reset` `grow` `mk` `import` `is_explicit` `is_not_zero` `normalizes_to_zero` `mk_max` `mk_imax` `begin_subst` `subst` `undef_param` | base-12, base-2(`reserve_pages`) |
| base-14 | `Level.normalize`(level.cpp:394-503) | 約 110 | `ctor_rank` `norm_lt` `max_args` `normalize` `normalize_core` `acc` | base-13 |
| base-15 | Canonical 形、`is_equiv`、`geq`(level.cpp:505-828) | 約 320 | `CNode::empty` `Canon::*`(19 個) `is_equiv` `geq_go` `k` `geq` | base-12, base-13, base-14。整列と挿入ができる可変長配列 |

---

## 8. 曖昧点・要確認

1. FTLC の既定ターゲットで `__AVX2__` が定義されるかは未確認。参照実行と step 数まで比較するなら、比較対象のバイナリがどの経路でビルドされたかを確認すること(`vec.h` によれば結果の違いはハッシュだけ)。
2. 再帰深さの閾値(5.2)は移植先で決め直す必要がある。深い入力では C++ 版と decline / accept が分かれ得る。
3. `Names::add` は `NK_BIGNUM` の名前を export 側で検索しない(`with_prefix` の 98-100 行)。同じ綴りの局所 id が別にできる可能性があるが、挙動はそのまま写す。
4. `Map64` は未使用。移植するかは全体方針で決める。
5. `GenMap::slot` の返すポインタを、呼び出し側が次の挿入をまたいで保持していないかは、呼び出し側ファイルの担当が確認する。

---

## 9. 件数チェック

下の数は 3 節の表の行数(定義 1 個 = 1 行)。

| ファイル | 定義数 | うち移植対象外(SIMD) |
|---|---|---|
| `base.h` | 51 | 0 |
| `base.cpp` | 46 | 0 |
| `vec.h` | 71 | 50 |
| `store.h` | 20 | 0 |
| `bignum.h` | 5 | 0 |
| `bignum.cpp` | 55 | 0 |
| `level.h` | 11 | 0 |
| `level.cpp` | 58 | 0 |
| `wk.h` | 3 | 0 |
| `probe.h` | 4 | 0 |
| `sha256.h` | 4 | 0 |
| `sha256.cpp` | 6 | 0 |
| `pins.inc` | 0 | 0 |
| 合計 | 334 | 50 |
