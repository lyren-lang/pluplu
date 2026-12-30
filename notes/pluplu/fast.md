# pluplu fast kernel 棚卸し (fast.h, fast_eval.cpp, fast_whnf.cpp, fast_tc.cpp, fast_info.cpp, closed.cpp)

ソースは `.vendor/pluplu/src/`。
行番号はこのディレクトリの現物に対するもの。
`base.h`, `store.h`, `level.h`, `vec.h`, `bignum.h`, `prelude.h`, `probe.h`, `wk.h`, `check.cpp` は型と呼び出し関係の確認に読んだだけで、棚卸しの対象外である。

**移植の判断に直結する点(詳細は §8)**: fast kernel を「常に放棄」で stub しても、誤った受理は生じず、reject が依存することもない。
ただし accept が decline や事実上の非停止に変わり得るので、「遅くなるだけで verdict は同一」とは保証できない。

## 1. 目的と構成

### 1.1 ファイルごとの役割

| ファイル | 役割 |
|---|---|
| `fast.h` | `FK` の全型・全状態と inline 高速路(値アクセサ、eval の入口、行キャッシュ) |
| `fast_eval.cpp` | 値ストア(interning)、level、closure と frame、行の評価、初期化と reset |
| `fast_whnf.cpp` | weak head normal form: iota, quot, 射影, delta, Nat 演算, List 演算 |
| `fast_tc.cpp` | 型付けと定義的等価、予算付き推測、`check_decl` / `check_block` |
| `fast_info.cpp` | 簡約せず宣言の行だけから読む定数情報 (`CI_*`) と `row_is_prop` |
| `closed.cpp` | 閉じた Bool 比較専用の call-by-need 簡約器。独自ヒープとコピー GC を持つ |

fast kernel は「accepted」しか言えない。
値は「export の行 + 緩い変数の値」で、eval は展開しない(let だけ値を入れる)。
型検査は行を直接たどり、型は値になる。
関数の型は `V_PILAM`(関数の行の closure)で、抽象化(abstract)は一度も行わない。

### 1.2 1宣言の一生

1. `check.cpp:155` `check_by_kernels` → `fast_may_check` (`check.cpp:95-101`): `TK_DECL`、`!careful`、`SAFE`、`kind <= DK_OPAQUE`(axiom, def, thm, opaque)のときだけ対象。
2. `fast_accepts` (`check.cpp:146`) → `fast_try` (`check.cpp:134`)。単独実行中 (`g_alone`) は `first_try = 8192` 段で一度試し、超えて失敗したら他ワーカーを起こして同じ FK で再実行する。
3. `FK::check_decl` (`fast_tc.cpp:1681`)。
   - ストアが上限超なら `reset_session`、open 側だけ超なら `reset_open`。
   - per-decl 状態を初期化し、`attempt(g_escape, ...)` の中で以下を行う。
   - universe param 数 (<= 64) と重複の検査、`need_closed(type)`、`mk_sub(d->lps, mk_levels(canon))` で param を worker 固有の `canon` に改名。
   - axiom(と `kind > DK_OPAQUE`): `ensure_sort(typed<true>(type))` で終了。
   - それ以外: value の lambda と type の Pi の domain が同じ行である間は共通 frame で束縛子を開く (1719-1731)。残りの型を `check_type`、theorem なら sort が 0 に正規化されることを確認し、`check_row(value, expected)`。
4. 呼び出し連鎖の主な形: `check_row` → `check_fun` / `enter_lets` / `typed<true>` → `type_row` → `cached` → `type_miss` / `type_app` → `check_arg` → `match_arg` → `def_eq` → `def_eq_core` → `whnf_core` / `lazy_delta` → `unfold` → `eval`。
5. `why == null` なら受理。失敗ならストアが大きいとき `reset_session` して `false`。`check.cpp` は参照カーネル `K.check_task` に回す。

帰納ブロック: `fast_typed` (`check.cpp:150`, `g_ordered` のときのみ) → `check_block`。型、ctor、rec の順に「宣言された型が well typed か」だけを `check_decl` で見て、通った段数 0..3 を返し、参照カーネルがその分の型検査を省く。
ブロック内の未到達の宣言は `hidden_at/hidden_n` で `find` から隠す。

読み込み中の先行検査: `early_check` (`check.cpp:836`) / `early_block` (`check.cpp:813`)。`hidden_*` でそのレコード以降を隠し、`step_limit` を `EARLY_STEPS = 2^17` 以上の有限値にする。受理は `confirm_early` (`check.cpp:903`) が取り消し得る。

### 1.3 参照カーネルに渡る経路(放棄の全経路)

- `fast_fail(msg)`(一覧は §6.2)。
- step 予算超過 (`out_of_steps` → `fast_fail("step budget")`)。
- `decline(...)`(stack 枯渇 "recursion too deep"、bignum 過大、level が深すぎる、メモリ不足など)。`check_decl` の `attempt` が `g_escape` を張っているので、プロセスの decline ではなく放棄になる。
- `check_block` が 3 未満を返す(残りは参照カーネルが普通に検査)。
- そもそも対象外(quot、帰納ブロック本体、`careful`、unsafe/partial は参照側の扱い)。

## 2. 型と状態

### 2.1 定数 (`fast.h`)

| 名前 | 値 | 意味 |
|---|---|---|
| `V` (`u32`) | | 値 id = レコード開始位置(8 バイト単位)。0 は無し |
| tag `V_NONE`..`V_RUN` | 0..13 | NONE=0, PH=1, SORT=2, CONST=3, APP=4, PROJ=5, LAM=6, PI=7, PILAM=8, NAT=9, STR=10, BYTES=11, LOCAL=12, RUN=13 |
| `VF_BIG` | bit4 | `V_NAT` が大数(`VF_CORE` と同じ bit) |
| `VF_CORE/DELTA/NAT/FORMER` | bit4..7 | whnf_core 対象 / unfold 可 / native 数値関数 / 帰納型 |
| `VF_HEAD` | 4 bit の OR | 適用は head からこれを継承 |
| `VSUB_SHIFT`, `VSUB_MAX` | 8, 0xFFFFFF | `w` の上位 24bit: 引数個数 / field 番号 / 代入番号 / native op |
| `ID_BITS`, `ID_MASK` | 27 | id は 27bit |
| `OPEN` | 1<<26 | local を含む値の id の bit |
| `PH` | 4 | placeholder(読まれない変数の値) |
| `SPARE` | 8 | 配列末尾の先読み余裕 |
| `TY_CHECKED/PROOF/DATA/PROP/TYPE` | bit31..27 | `Val.ty` の上位の印 |
| `CI_ARGS`=48, `CI_SKIP` (bit0..47), `CI_ARITY_SHIFT`=48 (7bit), `CI_PROOF` 56, `CI_DATA` 57, `CI_PROP` 58, `CI_TYPE` 59, `CI_NATIVE` 60, `CI_KNOWN` 63 | | `const_info` の u64 |
| `LINE_SHIFT`=5, `BLOCK_LINES`=2^21, `BLOCK_BITS`=18, `NearLine::PLACES`=12 | | near 表の形 |
| `Q_FALSE/TRUE/UNDEF` | 0/1/2 | 3値 |
| `FK::UNCHECKED`, `FK::PART` | bit31 | キャッシュ値の印(型のみ / 値が行全体を示さない) |
| `KEY_VALUES`=12 | | loose キーの値数上限 |
| `RD_MASKS`=4, `RD_LISTED`=252, `RD_MOST`=2^13, `RD_MORE`=bit63 | | 広い読み集合 |
| `EQ_ALL`=2^17 | | この step 以降は等値ペアを全部記録 |
| `FIELD_ROWS`=1024, `CELL`=1<<32, `APP_INLINE`=22, `ARGS_INLINE`=24, `LARGE_UNITS`=2^18 | | |
| `NAT_MAX_SIZE`=128MiB, `MAX_FIELDS`=2^20 | whnf/tc に重複定義 | |
| `WHNF_SLACK`=4096, `WHNF_WAIT`=8192 | `fast_tc.cpp:25` | |
| `MAX_BINDERS`=64, `Class{UNKNOWN,PROP,DATA}` | `fast_info.cpp:19-21` | |

enum: `FK::Op` (`OP_NONE=0, ADD, SUB, MUL, POW, GCD, MOD, DIV, BEQ, BLE, LAND, LOR, XOR, SHL, SHR, SUCC, SIZE, GET`)、`FK::Kind{VALUE,TYPE,TYPE_CHECKED}`、`FK::Status{ST_CONTINUE,ST_UNKNOWN,ST_EQUAL,ST_DIFF}`。
`prelude.h` の `NatOp` は `OP_ADD=0` で始まり、同名だが 1 ずれる(§7)。

### 2.2 値の表現

レコードは 8 バイト単位の連続領域 `mem` 上にあり、`V` はその番号。
頭 24 バイト + 内容 k 語(1語=8バイト)で、次の id は `id + 3 + k`。
`mem` は仮想予約で、レコードは移動しない。

| offset | 欄 | 意味(union は tag で選ぶ。0 は未知) |
|---|---|---|
| 0 | `w` | tag(4bit) \| flags(bit4-7) \| 上位24bit |
| 4 | `ty` | 型の id(下位27bit) + `TY_*` |
| 8 | `core` / `dom` / `decl` | whnf_core 結果 / 束縛子の domain / `V_CONST` の宣言番号+1 |
| 12 | `corec` / `sub` / `pass` | cheap_proj 版 core / `V_CONST` の代入番号+1 / `V_LAM` の第2引数を捨てる先(PH=無し) |
| 16 | `whnf` / `cod` | whnf / 引数に依らない `inst` 結果 |
| 20 | `unf` / `done` | unfold 結果 / `V_PILAM` 検査済み=1 |
| 24 | `a`, `b` | 内容の最初の語。`rest(v)` は `&b`(offset 28)から |

| tag | `w` の上位 | `a` | `b` 以降 | 内容語数 |
|---|---|---|---|---|
| `V_PH` | - | - | - | id 4 に `w` だけ書く |
| `V_SORT` | 0 | level | 0 | 1 |
| `V_CONST` | native op(`VF_NAT` 時) | name | level list の LP offset。第2語 = `const_info` (u64) | 2 |
| `V_APP` | 引数個数 n。flags は head の `VF_HEAD` | head(APP にも LAM にもならない) | 引数を**後ろから順**に n 個。余りは0 | (n+2)/2 |
| `V_PROJ` | field 番号。`VF_CORE` | 構造体名 | 構造体の値 | 1 |
| `V_LAM`, `V_PI`, `V_RUN` | sub(行が `F_LPARAM` のときだけ) | 行 | 行が読む変数の値を**変数番号の昇順**に。0 詰め | (k+2)/2 |
| `V_PILAM` | 同上 | 関数の行 (`T_LAM`) | 同上 | 同上 |
| `V_NAT` | `VF_BIG` | 下位32 / `bigs` の添字 | 上位32 / 0 | 1 |
| `V_STR`, `V_BYTES` | 0 | `strs` の添字 | 0 | 1 |
| `V_LOCAL` | 0 | 同じ型で開いている local の数 k | 型の値 | 1 |

closure の行 `a` は、narrow 版 (`mk_closure`, `fast_eval.cpp:437-445`) では `first_copy(row)`、wide 版 (454) では元の `row`(そこまで読む行に copy は無い)。
捕捉値は copy 同士で同じ順序なので、復元 (`open_frame`) は `reads(a)` の bit に順に撒く。
wide 版の並びは「mask 0..3 (各 63 変数) の順、続けて `fars` の遠い変数の順」。

`V_RUN` は「13 個以上の変数を読む行」の結果置き場で、`core` に値(`PART` 付き)、`ty` に型(`UNCHECKED` 付き)を入れる。
ここでの `ty` は通常の型欄とは違う使い方をする (`fast.h:1001-1014`)。

### 2.3 Interning

- 2つの tier: `tier[0]` closed (id `[first, OPEN)`)、`tier[1]` open (`[OPEN+skip, 2^27)`)。tier は `newest`(構成要素の最大 id)が `>= OPEN` かで決まる。closed の `first` は 8(小さいファイルでは `LARGE_UNITS - 2^13`)。
- キー: `(w, 内容 k 語)`。`ty` などの記憶欄はキーに含まない。`k` は明示比較しないが、`w` と先頭語から一意に決まる。
- hash: `vec::hash_words(w, q, k)`。先頭 4 語は k に依らず読むので、k を超える部分は 0 でなければならない。4 語を超える分も混ぜる。
- 等値: `is_value` (`fast.h:439`): `w` 一致かつ k 語一致。
- 探索: `newest > PH` なら `near_lines[newest >> 5]`(12 スロット、tag byte = hash bit5-12、id に hash 下位 5bit を併記)。満杯なら hash で選ぶ block 行(4 倍ずつ拡大)、上限なら tier の開番地表。`newest <= PH`(葉の値)は最初から表。
- `V_CONST` だけは `(name, list)` のみで hash し、比較も先頭語と tag だけ (`mk_const_miss`)。flags, `const_info`, `decl` は初回作成時の `find` の結果で固定される。
- 移植上の要点: near 表は局所性のための最適化で、意味は「tier ごとの (w, 内容) → id の一意な写像」である。**構造が等しければ id が等しい**ことに全体が依存する。
- 「open な値のキーには環境が要る」という文言はソースに無い。該当する仕組みはこうだと解釈した: open な値は `V_LOCAL(k, 型)` を葉に持つので値だけで自己完結し、環境は不要。環境が要るのは**行**のキャッシュで、キーは「行(first copy) + その行が読む変数の値 + sub」である。
- id の再利用: `reset_open` / `reset_session` は `T.n = T.first` に戻すので、**id は再利用される**。したがって消える tier の id を保持する場所はすべて同時に消さなければならない(§2.6)。
- closed な値の記憶欄に open な値を入れてはならない (`keep`, `fast.h:415`)。

### 2.4 frame と緩い変数

- frame は値の連続列で、変数 i は `top[i]`。束縛子の下に入ると前に1個積む。適用の引数は後ろが先なので、引数列がそのまま呼ばれる本体の frame になる。
- `cx` (u64) = 下位32: universe 代入番号、上位32: frame のセル数。
- frame stack: `fbase..fend` (2^26 セル)、`fsp` は下向き。`need_cells` で残量検査。呼び出し側が `fsp` を保存・復元して回収する。
- `grow_frame(top, cx, more)`: `top == fsp` ならその場で延長、そうでなければ `top` の `cx>>32` セルをコピー。
- `open_frame(v, more, &cx)`: closure の捕捉値を読み集合の位置へ撒く。読まれない位置は未定義(debug では PH)。
- 変数の値の出所: 開いた束縛子は `V_LOCAL`(読まれないなら PH)、let は値(読まれないなら PH)、beta は引数。
- 読み集合: `reads(row)` は `Row.w` の 22bit + `hi` の 31bit。`HI_MORE` の行は `reads_far` → `wide_masks` / `wide_reads`(`RdSlot`、遠い変数は `fars` に `[個数, 昇順の番号...]`)。

### 2.5 struct 一覧

| 型 | 欄 |
|---|---|
| `Val` | §2.2 |
| `HTab` / `Slot` | `t, mask, count, base_cap` / `{h, id}`(id 0 = 空) |
| `NearLine` | `tag[12]`, `n`(下位4bit 使用数、bit4-8 block の log2 行数、bit9- 先頭行), `id[12]`(id \| hash<<27) |
| `Tier` | `tab, shift, mask, base_bits, count, grow_at, made, blocks, nblocks, first, n, lim, end` |
| `FastStats` | 統計 18 欄(移植は任意。`probes` 系も結果に影響しない) |
| `FK::Sub` | `{names(Decl の lps 配列), n, list}`。`subs[0]` は param 無し |
| `FK::Places` | 各キャッシュのサイズ(log2)/ `drop` は 64-log2 |
| `LvSlot` `{gid, sub, lv, used}`, `NamedSlot` `{key, val}`, `ListSlot` `{gl, sub, list}`, `ConstSlot` `{key, val}` | 直写キャッシュ |
| `Shut` | `{key=(row,sub), val, typ}` 緩い変数の無い行 |
| `Loose` | `key[14]` = 読む値(昇順, 最大12, 0詰め), [12]=first copy の行, [13]=sub / `val`, `typ`。64 バイト |
| `RdSlot` | `{m[4], row, far}`(`far==NONE`: 未知) |
| `FieldFn` / `FieldRow` | `{d, arity, sname, idx}` / `{d, sname, idx, row, arity:u16, lets:u16}` |
| `Unsettled` | `{t, s}` 引数が等しいか未決の呼び出しペア |
| `vec::Kept` / `vec::Key` | 待避したキー / 14 語のキー |
| closed: `Unknown`, `Id=u32`, `Kind`, `Cell{kind,x,env}` | 下表 |
| closed: `Numbers{Entry{value, moved, shift}, digits(Arena), table}` | BIG は `value >> shift` |
| closed: `Machine` | `k, space[2]/heap, numbers[2]/nums, stack, closed[128]{row,id}, list_row, prefix, indexing, try_ranges, used_range, large_numbers, depth, fuel=2^30, last, longer, late`。定数 `LIMIT=2^19, DIGITS=8Mi, MAX_BYTES=2^19` |

`Cell` の kind ごとの意味: `ROW` x=行, env / `FK_VALUE` x=V / `LAMBDA` x=本体行, env / `CTOR` x=ctor 名, env=フィールドの BIND 鎖(索引0が第1フィールド) / `NUM` x=u32 / `BIG` x=`nums->table` の添字 / `BIND` x=thunk, env=親 / `RANGE` x=n(区間 [0,n)) / `UNAVAILABLE` / `MOVED` x=移動先。
heap の 0 番は空環境。

### 2.6 状態の寿命・キャッシュ・消去

| 状態 | キー → 値 | 消える時点 |
|---|---|---|
| `tier[0]` 値と記憶欄 | (w,内容) → id | `reset_session` |
| `tier[1]` | 同上 | `reset_open` |
| `shut` | (row,sub) → val/typ | `clear_closed_caches`(reset_session, full_caches) |
| `named` | (first copy 行, sub) → 定数値 | 同上 |
| `cvc` | (name, list) → 定数値 | 同上 |
| `llc` | (export level list のアドレス, sub) → list | 同上 |
| `lvc` | (gid, sub) → level | 同上 |
| `loose` | 上記 14 語 → val/typ | `clear_open_caches`(reset_open, full_caches) |
| `eq_last` | pair_key → 同じキー | 同上 |
| `eq_yes[0]` / `[1]` | 等値ペア(closed/open) | reset_session / reset_open |
| `unit_like[0]` / `[1]` | 型 → bool | 同上 |
| `eq_no`, `eq_out` | 不一致ペア / 失敗時の予算 | `check_decl` 開始と `reset_open`。`eq_out` は `guess` と `guess_args` が共用 |
| `open_ty`, `lcount` | スコープ内 local の型 / 型ごとの数 | 同上 |
| `stk`, `far_stk` | 作業スタック | `check_decl` 開始(`stk` は reset_session でも) |
| `c_major` | rec 名 → 帰納型名 | reset_session |
| `wkv` | 既知定数 | reset_session |
| `LP`, `lt`, `subs`, `subt`, `bigs`, `bigt`, `strs`, `strt`, `arena`, `names`, `L`, `canon` | level list, 代入, リテラル | reset_session |
| `wide_seen` | row*2+value → 1 | reset_open |
| `sized_list`, `list_size` | 直近に長さを数えた list | reset_open(`list_size` は `sized_list` でガード) |
| `rds`, `fars` | 行 → 読み集合 | `forget_reads`(`check_decl` で `rd_count > 2^13`)。ファイルのみに依存 |
| `widths` | 行 → 幅 | 消されない(ファイルのみに依存) |
| `field_fns` | decl → FieldFn | 消されない(同上) |
| `field_rows` | (decl,sname,idx) → 行 | reset_session(`find` の可視性に依存) |
| `info_table` | decl → const_info | 全ワーカー共有。`forget_const_info(s)` のみ |
| per-decl スカラ | `steps, step_stop, step_hard, probing, cut, probe, run_out, fsp, eager_reduce, shown, rd_depth, why` | `check_decl` 開始 |
| その他 | `left_out`(単調増加), `tasks_seen`, `hidden_at/n` | - |

寿命の区分: per declaration(上の per-decl と eq_no 等)、per worker session(値ストアとキャッシュ、`closed_limit`/`open_limit` 超で reset)、frozen(export の `G`、`P`、`WK`、ファイルのみに依存する読み集合)。
mark/release するのは `arena`(`reduce_nat_op` 604-659、`is_nat_succ` 1273-1276: 新しい大数が登録されなければ解放)と `fsp`、`stk`(base を保存して戻す)、`open_ty`(`close_locals`)。
`Arena` の一括解放は `reset_session` のみ。
しきい値: `closed_limit=3<<20` 単位、`open_limit=3<<18`、`large=1<<23`、LP > 2^22 または subs > 2^20 でも reset。

## 3. 関数一覧(チェックリスト)

対象は定義を持つ関数・メソッド・テンプレート特殊化・名前付き lambda・関数形マクロ。
宣言のみ(`fast.h:124-133` などの prototype、`fast.h:913-918` の特殊化宣言、`fast_tc.cpp:359-360` の明示的インスタンス化)は定義側で数える。
引数に直接書かれた無名 lambda は親関数に含める。
「呼び出し」欄は主なものを挙げる(アクセサ `at/tag/rest/nargs/head` などの fast.h 内の小関数は省略)。

### 3.1 fast.h
| 名前 | 位置 | signature | 説明 | 他ファイル等の呼び出し | 変更する状態 |
|---|---|---|---|---|---|
| `HTab::added` | fast.h:145-147 | `FORCE_INLINE void added()` | 挿入後に count を増やし、半分を超えたら grow | HTab::grow (fast_eval) | HTab::count, t, mask |
| `Tier::used` | fast.h:179-179 | `u32 used() const` | 使用中ユニット数 n-first | - | - |
| `COUNT (macro)` | fast.h:185-185 | `#define COUNT(what) ((void)(what)++)` | PLU_COUNT ビルドのみ統計を加算 | - | 統計 |
| `FastStats::add` | fast.h:194-213 | `void add(const FastStats& o)` | 統計の加算 | - | FastStats 全欄 |
| `FK::spot` | fast.h:248-248 | `static FORCE_INLINE u64 spot(u64 key, u32 drop)` | Fibonacci ハッシュで直写キャッシュの添字 | - | - |
| `FK::under` | fast.h:263-263 | `static FORCE_INLINE u64 under(u32 row, u32 sub)` | (row, sub) を u64 キーに | - | - |
| `FK::named_place` | fast.h:264-264 | `FORCE_INLINE NamedSlot& named_place(u64 key) const` | named[] の場所 | - | - |
| `FK::list_place` | fast.h:265-267 | `FORCE_INLINE ListSlot& list_place(const u32* gl, u32 sub) const` | llc[] の場所(キーは level list のポインタ値と sub) | - | - |
| `FK::const_place` | fast.h:268-268 | `FORCE_INLINE ConstSlot& const_place(u64 key) const` | cvc[] の場所 | - | - |
| `FK::loose_place` | fast.h:283-285 | `FORCE_INLINE Loose& loose_place(const vec::Key& key) const` | loose[] の場所。place(key) & loose_mask はバイトオフセット | vec::place | - |
| `FK::steps_in_all` | fast.h:331-331 | `u64 steps_in_all() const` | min(step_limit, first_try) | - | - |
| `FK::totals` | fast.h:357-363 | `FastStats totals() const` | st にストアの現況を加えた統計 | - | - |
| `FK::is_id` | fast.h:375-378 | `bool is_id(V v) const` | (debug) 値 id の妥当性 | - | - |
| `FK::at` | fast.h:379-382 | `FORCE_INLINE Val& at(V v) const` | 値 id から Val& (mem + v*8) | - | (返り値経由で Val) |
| `FK::tag` | fast.h:383-383 | `FORCE_INLINE u32 tag(V v) const` | w の下位4bit | - | - |
| `FK::is_open` | fast.h:384-384 | `FORCE_INLINE static bool is_open(V v)` | OPEN ビット | - | - |
| `FK::is_const` | fast.h:385-385 | `FORCE_INLINE bool is_const(V v, u32 name) const` | 名前が name の V_CONST か | - | - |
| `FK::is_const0` | fast.h:386-388 | `FORCE_INLINE bool is_const0(V v, u32 name) const` | 同上かつ universe level なし | - | - |
| `FK::is_pi` | fast.h:389-389 | `FORCE_INLINE bool is_pi(V v) const` | V_PI または V_PILAM | - | - |
| `FK::head` | fast.h:390-390 | `FORCE_INLINE V head(V v) const` | 適用の head、他は自身 | - | - |
| `FK::nargs` | fast.h:391-391 | `FORCE_INLINE u32 nargs(V v) const` | 適用の引数個数、他は0 | - | - |
| `FK::rest` | fast.h:394-394 | `FORCE_INLINE const V* rest(V v) const` | レコード +28 バイト(b 以降): 引数(後ろが先)または捕捉値 | - | - |
| `FK::arg` | fast.h:395-398 | `FORCE_INLINE V arg(V v, u32 i) const` | 前から i 番目の引数 | - | - |
| `FK::lvls` | fast.h:400-403 | `FORCE_INLINE const u32* lvls(V c) const` | 定数の level list [n,l..] への LP 内ポインタ | - | - |
| `FK::info` | fast.h:404-407 | `FORCE_INLINE u64 info(V c) const` | 定数の const_info (レコード2語目) | load64 | - |
| `FK::decl_of` | fast.h:408-412 | `FORCE_INLINE const Decl* decl_of(V c) const` | 定数の Decl (decl は index+1) | - | - |
| `FK::keep` | fast.h:415-418 | `FORCE_INLINE V keep(V of, V known) const` | closed な値の記録に open な値が入るなら fail | fast_fail | - |
| `FK::two` | fast.h:433-433 | `static FORCE_INLINE u64 two(u32 a, u32 b)` | 2つの u32 を u64 に(a が下位) | - | - |
| `FK::intern1` | fast.h:434-437 | `V intern1(u32 w, u32 a, u32 b, V newest)` | 1語の内容を intern | intern (fast_eval) | 値ストア |
| `FK::is_value` | fast.h:439-444 | `FORCE_INLINE bool is_value(V id, u32 w, const u64* q, u32 k) const` | id のレコードが (w, q[0..k]) と一致するか。ty 等は比較しない | vec::same_words, load32, memcmp | - |
| `FK::mk_sort` | fast.h:451-451 | `V mk_sort(Lv l)` | level を normalize して V_SORT | Levels::normalize, intern | 値ストア |
| `FK::mk_const` | fast.h:452-457 | `FORCE_INLINE V mk_const(u32 name, u32 list)` | 定数値。cvc を引き、外れたら mk_const_miss | mk_const_miss (fast_eval) | (miss 側) |
| `FK::mk_app1` | fast.h:462-466 | `V mk_app1(V h, V a)` | 1引数適用 | mk_app (fast_eval) | 値ストア |
| `FK::mk_app2` | fast.h:467-472 | `V mk_app2(V h, V a, V b)` | 2引数適用(配列は後ろが先) | mk_app | 値ストア |
| `FK::closure_word` | fast.h:474-476 | `FORCE_INLINE static u32 closure_word(u32 t, u32 row, u64 cx)` | closure の w: tag と(行が level 変数を持てば)sub | if_flag | - |
| `FK::mk_lam` | fast.h:478-478 | `V mk_lam(u32 row, const V* top, u64 cx)` | V_LAM closure | mk_closure (fast_eval) | 値ストア |
| `FK::mk_proj` | fast.h:479-490 | `V mk_proj(u32 sname, u32 idx, V s)` | 射影。ctor 適用(データ)の射影は即フィールド、ほかは V_PROJ(VF_CORE) | reduce_proj_core (fast_whnf), intern | left_out, 値ストア |
| `FK::field` | fast.h:494-494 | `u32 field(V v) const` | V_PROJ の field index | - | - |
| `FK::mk_local` | fast.h:496-496 | `V mk_local(u32 k, V ty)` | 開いた束縛子 (k, 型)。必ず open 側 | intern | 値ストア |
| `FK::mk_nat` | fast.h:497-497 | `V mk_nat(u64 v)` | u64 の数値 | intern | 値ストア |
| `FK::nat_small` | fast.h:500-503 | `bool nat_small(V v) const` | VF_BIG でない | - | - |
| `FK::nat_u64` | fast.h:504-507 | `u64 nat_u64(V v) const` | 小さい数値の中身 | - | - |
| `FK::lit` | fast.h:509-512 | `const Str* lit(V v) const` | V_STR/V_BYTES の Str* | - | - |
| `FK::wk` | fast.h:513-516 | `V wk(u32 which, u32 name)` | level なし既知定数を wkv にメモ | mk_const | wkv |
| `FK::lvl_list` | fast.h:522-527 | `FORCE_INLINE u32 lvl_list(const u32* gl, u32 sub)` | export の level list を sub で具体化した list (llc) | lvl_list_miss (fast_eval) | (miss 側) |
| `FK::need_cells` | fast.h:533-535 | `FORCE_INLINE void need_cells(u64 k) const` | フレームスタック残量の検査 | fast_fail | - |
| `FK::reads0` | fast.h:544-544 | `FORCE_INLINE static bool reads0(u32 row)` | 行が変数0を読むか | node_sup | - |
| `FK::closed_row` | fast.h:547-547 | `FORCE_INLINE static bool closed_row(u32 row)` | 行の語だけで閉と分かるか | - | - |
| `FK::reads` | fast.h:548-554 | `FORCE_INLINE u64 reads(u32 row)` | 行が読む変数の bit 集合。bit63 は「63以上もある」 | reads_far (fast_eval) | (reads_far 側) |
| `FK::seen_wide` | fast.h:557-561 | `bool seen_wide(u32 row, bool value)` | 広い行の2回目かを wide_seen に記録(row*2+value) | GenMap::slot | wide_seen |
| `FK::need_closed` | fast.h:564-566 | `FORCE_INLINE void need_closed(u32 row)` | 緩い変数があれば fail | reads, fast_fail | - |
| `FK::far_list` | fast.h:572-575 | `const u32* far_list(const RdSlot& s) const` | RdSlot の遠い変数リスト(先頭が個数) | - | - |
| `FK::eval` | fast.h:585-597 | `FORCE_INLINE V eval(u32 row, const V* top, u64 cx)` | 行を値に。BVAR/定数/閉/開の高速路 | eval_const, eval_closed, eval_open | (下位) |
| `FK::eval_const` | fast.h:602-607 | `FORCE_INLINE V eval_const(u32 row, const Row& n, u64 cx)` | 定数行の値(named キャッシュ) | first_copy, eval_const_miss (fast_eval) | (miss 側) |
| `FK::shut_place` | fast.h:613-613 | `FORCE_INLINE Shut& shut_place(u64 key) const` | shut[] の場所 | - | - |
| `FK::known` | fast.h:615-618 | `FORCE_INLINE V known(u32 val)` | キャッシュ値の PART ビットを left_out に反映して剥がす | - | left_out |
| `FK::shut_take` | fast.h:620-625 | `FORCE_INLINE Shut& shut_take(u32 row, u32 sub) const` | shut の場所をこのキーのものにする(違えば消去) | - | shut |
| `FK::eval_closed` | fast.h:626-634 | `FORCE_INLINE V eval_closed(u32 row, u32 sub)` | 閉行の値(shut キャッシュ) | count_hit, eval_closed_miss (fast_eval) | left_out |
| `FK::fetch_decl` | fast.h:643-649 | `static FORCE_INLINE void fetch_decl(u32 row)` | prefetch のみ(移植不要) | __builtin_prefetch | - |
| `FK::eval_decl` | fast.h:651-655 | `V eval_decl(u32 row, u32 sub)` | 宣言の type/value/rule 行を空フレームで評価 | value (fast_eval) | (下位) |
| `FK::count_hit` | fast.h:670-670 | `FORCE_INLINE void count_hit()` | 統計 | COUNT | st.hits |
| `FK::mark<K>` | fast.h:673-675 | `template <Kind K> FORCE_INLINE u32 mark(u64 before) const` | キャッシュに付ける印: VALUE は PART, TYPE は UNCHECKED, TYPE_CHECKED は0 | - | - |
| `FK::is_binder` | fast.h:677-677 | `bool is_binder(V b) const` | V_LAM/V_PI/V_PILAM | - | - |
| `FK::dom` | fast.h:678-681 | `FORCE_INLINE V dom(V b)` | 束縛子の domain(遅延) | dom_miss (fast_eval) | Val.dom |
| `FK::body_row` | fast.h:683-686 | `FORCE_INLINE u32 body_row(V b) const` | 束縛子の本体の行 | - | - |
| `FK::body_reads0` | fast.h:687-687 | `FORCE_INLINE bool body_reads0(V b) const` | 本体が変数を読むか | - | - |
| `FK::find` | fast.h:693-699 | `const Decl* find(u32 name)` | 名前から安全な宣言。hidden 範囲は見えない(符号なし比較) | G.decl_at | - |
| `FK::get` | fast.h:700-704 | `const Decl* get(u32 name)` | find、なければ fail | fast_fail | - |
| `FK::tick` | fast.h:705-707 | `FORCE_INLINE void tick()` | steps++、step_hard 超過で out_of_steps | out_of_steps (fast_eval) | steps |
| `FK::spent` | fast.h:709-709 | `FORCE_INLINE bool spent() const` | 推測の予算切れか(steps > step_stop) | - | - |
| `FK::may_core` | fast.h:712-715 | `FORCE_INLINE bool may_core(V v) const` | 未簡約があり得るか(V_PROJ か VF_CORE の適用、bit 演算) | - | - |
| `FK::whnf_core` | fast.h:716-720 | `FORCE_INLINE V whnf_core(V v, bool cheap_proj = false)` | Lean whnf_core。core/corec キャッシュ | whnf_core_miss (fast_whnf) | (miss 側) |
| `FK::may_unfold` | fast.h:724-724 | `FORCE_INLINE bool may_unfold(V v) const` | VF_DELTA | - | - |
| `FK::is_delta` | fast.h:726-726 | `const Decl* is_delta(V v) const` | delta できるなら Decl (Lean is_delta) | - | - |
| `FK::field_fn` | fast.h:733-737 | `FORCE_INLINE const FieldFn& field_fn(const Decl* d)` | 「引数の射影だけ」の定義かの直写キャッシュ(512) | find_field_fn (fast_whnf) | field_fns |
| `FK::field_row` | fast.h:747-752 | `FORCE_INLINE const FieldRow& field_row(const Decl* d, u32 sname, u32 idx)` | インスタンス定義内のフィールド行の直写キャッシュ(1024) | find_field_row (fast_whnf) | field_rows, field_rows_used |
| `FK::is_field_call` | fast.h:755-759 | `FORCE_INLINE bool is_field_call(V v)` | field 関数の飽和呼び出しか | field_fn | field_fns |
| `FK::is_nat_op` | fast.h:770-770 | `bool is_nat_op(V v) const` | native 数値関数の2引数適用 | - | - |
| `FK::reduce_nat` | fast.h:771-771 | `FORCE_INLINE bool reduce_nat(V v, V* out)` | Lean reduce_nat の入口 | reduce_nat_op (fast_whnf) | (下位) |
| `FK::is_nat_lit_ext` | fast.h:773-773 | `bool is_nat_lit_ext(V v)` | 数値リテラルか Nat.zero | is_const0 | - |
| `FK::type_of` | fast.h:780-783 | `FORCE_INLINE V type_of(V v)` | well-typed な値の型(Val.ty)。Lean infer_type | type_of_miss (fast_tc) | (miss 側) |
| `FK::type_row<CHK> (3引数)` | fast.h:790-793 | `template <bool CHK> FORCE_INLINE V type_row(u32 row, const V* top, u64 cx)` | wait を自前で持つ版 | vec::Kept | (下位) |
| `FK::type_row<CHK> (4引数)` | fast.h:794-805 | `template <bool CHK> FORCE_INLINE V type_row(u32 row, const V* top, u64 cx, vec::Kept& wait)` | 行の型。CHK なら検査も(Lean infer_type_core) | type_of, eval_const, type_closed, type_open (fast_tc) | (下位) |
| `FK::skip_args` | fast.h:842-847 | `FORCE_INLINE u64 skip_args(V v) const` | 定数適用で比較不要な引数の mask (const_info) | info | - |
| `FK::skipped` | fast.h:849-852 | `FORCE_INLINE static bool skipped(u64 skip, u32 n, u32 i)` | 後ろから i 番目が skip 対象か | - | - |
| `FK::is_nat_zero` | fast.h:904-906 | `bool is_nat_zero(V v)` | Nat.zero か数値0 | - | - |
| `FK_CHECK_STACK (macro)` | fast.h:910-911 | `#define FK_CHECK_STACK()` | FK のスレッドの stack_limit を超えたら stack_exhausted | stack_below, stack_exhausted (base) | - |
| `FK::cached_value` | fast.h:923-940 | `FORCE_INLINE V FK::cached_value(u32 row, const V* top, u64 cx)` | 開いた非関数行の値。loose キャッシュ(近いキー) | vec::near/near_key/is_key/put_key, first_copy, cached_far, value_miss (fast_eval) | loose, left_out |
| `FK::cached<K>` | fast.h:944-960 | `template <FK::Kind K> V FK::cached(u32 row, const V* top, u64 cx, vec::Kept& wait)` | 同じく型(TYPE/TYPE_CHECKED)。キーは Kept に退避 | vec::near_key/is_key/keep, cached_far, cached_miss | loose (cached_miss 経由) |
| `FK::cached_miss<K> (汎用)` | fast.h:962-968 | `template <FK::Kind K> NOINLINE V FK::cached_miss(u32 row, const V* top, u64 cx, Loose* e, const vec::Kept& wait)` | miss<K> を計算し loose に書く | miss<K> (fast_eval/fast_tc), vec::kept/put_key | loose |
| `FK::cached_far<K>` | fast.h:972-998 | `template <FK::Kind K> NOINLINE V FK::cached_far(u32 row, const V* top, u64 cx)` | 読む変数が離れている/多い/0個の行。初回の広い行は計算だけ | seen_wide, reads, miss<K>, vec::far_key/near_key, value_miss, cached_miss, cached_run | loose, wide_seen, left_out |
| `FK::cached_run<K>` | fast.h:1001-1014 | `template <FK::Kind K> NOINLINE V FK::cached_run(u32 row, const V* top, u64 cx)` | 13変数以上: V_RUN レコードの core(値)/ty(型)をキャッシュに使う | mk_closure, miss<K>, keep | V_RUN の Val.core/ty, left_out |

### 3.2 fast_eval.cpp
| 名前 | 位置 | signature | 説明 | 他ファイル等の呼び出し | 変更する状態 |
|---|---|---|---|---|---|
| `fast_fail` | fast_eval.cpp:6-6 | `void fast_fail(const char* why) noexcept` | 高速カーネルの放棄。g_escape へ脱出 | leave (base) | (非局所脱出) |
| `FK::out_of_steps` | fast_eval.cpp:8-11 | `void FK::out_of_steps() noexcept` | steps_in_all 超過なら fail、そうでなければ run_out へ "budget" 脱出 | leave | (非局所脱出) |
| `FastStats::print` | fast_eval.cpp:13-23 | `void FastStats::print() const` | -v の統計出力 | fprintf | - |
| `λ M (print 内)` | fast_eval.cpp:14-14 | `auto M = [](u64 x)` | 百万単位に換算 | - | - |
| `HTab::init` | fast_eval.cpp:28-34 | `void HTab::init(u32 cap_pow2)` | 表の確保と消去 | xmalloc | HTab |
| `HTab::clear` | fast_eval.cpp:36-44 | `void HTab::clear()` | 消去。4倍超に育っていたら作り直し | xfree | HTab |
| `HTab::grow` | fast_eval.cpp:46-61 | `void HTab::grow()` | 倍に再ハッシュ。2^30 で fail | xmalloc, xfree, fast_fail | HTab |
| `hstep` | fast_eval.cpp:63-66 | `static FORCE_INLINE u64 hstep(u64 h, u64 x)` | ハッシュ混合1段(u64 wrap) | - | - |
| `hfin` | fast_eval.cpp:67-70 | `static FORCE_INLINE u32 hfin(u64 h)` | ハッシュ仕上げ | - | - |
| `FK::words` | fast_eval.cpp:81-98 | `u32 FK::words(V v)` | レコードの内容語数(8バイト単位) | reads, wide_reads, far_list, popcount | (wide_reads が rds/fars) |
| `tab_init` | fast_eval.cpp:100-107 | `static void tab_init(Tier& T, u32 bits)` | Tier のハッシュ表を作る(grow_at=5/8) | xmalloc | Tier.tab/shift/mask/count/grow_at |
| `FK::grow_tab` | fast_eval.cpp:109-127 | `void FK::grow_tab(Tier& T)` | 表を倍にし hash_of で再挿入。2^30 で fail | hash_of, xfree, G.nodes.fetch | Tier.tab ほか |
| `λ ahead (grow_tab 内)` | fast_eval.cpp:118-118 | `const auto ahead = [&](u32 i)` | prefetch 用 | - | - |
| `lines_between` | fast_eval.cpp:131-133 | `static size_t lines_between(u32 from, u32 to)` | near 行が何本必要か | - | - |
| `FK::clear_tier` | fast_eval.cpp:135-164 | `void FK::clear_tier(Tier& T)` | ストアを空に(id は first から再利用) | renew_pages (base), tab_init, xfree | near_lines, mem, Tier |
| `FK::more_room` | fast_eval.cpp:169-180 | `NOINLINE void FK::more_room(Tier& T, u32 units)` | 次の 2MB を確保。大きくなれば full_caches。end 超過で fail | large_pages, full_caches, populate_pages | Tier.lim, drop, caches |
| `FK::add_value` | fast_eval.cpp:184-196 | `FORCE_INLINE V FK::add_value(Tier& T, u32 w, const u64* q, u32 k)` | 新レコード追加(頭24B + 4語は常にコピー) | more_room, vec::copy_words | Tier.n/made, mem |
| `FK::find_near` | fast_eval.cpp:200-208 | `FORCE_INLINE V FK::find_near(const NearLine& L, u32 h, u32 w, const u64* q, u32 k) const` | near 行内検索(tag byte 一致 → id の上位5bit → is_value) | vec::which, is_value | - |
| `FK::put_near` | fast_eval.cpp:209-213 | `FORCE_INLINE void FK::put_near(NearLine& L, u32 h, V id)` | near 行へ追加 | - | NearLine |
| `block_line` | fast_eval.cpp:214-216 | `static FORCE_INLINE NearLine& block_line(Tier& T, u32 n, u32 h)` | block 内の行をハッシュで選ぶ | - | - |
| `FK::intern_here` | fast_eval.cpp:218-228 | `FORCE_INLINE V FK::intern_here(u32 w, const u64* q, u32 k, V newest)` | intern 本体。tier は newest>=OPEN、子があれば near 行、無ければ表 | vec::hash_words, intern_far, intern_block, add_value | 値ストア |
| `FK::intern` | fast_eval.cpp:229-229 | `V FK::intern(u32 w, const u64* q, u32 k, V newest)` | 非 inline 版 | intern_here | 値ストア |
| `FK::intern_block` | fast_eval.cpp:231-244 | `NOINLINE V FK::intern_block(Tier& T, NearLine& L, u32 h, u32 w, const u64* q, u32 k)` | 行が満杯: block を探し、足りなければ拡大/表へ | larger_block, intern_far, add_value | T.blocks, NearLine |
| `FK::larger_block` | fast_eval.cpp:247-264 | `NOINLINE bool FK::larger_block(Tier& T, NearLine& L)` | 4倍の block に移し替え。上限で false | hash_of, put_near | T.blocks, T.nblocks, NearLine.n |
| `FK::intern_far` | fast_eval.cpp:266-276 | `NOINLINE V FK::intern_far(Tier& T, u32 h, u32 w, const u64* q, u32 k)` | Tier の開番地表(線形探索) | is_value, add_value, put_far | Tier.tab |
| `FK::put_far` | fast_eval.cpp:277-281 | `V FK::put_far(Tier& T, u32 i, u32 hbits, V id)` | 表へ登録し必要なら grow | grow_tab | Tier.tab/count |
| `may_be_native` | fast_eval.cpp:285-292 | `bool may_be_native(u32 name)` | 名前が native 候補か(prelude の可否は見ない) | WK | - |
| `native_op` | fast_eval.cpp:293-304 | `static u32 native_op(u32 name)` | prelude が認めた FK::Op 番号(NatOp と 1 ずれる) | P.op (prelude.h) | - |
| `const_hash` | fast_eval.cpp:309-312 | `static FORCE_INLINE u32 const_hash(u64 name_list)` | V_CONST は (name,list) だけでハッシュ | vec::hash_words | - |
| `FK::hash_of` | fast_eval.cpp:313-321 | `u32 FK::hash_of(V v)` | レコードの再ハッシュ | words, const_hash, vec::hash_words | - |
| `FK::mk_const_miss` | fast_eval.cpp:324-362 | `V FK::mk_const_miss(u32 name, u32 list)` | (name,list) の定数値を探すか作る。flags と const_info と decl を付ける | G.decl_at, fetch_const_info/const_info (fast_info), find, native_op | cvc, Tier[0], Val.decl |
| `FK::eval_const_miss` | fast_eval.cpp:363-368 | `NOINLINE V FK::eval_const_miss(u32 row, u32 sub)` | 定数行: level を具体化して mk_const、named へ | const_levels, lvl_list, mk_const | named |
| `FK::mk_app` | fast_eval.cpp:372-376 | `V FK::mk_app(V h, const V* as, u32 n)` | 適用を作る。head が V_LAM なら beta (apply) | apply (fast_whnf) | 値ストア |
| `FK::mk_app_value` | fast_eval.cpp:379-421 | `NOINLINE V FK::mk_app_value(V h, const V* as, u32 n)` | 平坦化して intern (引数は後ろが先) | need_cells, intern | fsp(一時), 値ストア |
| `FK::mk_app_fwd` | fast_eval.cpp:423-431 | `V FK::mk_app_fwd(V h, const V* as, u32 n)` | 前から順の引数配列で mk_app | need_cells, mk_app | fsp |
| `FK::mk_closure` | fast_eval.cpp:434-464 | `V FK::mk_closure(u32 t, u32 row, const V* top, u64 cx)` | 行が読む値だけを集めて closure/V_RUN を intern | reads, first_copy, vec::collect, wide_reads, intern | gathered, fsp, rds |
| `FK::mk_nat_bn` | fast_eval.cpp:466-480 | `V FK::mk_nat_bn(const BN* b)` | 大数リテラル(内容で dedup) | bn_fits_u64/bn_hash/bn_eq (bignum), mk_nat | bigs, bigt |
| `FK::mk_lit` | fast_eval.cpp:482-498 | `V FK::mk_lit(u32 t, const Str* s)` | 文字列/バイト列リテラル(内容で dedup) | hash_bytes, memcmp | strs, strt |
| `FK::nat_bn` | fast_eval.cpp:500-503 | `const BN* FK::nat_bn(V v)` | 数値を BN* に(小は arena 確保) | bn_from_u64 | arena |
| `FK::mk_levels` | fast_eval.cpp:508-538 | `u32 FK::mk_levels(const Lv* ls, u32 n)` | level list を hash-cons。ls が LP 内を指す場合に対処 | hstep, hfin, Vec::reserve | LP, lt |
| `FK::mk_sub` | fast_eval.cpp:540-561 | `u32 FK::mk_sub(const u32* pnames, u32 n, u32 list)` | (param 名配列, level list) を代入番号に | fast_fail | subs, subt |
| `FK::lvl` | fast_eval.cpp:563-589 | `Lv FK::lvl(u32 gid, u32 sub)` | export level を代入 sub で具体化し normalize (lvc) | Levels::import/normalize/instantiate/undef_param (level.cpp) | lvc, L |
| `FK::lvl_list_miss` | fast_eval.cpp:591-605 | `NOINLINE u32 FK::lvl_list_miss(const u32* gl, u32 sub)` | level list を1個ずつ lvl して mk_levels | lvl, mk_levels | llc, LP |
| `FK::sub_of` | fast_eval.cpp:607-616 | `u32 FK::sub_of(V c)` | 定数の level を宣言の param への代入番号に(Val.sub に+1で記憶) | mk_sub | Val.sub |
| `FK::frame_width` | fast_eval.cpp:626-663 | `u32 FK::frame_width(u32 row)` | HI_MORE の行の最大緩変数+1 | reads, widths (GenMap) | widths |
| `λ part (frame_width 内)` | fast_eval.cpp:635-638 | `auto part = [&](u32 child, u32 under)` | 子の幅を束縛深さ分引いて max | frame_width | width |
| `wide_place` | fast_eval.cpp:667-670 | `static FORCE_INLINE u32 wide_place(u32 row, u32 mask)` | rds の添字(16行ごとに隣接) | row_at | - |
| `FK::find_wide` | fast_eval.cpp:671-675 | `FORCE_INLINE FK::RdSlot* FK::find_wide(u32 row) const` | rds 検索(row==NONE が空) | - | - |
| `FK::forget_reads` | fast_eval.cpp:676-685 | `void FK::forget_reads()` | rds と fars を全消去 | xfree, xmalloc | rds, rd_mask, rd_count, fars |
| `FK::put_wide` | fast_eval.cpp:686-710 | `const FK::RdSlot* FK::put_wide(const RdSlot& s)` | rds に登録/上書き(rehash あり) | find_wide, wide_place | rds, rd_mask, rd_count |
| `FK::reads_far` | fast_eval.cpp:712-717 | `u64 FK::reads_far(u32 row)` | bit63 付き読み集合を返す | wide_masks, frame_width, wide_reads | rds |
| `leave_binder` | fast_eval.cpp:720-722 | `static FORCE_INLINE void leave_binder(u64* m, u32 n)` | 63bit mask 列を1束縛子分シフト | - | 引数 |
| `link_masks` | fast_eval.cpp:724-727 | `static FORCE_INLINE void link_masks(u64* m, u32 n)` | 後続があれば bit63 を立てる | - | 引数 |
| `FK::wide_masks` | fast_eval.cpp:731-773 | `const FK::RdSlot* FK::wide_masks(u32 row)` | HI_MORE 行の固定長 mask。深さ1000/範囲外は far=NONE | wide_masks(再帰), put_wide | rds, rd_depth |
| `λ add (wide_masks 内)` | fast_eval.cpp:737-754 | `auto add = [&](u32 r, u32 under)` | 子の読み集合を合成 | wide_masks, leave_binder | s, known |
| `FK::wide_reads` | fast_eval.cpp:776-844 | `const FK::RdSlot* FK::wide_reads(u32 row)` | far リストも含む完全な読み集合 | find_wide, put_wide | rds, fars, far_stk, far_part, far_both |
| `λ add (wide_reads 内)` | fast_eval.cpp:783-819 | `auto add = [&](u32 r, u32 under)` | 子の集合をマージ(far はソート済み併合) | wide_reads, leave_binder | s, far_stk, far_part, far_both |
| `FK::grow_frame` | fast_eval.cpp:849-861 | `V* FK::grow_frame(const V* top, u64 cx, u32 more)` | frame の前に more セル確保(top==fsp なら in place、否ならコピー) | need_cells | fsp |
| `FK::open_frame` | fast_eval.cpp:863-897 | `V* FK::open_frame(V v, u32 more, u64* cx)` | closure の捕捉値をフレームに展開 | reads, wide_reads, vec::spread, need_cells | fsp, *cx |
| `FK::eval_closed_miss` | fast_eval.cpp:904-909 | `NOINLINE V FK::eval_closed_miss(u32 row, u32 sub)` | 閉行を評価し shut へ | eval_miss, shut_take | shut |
| `FK::eval_open` | fast_eval.cpp:911-915 | `V FK::eval_open(u32 row, const V* top, u64 cx)` | 開行: LAM/PI は closure、他は cached_value | mk_closure, cached_value | - |
| `FK::value` | fast_eval.cpp:917-919 | `NOINLINE V FK::value(u32 row, const V* top, u64 cx)` | eval の非 inline 版 | eval | - |
| `FK::miss<VALUE>` | fast_eval.cpp:921-921 | `template <> V FK::miss<FK::VALUE>(u32 row, const V* top, u64 cx)` | cache miss の値版 | eval_miss | - |
| `row_tag` | fast_eval.cpp:923-923 | `static FORCE_INLINE u32 row_tag(u32 row)` | 行の tag | - | - |
| `FK::eval_miss` | fast_eval.cpp:925-946 | `V FK::eval_miss(u32 row, const V* top, u64 cx)` | tag 別の評価。steps++ (tick でない) | lvl, mk_sort, eval_const, mk_lam, mk_closure, eval_let, mk_proj, mk_nat(_bn), mk_lit | steps, st.evals |
| `FK::eval_app` | fast_eval.cpp:948-984 | `FORCE_INLINE V FK::eval_app(u32 row, const V* top, u64 cx)` | 適用 spine を後ろから評価し直接 intern。長いと eval_app_long | eval, mk_app, intern_here | 値ストア |
| `FK::is_entry` | fast_eval.cpp:987-990 | `bool FK::is_entry(const Loose& e, u32 row, const V* top, u64 cx)` | (PLU_DEBUG) entry の鍵検査 | vec::far_key/is_key | - |
| `FK::value_miss` | fast_eval.cpp:996-1012 | `NOINLINE V FK::value_miss(u32 row, const V* top, u64 cx, Loose* e)` | cached_value の miss。entry の val が空なら書く | eval_app, eval_miss, mark | steps, loose entry |
| `FK::eval_app_long` | fast_eval.cpp:1014-1029 | `NOINLINE V FK::eval_app_long(u32 row, const V* top, u64 cx)` | 任意長の適用 | value, mk_app, need_cells | fsp |
| `FK::eval_let` | fast_eval.cpp:1031-1056 | `V FK::eval_let(u32 row, const V* top, u64 cx)` | let 列: 値をフレームに(未使用は PH) | grow_frame, eval_miss, value | left_out, fsp |
| `FK::eval_call` | fast_eval.cpp:1058-1068 | `V FK::eval_call(u32 row, u32 sub, const V* as, u32 n, u32* used)` | 宣言の lambda 列に引数を渡して本体を評価 | need_closed, eval | *used |
| `FK::dom_miss` | fast_eval.cpp:1070-1078 | `V FK::dom_miss(V b)` | closure の domain を評価し Val.dom へ | open_frame, value, keep | Val.dom |
| `FK::inst` | fast_eval.cpp:1080-1093 | `V FK::inst(V b, V x)` | 束縛子値に x を代入(Lean instantiate 相当)。V_PILAM は本体の型 | open_frame, typed<false> (fast_tc), value, keep | Val.cod, fsp |
| `FK::large_pages` | fast_eval.cpp:1098-1103 | `void FK::large_pages()` | huge page 要求(移植不要) | want_large_pages | modest |
| `FK::init` | fast_eval.cpp:1105-1193 | `void FK::init()` | 予約メモリ、表、キャッシュ、上限値、環境変数 | Levels::init, reserve_pages, HTab::init, set_places, reset_session | FK ほぼ全欄 |
| `FK::start_over` | fast_eval.cpp:1195-1199 | `void FK::start_over()` | 別スレッド/宣言集合変更後の再初期化 | reset_session | stack_limit, hidden_* |
| `FK::full_caches` | fast_eval.cpp:1205-1211 | `void FK::full_caches()` | キャッシュを最大化(変わるなら全消去) | set_places, clear_* | drop, loose_mask, caches |
| `FK::set_places` | fast_eval.cpp:1213-1217 | `void FK::set_places(u32 most)` | 各キャッシュの場所数を min(full,most) に | - | drop, loose_mask |
| `λ bits (set_places 内)` | fast_eval.cpp:1214-1214 | `auto bits = [&](u32 all)` | 64-log2 場所数 | - | - |
| `FK::clear_open_caches` | fast_eval.cpp:1218-1221 | `void FK::clear_open_caches()` | eq_last を0、loose を 0xFF で消去 | memset | eq_last, loose |
| `FK::clear_closed_caches` | fast_eval.cpp:1222-1228 | `void FK::clear_closed_caches()` | shut/named/cvc を 0xFF、lvc/llc を0 | memset | shut, lvc, llc, named, cvc |
| `FK::reset_open` | fast_eval.cpp:1230-1246 | `void FK::reset_open()` | open ストアとそれを指すものを全破棄 | clear_tier, clear_open_caches, GenMap::clear | tier[1], eq_yes[1], unit_like[1], eq_no, eq_out, open_ty, lcount, wide_seen, sized_list, st |
| `FK::reset_session` | fast_eval.cpp:1248-1284 | `void FK::reset_session()` | 全破棄して LP[0], subs[0], canon(64個の private param) を作り直す | reset_open, clear_tier, Arena/Names/Levels::reset | tier[0], arena, names, L, LP, lt, subs, subt, bigs, strs, eq_yes[0], unit_like[0], c_major, stk, closed caches, field_rows, wkv, canon |

### 3.3 fast_whnf.cpp
| 名前 | 位置 | signature | 説明 | 他ファイル等の呼び出し | 変更する状態 |
|---|---|---|---|---|---|
| `nat_size_in_bytes` | fast_whnf.cpp:8-8 | `static FORCE_INLINE u64 nat_size_in_bytes(const BN* b)` | BN のバイト数(0 は8) | - | - |
| `WKV (macro)` | fast_whnf.cpp:14-14 | `#define WKV(id) wk(WKI_##id, WK.id)` | wk(WKI_x, WK.x) | wk | wkv |
| `FK::nat_lit_to_ctor` | fast_whnf.cpp:19-26 | `V FK::nat_lit_to_ctor(V v)` | 数値を Nat.zero / Nat.succ 適用に (Lean nat_lit_to_constructor) | bn_pred, mk_app1, mk_nat(_bn) | arena, bigs |
| `FK::string_lit_to_ctor` | fast_whnf.cpp:29-52 | `V FK::string_lit_to_ctor(V v)` | String.ofList [Char.ofNat..]。UTF-8 を後ろから復号 | mk_levels, mk_const, mk_app1/2 | 値ストア |
| `FK::byte_array_lit_data` | fast_whnf.cpp:54-68 | `V FK::byte_array_lit_data(V v)` | Array.mk (List UInt8) | mk_levels, mk_const, mk_app1/2 | 値ストア |
| `FK::major_induct` | fast_whnf.cpp:74-94 | `u32 FK::major_induct(const Decl* rec)` | recursor の major premise の帰納型名(型の行を読む) | GenMap::find/put | c_major |
| `FK::to_ctor_when_K` | fast_whnf.cpp:96-114 | `V FK::to_ctor_when_K(const Decl* induct, u32 nparams, V e)` | K-like: major を唯一の ctor に (Lean to_cnstr_when_K) | type_of, def_eq (fast_tc), mk_const, mk_app, out_of_steps | 値ストア |
| `FK::to_ctor_when_structure` | fast_whnf.cpp:116-149 | `V FK::to_ctor_when_structure(const Decl* induct, const Decl* rec, V e)` | 構造体 eta で major を展開 (Lean to_cnstr_when_structure)。format<32 は Prop を除外 | type_of (fast_tc), mk_proj, mk_app, get | stk |
| `FK::nat_translation` | fast_whnf.cpp:154-186 | `bool FK::nat_translation(V fn, V a, V* out)` | lambda x => f (f x) の塔を加算に短絡 | whnf_core, open_local/close_locals (fast_tc), inst, whnf, unfold, mk_app2 | open_ty, lcount, *out |
| `FK::ind_reduce` | fast_whnf.cpp:188-248 | `bool FK::ind_reduce(V v, bool cheap_proj, V* out)` | iota 簡約 (Lean inductive_reduce_rec) | major_induct, to_ctor_when_K/structure, is_proof (fast_tc), whnf, eval_call, sub_of, nat_translation, mk_app | fsp |
| `FK::quot_reduce` | fast_whnf.cpp:250-270 | `bool FK::quot_reduce(V v, V* out)` | Quot.lift/ind (Lean quot_reduce_rec) | whnf, mk_app1, mk_app | *out |
| `FK::reduce_rec` | fast_whnf.cpp:273-278 | `bool FK::reduce_rec(V v, bool cheap_proj, V* out)` | quot_init なら quot、次に iota (Lean reduce_recursor) | quot_reduce, ind_reduce | *out |
| `FK::reduce_proj_core` | fast_whnf.cpp:280-316 | `bool FK::reduce_proj_core(V c, u32 sname, u32 idx, V* out)` | ctor 適用/リテラルからフィールド (Lean reduce_proj_core) | whnf, string_lit_to_ctor, byte_array_lit_data, mk_lit, decl_of | *out |
| `dropping_second` | fast_whnf.cpp:326-356 | `static NOINLINE V dropping_second(FK& k, V f)` | 第2引数を捨てる wrapper closure の連鎖を辿り pass に記録 | reads, reads0, rest, tick, keep, vec::count | Val.pass, stk |
| `FK::apply` | fast_whnf.cpp:359-401 | `V FK::apply(V f, const V* as, u32 n)` | beta: closure に引数(後ろが先)。可視な beta は frame 延長 | tick, dropping_second, open_frame, grow_frame, value, eval, mk_app | left_out, fsp, steps |
| `FK::whnf_core_miss` | fast_whnf.cpp:403-442 | `NOINLINE V FK::whnf_core_miss(V v0, bool cheap_proj)` | Lean whnf_core のループ(proj, iota/quot, proj head)。結果を core/corec へ | reduce_proj_core, read_field, whnf_core, reduce_rec, mk_app, keep | Val.core/corec, steps |
| `FK::find_field_fn` | fast_whnf.cpp:447-459 | `void FK::find_field_fn(FieldFn& f, const Decl* d)` | 定義が fun .. s => s.i の形か判定 | closed_row | FieldFn |
| `FK::unfold` | fast_whnf.cpp:461-516 | `bool FK::unfold(V v, V* out)` | delta+beta (Lean unfold_definition)。開いた Nat.add の 0 の特別扱い、field call | is_nat_zero, whnf, eval_decl, eval_call, sub_of, read_field, mk_proj, mk_app, tick, keep | Val.unf, core/corec, steps |
| `FK::reduce_nat_op` | fast_whnf.cpp:521-662 | `bool FK::reduce_nat_op(V v, V* out)` | 数値演算 (Lean reduce_nat)。u64 高速路と bignum、128MiB 上限 | whnf, lit, bn_* (bignum), mk_nat(_bn), Arena::mark/release_to, fast_fail | arena, bigs |
| `FK::whnf` | fast_whnf.cpp:667-675 | `V FK::whnf(V v)` | whnf (Val.whnf キャッシュ) | whnf_miss | (miss 側) |
| `FK::find_field_row` | fast_whnf.cpp:677-694 | `void FK::find_field_row(FieldRow& f, const Decl* d, u32 sname, u32 idx)` | 定義本体 lam* let* ctor-app から idx 番フィールド行を特定 | closed_row, find | field_rows_used, FieldRow |
| `FK::read_field` | fast_whnf.cpp:701-741 | `V FK::read_field(V s, u32 sname, u32 idx)` | s が簡約する構造体のフィールドを得る。必要な let だけ評価 | tick, whnf_core, whnf, reduce_proj_core, unfold, field_row, sub_of, value, grow_frame, reads, keep | fsp, steps |
| `FK::reduce_length` | fast_whnf.cpp:747-783 | `bool FK::reduce_length(V v, V* out)` | List.length の畳み込み。直前の list_set の結果を再利用 | whnf_core, unfold, whnf, tick, mk_nat, mk_app1/2 | sized_list, list_size |
| `FK::reduce_list` | fast_whnf.cpp:785-890 | `bool FK::reduce_list(V v, V* out)` | admit 済みリスト演算 (elem, length, concat, set, getD, get, get_fin) | whnf, whnf_core, unfold, mk_const, mk_app, mk_nat, tick, find | stk, steps |
| `λ cons (reduce_list 内)` | fast_whnf.cpp:821-824 | `auto cons = [&](V h, V t)` | List.cons alpha h t | mk_app, mk_const | 値ストア |
| `λ link (reduce_list 内)` | fast_whnf.cpp:828-828 | `auto link = [&](V p)` | 同じ concat の適用か | - | - |
| `FK::whnf_miss` | fast_whnf.cpp:892-923 | `NOINLINE V FK::whnf_miss(V v)` | Lean whnf: whnf_core → nat → list → delta の反復。goto done | whnf_core, reduce_nat, reduce_list, unfold, tick, keep | Val.whnf, steps |

### 3.4 fast_tc.cpp
| 名前 | 位置 | signature | 説明 | 他ファイル等の呼び出し | 変更する状態 |
|---|---|---|---|---|---|
| `nat_size_in_bytes` | fast_tc.cpp:20-20 | `static FORCE_INLINE u64 nat_size_in_bytes(const BN* b)` | BN のバイト数(whnf と重複定義) | - | - |
| `WKV (macro)` | fast_tc.cpp:27-27 | `#define WKV(id) wk(WKI_##id, WK.id)` | 既知定数 | wk | wkv |
| `pair_key` | fast_tc.cpp:29-31 | `static FORCE_INLINE u64 pair_key(u32 a, u32 b)` | 順不同の (a,b) キー | - | - |
| `row_tag` | fast_tc.cpp:32-32 | `static FORCE_INLINE u32 row_tag(u32 row)` | 行の tag | - | - |
| `FK::ensure_sort` | fast_tc.cpp:37-42 | `V FK::ensure_sort(V t)` | Lean ensure_sort | whnf (fast_whnf), fast_fail | - |
| `FK::ensure_pi` | fast_tc.cpp:44-49 | `V FK::ensure_pi(V t)` | Lean ensure_pi | whnf, fast_fail | - |
| `FK::is_prop` | fast_tc.cpp:51-77 | `bool FK::is_prop(V type)` | 型が Prop に属すか(TY_PROP/TY_TYPE に記憶) | info, row_is_prop (fast_info), Levels::normalizes_to_zero | Val.ty の印 |
| `FK::known_proof` | fast_tc.cpp:79-93 | `int FK::known_proof(V v) const` | 簡約せず分かる範囲で proof か (Q_*) | info | - |
| `FK::is_proof` | fast_tc.cpp:95-101 | `bool FK::is_proof(V v)` | proof か(TY_PROOF/TY_DATA に記憶) | known_proof, is_prop, type_of | Val.ty の印 |
| `FK::open_local` | fast_tc.cpp:103-110 | `V FK::open_local(V d)` | 束縛子を開く (型, 同型の開数) | GenMap::slot, mk_local | lcount, open_ty |
| `FK::close_locals` | fast_tc.cpp:112-114 | `void FK::close_locals(u32 left)` | open_ty を left まで戻す | GenMap::find | lcount, open_ty |
| `FK::const_type` | fast_tc.cpp:116-120 | `V FK::const_type(V c)` | 定数の型(宣言の型行を代入付きで評価) | sub_of, eval_decl (fast.h/eval) | - |
| `FK::infer_lit` | fast_tc.cpp:123-146 | `V FK::infer_lit(V v)` | リテラルの型 (Lean infer lit) | get, fast_fail, WKV | - |
| `FK::type_of_app` | fast_tc.cpp:150-187 | `V FK::type_of_app(V v)` | 適用の型: 型の束縛子を行のまま通る | type_of, ensure_pi, open_frame, typed<false>, value | fsp |
| `FK::proj_type<F>` | fast_tc.cpp:190-237 | `template <class F> V FK::proj_type(V stype, u32 sname, u32 idx, F&& structure)` | 射影の型 (Lean infer_proj)。structure() は構造体の値を作る thunk | whnf, get, is_prop, mk_sub, reads, mk_proj, value, proj_type_slow | fsp |
| `FK::proj_type_slow` | fast_tc.cpp:240-265 | `NOINLINE V FK::proj_type_slow(V type, u32 sname, u32 idx, V s, bool prop_type)` | 同上を簡約しながら | get, eval_decl, mk_sub, whnf, inst, mk_proj, is_prop, dom | - |
| `FK::type_of_miss` | fast_tc.cpp:267-309 | `V FK::type_of_miss(V v)` | 値の型をタグ別に計算し Val.ty へ | const_type, infer_lit, type_of_app, proj_type, intern (V_PILAM), open_frame, type_pi<false>, open_local, inst, Levels::succ/mk_imax, keep | Val.ty, steps |
| `FK::type_closed<CHK>` | fast_tc.cpp:314-324 | `template <bool CHK> V FK::type_closed(u32 row, u32 sub)` | 閉行の型(shut.typ, UNCHECKED) | type_miss, shut_place/take | shut |
| `FK::miss<TYPE>` | fast_tc.cpp:326-326 | `template <> V FK::miss<FK::TYPE>(u32 row, const V* top, u64 cx)` | cache miss の型版 | type_miss<false> | - |
| `FK::miss<TYPE_CHECKED>` | fast_tc.cpp:327-327 | `template <> V FK::miss<FK::TYPE_CHECKED>(u32 row, const V* top, u64 cx)` | cache miss の検査版 | type_miss<true> | - |
| `FK::type_open<CHK>` | fast_tc.cpp:329-332 | `template <bool CHK> V FK::type_open(u32 row, const V* top, u64 cx, vec::Kept& wait)` | 開行: LAM は type_lam、他は cached | type_lam, cached (fast.h) | - |
| `FK::typed<CHK>` | fast_tc.cpp:334-337 | `template <bool CHK> NOINLINE V FK::typed(u32 row, const V* top, u64 cx)` | type_row の非 inline 版 | type_row | - |
| `FK::type_miss<CHK>` | fast_tc.cpp:339-357 | `template <bool CHK> V FK::type_miss(u32 row, const V* top, u64 cx)` | tag 別の型付け (Lean infer_type_core) | type_app_call, mk_sort, lvl, value, type_of, type_lam, type_pi, type_let, proj_type, typed | steps, st |
| `is_eager_reduce` | fast_tc.cpp:362-369 | `static bool is_eager_reduce(u32 row)` | 行が eagerReduce の適用か | WK | - |
| `FK::type_valued` | fast_tc.cpp:371-382 | `FORCE_INLINE V FK::type_valued(u32 row, const V* top, u64 cx, V x, bool all)` | 値 x を持つ行の型付け。TY_CHECKED なら省略 | typed<true> | shown, Val.ty |
| `FK::check_type` | fast_tc.cpp:383-389 | `FORCE_INLINE V FK::check_type(u32 row, const V* top, u64 cx, V* sort)` | 行が型であることを検査し値と sort を返す | value, ensure_sort, type_valued | *sort, left_out 参照 |
| `FK::check_arg` | fast_tc.cpp:395-428 | `FORCE_INLINE V FK::check_arg(u32 row, const V* top, u64 cx, u32 dom_row, const V* dtop, u64 dcx, bool need, V known)` | 引数を domain に照合。必要なら値、否なら PH | type_of, check_lam_arg, eval, type_row<true>, match_arg | shown, Val.ty |
| `FK::check_lam_arg` | fast_tc.cpp:429-432 | `NOINLINE V FK::check_lam_arg(u32 row, const V* top, u64 cx, u32 dom_row, const V* dtop, u64 dcx, bool need, V known)` | lambda 引数は check_fun | value, check_fun | - |
| `FK::match_arg` | fast_tc.cpp:434-445 | `NOINLINE void FK::match_arg(u32 row, V A, V D)` | 型の不一致は def_eq。eagerReduce 中は eager_reduce | is_eager_reduce, def_eq, fast_fail | eager_reduce |
| `FK::type_redex` | fast_tc.cpp:451-466 | `NOINLINE V FK::type_redex(u32 row, const V* top, u64 cx)` | (fun x => b) a を置換前に fresh local で検査 | typed, ensure_sort, grow_frame, open_local, value, close_locals, check_arg | fsp, open_ty |
| `FK::type_twice` | fast_tc.cpp:469-475 | `NOINLINE V FK::type_twice(u32 lam, const V* top, u64 cx, V T)` | 同一 lambda 2引数の省略検査 | check_fun, dom, value | - |
| `FK::type_app<CHK>` | fast_tc.cpp:477-573 | `template <bool CHK> FORCE_INLINE V FK::type_app(u32 row, const V* top, u64 cx)` | 適用の型付け (Lean infer_app)。shown から引数値を再利用 | type_redex, type_row, type_twice, ensure_pi, open_frame, check_arg, typed, value, reads, need_cells | shown, fsp |
| `FK::type_app_call<CHK>` | fast_tc.cpp:575-575 | `template <bool CHK> NOINLINE V FK::type_app_call(u32 row, const V* top, u64 cx)` | 非 inline 版 | type_app | - |
| `FK::cached_miss<TYPE_CHECKED> (特殊化)` | fast_tc.cpp:578-592 | `template <> NOINLINE V FK::cached_miss<FK::TYPE_CHECKED>(u32 row, const V* top, u64 cx, Loose* e, const vec::Kept& wait)` | 適用行の検査 miss | type_app_call, type_miss, tick, vec::kept/is_key/put_key | loose, steps |
| `FK::check_dom` | fast_tc.cpp:597-604 | `V FK::check_dom(u32 row, const V* top, u64 cx, V D)` | 関数の変数型を期待 domain に照合 | value, type_valued, ensure_sort, def_eq | - |
| `FK::type_lam<CHK>` | fast_tc.cpp:606-632 | `template <bool CHK> V FK::type_lam(u32 row, const V* top, u64 cx)` | lambda の型 V_PILAM を作り、CHK なら本体を一度検査 | mk_closure, grow_frame, check_type, typed, open_local, close_locals | Val.done, Val.cod, fsp, steps |
| `FK::type_pi<CHK>` | fast_tc.cpp:634-677 | `template <bool CHK> V FK::type_pi(u32 row, const V* top, u64 cx)` | forall の sort (imax を内側から) | check_type, typed, value, ensure_sort, Levels::mk_imax, open_local | stk, fsp, open_ty |
| `FK::check_let` | fast_tc.cpp:679-688 | `void FK::check_let(u32 row, const V* top, u64 cx)` | let の型と値の検査 | check_type, check_fun, typed, def_eq | - |
| `FK::simple_step` | fast_tc.cpp:693-712 | `bool FK::simple_step(u32 row)` | let 反復省略が使える単純な呼び出しか | find, closed_row | - |
| `FK::enter_lets<CHK>` | fast_tc.cpp:714-748 | `template <bool CHK> V* FK::enter_lets(u32& row, const V* top, u64& cx)` | let 列をフレーム化。同形の反復は1回の検査で済ます | grow_frame, check_let, value, open_local, close_locals, simple_step, eval_miss | row, cx (参照), fsp, open_ty |
| `λ same (enter_lets 内)` | fast_tc.cpp:726-729 | `auto same = [&](u32 r)` | 直前と同じ let か | - | - |
| `FK::type_let<CHK>` | fast_tc.cpp:750-756 | `template <bool CHK> V FK::type_let(u32 row, const V* top, u64 cx)` | let の型 | enter_lets, typed | fsp |
| `FK::check_row` | fast_tc.cpp:758-773 | `void FK::check_row(u32 row, const V* top, u64 cx, V type)` | 行を期待型に対して検査 | check_fun, enter_lets, typed, def_eq | fsp |
| `FK::check_fun` | fast_tc.cpp:775-819 | `void FK::check_fun(u32 row, const V* top, u64 cx, V type)` | lambda と Pi を束縛子ごとに並走して検査 | seen_wide, mk_closure, is_pi, whnf, grow_frame, open_frame, check_dom, value, open_local, check_row, type_lam, def_eq, put_eq | Val.done, eq_last/eq_yes, fsp, open_ty |
| `FK::def_eq` | fast_tc.cpp:824-830 | `bool FK::def_eq(V a, V b)` | Lean is_def_eq (予算切れは false、成功は記録) | def_eq_core, put_eq, spent | eq caches |
| `FK::known_eq` | fast_tc.cpp:832-837 | `bool FK::known_eq(V a, V b)` | 既知の等値か | pair_key, GenMap::has | - |
| `FK::put_eq` | fast_tc.cpp:838-842 | `void FK::put_eq(V a, V b)` | 等値を記録(steps>=2^17 で集合にも) | pair_key, spot | eq_last, eq_yes |
| `FK::same_reads` | fast_tc.cpp:845-853 | `bool FK::same_reads(u32 ra, const V* ta, u64 ca, u32 rb, const V* tb, u64 cb)` | 2つの行が両フレームで同じ値を読むか | reads | - |
| `FK::def_eq_binding` | fast_tc.cpp:857-904 | `bool FK::def_eq_binding(V a, V b)` | Lean is_def_eq_binding。copy 行+同値で打ち切り | dom, def_eq, inst, open_local, open_frame, first_copy, value, same_reads | fsp, open_ty |
| `FK::def_eq_levels` | fast_tc.cpp:906-914 | `bool FK::def_eq_levels(u32 l1, u32 l2)` | level list の同値 | Levels::is_equiv | - |
| `is_lit_tag` | fast_tc.cpp:916-916 | `static FORCE_INLINE bool is_lit_tag(u32 t)` | リテラル tag か | - | - |
| `FK::quick` | fast_tc.cpp:918-935 | `int FK::quick(V a, V b)` | Lean quick_is_def_eq | known_eq, def_eq_binding, is_equiv | - |
| `FK::def_eq_args` | fast_tc.cpp:938-949 | `bool FK::def_eq_args(V a, V b)` | 引数を後ろから比較(skip あり) | skip_args, def_eq | - |
| `FK::same_call` | fast_tc.cpp:951-962 | `bool FK::same_call(V a, V b) const` | 同じ関数・同じ引数個数の適用か(自己再帰) | - | - |
| `FK::may_reduce` | fast_tc.cpp:964-973 | `bool FK::may_reduce(V h) const` | head が簡約し得るか | decl_of | - |
| `FK::def_eq_heads` | fast_tc.cpp:975-978 | `bool FK::def_eq_heads(V f, V g)` | head の比較 | def_eq_levels, def_eq | - |
| `FK::def_eq_call` | fast_tc.cpp:980-980 | `bool FK::def_eq_call(V a, V b)` | head と引数 | def_eq_heads, def_eq_args | - |
| `FK::guess_args` | fast_tc.cpp:986-1009 | `bool FK::guess_args(V a, V b)` | 推測中の引数比較。予算を使い切ったペアを eq_out に記憶 | skip_args, def_eq, spent | eq_out, cut |
| `FK::guess<F>` | fast_tc.cpp:1015-1054 | `template <class F> int FK::guess(u64 key, u64 budget, F&& f)` | 予算付き比較: 1/0/-1。run_out の受け口 | ProbeBudget (probe.h), attempt (base), close_locals | step_stop, step_hard, probing, cut, eq_out, probe, st, (脱出時) stk, fsp, open_ty, eager_reduce |
| `FK::probe_call` | fast_tc.cpp:1056-1065 | `int FK::probe_call(V a, V b, u64 budget)` | 引数を先に比べる試み(eq_no 記憶) | may_reduce, def_eq_call, guess, def_eq_heads, guess_args | eq_no |
| `FK::def_eq_app` | fast_tc.cpp:1067-1077 | `bool FK::def_eq_app(V a, V b)` | Lean is_def_eq_app | def_eq, skip_args | - |
| `FK::proof_irrel` | fast_tc.cpp:1079-1088 | `int FK::proof_irrel(V a, V b)` | Lean is_def_eq_proof_irrel | known_proof, is_proof, type_of, def_eq | - |
| `FK::try_unfold_proj_app` | fast_tc.cpp:1090-1099 | `bool FK::try_unfold_proj_app(V e, V* out)` | Lean try_unfold_proj_app | whnf_core | *out |
| `compare_hints` | fast_tc.cpp:1102-1114 | `static int compare_hints(const Decl* a, const Decl* b)` | Lean compare(reducibility_hints) | Decl | - |
| `FK::can_step` | fast_tc.cpp:1116-1116 | `bool FK::can_step(V v)` | delta か射影簡約ができるか | whnf_core, is_delta | - |
| `FK::step` | fast_tc.cpp:1118-1123 | `V FK::step(V v)` | 1回の unfold + whnf_core | whnf_core, unfold | - |
| `FK::step_on_budget` | fast_tc.cpp:1127-1166 | `int FK::step_on_budget(V v, V* out, u64 budget, bool far)` | 予算付き step / whnf: 1 か -1 | is_field_call, unfold, whnf, whnf_core, attempt | step_hard, st.waited, (脱出時) stk, fsp, open_ty, eager_reduce |
| `λ go (step_on_budget 内)` | fast_tc.cpp:1142-1145 | `auto go = [&]` | 実際の簡約 | unfold, whnf, whnf_core | u, *out |
| `FK::step_or_settle` | fast_tc.cpp:1173-1183 | `bool FK::step_or_settle(V v, V* out, bool far, Unsettled& pair)` | step と未決の引数推測を交互に(予算8倍ずつ) | step_on_budget, probe_call, whnf, step | pair |
| `FK::decide` | fast_tc.cpp:1192-1200 | `bool FK::decide(V v, u32 expected)` | Bool への閉項を closed_bool と whnf で交互に | closed_bool (closed.cpp), step_on_budget, is_const0 | - |
| `FK::lazy_delta_step` | fast_tc.cpp:1202-1262 | `FK::Status FK::lazy_delta_step(V& t_n, V& s_n, Unsettled& pair)` | Lean lazy_delta_reduction_step | is_delta, try_unfold_proj_app, step_or_settle, compare_hints, same_call, probe_call, step_on_budget, quick | t_n, s_n, pair |
| `FK::is_nat_succ` | fast_tc.cpp:1264-1285 | `bool FK::is_nat_succ(V v, V* pred)` | succ 形なら前者 | mk_nat(_bn), bn_pred | arena, bigs |
| `FK::same_sum` | fast_tc.cpp:1290-1310 | `bool FK::same_sum(V nested, V flat)` | (x+m)+n と x+k を x を評価せず比較(24回まで) | can_step, step, reduce_nat, mk_app2, whnf | - |
| `FK::def_eq_offset` | fast_tc.cpp:1312-1323 | `int FK::def_eq_offset(V t, V s)` | Lean is_def_eq_offset | guess, same_sum, is_nat_succ, def_eq_core | - |
| `FK::lazy_delta` | fast_tc.cpp:1325-1369 | `int FK::lazy_delta(V& t_n, V& s_n, Unsettled pair)` | Lean lazy_delta_reduction。過去4形の一致でも成功 | tick, def_eq_offset, can_step, step, quick, probe_call, reduce_nat, def_eq_core, lazy_delta_step | t_n, s_n, steps |
| `FK::lazy_delta_proj` | fast_tc.cpp:1372-1392 | `bool FK::lazy_delta_proj(V t_n, V s_n, u32 sname, u32 idx)` | Lean lazy_delta_proj_reduction | lazy_delta_step, reduce_proj_core, def_eq_core | steps |
| `FK::try_eta_rec` | fast_tc.cpp:1397-1439 | `bool FK::try_eta_rec(V t, V s, int* res)` | major 不足の recursor の eta (format>=32) | major_induct, get, type_of, whnf, open_local, inst, mk_app_fwd, ind_reduce, def_eq | stk, open_ty, *res |
| `FK::try_eta` | fast_tc.cpp:1442-1461 | `bool FK::try_eta(V t, V s)` | Lean try_eta_expansion | type_of, whnf, def_eq, open_local, inst, mk_app1, try_eta_rec | open_ty |
| `FK::try_eta_struct` | fast_tc.cpp:1464-1508 | `bool FK::try_eta_struct(V t, V s)` | Lean try_eta_struct | get, type_of, def_eq, inst, mk_app_fwd, mk_proj, skip_args | stk, open_ty |
| `FK::try_string_lit` | fast_tc.cpp:1511-1515 | `int FK::try_string_lit(V t, V s)` | Lean try_string_lit_expansion (4.37) | string_lit_to_ctor, whnf, def_eq_core | - |
| `FK::is_unit_like` | fast_tc.cpp:1517-1523 | `bool FK::is_unit_like(V t)` | unit 的型のメモ | is_unit_like_core | unit_like[open] |
| `FK::is_unit_like_core` | fast_tc.cpp:1527-1569 | `bool FK::is_unit_like_core(V t)` | フィールドが全て Prop/unit 的な構造体へ至る型 | whnf, inst, open_local, get, need_closed, value, mk_sub, is_prop, dom | open_ty |
| `FK::def_eq_unit_like` | fast_tc.cpp:1571-1588 | `bool FK::def_eq_unit_like(V t, V s)` | Lean is_def_eq_unit_like | type_of, whnf, get, is_unit_like, def_eq_core | - |
| `FK::same_result` | fast_tc.cpp:1591-1597 | `bool FK::same_result(V t, V s) const` | whnf か unf が同じと判明済みか | - | - |
| `FK::def_eq_core` | fast_tc.cpp:1599-1676 | `bool FK::def_eq_core(V t, V s)` | Lean is_def_eq_core の全順序 | quick, same_result, same_call, def_eq_call, decide, proof_irrel, probe_call, whnf_core, whnf, lazy_delta, lazy_delta_proj, def_eq_app, try_eta, try_eta_struct, try_string_lit, def_eq_unit_like | steps ほか |
| `FK::check_decl` | fast_tc.cpp:1681-1748 | `bool FK::check_decl(const Decl* d)` | 1宣言の検査の入口。true=受理 | reset_session/open, forget_reads, ProbeBudget::begin, attempt(g_escape), mk_sub, mk_levels, typed, check_type, check_row, open_local | why, st, steps, 全 per-decl 状態 |
| `well_known` | fast_tc.cpp:1750-1759 | `static bool well_known(u32 name)` | WK の名前か | WK_NAMES | - |
| `FK::check_block` | fast_tc.cpp:1771-1797 | `u32 FK::check_block(u32 task, bool early)` | 帰納ブロックの型/ctor/rec の型付け。通った段数0..3 | check_decl, well_known, reset_session | hidden_at, hidden_n, st |

### 3.5 fast_info.cpp
| 名前 | 位置 | signature | 説明 | 他ファイル等の呼び出し | 変更する状態 |
|---|---|---|---|---|---|
| `tag_of` | fast_info.cpp:28-28 | `u32 tag_of(u32 row)` | 行の tag | node_tag | - |
| `strip` | fast_info.cpp:30-33 | `u32 strip(u32 row)` | MDATA を剥ぐ | - | - |
| `safe_decl` | fast_info.cpp:35-40 | `const Decl* safe_decl(u32 name)` | 名前から安全な宣言(hidden は見ない) | G.decl_at | - |
| `level_class` | fast_info.cpp:44-63 | `Class level_class(u32 l, const Decl* of, const u32* ls, int fuel)` | level が常に0/決して0でない/不明(fuel 再帰) | G.levels | - |
| `former_class` | fast_info.cpp:66-74 | `Class former_class(u32 type, u32 m, const Decl* of, const u32* ls)` | 型の型を m 引数分たどり sort を分類 | level_class | - |
| `type_class` | fast_info.cpp:77-123 | `Class type_class(u32 row, Context& ctx)` | 文脈内の型が命題か非命題か | safe_decl, former_class, const_levels | ctx (復元) |
| `may_read` | fast_info.cpp:126-133 | `bool may_read(u32 row, u32 i)` | 行が変数 i を読み得るか | node_sup | - |
| `read_const_info` | fast_info.cpp:137-184 | `static u64 read_const_info(const Decl* d)` | CI_* ビット列を宣言の行から計算 | may_be_native (fast_eval), type_class, may_read, level_class | - |
| `info_table` | fast_info.cpp:188-198 | `static u64* info_table()` | 全ワーカー共有の const_info 表(遅延確保。初期化 λ を含む) | reserve_pages, populate_pages | static table |
| `forget_const_info` | fast_info.cpp:199-199 | `void forget_const_info(const Decl* d)` | 1件を忘れる(check.cpp が使う) | info_table | table |
| `forget_const_infos` | fast_info.cpp:200-200 | `void forget_const_infos()` | 全件忘れる | renew_pages | table |
| `fetch_const_info` | fast_info.cpp:201-201 | `void fetch_const_info(u32 decl)` | prefetch のみ | __builtin_prefetch | - |
| `const_info` | fast_info.cpp:202-211 | `u64 const_info(const Decl* d)` | 表を引き、なければ計算して relaxed store | read_const_info | table |
| `row_is_prop` | fast_info.cpp:213-220 | `int row_is_prop(u32 row)` | 1/0/2(不明) | type_class | - |

### 3.6 closed.cpp
| 名前 | 位置 | signature | 説明 | 他ファイル等の呼び出し | 変更する状態 |
|---|---|---|---|---|---|
| `stop` | closed.cpp:14-14 | `[[noreturn]] NOINLINE void stop()` | Unknown を throw(この評価器を断念) | - | (例外) |
| `Numbers::~Numbers` | closed.cpp:41-41 | `~Numbers()` | digits arena を解放 | Arena::free_all | digits |
| `Numbers::add` | closed.cpp:43-46 | `u32 add(const BN* value, u32 shift = 0)` | 大数表に追加 | Vec::push | table |
| `Machine::Machine` | closed.cpp:51-51 | `explicit Machine(FK& kernel) : k(kernel)` | FK& を保持 | - | k |
| `Machine::tick` | closed.cpp:77-80 | `void tick()` | k.steps >= last なら out_of_time、否なら steps++ | - | k.steps |
| `Machine::out_of_time` | closed.cpp:81-93 | `NOINLINE void out_of_time()` | 共有 prefix か大数があれば last を longer に延長、否なら late で stop | stop | last, late |
| `Machine::alloc` | closed.cpp:95-100 | `Id alloc(Cell c)` | Cell 追加(2^19 超で stop) | Vec::push | heap |
| `Machine::collect` | closed.cpp:105-144 | `NOINLINE void collect(Cell& cur)` | コピー GC(stack, closed, prefix, cur が根) | bn_shr, bn_copy (bignum) | heap, nums, space, numbers, stack, closed, prefix, cur |
| `λ copy (collect 内)` | closed.cpp:113-121 | `auto copy = [&](Id i) -> Id` | Cell を to へ移し MOVED 印 | - | to, 元 heap |
| `λ move (collect 内)` | closed.cpp:122-135 | `auto move = [&](Cell& c)` | 移した Cell の参照先と BIG を更新 | copy, bn_shr, bn_copy | dest, item.moved |
| `Machine::extend` | closed.cpp:146-150 | `Id extend(u32 body, Id val, Id env)` | 本体が変数を読む分だけ BIND を作る | node_sup, alloc | heap |
| `Machine::lookup` | closed.cpp:152-165 | `Id lookup(Id env, u32 i)` | BIND 鎖の i 番目(i>=4096 や空は stop) | - | - |
| `Machine::captures` | closed.cpp:169-179 | `Id captures(V v)` | FK closure の捕捉値を BIND 鎖に復元 | k.reads, k.rest (fast) | heap |
| `Machine::delay` | closed.cpp:181-189 | `Id delay(u32 row, Id env)` | 行を thunk に。閉行は closed[] で共有 | lookup, alloc | closed, heap |
| `Machine::project` | closed.cpp:193-199 | `Cell project(u32 name, u32 idx, Id object)` | ctor を force してフィールド | force, k.find, lookup | - |
| `Machine::iota` | closed.cpp:204-246 | `Cell iota(const Decl* rec, u32 count)` | recursor の簡約(successor sort のみ、K/eta なし) | k.find, k.major_induct (fast_whnf), force, numeral, bn_pred, extend | stack, heap |
| `λ bind (iota 内)` | closed.cpp:234-239 | `auto bind = [&](Id arg)` | rule の lambda に1引数 | extend, stop | env, body |
| `Machine::number` | closed.cpp:248-252 | `u32 number(Id id)` | force して小さい NUM | force | - |
| `Machine::numeral(const BN*)` | closed.cpp:254-259 | `Cell numeral(const BN* v)` | 32bit に収まれば NUM、否なら BIG | bn_low, bn_bytes, Numbers::add | nums, large_numbers |
| `Machine::numeral(u64)` | closed.cpp:261-264 | `Cell numeral(u64 n)` | u64 版 | bn_from_u64 | nums |
| `Machine::big` | closed.cpp:266-275 | `const BN* big(Cell v)` | BN* を得る(保留シフトを実行) | bn_from_u64, bn_shr | nums->table |
| `Machine::shifted` | closed.cpp:277-288 | `Cell shifted(Cell lhs, Cell rhs)` | 右シフトを遅延 | bn_bits, bn_shr, numeral | nums->table |
| `Machine::masked` | closed.cpp:290-299 | `Cell masked(Cell lhs, Cell rhs)` | 保留シフト+AND | big, bn_index, bn_shr_and, numeral | nums->table |
| `Machine::wide_op` | closed.cpp:303-331 | `Cell wide_op(NatOp op, Cell lhs, Cell rhs)` | 大数演算(512KiB 上限) | bn_* (bignum), numeral, shifted, masked | nums |
| `Machine::uniform` | closed.cpp:336-352 | `Cell uniform(NatOp op, Cell a, Cell b)` | RANGE を含む演算で結果が一定の場合のみ | stop | - |
| `Machine::nat_op` | closed.cpp:356-409 | `bool nat_op(u32 name, Cell& out)` | prelude が認めた二項演算。両辺を force | P.op, force, uniform, wide_op, numeral | stack |
| `Machine::list_get` | closed.cpp:415-440 | `bool list_get(Cell& out)` | 閉じたリスト定数の get を prefix 共有 | k.closed_row, number, force, lookup, tick | prefix, list_row, indexing, stack |
| `Machine::bounded` | closed.cpp:446-474 | `bool bounded(Cell& out)` | Nat.decidableBallLT を直接実行(初回は RANGE) | number, force, extend, alloc, tick | used_range, stack |
| `Machine::constant` | closed.cpp:476-505 | `Cell constant(u32 name, u32 levels, u32 count)` | 定数の簡約の振り分け | k.find, force, bn_succ, nat_op, bounded, list_get, iota | stack, heap |
| `Machine::force` | closed.cpp:507-578 | `Cell force(Id id)` | call-by-need の weak head 評価ループ (goto done) | stack_below, tick, collect, k.at/tag/nargs/rest/body_row/field/nat_u64 (fast), alloc, delay, extend, project, constant, lookup, numeral | stack, depth, fuel, heap |
| `FK::closed_bool` | closed.cpp:584-612 | `int FK::closed_bool(V v, u32 expected, u64 budget) noexcept` | 1: v は expected / 0: 不明 / -1: 予算増で可能性 | find, is_const, Machine | steps (Machine 経由), c_major ほか |

## 4. `vec.h` の使用箇所とスカラでの意味

| 箇所 | 呼び出し | スカラでの意味 |
|---|---|---|
| `fast.h:284` | `place(key) & loose_mask` | キー14語のハッシュ。`& loose_mask` は 64 バイト境界のバイトオフセット → 添字 = hash の一部 mod 表長。実装ごとにハッシュは違ってよい |
| `fast.h:421,435`, `eval:310,357` | `AT_ONCE`(=4) | intern に渡す内容は最低 4 語読め、k 超は 0 |
| `fast.h:443` | `same_words(r+24, q, k)` | k<=4 語の一致比較 |
| `fast.h:928,948,980` | `near(m)` | mask の立つ bit が連続 12 幅に収まるか。速度のみ(far と結果は同じ) |
| `fast.h:929,949,980` | `near_key` / `far_key` | `key = [m の bit 昇順の top[i] ..., 0 詰めで12個, row, sub]` |
| `fast.h:931,951,965,982,991` / `tc:589` / `eval:989` | `is_key(e->key, key)` | 14 語の一致(val/typ は含まない) |
| `fast.h:937,965,991` / `tc:589` | `put_key` | 14 語を書き、`val=typ=0` にする(**この副作用を落とさないこと**) |
| `fast.h:958,964,995` / `tc:588` / `fast.h:241` 型 `Kept` | `keep` / `kept` | キーのコピー退避と復元 |
| `fast.h:978` | `count(m)` | popcount |
| `eval:192` | `copy_words(r+3, q)` | 4 語コピー(k<4 でも) |
| `eval:202-204` | `which(L.tag, t)`, `STEP` | 16 バイト中 tag が t の位置を列挙 → 0..n-1 の線形走査 |
| `eval:220,311,317,320` | `hash_words(w, q, k)` | (w, k 語) のハッシュ |
| `eval:442` | `collect(m, top, small+1, &newest)` | m の bit 昇順に値を詰め、8 語境界まで 0、最大値を返す。個数を返す |
| `eval:456` | `collect(s.m[i]&~RD_MORE, top+63*i, p+k)` | 同(最大値は後で 459-460 が走査) |
| `eval:885,887` | `spread(m, c, t)` | collect の逆: m の i 番目の bit 位置に順に書く。他の位置は不定。使った個数を返す |
| `whnf:343` | `count(mask & (bit-1))` | 捕捉列内の順位 |

## 5. 再帰構造と予算

### 5.1 相互再帰クラスタ

- **eval**: `eval/value/eval_open/cached_value/value_miss/eval_miss/eval_app/eval_app_long/eval_let/eval_closed(_miss)/eval_call` ↔ `mk_app` ↔ `apply`。`mk_proj → reduce_proj_core → whnf` の静的な辺があるが、`mk_proj` が渡すのは `V_APP` だけなので実行時には入らない。
- **whnf**: `whnf/whnf_miss/whnf_core(_miss)/unfold/read_field/reduce_nat_op/reduce_list/reduce_length/reduce_rec/ind_reduce/quot_reduce`。
- **typing**: `type_of/type_of_miss/type_of_app/proj_type/type_row/type_*/cached*/check_*`。
- **conversion**: `def_eq/def_eq_core/quick/def_eq_binding/lazy_delta*/guess*/try_eta*/is_unit_like*`。
- whnf, typing, conversion は1つの強連結成分である(`to_ctor_when_K` → `type_of` + `def_eq`、`is_proof` → `type_of`、`nat_translation` → `open_local`/`inst`)。`inst` は `V_PILAM` に対して `typed<false>` を呼ぶので、束縛子値を介して eval 側にも戻る(eval 自身は `inst` を呼ばない)。
- **wide read**: `wide_masks`, `wide_reads`, `frame_width` の自己再帰。
- **closed.cpp**: `force` ↔ `constant/nat_op/iota/project/bounded/list_get/number`。

### 5.2 深さと仕事の上限

| 仕組み | 値 | 尽きたとき |
|---|---|---|
| `FK_CHECK_STACK` (`stack_limit`) | スレッドの stack(既定 1GiB)- 256KiB | `decline` → `g_escape` → 放棄。probing 中でも `run_out` ではなく宣言全体を放棄 |
| `step_limit` | 既定 `~0`(**事実上無制限**)。`PLU_STEPS`、先行検査では有限 | 放棄 |
| `first_try` | 8192(単独実行中のみ) | 放棄して再実行 |
| `step_stop`(推測の予算) | `ProbeBudget`: START 8192, SHORT 128, EARN16 32, MOST 2^24, ADVANCE 8192 | `spent()` が真になり比較は「不一致」を返すだけ。結果は信用せず `-1` |
| `step_hard` | 推測の予算 + 4096、または `step_on_budget` の予算 | `run_out` へ脱出(進行中の仕事のみ破棄) |
| `step_or_settle` | 8192 から 8 倍ずつ、`< step_limit/64` | 予算なしで実行 |
| `decide` | 2^13 から 4 倍ずつ | `steps >= step_limit` で false |
| `wide_masks` の `rd_depth` | 1000 | `far=NONE`(`wide_reads` に任せる) |
| `level_class` fuel | 16 | UNKNOWN |
| `MAX_BINDERS` | 64 | UNKNOWN |
| `nat_translation` | depth 64、本体 8 回 | false |
| `same_sum` | 24 回 | false |
| closed: `depth` 8192 / `stack_below` / `fuel` 2^30 / `LIMIT` / `DIGITS` | | `stop()` → `closed_bool` が 0 |
| closed: `last` / `longer`(budget / budget*512) | | `late` → `-1` |
| 表・ストア | 値 id 上限、HTab/tab 2^30、subs 2^24、frame 2^26 | 放棄 |

`steps` は `tick()` のほか `eval_miss` (928)、`value_miss` (1002)、`Machine::tick` でも増える(前2者は上限検査なし)。

### 5.3 深さ検査の無い再帰・上限の無いループ(全部)

再帰:
- `same_call` の自己再帰 (`tc:960`): `V_PROJ` の入れ子の深さだけ。検査なし。
- `apply` → `mk_app` → `apply` (`whnf:400` → `eval:374`): 本体が `V_LAM` 値を返し残り引数があるときの再帰。各段で引数を1個以上消費するので引数個数が上限だが、`apply` 自体に stack 検査は無い(`eval(row)` が変数なら検査を通らない)。
- `check_row` ↔ `enter_lets<true>` (`tc:767`): let 列は一度に消費するので、実質は他の検査付き経路に入る。
- `unfold` → `unfold`(`whnf:475`、開いた `Nat.add` の右辺): 内側は nat op でないので同じ分岐に戻らず、深さ1。
- `eval_app` の spine は反復、引数の評価は再帰(`value_miss`/`eval_miss` の検査を通る)。
- `words/hash_of` → `reads` → `wide_masks` は検査あり。

それ以外の再帰環は `FK_CHECK_STACK` を通る。検査箇所: `frame_width, wide_masks, wide_reads, eval_miss, value_miss, whnf_core_miss, unfold(field), whnf_miss, type_of_miss, type_miss, cached_miss<TYPE_CHECKED>, type_lam, type_pi, check_fun, def_eq_binding, def_eq_core, is_unit_like_core`。
`level.cpp` 側の再帰は対象外。

反復で回数上限が予算頼み(既定では無制限): `whnf_core_miss`, `whnf_miss`, `read_field`, `reduce_length`, `reduce_list`(elem, concat, get), `lazy_delta`, `lazy_delta_proj`, `decide`, `dropping_second`(値は非循環なので終了)。
`Nat` 演算は1回で大きな仕事をし得る(128MiB 上限)。

## 6. 失敗と放棄の仕組み

### 6.1 仕組みと捕捉点

| 仕組み | 送出 | 捕捉 |
|---|---|---|
| `fast_fail` = `leave(g_escape)` (setjmp/longjmp) | `eval:6` | `check_decl` の `attempt(g_escape)` (`tc:1703`) |
| `out_of_steps` = `leave(run_out,"budget")` | `eval:10` | `guess` (`tc:1032`)、`step_on_budget` (`tc:1156`)。**一番内側**が受ける |
| `decline` / `stack_exhausted` | base.cpp(`g_escape` があれば leave "declined") | `tc:1703`。その外(`reset_session`, `forget_reads` など)なら `check.cpp:210` で宣言全体が decline |
| `throw Unknown{}` (`stop`) | `closed.cpp:14` | `closed_bool` の `catch` (`closed.cpp:606`) |
| 戻り値 | `bool`、`-1/0/1`(`guess, probe_call, closed_bool`)、`Q_*`、`ST_*`、値 `0`(`read_field, type_twice`) | 呼び出し側 |

`KernelError`(例外)は fast kernel からは投げない。`attempt` は `noexcept` で、例外は抜けられない。
longjmp はデストラクタを走らせない(`closed.cpp` の `Machine` は漏れる。無害)。

`guess` の脱出後の復元: `stk.n, fsp, open_ty`(`close_locals`), `eager_reduce`, `step_stop, step_hard, probing`。`step_on_budget` は `stk.n, fsp, open_ty, eager_reduce, step_hard`。
`left_out`、途中で記録済みの事実(core/whnf/unf/等値)はそのまま残す(完了時にしか書かないため健全)。
入れ子では `step_hard` が外側の予算でも内側の `guess` が先に捕まえる。内側は「ran out」と記録して戻り、復元された外側の `step_hard` により次の `tick` で外へ抜ける。移植でこの順序を保つこと。
推測中の「不一致」は知識にしてはならない(`eq_no` は `!spent()` のときだけ: `tc:1063`)。

### 6.2 `fast_fail` のメッセージ一覧

- "a closed value led to an open one": `fast.h:416`
- "application type mismatch": `fast_tc.cpp:444`
- "byte array literal without Lean's ByteArray": `fast_tc.cpp:143`
- "constructor expected": `fast_tc.cpp:1544`, `fast_tc.cpp:1582`, `fast_whnf.cpp:139`
- "constructor type lacks parameters": `fast_tc.cpp:1552`
- "duplicate universe level parameter": `fast_tc.cpp:1707`
- "exponent does not fit 32 bits": `fast_whnf.cpp:614`
- "function expected": `fast_tc.cpp:48`
- "function type mismatch": `fast_tc.cpp:602`, `fast_tc.cpp:818`
- "incorrect number of universe levels": `fast_eval.cpp:612`
- "invalid projection": `fast_tc.cpp:192`, `fast_tc.cpp:195`, `fast_tc.cpp:197`, `fast_tc.cpp:200`, `fast_tc.cpp:201`, `fast_tc.cpp:204`, `fast_tc.cpp:206`, `fast_tc.cpp:247`, `fast_tc.cpp:252`, `fast_tc.cpp:254`, `fast_tc.cpp:261`, `fast_tc.cpp:263`
- "let value type mismatch": `fast_tc.cpp:687`
- "loose bound variable": `fast.h:565`
- "many universe parameters": `fast_tc.cpp:1704`
- "nat op": `fast_whnf.cpp:654`
- "no type": `fast_tc.cpp:305`
- "number literal, but Nat is not Lean's Nat": `fast_tc.cpp:126`
- "numeral too large": `fast_tc.cpp:128`, `fast_whnf.cpp:544`, `fast_whnf.cpp:617`, `fast_whnf.cpp:646`, `fast_whnf.cpp:656`
- "projection index too large": `fast.h:480`
- "recursor rule is not a function of its arguments": `fast_whnf.cpp:243`
- "recursor type has no major premise": `fast_tc.cpp:1408`
- "recursor without types": `fast_whnf.cpp:132`
- "shift does not fit 32 bits": `fast_whnf.cpp:644`
- "step budget": `fast_eval.cpp:9`
- "string literal without Lean's String": `fast_tc.cpp:132`
- "structure type lacks parameters": `fast_whnf.cpp:141`
- "structure without a constructor": `fast_tc.cpp:1542`, `fast_tc.cpp:1580`
- "table too large": `fast_eval.cpp:48`, `fast_eval.cpp:111`
- "theorem type is not a proposition": `fast_tc.cpp:1736`
- "too many arguments": `fast_eval.cpp:406`, `fast_tc.cpp:1413`
- "too many fields": `fast_whnf.cpp:142`
- "too many universe substitutions": `fast_eval.cpp:556`
- "too many values": `fast_eval.cpp:174`
- "too many variables": `fast.h:534`
- "type expected": `fast_tc.cpp:41`
- "type mismatch": `fast_tc.cpp:772`
- "undeclared universe parameter": `fast_eval.cpp:574`, `fast_eval.cpp:582`
- "unexpected row": `fast_eval.cpp:944`, `fast_tc.cpp:355`
- "unexpected wide row": `fast_eval.cpp:659`
- "universe level count mismatch": `fast_eval.cpp:541`, `fast_tc.cpp:209`, `fast_tc.cpp:1546`
- "universe parameter where none is declared": `fast_eval.cpp:577`
- "unknown constant": `fast.h:702`, `fast_eval.cpp:611`, `fast_tc.cpp:118`, `fast_tc.cpp:1401`, `fast_tc.cpp:1468`, `fast_whnf.cpp:306`

ほかに `eval:8-10` の "step budget"。
また fast kernel は `DK_DEF` しか unfold しない(`eval:350`)ので、定理の展開が要る項は型不一致で放棄になる。

## 7. 移植の落とし穴

1. **配列内への生ポインタ**
   - `rest(v)` (`fast.h:394`) をレコード内ポインタとして長く保持し、再帰や intern をまたぐ: `tc:153,506,941-942,990`、`whnf:106,145,235-236,246,268,426,505,511,719`、`closed:525`。C++ では `mem` が移動しないので安全。移植では (値 id, offset) で持てばよい。
   - `Val&` (`at`)、`const Val&` (`eval:82,864`)。
   - `lvls(c)` は `LP.d` 内 (`fast.h:402`)。`LP` は伸びる。`mk_levels` は入力が `LP` 内を指す場合を扱う (`eval:527-530`)。`lvl` は `LP.d + S.list + 1` を渡し (583)、`Sub` は値コピー (581)。
   - `stk.d + base` を `mk_app` / `mk_app_fwd` に渡す: `whnf:146`、`tc:1428,1431,1489,1490`。呼ばれた側で `stk` が伸びる前に読み終える(`mk_app_fwd` は先に `fsp` へコピー)。
   - `far_list` は `fars.d` 内 (`fast.h:574`)。`mk_closure:448` は intern をまたいで持つが、その後は読まない。
   - `wide_masks/wide_reads/find_wide` が返すポインタは `rds` 内で、`put_wide` の rehash (`eval:691-704`) で無効になる。`wide_reads:791` はコピーしている。
2. **frame のポインタ演算**
   - `top` は frame stack、値レコード内(`as`)、C のローカル配列(`tc:735`)のいずれも指す。
   - `grow_frame` の `top == fsp` の同一性判定 (`eval:850`)。引数列をそのまま frame にして下に延長する (`whnf:376,392`、`tc:175`、`eval:1067`)。
   - `open_frame(...) - k` (`whnf:379`, `tc:178,552`)、`t[63*i]` (`eval:887`)。
   - `type_pi` の `t0_ - k`(外側束縛子の frame は内側の frame の末尾) (`tc:671`)。
   - `check_fun` の `fsp = f` で型側の frame を捨ててから本体を in place 延長 (`tc:806`)。
3. **キャッシュ entry の参照を再帰越しに保持**: `Loose* e` (`fast.h:930,950,981`)。`value_miss` は `e->val == 0` のときだけ書く (`eval:1007`)。`cached_miss` は鍵を再確認 (`fast.h:965`, `tc:589`)。`full_caches` は探索中にも `drop/loose_mask` を変える (`eval:1202-1211`)。0xFF で消した entry の `val` は非0であることに依存がある。
4. **union と欄の多重利用**: `Val` の union (`fast.h:92-109`)、`V_RUN` の `core/ty` をキャッシュに流用 (`fast.h:1004-1012`)、`UNCHECKED` と `TY_CHECKED` が同じ bit31、`VF_BIG == VF_CORE` (`fast.h:62,65`。`may_core` は tag も見るので区別できる)。`may_core` の bit 演算 `(w & 0x1E) == (V_APP|VF_CORE)` (714) は tag の番号に依存。`same_result` の `(tag-3u) > 2u` (`tc:1595`) も同様。
5. **punning と endian**: u32 2個を u64 1語に詰める(`two`: 前者が下位)。`load64(as+2j+1)` (`eval:396`)、`(const u64*)p` (418,445,461)、`(const u64*)&n.a` (317, `tc:285`)、`load64(&n.a)` (315,334)、`info()` (`fast.h:406`)、`memcpy` (`eval:319`, `tc:284`)、`uintptr_t` による整列 (409,453,1115)。
6. **末尾を超える読み書き**: `SPARE`。`collect` は 8 語単位で読む(frame 末尾は `fend = fbase+cells-16`: `eval:1137`)。`mk_app1/2` のローカル配列は未初期化の余白を持つ (`fast.h:463-470`)。`same_words` は 32 バイト読む。`add_value` は常に 4 語書く (`eval:192`)。`hash_words` は k 超の 0 を要求する(`mk_app_value:393,415`、`mk_closure:444,458`)。`open_frame` の spread は 8 の倍数まで書く(読まれない位置はゴミ。移植では PH で埋める)。
7. **SIMD**: `vec.h` 経由のみ(§4)。`__builtin_prefetch` は削除可(`fast.h:645-648`, `eval:119-120,325,343,509`, `info:201`)。
8. **setjmp**: `attempt/leave`。`r` は longjmp 後に使う (`tc:1031-1032,1155-1156`)。効果ハンドラで置き換える際、復元対象は §6.1。
9. **thread_local / 共有**: `g_escape`, `g_stack_limit`。`const_info` の共有表は relaxed atomic (`info:202-211`)、関数内 static (189, 203)。
10. **alloca / VLA**: 無し。
11. **goto**: `whnf:911,917` → `done:`920、`tc:1346` → `stepped:`1359、`closed:561,567` → `done:`571。
12. **符号なしの巻き戻り**
    - `di - hidden_at < hidden_n` (`fast.h:696`)、`hidden_n = NONE - at` (`tc:1783`)。
    - `count(m) - 1 >= 12`: m=0 は巻き戻って `cached_run` に行く (`fast.h:978`)。
    - `budget < step_hard - steps` 等 (`tc:1027,1028,1154`): 上限検査なしの `steps++` があるので理論上 `steps` が超え得る。
    - `budget * 512` (`closed:601`)、`8 * budget` / `budget *= 4` (`tc:1193,1198`)。
    - ハッシュの乗算 (`spot`, `hstep`, `hfin`, `wide_place`, `field_row:749`)。
    - 符号拡張: `(u64)((i64)(i32)n.w >> SUP_SHIFT)` (`fast.h:927,947`)。`SUP_OVF` が bit31 なので、広い行は mask の上位が全部1になり `near` が偽になる。
13. **同名で値が違う op**: `FK::Op`(`OP_ADD=1`)と `NatOp`(`OP_ADD=0`)。`native_op` は `FK::OP_ADD + i` と `P.op(i)` (`eval:298-299`)、`nat_translation` は `::OP_ADD` (`whnf:155`)、`closed.cpp:356-372` は `NatOp`、`whnf:523` は `FK::Op`。
14. **テンプレートと関数引数**: `cached<K>` 系、`type_*<CHK>`、`mark<K>`、`proj_type<F>`、`guess<F>`、`attempt<F>`。`miss<K>` と `cached_miss<TYPE_CHECKED>` は特殊化。
15. **ポインタの同一性**: `llc` のキーは level list のアドレス (`fast.h:266`)、`mk_sub` は `lps` 配列のアドレスで同一判定 (`eval:544,551`。内容が同じでも別番号になり、closure の `w` に入る)、`FieldFn/FieldRow` は `Decl*`、`mk_lit` の `o == s`、行の `node_ptr` (BN*, Str*)。
16. **引数の評価順は C++ で未規定**: `def_eq(type_of(a), type_of(b))` (`tc:1087`)、`mk_app1(mk_const(..), ..)` など。結果の正しさには影響しないが、id の割り当て順と step 数が変わるので、C++ との逐一比較はこの点で食い違い得る。
17. **状態の復元漏れに見える箇所**: `shown` は `type_valued/check_arg` が前後で設定する大域的な受け渡し (`tc:377-379,419-421,478-479`)。`left_out` は「行全体が値に現れたか」を差分で見る (`tc:384-386,410-412,598-600`)。どちらも落とすと健全性に直結する(検査していない行を検査済みにする)。
18. **closed.cpp の GC**: `collect` は `cur` への参照と `to[i]` への参照を持ちつつ `to` に push するので、事前 `reserve(LIMIT)` が前提 (`closed:111`)。再帰 `force` をまたいで生きる id は `stack/closed/prefix` 上だけ (102-104)。`Cell` は必ず値コピー。`nat_op` は lhs を force 後に読み直す (379)。

## 8. 健全性に関わるか、速度だけか

### 結論

- **reject の verdict は fast kernel に依存しない。** `check.cpp:7-11` の通り、拒否するのは参照カーネル(と `quot_comes_out`、cycle 検査)だけである。`check_by_kernels` は受理なら `return` (`check.cpp:160`)、そうでなければ `K.check_task` (161, 179)。
- **stub は健全性を下げない。** 常に放棄し、`check_block` が 0 を返せば、参照カーネルが全部を自分で検査する(`typed=0` なら型検査の省略も無い: `ref_ind.cpp:454,595,1045,1332`)。先行受理も起きない。
- **ただし verdict の完全一致は保証されない。** 受理した宣言を参照カーネルは再検査しないので、accept の verdict が fast kernel の受理に依存し得る。
  1. 参照カーネルが資源で倒れる: "term store too large" (`ref_term.cpp:73`)、"bound variable index too large" (125, 458)、"recursion too deep"、out of memory。`run_task` (`check.cpp:210-216`) が `g_declined` を立て、`check.cpp:1106` で exit 2 (decline) になる。
  2. 参照カーネルには step 上限が無い(`fuel=~0`、先行検査を除く)ので、非停止(実質タイムアウト)もあり得る。
  3. 参照カーネルに無い近道が fast kernel にある: `closed.cpp` の評価器、`P.list_elem`(`prelude.h:50` "in FK only")、`read_field`/`field_rows`、`dropping_second`、行キャッシュと `V_PILAM` による項の非構築。大きな反射証明ではここで差が出る可能性が高い。
  4. 理論上の逆方向: 参照カーネルは過大な数値を reject する (`ref_tc.cpp:321,1046,1144,1171,1181`) が fast は放棄するだけなので、fast が評価順の違いでその数値を一度も計算せず受理する宣言があれば、pluplu は accept、stub は reject になる。実例は確認していない。
  5. fast と参照の判定が本当に食い違う(fast の健全性バグ)場合も当然差が出る。
- 移植した参照カーネルの資源上限が C++ より小さければ(配列上限、再帰深さ、速度)、1 と 2 の差は広がる。
- **`closed.cpp`** は `FK::decide` (`fast_tc.cpp:1194`) からだけ呼ばれ、参照カーネルは使わない。肯定だけの近道で型も「検査済み」印も付けない。常に 0 を返す stub にしても fast kernel の残りは健全で、差は「fast が受理できず参照に回る宣言が増える」ことによる上の 1-3 だけである。
- 実測手段: C++ 版は `PLU_FAST=0` (`check.cpp:1025`) がこの stub と同じ構成になる。移植の順序を決める前に、対象コーパスで verdict と時間を比較することを勧める。この棚卸しでは実行していない。
- `PLU_BOTH=1` (`check.cpp:220-381`) は両者の不一致を検出する試験経路で、移植した fast kernel の検証に使える。
- stub にする場合も `check.cpp` が呼ぶ `forget_const_info(s)`、`init`、`start_over`、`totals` の形は要る(中身は空でよい)。

fast kernel の中で**健全性を担う**部分(移植するなら厳密に): intern の一意性、`keep`、`left_out`/`PART`、`TY_CHECKED`/`done`/`UNCHECKED` の印、reset 時のキャッシュ消去、`spent()` 時に否定結果を記録しないこと、`find` の可視性(`hidden_*`)、`open_local` の番号付け。
速度だけの部分: near 表と block、prefetch、ページ操作、直写キャッシュの大きさ、`field_rows`、`dropping_second`、`nat_translation`、`decide`/`closed.cpp`、推測予算(受理できる範囲は変わる)。

## 9. 作業パッケージ

依存順に並べる。
行数はソース上の範囲(コメント込み)。

| 順 | id | 範囲 | 行数 | 内容 | 関数 | 前提 |
|---|---|---|---|---|---|---|
| 1 | `fast-info-1` | fast_info.cpp:1-220 | 220 | 定数情報 | `tag_of`, `strip`, `safe_decl`, `level_class`, `former_class`, `type_class`, `may_read`, `read_const_info`, `info_table`, `forget_const_info`, `forget_const_infos`, `fetch_const_info`, `const_info`, `row_is_prop` | fast-h-1, fast-eval-2(may_be_native) |
| 2 | `fast-h-1` | fast.h:1-341 | 341 | 定数, タグ, Val, HTab/Tier/NearLine, FK の状態定義 | `HTab::added`, `Tier::used`, `COUNT (macro)`, `FastStats::add`, `FK::spot`, `FK::under`, `FK::named_place`, `FK::list_place`, `FK::const_place`, `FK::loose_place`, `FK::steps_in_all` | なし |
| 3 | `fast-eval-1` | fast_eval.cpp:1-182 | 182 | 表・ストアの確保と消去 | `fast_fail`, `FK::out_of_steps`, `FastStats::print`, `λ M (print 内)`, `HTab::init`, `HTab::clear`, `HTab::grow`, `hstep`, `hfin`, `FK::words`, `tab_init`, `FK::grow_tab`, `λ ahead (grow_tab 内)`, `lines_between`, `FK::clear_tier`, `FK::more_room` | fast-h-1 |
| 4 | `fast-eval-2` | fast_eval.cpp:183-369 | 187 | intern と定数値 | `FK::add_value`, `FK::find_near`, `FK::put_near`, `block_line`, `FK::intern_here`, `FK::intern`, `FK::intern_block`, `FK::larger_block`, `FK::intern_far`, `FK::put_far`, `may_be_native`, `native_op`, `const_hash`, `FK::hash_of`, `FK::mk_const_miss`, `FK::eval_const_miss` | fast-eval-1 |
| 5 | `fast-h-2` | fast.h:342-535 | 194 | 値アクセサと値の構築子 | `FK::totals`, `FK::is_id`, `FK::at`, `FK::tag`, `FK::is_open`, `FK::is_const`, `FK::is_const0`, `FK::is_pi`, `FK::head`, `FK::nargs`, `FK::rest`, `FK::arg`, `FK::lvls`, `FK::info`, `FK::decl_of`, `FK::keep`, `FK::two`, `FK::intern1`, `FK::is_value`, `FK::mk_sort`, `FK::mk_const`, `FK::mk_app1`, `FK::mk_app2`, `FK::closure_word`, `FK::mk_lam`, `FK::mk_proj`, `FK::field`, `FK::mk_local`, `FK::mk_nat`, `FK::nat_small`, `FK::nat_u64`, `FK::lit`, `FK::wk`, `FK::lvl_list`, `FK::need_cells` | fast-h-1, fast-eval-2 |
| 6 | `fast-eval-3` | fast_eval.cpp:370-617 | 248 | 適用, closure, リテラル, level | `FK::mk_app`, `FK::mk_app_value`, `FK::mk_app_fwd`, `FK::mk_closure`, `FK::mk_nat_bn`, `FK::mk_lit`, `FK::nat_bn`, `FK::mk_levels`, `FK::mk_sub`, `FK::lvl`, `FK::lvl_list_miss`, `FK::sub_of` | fast-h-2 |
| 7 | `fast-eval-4` | fast_eval.cpp:618-898 | 281 | 読み集合と frame | `FK::frame_width`, `λ part (frame_width 内)`, `wide_place`, `FK::find_wide`, `FK::forget_reads`, `FK::put_wide`, `FK::reads_far`, `leave_binder`, `link_masks`, `FK::wide_masks`, `λ add (wide_masks 内)`, `FK::wide_reads`, `λ add (wide_reads 内)`, `FK::grow_frame`, `FK::open_frame` | fast-h-2 |
| 8 | `fast-h-3` | fast.h:536-690, fast.h:920-1014 | 250 | eval の高速路と行キャッシュ | `FK::reads0`, `FK::closed_row`, `FK::reads`, `FK::seen_wide`, `FK::need_closed`, `FK::far_list`, `FK::eval`, `FK::eval_const`, `FK::shut_place`, `FK::known`, `FK::shut_take`, `FK::eval_closed`, `FK::fetch_decl`, `FK::eval_decl`, `FK::count_hit`, `FK::mark<K>`, `FK::is_binder`, `FK::dom`, `FK::body_row`, `FK::body_reads0`, `FK::cached_value`, `FK::cached<K>`, `FK::cached_miss<K> (汎用)`, `FK::cached_far<K>`, `FK::cached_run<K>` | fast-eval-3, fast-eval-4 |
| 9 | `fast-eval-5` | fast_eval.cpp:899-1094 | 196 | 行の評価と inst | `FK::eval_closed_miss`, `FK::eval_open`, `FK::value`, `FK::miss<VALUE>`, `row_tag`, `FK::eval_miss`, `FK::eval_app`, `FK::is_entry`, `FK::value_miss`, `FK::eval_app_long`, `FK::eval_let`, `FK::eval_call`, `FK::dom_miss`, `FK::inst` | fast-h-3, (A) |
| 10 | `fast-eval-6` | fast_eval.cpp:1095-1284 | 190 | init と reset | `FK::large_pages`, `FK::init`, `FK::start_over`, `FK::full_caches`, `FK::set_places`, `λ bits (set_places 内)`, `FK::clear_open_caches`, `FK::clear_closed_caches`, `FK::reset_open`, `FK::reset_session` | fast-eval-1..4 |
| 11 | `fast-h-4` | fast.h:691-919 | 229 | whnf/型付け/変換の inline 補助 | `FK::find`, `FK::get`, `FK::tick`, `FK::spent`, `FK::may_core`, `FK::whnf_core`, `FK::may_unfold`, `FK::is_delta`, `FK::field_fn`, `FK::field_row`, `FK::is_field_call`, `FK::is_nat_op`, `FK::reduce_nat`, `FK::is_nat_lit_ext`, `FK::type_of`, `FK::type_row<CHK> (3引数)`, `FK::type_row<CHK> (4引数)`, `FK::skip_args`, `FK::skipped`, `FK::is_nat_zero`, `FK_CHECK_STACK (macro)` | fast-h-3, (B) |
| 12 | `fast-whnf-1` | fast_whnf.cpp:1-187 | 187 | リテラル→ctor, K/eta, nat_translation | `nat_size_in_bytes`, `WKV (macro)`, `FK::nat_lit_to_ctor`, `FK::string_lit_to_ctor`, `FK::byte_array_lit_data`, `FK::major_induct`, `FK::to_ctor_when_K`, `FK::to_ctor_when_structure`, `FK::nat_translation` | fast-h-4, (B) |
| 13 | `fast-whnf-2` | fast_whnf.cpp:188-443 | 256 | iota, quot, proj, apply, whnf_core | `FK::ind_reduce`, `FK::quot_reduce`, `FK::reduce_rec`, `FK::reduce_proj_core`, `dropping_second`, `FK::apply`, `FK::whnf_core_miss` | fast-whnf-1 |
| 14 | `fast-whnf-3` | fast_whnf.cpp:444-663 | 220 | unfold と Nat 演算 | `FK::find_field_fn`, `FK::unfold`, `FK::reduce_nat_op` | fast-whnf-2 |
| 15 | `fast-whnf-4` | fast_whnf.cpp:664-923 | 260 | whnf, read_field, List 演算 | `FK::whnf`, `FK::find_field_row`, `FK::read_field`, `FK::reduce_length`, `FK::reduce_list`, `λ cons (reduce_list 内)`, `λ link (reduce_list 内)`, `FK::whnf_miss` | fast-whnf-3 |
| 16 | `fast-tc-1` | fast_tc.cpp:1-188 | 188 | 基本述語と定数/適用の型 | `nat_size_in_bytes`, `WKV (macro)`, `pair_key`, `row_tag`, `FK::ensure_sort`, `FK::ensure_pi`, `FK::is_prop`, `FK::known_proof`, `FK::is_proof`, `FK::open_local`, `FK::close_locals`, `FK::const_type`, `FK::infer_lit`, `FK::type_of_app` | fast-h-4, (B) |
| 17 | `fast-tc-2` | fast_tc.cpp:189-361 | 173 | 射影の型, type_of_miss, type_miss | `FK::proj_type<F>`, `FK::proj_type_slow`, `FK::type_of_miss`, `FK::type_closed<CHK>`, `FK::miss<TYPE>`, `FK::miss<TYPE_CHECKED>`, `FK::type_open<CHK>`, `FK::typed<CHK>`, `FK::type_miss<CHK>` | fast-tc-1 |
| 18 | `fast-tc-3` | fast_tc.cpp:362-593 | 232 | 引数検査と適用 | `is_eager_reduce`, `FK::type_valued`, `FK::check_type`, `FK::check_arg`, `FK::check_lam_arg`, `FK::match_arg`, `FK::type_redex`, `FK::type_twice`, `FK::type_app<CHK>`, `FK::type_app_call<CHK>`, `FK::cached_miss<TYPE_CHECKED> (特殊化)` | fast-tc-2 |
| 19 | `fast-tc-4` | fast_tc.cpp:594-820 | 227 | 束縛子, let, check_row/fun | `FK::check_dom`, `FK::type_lam<CHK>`, `FK::type_pi<CHK>`, `FK::check_let`, `FK::simple_step`, `FK::enter_lets<CHK>`, `λ same (enter_lets 内)`, `FK::type_let<CHK>`, `FK::check_row`, `FK::check_fun` | fast-tc-3 |
| 20 | `fast-tc-5` | fast_tc.cpp:821-1101 | 281 | 等値キャッシュ, binding, 引数比較, guess | `FK::def_eq`, `FK::known_eq`, `FK::put_eq`, `FK::same_reads`, `FK::def_eq_binding`, `FK::def_eq_levels`, `is_lit_tag`, `FK::quick`, `FK::def_eq_args`, `FK::same_call`, `FK::may_reduce`, `FK::def_eq_heads`, `FK::def_eq_call`, `FK::guess_args`, `FK::guess<F>`, `FK::probe_call`, `FK::def_eq_app`, `FK::proof_irrel`, `FK::try_unfold_proj_app` | fast-tc-2, fast-info-1 |
| 21 | `fast-tc-6` | fast_tc.cpp:1102-1393 | 292 | lazy delta, step, decide, offset | `compare_hints`, `FK::can_step`, `FK::step`, `FK::step_on_budget`, `λ go (step_on_budget 内)`, `FK::step_or_settle`, `FK::decide`, `FK::lazy_delta_step`, `FK::is_nat_succ`, `FK::same_sum`, `FK::def_eq_offset`, `FK::lazy_delta`, `FK::lazy_delta_proj` | fast-tc-5, fast-whnf-4 |
| 22 | `fast-tc-7` | fast_tc.cpp:1394-1677 | 284 | eta, unit-like, def_eq_core | `FK::try_eta_rec`, `FK::try_eta`, `FK::try_eta_struct`, `FK::try_string_lit`, `FK::is_unit_like`, `FK::is_unit_like_core`, `FK::def_eq_unit_like`, `FK::same_result`, `FK::def_eq_core` | fast-tc-6 |
| 23 | `closed-1` | closed.cpp:1-192 | 192 | ヒープ, GC, 環境 | `stop`, `Numbers::~Numbers`, `Numbers::add`, `Machine::Machine`, `Machine::tick`, `Machine::out_of_time`, `Machine::alloc`, `Machine::collect`, `λ copy (collect 内)`, `λ move (collect 内)`, `Machine::extend`, `Machine::lookup`, `Machine::captures`, `Machine::delay` | fast-h-1, fast-h-2 |
| 24 | `closed-2` | closed.cpp:193-354 | 162 | 射影, iota, 数値 | `Machine::project`, `Machine::iota`, `λ bind (iota 内)`, `Machine::number`, `Machine::numeral(const BN*)`, `Machine::numeral(u64)`, `Machine::big`, `Machine::shifted`, `Machine::masked`, `Machine::wide_op`, `Machine::uniform` | closed-1 |
| 25 | `closed-3` | closed.cpp:355-612 | 258 | native 演算, list, bounded, force, closed_bool | `Machine::nat_op`, `Machine::list_get`, `Machine::bounded`, `Machine::constant`, `Machine::force`, `FK::closed_bool` | closed-2, fast-whnf-1 |
| 26 | `fast-tc-8` | fast_tc.cpp:1678-1797 | 120 | check_decl, check_block | `FK::check_decl`, `well_known`, `FK::check_block` | fast-tc-4, fast-tc-7, fast-eval-6 |

### 相互再帰で、先にシグネチャを固定すべき組

- **A (eval)**: `fast-h-3`, `fast-eval-3`, `fast-eval-5`, `fast-whnf-2`(`apply`, `reduce_proj_core`)。
- **B (whnf/typing/conversion の単一 SCC)**: `fast-h-4`, `fast-whnf-1..4`, `fast-tc-1..7`, `closed-3`(`closed_bool`)。`fast-eval-5` の `inst` も `typed<false>` を呼ぶ。
- **closed 内部**: `closed-1..3`(`Machine` のメソッドが相互再帰)。
- 事前に共通で決めること: `FK` の状態レコード全体(`fast-h-1` の成果)、値 id と frame の表現 `(配列, 開始, 長さ)`、放棄と `run_out` の2つの効果、`vec` のスカラ置換(`collect/spread/hash_words/key`)。

## 関数数

| ファイル | 数 |
|---|---|
| `fast.h` | 92 |
| `fast_eval.cpp` | 83 |
| `fast_whnf.cpp` | 27 |
| `fast_tc.cpp` | 88 |
| `fast_info.cpp` | 14 |
| `closed.cpp` | 31 |
| 合計 | 335 |

名前付き lambda と関数形マクロ(`COUNT`, `FK_CHECK_STACK`, `WKV` 2件)を含む。
