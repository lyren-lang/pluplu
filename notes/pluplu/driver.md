# pluplu driver 群の棚卸し

対象は `.vendor/pluplu/src/` の `main.cpp`、`check.h`、`check.cpp`、`order.h`、`order.cpp`、`prelude.h`、`prelude.cpp`、`implicit.cpp`、および `pins.inc`。
行番号はすべてこのディレクトリのソースに対するもの。
`store.h`、`base.h`、`ref.h`、`fast.h`、`level.h`、`wk.h` は型の参照にだけ使った。

## 0. 移植者が最初に知るべきこと

- 判定は「reject は即時終了、decline はフラグに記録して続行、どちらもなければ accept」。reject が decline に勝つ。
- `-j 1` では、スケジューラ全体が「レコード番号の昇順に `for t in 0..ntasks`」に縮む。
- 読み込み中の先行検査 (`early_*`) は大きいファイルでしか動かない最適化で、丸ごと落とせる (`PLU_COLD=0` と同じ経路になる)。
- prelude の等式確認は、同じ `RK` インスタンスで、同じ順序で、fuel 4,000,000 のまま行う。順序を変えると結果が変わりうる。
- `PLU_DEBUG` は環境変数ではなくコンパイル時マクロ (`-DPLU_DEBUG`)。

## 1. 目的と実行全体の制御フロー

### 1.1 各ファイルの目的

| ファイル | 目的 |
|---|---|
| `main.cpp` | 引数解析、読み込み、デバッグ用モード、`check_export` の呼び出し、大きいファイル向けの時間報告、ページ返却 |
| `check.h` | `CheckOptions`、`EXIT_DISAGREE`、`check_meanwhile`、`check_export` の宣言 |
| `check.cpp` | 全体の段取り、worker へのレコード配分、二つのカーネルの使い分け、判定の集約、`PLU_BOTH`、読み込み中の先行検査 |
| `order.h` / `order.cpp` | ファイルの宣言が順に再生できるか (順序の確認と閉路探索)、`Quot` の形の確認、`in_parallel` |
| `prelude.h` / `prelude.cpp` | ファイル自身の prelude を調べ、native 規則を `P` に立てる。SHA-256 指紋 |
| `implicit.cpp` | ファイルが省いた recursor を reference kernel に作らせ、宣言表に挿入する |

### 1.2 一回の実行の順序

1. `main` (`main.cpp:94`): 引数解析。`check = !show && !print_closure && !print_pins && !digest && !read_only`。
2. `check` が真なら `check_meanwhile(opt)` (`check.cpp:1030`) を呼ぶ。中で `take_options` が環境変数を読む。`PLU_FAST=0` か `--only` なら `nullptr`。
3. `read_export` (`reader.cpp`、他グループ)。戻り値が非 0 ならそのまま終了コード。`meanwhile` が使われるのは cold read (32 MB 以上でディスクから、または `PLU_COLD`) のときだけで、その間に `early_step` → `early_begin` / `early_check` / `early_long` が走る。
4. デバッグモードの分岐。優先順は `--show` > `--print-closure` > `--print-pins` > `--digest` > `--read-only`。どれも 0 で終了する (`--show` で名前が無ければ 2)。
5. `check_export` (`check.cpp:1043`):
   1. `take_options`、`g_quot_init = G.has_quot`。
   2. `--only` があれば `stored_decl` で対象の task を決め `threads = 1`。該当が無ければ 2。
   3. `threads` を `G.ntasks` 以下に丸める (0 件なら 1)。`WorkerState` を確保 (early のものがあれば流用)。
   4. `first_thread` (`check.cpp:964`) を実行。小さいファイルで `deepen_stack()` が成功すれば main スレッド上、そうでなければ新スレッド上。
6. `first_thread` の中:
   1. `quot_comes_out()` (`--only` 時は省略)。偽なら `F.wrong` を立てて戻る → reject。
   2. `supply_recursors(g_quot_init, g_verbose)`。
   3. `CHECK(!G.decl_cap || G.ndecls <= G.decl_cap)`。
   4. `prelude_admit` と `file_order_is_replayable`。スレッドが 2 以上で `G.nnodes >= SMALL_FILE` なら並行、そうでなければ **`prelude_admit` が先、順序確認が後**。
   5. `confirm_early`。
   6. `!ordered || getenv("PLU_SEARCH")` なら `F.searched = true` とし、`--only` でなければ `has_cycle()`。真なら `F.wrong` → reject。
   7. `-v` の報告、`g_both` なら `g_rows` 確保、`share_out`、`F.ready` 通知、`worker(&F.ws[0])`。
7. `check_export` に戻る: `F.wrong` なら `EXIT_REJECT`。小さくないファイルは `start_others()`。`all_done()` で待つ。
8. 全レコードがちょうど一回扱われたかを件数と番号の和で確認 (違えば decline)。`--only` 時は省略。
9. `print_totals` (`-v` かつ非 `g_both`)。
10. どれかの `RK` が `saw_forward_ref` で、`!F.searched` かつ `--only` でなければ `has_cycle()`。真なら `EXIT_REJECT` (`g_declined` より優先)。**意味論として必須**。
11. `g_both` なら `report_both`。そうでなければ `g_declined ? EXIT_DECLINE : EXIT_ACCEPT`。
12. `main`: `-v` の行、`tell_times`、`give_back_pages`、`return rc`。

### 1.3 終了コードの決まり方

| コード | 経路 |
|---|---|
| 0 | 全レコードを扱い終え、reject も decline も無い |
| 1 | `reject_now` の `_exit(1)`、`F.wrong` (quot の形、閉路)、後追いの `has_cycle`、`read_export` (形式不正、名前の二重宣言) |
| 2 | `g_declined`、`decline()` のうち `g_escape` が無い場所のもの (即 `_exit(2)`)、使い方の誤り、ファイルを開けない、`--only` の名前が無い |
| 3 | `PLU_BOTH` で二カーネルが不一致 (`EXIT_DISAGREE`) |
| (abort) | `CHECK` 失敗 (`bug`) |

宣言ごとの結果が食い違うときの扱い:

- **reject が出た時点で終了する。** どの worker でも、最初に `reject_now` に達したものが `_exit` する。終了コードは 1 で、どのレコードが先かには依存しない (`-v` の出力だけが依存する)。
- **decline は `g_declined = true` にして次のレコードへ進む。** 後で reject が出れば 1。
- **例外: format 3.1 の「疑わしい block」。** `KernelError` を捕えたあと `block_in_doubt(K)` が真なら (`G.format < 32` かつ、ある `TK_INDUCT` レコードを reference kernel が decline する)、reject を decline に変える。結果はプロセス内で一度だけ計算して `static known` に覚える。
- worker 間の集約は共有の `g_declined` 一つと `_exit` だけ。`WorkerState` の数値は `-v` 用。ほかに集約するのは `records` / `record_sum` と `K->saw_forward_ref` (OR)。
- `run` ラムダ内の `new_kernels` は `attempt` の外なので、そこでの `decline` は即 `_exit(2)` (資源不足のみ)。

### 1.4 コマンドライン引数

| 引数 | 変わること |
|---|---|
| `-j N` | スレッド数。`atoi`、1 未満は 1。既定は `hardware_concurrency()`。読み込みにも使う |
| `-v` | 診断出力と、`check_by_kernels` の計測経路 (呼ぶカーネルと順序は同じ) |
| `--read-only` | 読むだけで 0 |
| `--digest` | `store_digest` の 2 語を stdout に出して 0 |
| `--only NAME` | その名前の safe 宣言のレコードだけ検査。early なし、`threads = 1`、`quot_comes_out`・閉路探索・件数確認を省く (`supply_recursors` 内の `has_cycle` は走る) |
| `--stack-mb N` | worker のスタック (既定 1024)。`CHECK_STACK` の限界を決めるので decline に影響する |
| `--print-pins LABEL` | `PIN_ROOTS` の指紋を `pins.inc` 形式で出力 |
| `--print-closure NAME` | 閉包内の各定数の局所 digest を出力 |
| `--show NAME` | 宣言の型・値・規則を stderr に出力 |
| その他の `-…`、値の欠けたオプション、ファイル未指定 | usage を出して 2 |

ファイル名が複数あれば最後が有効。

### 1.5 環境変数

このグループが読むもの:

| 変数 | 効果 | 判定への影響 |
|---|---|---|
| `PLU_BOTH` (`[0]!='0'`) | 両カーネルを全レコードに走らせる。`PLU_FAST=0` と併用は decline | 終了コード 3 が加わる |
| `PLU_FAST` (`[0]=='0'` で無効) | fast kernel を使わない | 時間と資源のみ (設計上) |
| `PLU_TRACE` | `g_trace`。fast が諦めたときの出力 (`-v` 併用)、`ref_ind.cpp` の出力 | なし |
| `PLU_SEARCH` | 順序が正しくても `has_cycle` を走らせる | format 3.1 の block 不一致 decline が出うる |
| `PLU_LARGE` | 「大きいレコード」の行数閾値。0 は逆順 | スケジュールのみ |
| `PLU_PARTS` | `=1` で小ファイルも大ファイル式に分配。存在するだけで alone モードを切る | スケジュールのみ |
| `PLU_COLD` | `early_begin`: `'2'` で必要名の確認を省く。2 以上で `g_least_steps = 0` (reader も読む) | 先行検査のみ |

このグループの外で読まれるもの: `PLU_STEPS`、`PLU_PB`、`PLU_EVC`、`PLU_VALUES`、`PLU_VALUE_CAP` (`fast_eval.cpp`)、`PLU_CHUNK` ほか reader の調整用、`PLU_POOL`、`PLU_SMALL_PAGES` (`base.cpp`)。
コンパイル時マクロ: `PLU_DEBUG` (`DCHECK`、`order.cpp:133-165` の再検証、`MANY = 1`)、`PLU_SANITIZED` (`deepen_stack` が常に偽)、`PLU_COUNT`、`PLU_ASAN`。

## 2. スレッドモデル

### 2.1 配分

- レコード (`G.tasks[t]`) の区間を `Run::left` (`atomic<u64>`、下位 32bit が次、上位 32bit が終端) で持つ。`g_runs` は `2*threads` 個で、前半が実行中の run、後半が各 worker の開始 run。
- `g_front` より前は `g_next` から短い run (残り行数の `1/(8*threads)`、最大 4096 件) を取る。`g_front` 以降は行数が均等になるよう最初から分割する。`g_front` は、大ファイル (`G.nnodes >= 1<<16` か `PLU_PARTS=1`) なら `seen` (early が見た件数、通常 0)、小ファイルなら `G.ntasks`。
- 手順: `take_run` → `take_whole` (未着手の開始 run。自分の分が先、次にファイル前方から) → `take_half` (残り行数が最大の run の後ろ半分を CAS で奪う)。
- 行数 `>= large_rows()` のレコードは `g_large` に降順で並べ、worker 0 以外が先に取る。二重取りは `Task::begun` の atomic exchange で防ぐ。worker 0 は常にファイル順 (壊れたファイルで後方の無限ループに先に入らないため)。
- alone モード: `G.nnodes < 1<<13` かつ `!g_both` かつ `!PLU_PARTS` かつ `threads > 1`。最初は一人で走り、2 ms 経過 (`worker`)、ref の項が `1<<13` 個 (`K.S.when_long`)、fast の step が `1<<13` 超 (`fast_try`) のいずれかで `fetch_help()`。
- 終了待ちは `join` ではなく `g_running` と条件変数。

atomic なもの: `g_declined`、`g_has_rejection`、`BothRow::fast/ref`、`g_next`、`g_next_large`、`Run::left`、`Task::begun`、`block_in_doubt::known`、`early_begin::seen`、`g_early`、`g_early_next`、`g_put_off[]`、`g_nput_off`、`g_next_put_off`、`g_at_long`、`confirm_early::dropped`、`G.has_quot`、`in_parallel::next`、`order.cpp` の `in_order`。
mutex: `g_mutex` + `g_change`、`share_out` の `listing`。

### 2.2 `-j 1` のとき

`share_out`: `g_workers = 1`、`threads == 1` なので `g_large` は作らない。
`worker`: `W.index == 0` かつ `!g_backwards` なので大レコードのループは飛ばす。
`next_record` は `take_run` で `[0, g_front)` を昇順に切り出し、次に `take_whole` で `[g_front, ntasks)` を取る。
`take_half` は何も見つけない。
`g_alone` は偽、`when_long = nullptr`、`fast_try` は `f()` だけ。

よって移植版の本体は次の形になる。

```
if only != NONE: run(only)
else for t in 0 .. ntasks-1: run(t)

run(t):
  (early は移植しない)
  kernels が未作成なら new_kernels
  both ? run_both(t) : run_task(t)
```

宣言の検査順はファイルのレコード順そのもの。
`PLU_LARGE=0` のときだけ逆順になる (テスト用)。

`-j 1` でも C++ では cold read 時に early 検査が走る (`run_deep(1, …)`)。
early は「受理したものは正しい」最適化で、残すと `Task::early` のレコードが飛ばされる。
移植版では `check_meanwhile` を `nullptr` 固定にし、`Task::early` は常に 0 とする。
差が出うるのは、early なら受理できたレコードが通常経路で資源不足 decline になる場合に限る。

落とせるコード: `Run`、`run_of`、`with_rows`、`share_out`、`begin_large`、`take_*`、`next_record`、`rows_ahead`、`fetch_*`、`work_left`、`started`、`start_thread`、`all_done`、`start_others`、`fetch_help`、`fast_try` の分岐、`deepen_stack`、`early_*`、`put_off`、`confirm_early`、`run_deep`、`in_parallel` (単純ループ)。

## 3. 二カーネル規約

### 3.1 fast kernel を試す条件

- 通常レコード: `for_fast_kernel(t)` = `T.kind == TK_DECL && !T.careful && d.safety == SAFE && d.kind <= DK_OPAQUE` (axiom、def、thm、opaque) かつ `W.F != nullptr`。
- `TK_INDUCT`: `W.F && g_ordered` のときだけ `fast_typed` → `W.F->check_block(t)`。戻り値 0..3 は、型・constructor・recursor のうち何段まで型が付いたか。block 内に unsafe な宣言か well-known 名があれば 0。

### 3.2 答えが確定する条件と引き渡し

- fast kernel は **accept しか言えない**。`true` ならそのレコードは確定 accept。
- `false` (理由は問わない) なら `K.check_task(t, fast_typed(W, t))` (`check.cpp:160-161`)。通常レコードの `fast_typed` は `kind != TK_INDUCT` なので 0。
- reference kernel は accept (正常終了)、reject (`throw KernelError`)、decline (`leave(g_escape)`) の三値。reject は reference kernel だけが出す。

### 3.3 inductive と quotient

- inductive block は必ず reference kernel が検査する。fast の役割は `typed` 段数を渡して、ref 側の型検査の一部を省かせることだけ (`RK::typed`)。
- quotient (`DK_QUOT` の `TK_DECL`) は `kind > DK_OPAQUE` なので reference kernel のみ (`check_quot`)。
- unsafe / partial の通常レコードは fast に行かず、`RK::check_task` が即 return する (検査せず accept)。
- `check_task` は、block 内の各 type を `check_induct_record`、各 ctor を `check_ctor_record`、各 rec を `check_rec_record` にかける (`ref_decl.cpp`、他グループ)。

### 3.4 `Task::careful` と「notes」

- `Task::careful = 1` は「このレコードは reference kernel だけが検査してよい」。`file_order_is_replayable` が立てる。fast kernel は、他の safe 宣言を全部与件とし、非循環性は確認済みという前提で動くため。
  - `TK_INDUCT` は常に 1。
  - `TK_DECL` は、ここまでの行が自分以降の宣言を名指ししていれば 1。quot は `Eq` が自分以降にあるときも 1。
- 「notes on constant rows」(`store.h:5`) は、`Store::crefs` のこと (定数行と literal 行ごとの `(行番号 << 32) | 名前 or CREF_*`)。reader が記録し、`file_order_is_replayable` が下位 32bit を「宣言番号 + 1」に書き換えて使い、`G.crefs = nullptr; G.ncrefs = 0` で捨てる。行そのものには何も書かない。カーネルは参照しない。
  - `store.h` のコメントは簡潔すぎて他の意味にも読めるが、`order.cpp` が行に書き込むコードは無い。

## 4. 型・定数・大域状態

### 4.1 `check.h` / `check.cpp`

- `struct CheckOptions { int threads=1; bool verbose=false; size_t stack_bytes=1<<30; const char* only=nullptr; }`
- `enum { EXIT_DISAGREE = 3 }` (`EXIT_ACCEPT=0, EXIT_REJECT=1, EXIT_DECLINE=2` は `base.h`)
- `struct WhyCount { const char* why; u64 n; u64 ns; }`
- `struct WorkerState` (`:51`): `index`; `at,to` (early の現在区間); `early`; `usual_steps`; `early_n, early_left, early_blocks`; `records, record_sum`; `RK* K`; `FK* F`; `ready`; `kind_ns[8], kind_n[8]` (7 は block); `slowest_ns, slowest_task=NONE`; `why[64], nwhy`; `gave_up_ns, retry_ns`; `ref_only_n, ref_only_ns, typed_n, typed_ns`。
  - 不変条件: 本人だけが書く。`records` の総和は `ntasks`、`record_sum` の総和は `ntasks*(ntasks-1)/2`。
  - 意味を持つのは `index, records, record_sum, K, F, ready` (と early を残すなら `usual_steps`)。
- `enum : u8 { R_NONE=0, R_ACCEPT, R_GAVE_UP, R_REJECT, R_DECLINE, R_SKIP }`
- `struct BothRow { atomic<u8> fast{R_NONE}, ref{R_NONE}; const char* msg=nullptr; }`。`g_rows[ntasks]`。
- `struct Fresh { u32 task; u8 fast, ref; const char* msg; }`
- `struct alignas(64) Run { atomic<u64> left; }` (下位 = 次、上位 = 終端。`lo >= hi` は空)
- `struct Start { void (*run)(void*); void* arg; }`、`struct Others { attr; ws; threads; }`
- `struct First { int threads; WorkerState* ws; bool ready=false; bool searched=false; const char* wrong=nullptr; }`
- `run_deep` 内の `struct One { f; arg; t; }`
- 定数: `ALONE_ROWS=1<<13`、`ALONE_SECONDS=0.002`、`ALONE_STEPS=1<<13`、`LARGE_ROWS=1<<14`、`SMALL_FILE=1<<16`、`AHEAD_ROWS=512`、`EARLY_STEPS=1<<17`、`STEPS_A_CHUNK=1<<13`、`LEAST_STEPS=1<<18`、`MOST_PUT_OFF=1<<12`、`EARLY_FUEL=1<<20`、`EARLY_NODES=1<<20`、`enum {EARLY_NOT_YET, EARLY_SOON, EARLY_ON}`
- 大域: `g_declined, g_verbose, g_quot_init, g_stack_bytes, g_only_task=NONE, g_fast=true, g_ordered=false` (意味あり)、`g_both, g_rows, g_has_rejection` (BOTH)、`g_alone, g_alone_until, g_next, g_front, g_shares, g_large, g_next_large, g_backwards, g_runs, g_workers, g_mutex, g_change, g_running, g_others` (スケジューラ)、`g_early*, g_nput_off, g_next_put_off, g_at_long, g_least_steps` (early)

### 4.2 `order.cpp`

- `struct DepGraph { GenMap seen; Vec<u32> work; Vec<u32> pool; Vec<u8> color; Vec<Frame> path; bool self_loop=false; }`
- `DepGraph::Frame { u32 node, begin, end, pos; }`: `pool[begin..end)` がそのノードの辺。pop で `pool.n = begin`。
- `color`: 0 未訪問、1 経路上、2 完了。添字は宣言番号 (代表)。

### 4.3 `prelude.h` / `prelude.cpp`

- `enum NatOp { OP_ADD=0, OP_SUB, OP_MUL, OP_POW, OP_GCD, OP_MOD, OP_DIV, OP_BEQ, OP_BLE, OP_LAND, OP_LOR, OP_XOR, OP_SHL, OP_SHR, OP_COUNT }`
  - `FK::Op` (`fast.h:492`) は `OP_NONE=0` から始まる別の番号体系なので混同しないこと。
- `enum : u8 { STR_BAD=0, STR_OK=1, STR_UNKNOWN=2 }`
- `struct Prelude`: `nat_ok`; `native` (NatOp ごとの 1bit); `str=STR_BAD`; `bytes=STR_BAD`; `str_by_oflist`; `str_expand`; `bytes_data`; `ba_size`; `ba_get`; `ball_lt, dec_intro, list_length, list_concat, list_set, list_get_d, list_elem, beq, list_get, list_get_fin, fin_mk` (すべて名前 id、初期 `NONE`)。大域 `Prelude P`。
- `struct D16 { u8 b[16]; bool odd=false; }`: `odd` は「Lean release の prelude には無いもの」を含む印で、伝播する。
- `struct Fingerprints`: `ememo, lmemo, nmemo` (id → `digs` の添字+1); `digs`; `Const { D16 name; u8 local[32]; bool odd; u32 from, n; }`; `cmemo` (名前 → `consts` の添字+1); `consts`; `mentions` (定数 i が要る名前は `mentions[from..from+n)`); `met, walked` (定数ごとに clear); `Frame { u32 e; u32 phase; }`; `work`; `seen, todo, closure` (閉包ごとに clear)。
- `struct Pin { name; hex; release; }`、`PINS[]` (番兵 `nullptr`)、`PIN_ROOTS[13]`
- `struct Equations { RK K; E x, y, zero, succ; }`、`enum ListOp { LENGTH, CONCAT, SET, GET_D }`

### 4.4 `implicit.cpp`

- `Arena lists` (追加レコードの `lps`、`ext`、level list の恒久領域)
- `struct ExportRec { RStore& S; Vec<u32> rows, levels; u32 nnodes, nlevels; }`: `rows[local E]` = store の行の place + 1、`levels[local Lv]` = store の level id + 1。件数は成功時だけ `G` に反映する。
- `struct Missing { u32 task, name; }`

### 4.5 このグループが読み書きする外部の型

- `Task { u32 first, ntypes, nctors, nrecs, rows_end; u8 kind, careful, large, begun, early; }`。block の宣言は types、ctors、recs の順に連続する。`rows_end` は「このレコードより前にファイルが定義した式の数」(番号であって place ではない)。
- `Decl { name, type, value, nlp, const u32* lps, u8 kind, safety, hint, flags, u32 height, task, n1..n4, const u32* ext }`。`ext`: induct は `[nall, all.., nctors, ctors..]`、rec は `[nall, all.., nrules, (ctor, nfields, rhs)..]`、def/thm/opaque は `[nall, all..]`。
- 行の **place** は `番号 * 3` (`row_at`)。`Decl::type/value`、行の子、rule の rhs は place。`Task::rows_end`、`nnodes`、`crefs` の上位は番号。

## 5. 関数一覧

「外部呼び出し」は他ファイルの関数。
`G` / `P` / `WK` は大域 store、prelude、well-known 名。
`fprintf` などの標準関数は省いた。
無名ラムダは親関数に含める。

### 5.1 `main.cpp`

| # | 名前 | 範囲 | signature | 内容 | 外部呼び出し | 大域状態 |
|--|--|--|--|--|--|--|
|1|`cpuid`|main.cpp:10-12|`void(u32 leaf,u32 part,u32* to)`|inline asm (x86_64 のみ)|—|—|
|2|`processor`|main.cpp:16-26|`const char*()`|CPU 名|—|static `name[49]`|
|3|`tell_caches`|main.cpp:30-47|`void()`|cache 構成を出力|—|—|
|4|`tell_times`|main.cpp:51-92|`void(double begun,int threads)`|`g_times.bytes >= LARGE_FILE` のとき時間報告 (`-v` 無しでも出る)|`now_seconds`,`memory_counts`,`getrusage`,`lone_read`,`clock_rate`|`g_times`,`G`|
|5|`tell` (lambda)|main.cpp:76-81|`(const char*,const MemoryCounts&,const MemoryCounts&)`|区間ごとの CPU/page 数|—|capture `counted`|
|6|`main`|main.cpp:94-173|`int(int,char**)`|引数解析、読み込み、分岐、検査|`now_seconds`,`read_export`,`check_meanwhile`,`find_name_path`,`RK::init/begin_task`,`RStore::import`,`dbg_term`,`prelude_print_closure`,`prelude_print_pins`,`store_digest`,`check_export`,`give_back_pages`|`G`,`g_times`|

### 5.2 `check.cpp`

| # | 名前 | 範囲 | signature | 内容 | 外部呼び出し | 大域状態 |
|--|--|--|--|--|--|--|
|1|`reject_now`|check.cpp:35-42|`[[noreturn]] void(const Decl*,const char*)`|`_exit(1)`|`name_to_string`|`g_verbose`|
|2|`cpu_ns`|check.cpp:77-81|`u64()`|thread CPU 時刻|`clock_gettime`|—|
|3|`note_why`|check.cpp:83-92|`void(WhyCount*,u32*,const char*,u64,u64)`|理由別集計 (64 種まで)|—|—|
|4|`for_fast_kernel`|check.cpp:95-100|`bool(u32 t)`|fast に出せるか|—|`G`|
|5|`fast_may_check`|check.cpp:101-101|`bool(const WorkerState&,u32)`|`W.F && for_fast_kernel`|—|—|
|6|`block_in_doubt`|check.cpp:110-120|`bool(RK&)`|format 3.1 で decline する block があるか|(`ref_answer`)|`G`, static `known`|
|7|`fast_try`|check.cpp:134-143|`template<T,F> T(FK&,T good,F&&)`|alone 中は短い予算で試し、長ければ助けを呼んで再実行|—|`g_alone`,`FK::first_try/steps`|
|8|`fast_accepts`|check.cpp:146-148|`bool(WorkerState&,u32)`|`check_decl`|`FK::check_decl`|`G`|
|9|`fast_typed`|check.cpp:150-153|`u32(WorkerState&,u32)`|block の typed 段数|`FK::check_block`|`g_ordered`,`G`|
|10|`check_by_kernels`|check.cpp:155-204|`void(WorkerState&,u32)`|fast → ref。`KernelError` を reject / doubt decline に|`RK::check_task`,`decline`,`name_to_string`,`xfree`|`g_verbose`,`g_trace`,`RK::failed_decl`,`FK::why`|
|11|`run_task`|check.cpp:206-217|`void(WorkerState&,u32)`|`attempt(g_escape)` で包み decline を記録|`attempt`,`name_to_string`|`g_escape`,`g_decline_msg`,`g_declined`,`K.S.when_long`,`g_alone`|
|12|`ref_answer`|check.cpp:234-247|`u8(RK&,u32,const char**,u32 typed=0)`|ref の答えを値にする|`attempt`,`RK::check_task`|`g_escape`|
|13|`fast_answer`|check.cpp:251-258|`u8(WorkerState&,u32)`|fast 側の答え (BOTH)|`FK::check_decl`|`G`|
|14|`run_both`|check.cpp:263-275|`void(WorkerState&,u32)`|両方走らせ記録|—|`g_rows`,`g_has_rejection`,`g_ordered`|
|15|`stands_on_rejected`|check.cpp:278-296|`bool(u32 t,bool direct=false)`|依存先に reject/skip があるか (BFS)|`record_deps`,`GenMap`|`g_rows`,`G`|
|16|`new_fast_kernel`|check.cpp:298-303|`void(WorkerState&)`|`FK` 作成、format、quot_init|`FK::init`|`G`,`g_quot_init`|
|17|`new_ref_kernel`|check.cpp:304-309|`void(WorkerState&)`|`RK` 作成|`RK::init`|`G`,`g_quot_init`|
|18|`new_kernels`|check.cpp:310-321|`void(WorkerState&)`|両カーネルの準備。early の `F` は `start_over`|`FK::start_over`|`g_fast`,`g_quot_init`|
|19|`fresh_thread`|check.cpp:324-333|`void*(void*)`|新しいカーネルで 1 件再検査|`set_stack_limit`|`g_stack_bytes`|
|20|`report_both`|check.cpp:335-381|`int(const pthread_attr_t*)`|集計: disagree→3、rejected&&!doubt→1、undecided→2、他 0|`name_to_string`,`xfree`,`pthread_*`|`g_rows`,`G`,`g_verbose`|
|21|`rows_before`|check.cpp:411-411|`u32(u32 t)`|直前レコードの `rows_end`|—|`G`|
|22|`rows_of`|check.cpp:412-412|`u32(u32 t)`|レコードの行数|—|`G`|
|23|`run_of`|check.cpp:427-427|`u64(u32 lo,u32 hi)`|区間の詰め込み|—|—|
|24|`large_rows`|check.cpp:432-435|`u32()`|閾値 (`PLU_LARGE`)|`getenv`|—|
|25|`with_rows`|check.cpp:439-448|`u32(u32 lo,u32 hi,u64 rows)`|行数で区切る二分探索|—|`G`|
|26|`share_out`|check.cpp:451-479|`void(u32 threads,u32 seen)`|run と `g_large` の準備|`in_parallel`,`std::sort`|`g_shares,g_workers,g_runs,g_front,g_backwards,g_large,g_both`,`G`|
|27|`begin_large`|check.cpp:482-482|`bool(u32 t)`|atomic exchange で取得|—|`G.tasks[].begun`|
|28|`take_run`|check.cpp:484-493|`bool(Run&)`|前方から短い run|—|`g_next,g_front,g_shares`|
|29|`take_whole`|check.cpp:497-508|`bool(Run&)`|未着手の開始 run|—|`g_runs,g_workers`|
|30|`take_half`|check.cpp:510-533|`bool(Run&)`|work stealing|—|`g_runs,g_workers`|
|31|`next_record`|check.cpp:535-542|`u32(Run&)`|次のレコード、無ければ `NONE`|—|—|
|32|`rows_ahead`|check.cpp:549-555|`bool(u32 t,u32 ntasks,u32* from,u32* to)`|prefetch 範囲|—|`G`|
|33|`fetch_rows`|check.cpp:556-562|`void(u32,u32)`|prefetch|`__builtin_prefetch`|`G`|
|34|`fetch_parts`|check.cpp:563-572|`void(u32,u32)`|prefetch (子)|`Rows::fetch`|`G`|
|35|`work_left`|check.cpp:575-578|`bool()`|他 worker の仕事があるか|—|`g_runs,g_next,g_front`|
|36|`worker`|check.cpp:580-605|`void(void*)`|worker 本体|—|`g_only_task,g_backwards,g_next_large,g_large,g_runs`,`G`|
|37|`run` (lambda)|check.cpp:582-590|`(u32 t)`|件数記録、early は飛ばす、`run_task`/`run_both`|`now_seconds`|`g_alone,g_alone_until,g_both`|
|38|`print_totals`|check.cpp:607-652|`void(WorkerState*,int)`|`-v` の集計|`FK::totals`,`FastStats::add/print`,`name_to_string`,`xfree`|`g_fast`,`G`|
|39|`started`|check.cpp:663-673|`void*(void*)`|スレッドの入口|`set_stack_limit`|`g_running,g_mutex,g_change`|
|40|`start_thread`|check.cpp:674-684|`bool(const pthread_attr_t*,void(*)(void*),void*)`|起動|`pthread_create`|`g_running`|
|41|`all_done`|check.cpp:685-689|`void()`|全終了待ち|—|`g_running`|
|42|`start_others`|check.cpp:694-697|`void()`|worker 1.. を起動|—|`g_others`|
|43|`fetch_help`|check.cpp:698-701|`void()`|alone 解除|—|`g_alone`|
|44|`deepen_stack`|check.cpp:708-735|`bool()`|main のスタックを伸ばせるか|`getrlimit`,`setrlimit`,`mmap`,`munmap`|`g_stack_bytes`|
|45|`early_begin`|check.cpp:776-805|`bool(u32 records)`|必要名が揃えば prelude を admit|`find_name_path`,`Store::decl_at`,`find_wellknown_names`,`prelude_admit`|`g_early*`,`G.ndecls`,`WK`,`g_quot_init`|
|46|`early_block`|check.cpp:813-833|`bool(WorkerState&,u32)`|block を予算付きで検査|`FK::check_block`,`attempt`,`RK::check_task`|`K.early/fuel/S.most`|
|47|`early_check`|check.cpp:836-852|`bool(WorkerState&,u32,u64)`|1 件の先行検査。偽は step 不足|`FK::check_decl`|`Task::early`,`F.hidden_at/hidden_n/step_limit`|
|48|`put_off`|check.cpp:854-857|`void(u32)`|後回し列へ|—|`g_put_off,g_nput_off`|
|49|`early_long`|check.cpp:858-871|`bool(WorkerState&,u64)`|後回し分を処理|—|`g_put_off,g_next_put_off,g_at_long`|
|50|`early_step`|check.cpp:873-900|`bool(u32 thread,u32 records,u64 chunks_left)`|`Meanwhile::step`|—|`g_early,g_early_ws,g_early_next`|
|51|`confirm_early`|check.cpp:903-932|`void(WorkerState*,int)`|順序・重複・bare が駄目なら early を取り消す|`in_parallel`,`forget_const_info(s)`|`g_ordered`,`G`,`WK`,`g_times.early`|
|52|`run_deep`|check.cpp:935-953|`void(u32 n,void(*f)(void*,u32),void*)`|`Meanwhile::run`|`pthread_attr_*`,`decline`|`g_stack_bytes`|
|53|`go` (lambda)|check.cpp:941-945|`(void*)`|`One` を展開して呼ぶ|—|—|
|54|`first_thread`|check.cpp:964-1019|`void(void*)`|検査前の全段と worker 0|`quot_comes_out`,`supply_recursors`,`prelude_admit`,`file_order_is_replayable`,`has_cycle`,`now_seconds`,`std::thread`|`g_only_task,g_quot_init,g_verbose,g_ordered,g_both,g_rows,g_early_next`,`G`|
|55|`look_at_order` (lambda)|check.cpp:977-980|`(int threads)`|順序確認|`file_order_is_replayable`|`g_ordered`|
|56|`take_options`|check.cpp:1021-1028|`void(const CheckOptions&)`|options と env|`getenv`,`decline`|`g_verbose,g_trace,g_stack_bytes,g_fast,g_both`|
|57|`check_meanwhile`|check.cpp:1030-1041|`const Meanwhile*(const CheckOptions&)`|early の準備|—|`g_early_ws,g_early_threads`, static `m`|
|58|`check_export`|check.cpp:1043-1108|`int(const CheckOptions&)`|全体の段取りと判定|`find_name_path`,`stored_decl`,`has_cycle`,`set_stack_limit`,`pthread_*`,`decline`|`g_quot_init,g_only_task,g_alone*,g_others,g_declined,g_both`,`G`,`K->saw_forward_ref`|

`check.h` に関数本体は無い。

### 5.3 `order.h` / `order.cpp`

| # | 名前 | 範囲 | signature | 内容 | 外部呼び出し | 大域状態 |
|--|--|--|--|--|--|--|
|1|`in_parallel`|order.h:16-30|`template<F> void(int threads,u64 n,u64 step,F&&)`|`[0,n)` を step ごとに並列実行|`std::thread`|—|
|2|`work` (lambda)|order.h:18-24|`()`|chunk を取って `f(lo,hi)`|—|`next`|
|3|`stored_decl`|order.cpp:7-13|`const Decl*(u32 name)`|safe な宣言か null|`Store::decl_at`|`G`|
|4|`rep_of`|order.cpp:15-39|`u32(const Decl*)`|block の代表宣言番号 (最大 3 hop)|—|`G`|
|5|`decl_p1`|order.cpp:45-45|`u32(u32 name)`|宣言番号+1、無ければ 0|—|`G.decl_of_name`|
|6|`max_of`|order.cpp:48-53|`u32(initializer_list<u32>)`|最大値|—|—|
|7|`decls_in`|order.cpp:55-55|`u32(const Task&)`|レコードの宣言数|—|—|
|8|`file_order_is_replayable`|order.cpp:60-169|`bool(int threads)`|§7.1|(`in_parallel`)|`G.crefs/ncrefs/tasks/decls`,`WK`|
|9|`record_p1` (lambda、`PLU_DEBUG`)|order.cpp:136-136|`(u32 d)`|宣言のレコード番号+1|—|`G`|
|10|`DepGraph::edge`|order.cpp:186-198|`void(u32 name,u32 self,bool block)`|辺追加、自己ループ検出|—|members|
|11|`DepGraph::consts`|order.cpp:200-233|`void(u32 root,u32 self,bool block)`|項を走査して辺を集める|`node_tag`|`G.nodes`,`WK`,`P.str_by_oflist`|
|12|`DepGraph::deps`|order.cpp:236-257|`void(u32 node)`|ノードの依存|—|`G.decls`,`WK.Eq`|
|13|`DepGraph::open`|order.cpp:259-268|`void(u32 node)`|DFS frame を積む|—|members|
|14|`DepGraph::cyclic`|order.cpp:270-293|`bool()`|反復 DFS|—|`G.ndecls`|
|15|`blocks_agree`|order.cpp:300-311|`bool()`|block の型が同じ `all` を持つか|`memcmp`|`G`|
|16|`quot_comes_out`|order.cpp:313-335|`bool()`|Quot 4 定数の形 (3.1 のみ)|—|`G`,`WK`|
|17|`said` (lambda)|order.cpp:315-318|`const Decl*(u32 name)`|safety を問わず引く|—|`G.decl_of_name`|
|18|`has_cycle`|order.cpp:337-342|`bool()`|閉路探索|`decline`|`G.format`|
|19|`record_deps`|order.cpp:344-358|`void(u32 task,Vec<u32>& reps)`|レコードの依存 (代表)|—|`G`|

### 5.4 `prelude.h` / `prelude.cpp`

| # | 名前 | 範囲 | signature | 内容 | 外部呼び出し | 大域状態 |
|--|--|--|--|--|--|--|
|1|`Prelude::list_op`|prelude.h:53-56|`bool(u32 name) const`|list native 対象か (`list_elem`,`list_get` は含まない)|—|—|
|2|`Prelude::list_arity`|prelude.h:57-57|`u32(u32 name) const`|length 2、set/getD 4、他 3|—|—|
|3|`Prelude::op`|prelude.h:58-58|`bool(u32 o) const`|bit 検査|—|—|
|4|`safe_decl`|prelude.cpp:12-18|`const Decl*(u32 name)`|safe 宣言 (NONE 可)|`Store::decl_at`|`G`|
|5|`strip`|prelude.cpp:23-26|`u32(u32 e)`|MDATA を剥ぐ|`node_tag`|`G.nodes`|
|6|`level_value`|prelude.cpp:29-49|`bool(u32 l,u64* out,int depth=0)`|閉じた level の値 (深さ 64 まで)|—|`G.levels`|
|7|`level_is_param`|prelude.cpp:51-53|`bool(u32 l,u32 p)`|param p か|—|`G.levels`|
|8|`level_is_param_succ`|prelude.cpp:55-57|`bool(u32,u32)`|p+1 か|—|`G.levels`|
|9|`g_const0`|prelude.cpp:60-63|`bool(u32 e,u32 name)`|level 無し定数|`const_levels`|`G`|
|10|`g_const_closed`|prelude.cpp:66-72|`bool(u32,u32,u64)`|`name.{v}`|`const_levels`|`G`|
|11|`g_const_param`|prelude.cpp:75-80|`bool(u32,u32,u32)`|`name.{p}`|`const_levels`|`G`|
|12|`g_pi`|prelude.cpp:82-88|`bool(u32,u32* dom,u32* body)`|Pi 分解|—|`G`|
|13|`g_app`|prelude.cpp:90-96|`bool(u32,u32* fn,u32* arg)`|App 分解|—|`G`|
|14|`g_bvar`|prelude.cpp:98-101|`bool(u32,u32 idx)`|bvar か|—|`G`|
|15|`g_sort_closed`|prelude.cpp:103-107|`bool(u32,u64)`|`Sort v`|—|`G`|
|16|`g_type_of_param`|prelude.cpp:110-113|`bool(u32,u32 p)`|`Sort (p+1)`|—|`G`|
|17|`ctor_decl`|prelude.cpp:116-121|`const Decl*(name,induct,cidx,nparams,nfields,nlp)`|ctor の形|—|—|
|18|`induct_decl`|prelude.cpp:124-134|`const Decl*(name,nlp,nparams,const u32* ctors,nctors)`|単独 block の inductive (添字 0)|—|—|
|19|`nat_shape`|prelude.cpp:137-147|`bool()`|`Nat` の形|—|`WK`|
|20|`fn_decl`|prelude.cpp:150-161|`const Decl*(name,a,b,c)`|`A→B→C` / `A→C`、nlp 0 (kind は問わない)|—|—|
|21|`list_shape`|prelude.cpp:164-187|`bool()`|`List` の形|—|`WK`|
|22|`list_of` (lambda)|prelude.cpp:172-175|`(u32 e,u32 p,u32 idx)`|`List.{p} #idx`|—|`WK`|
|23|`oflist_shape`|prelude.cpp:191-204|`bool()`|3.1 の `String.ofList`|—|`P.nat_ok`,`WK`|
|24|`string_shape`|prelude.cpp:208-220|`bool()`|`String` (ByteArray 版) の形|—|`WK`|
|25|`bytes_shape`|prelude.cpp:223-233|`bool()`|`ByteArray` の形|—|`WK`|
|26|`Fingerprints::~Fingerprints`|prelude.cpp:274-281|destructor|Vec 解放|`Vec::release`|—|
|27|`Fingerprints::cut`|prelude.cpp:283-290|`static D16(Sha256&,bool odd)`|先頭 16 byte|`Sha256::finish`|—|
|28|`Fingerprints::keep`|prelude.cpp:291-295|`D16(GenMap&,u32 id,D16)`|memo 登録|`GenMap::put`|`digs`|
|29|`Fingerprints::name_dig`|prelude.cpp:297-318|`D16(u32 name)`|名前の digest|`Sha256`,`name_kind/len`|`G.names`,`nmemo`|
|30|`Fingerprints::level_dig`|prelude.cpp:320-357|`D16(u32 l,int depth=0)`|level の digest (深さ 512)|`Sha256`|`G.levels`,`lmemo`|
|31|`Fingerprints::want`|prelude.cpp:360-366|`void(u32 name)`|参照定数を記録 (定数内で一意)|`GenMap::slot`|`met`,`mentions`|
|32|`Fingerprints::memo`|prelude.cpp:368-368|`D16(u32 e)`|計算済み digest|`GenMap::find`|`ememo`|
|33|`Fingerprints::expr_dig`|prelude.cpp:373-460|`D16(u32 root)`|項の digest (反復)|`Sha256`,`const_levels`,`node_ptr`,`node_u64`|`G.nodes`,`work`,`walked`,`ememo`,`WK.Nat`|
|34|`add` (lambda, expr_dig)|prelude.cpp:418-421|`(const D16&)`|追加と odd 伝播|`Sha256::add`|—|
|35|`Fingerprints::constant`|prelude.cpp:463-541|`u32(u32 name)`|定数の局所 digest|`Sha256`|`G`,`WK.Eq`,`cmemo,consts,mentions`|
|36|`add` (lambda, constant)|prelude.cpp:472-475|`(const D16&)`|同上|`Sha256::add`|—|
|37|`Fingerprints::run`|prelude.cpp:544-581|`bool(u32 root,u8 out[32],u32* nconsts=nullptr)`|閉包の指紋|`std::sort`,`Sha256`|`seen,todo,closure`|
|38|`to_hex`|prelude.cpp:584-591|`void(const u8[32],char[65])`|16 進小文字|—|—|
|39|`fingerprint`|prelude.cpp:593-598|`bool(Fingerprints&,u32,char[65],u32*=nullptr)`|run + to_hex|—|—|
|40|`pinned`|prelude.cpp:614-623|`bool(Fingerprints&,const char*,bool verbose)`|`PINS` との照合|`find_name_path`|`PINS`|
|41|`prelude_print_closure`|prelude.cpp:626-648|`void(const char*)`|閉包を出力|`find_name_path`,`name_to_string`,`xfree`|`G`|
|42|`prelude_print_pins`|prelude.cpp:650-662|`void(const char* label)`|pin 行を出力|`find_name_path`|`PIN_ROOTS`|
|43|`Equations::start`|prelude.cpp:671-683|`void()`|`RK` と x,y,zero,succ|`RK::init/begin_task`,`RStore::mk_const/new_local`|`G`,`WK`|
|44|`Equations::c`|prelude.cpp:684-684|`E(u32 name)`|level 無し定数|`mk_const`|—|
|45|`Equations::s`|prelude.cpp:685-685|`E(E)`|`Nat.succ a`|`mk_app`|—|
|46|`Equations::ap`|prelude.cpp:686-686|`E(u32 f,E,E)`|2 引数適用|`mk_app`|—|
|47|`Equations::ap1`|prelude.cpp:687-687|`E(u32 f,E)`|1 引数適用|`mk_app`|—|
|48|`Equations::list_op`|prelude.cpp:692-733|`u32(const char* path,ListOp)`|型と cons 等式の確認。成功で名前、失敗で `NONE`|`find_name_path`,`Levels::param/succ`,`mk_sort/mk_const/new_local/mk_app`|`WK`|
|49|`list_of` (lambda, list_op)|prelude.cpp:697-700|`(u32 e,u32 i)`|`List.{p} #i`|—|`WK`|
|50|`at_alpha` (lambda, list_op)|prelude.cpp:717-717|`(u32 n)`|`n.{u} α`|`mk_const/mk_app`|—|
|51|`cons` (lambda)|prelude.cpp:720-720|`(E h,E t)`|cons セル|`mk_app`|—|
|52|`cat` (lambda)|prelude.cpp:726-726|`(E l)`|`concat l a`|`mk_app`|—|
|53|`apply` (lambda)|prelude.cpp:729-729|`(E l,E i)`|`f l i a`|`mk_app`|—|
|54|`Equations::list_elem`|prelude.cpp:737-777|`bool(u32 elem,u32 cmp)`|`List.elem` の等式|`find_name_path`, `RStore`|`WK`|
|55|`type` (lambda)|prelude.cpp:754-763|`bool(const Decl*,bool list)`|`(α) (BEq α) α (α \| List α) → Bool`|—|—|
|56|`at_alpha` (lambda, list_elem)|prelude.cpp:768-768|`(u32 n)`|`n.{u} α`|`mk_const/mk_app`|—|
|57|`call` (lambda)|prelude.cpp:771-771|`(u32 f,E arg)`|`f α inst a arg`|`mk_app`|—|
|58|`Equations::list_get`|prelude.cpp:781-807|`bool(u32 name)`|`List.get!Internal` の cons 2 等式|`find_name_path`, `RStore`|`WK`,`G.nodes`|
|59|`at_alpha` (lambda, list_get)|prelude.cpp:798-798|`(u32 n)`|`n.{u} α`|`mk_const/mk_app`|—|
|60|`Equations::eq`|prelude.cpp:811-825|`bool(E l,E r)`|fuel 4000000 で `is_def_eq`。例外と escape はすべて偽|`attempt`,`RK::is_def_eq`|`g_escape`,`K.fuel`|
|61|`prelude_admit`|prelude.cpp:828-958|`void(bool verbose)`|§6|`find_name_path`|`P`,`WK`,`G.format`|
|62|`S1` (lambda)|prelude.cpp:836-836|`(E a)`|succ|—|—|
|63|`has` (lambda)|prelude.cpp:837-837|`(u32 name)`|safe 宣言があるか|—|—|

### 5.5 `implicit.cpp`

| # | 名前 | 範囲 | signature | 内容 | 外部呼び出し | 大域状態 |
|--|--|--|--|--|--|--|
|1|`ExportRec::ExportRec`|implicit.cpp:20-30|`(RStore&,u32 ne,u32 nl)`|既知の local→global 対応を種まき (`S.lv.imp`,`S.imp`)|`Vec::resize_zero`|`RStore` 内部表|
|2|`ExportRec::level`|implicit.cpp:32-48|`u32(Lv)`|level を store へ (再帰)|`decline`,`CHECK_STACK`|`G.levels,level_flags,level_cap,nnames`|
|3|`ExportRec::reads`|implicit.cpp:50-54|`static u64(u32 id)`|行の参照変数 mask|`node_sup`,`decline`|`G.nodes`|
|4|`ExportRec::row`|implicit.cpp:56-105|`u32(E)`|項を行に写す (再帰、共有は memo)|`RStore::const_lvls`,`row_at`,`decline`|`G.nodes,nnames,node_cap`,`lists`|
|5|`ExportRec::recursor`|implicit.cpp:107-125|`Decl(u32 task,const Decl*)`|type、lps、ext を恒久化|`decline`|`lists`,`G.nnames`|
|6|`supply_recursors`|implicit.cpp:129-205|`void(bool quot_init,bool verbose)`|§8|`find_name_str`,`has_cycle`,`reserve_pages`,`release_pages`,`RK::init/check_task`,`env->find`,`attempt`,`Arena::mark/release_to/free_all`|`G` 全般,`g_escape`,`lists`|

## 6. prelude の native 規則

`prelude_admit` は `P = Prelude()` で初期化してから順に立てる。
early で一度呼ばれていても、`first_thread` で呼び直して上書きする。

### 6.1 一覧と証拠 (この順に判定する)

前提: `nat_ok = nat_shape()`。
`Nat : Sort 1` が単独 block、ctor が `zero : Nat` と `succ : Nat → Nat` の 2 つ。
偽なら下の Nat 系と list 系はすべて立たない。

| 規則 | 証拠 (型は `fn_decl`、等式は `Equations::eq`) | 追加の前提 |
|---|---|---|
| Nat literal、`Nat.succ` の literal 計算 | `nat_ok` | — |
| `Nat.add` | `N→N→N`; `add x 0 = x`; `add x (y+1) = succ (add x y)` | — |
| `Nat.sub` | `pred 0 = 0`; `pred (x+1) = x`; `sub x 0 = x`; `sub x (y+1) = pred (sub x y)` | `Nat.pred` が safe 宣言 |
| `Nat.mul` | `mul x 0 = 0`; `mul x (y+1) = add (mul x y) x` | ADD |
| `Nat.pow` | `pow x 0 = 1`; `pow x (y+1) = mul (pow x y) x` | MUL |
| `Nat.beq` | `N→N→Bool`; `(0,0)=true`, `(0,y+1)=false`, `(x+1,0)=false`, `(x+1,y+1)=beq x y` | `Bool.true/false` |
| `Nat.ble` | `(0,0)=true`, `(0,y+1)=true`, `(x+1,0)=false`, `(x+1,y+1)=ble x y` | 同上 |
| `Nat.shiftLeft` | `shl x 0 = x`; `shl x (y+1) = shl (mul 2 x) y` | MUL |
| `Nat.div`,`mod`,`gcd`,`land`,`lor`,`xor` | `N→N→N` かつ指紋一致 | — |
| `Nat.shiftRight` | `shr x 0 = x`; `shr x (y+1) = div (shr x y) 2` | DIV |
| `ball_lt`,`dec_intro` | `Decidable.intro` が ctor (cidx 0, params 1, fields 2, nlp 0) かつ `Nat.decidableBallLT` の指紋一致 | — |
| `list_get` (`List.get!Internal`) | DK_DEF, nlp 1, `list_shape`, 型 `(α : Type u) [Inhabited.{u+1} α] → List α → Nat → α`; `get (h::t) 0 = h`; `get (h::t) (x+1) = get t x` | — |
| `list_elem`,`beq` (`List.elem`,`BEq.beq`) | 型の形、`Bool` の形、`Bool.or true v = true`、`or false v = v`、`elem a [] = false`、`elem a (h::t) = or (beq a h) (elem a t)` | `list_shape` |
| `list_length` | `length [] = 0`; `length (h::t) = succ (length t)` | `list_shape` |
| `list_concat` | `concat [] a = [a]`; `concat (h::t) a = h :: concat t a` | `list_shape` |
| `list_set` | `set (h::t) 0 a = a::t`; `set (h::t) (x+1) a = h :: set t x a` (nil の等式は無い) | `list_shape` |
| `list_get_d` | `getD (h::t) 0 a = h`; `getD (h::t) (x+1) a = getD t x a` (nil の等式は無い) | `list_shape` |
| `list_get_fin`,`fin_mk` (`List.get`,`Fin.mk`) | `List.get` の指紋一致 | `list_shape` |

文字列と byte array (`nat_ok` の外で判定する):

- `str_pinned` = `String` が safe 宣言で指紋一致。
- format 3.1 (`G.format < 32`): `oflist_shape()` なら `str = OK, str_by_oflist, str_expand`。次に `str_pinned` なら `OK`。それ以外は `string_shape() ? UNKNOWN : BAD`。`bytes` は `BAD` のまま。`oflist_shape` は `nat_ok`、`list_shape`、`Char : Sort 1`、`String : Sort 1`、`Char.ofNat : Nat → Char`、`String.ofList : List Char → String` を要求する。
- format 3.2: `ba_pinned` = `ByteArray` の指紋一致。`bytes = ba_pinned ? OK : bytes_shape() ? UNKNOWN : BAD`。`str = str_pinned && ba_pinned ? OK : string_shape() ? UNKNOWN : BAD`。`ba_pinned && nat_ok` なら `bytes_data` (`UInt8.ofNat`)、`ba_size` (`ByteArray.size`)、`ba_get` (`ByteArray.getAsNat!`) を各指紋で立てる。

### 6.2 証拠が無いとき

| 状況 | 結果 |
|---|---|
| native 演算・list 規則・ballLT が off | 普通に unfold する (遅い。資源不足で decline になりうる) |
| `!nat_ok` で数値 literal | reference は `kfail` (reject、`ref_tc.cpp:319`)。fast は諦める |
| `str == STR_BAD` / `bytes == STR_BAD` で literal | reject (`ref_tc.cpp:325`,`:337`) |
| `STR_UNKNOWN` で literal | decline (`ref_tc.cpp:327`,`:339`) |
| `ba_size` / `ba_get` が off | その native 演算をしない |

`P` の利用先は `fast_eval/whnf/tc.cpp`、`ref_tc.cpp`、`closed.cpp`、`order.cpp` (`str_by_oflist`)。

### 6.3 指紋の計算

整数は little endian。`dig16(x)` は SHA-256 の先頭 16 byte。

- 名前: `dig16(0x20, 根から各成分: u8 kind, (NUM なら u64 値、他は u32 長さ + bytes))`。4096 成分以上は odd。
- level: ZERO `0x10`; SUCC `0x11 a`; MAX `0x12 a b`; IMAX `0x13 a b`; PARAM `0x14 name`; 深さ 512 超か範囲外は `0x1F` で odd。
- 項: `u8 (1+tag)` の後、BVAR `u32 idx`; SORT level; CONST `name, u32 n, levels`; PROJ `name, u32 field, 子`; NAT big `u32 n, u64 limbs`、small `u32 (v?1:0)` と v≠0 なら `u64 v`; STR/BYTES は odd; APP/LAM/PI/LET は子の digest。束縛名、binder info、LET の nondep は入れない。MDATA は子と同じ digest。
- 定数の局所 digest (32 byte 全体): safe 宣言が無ければ `0xFF` で odd。あれば `u8 (0x40+kind), u32 nlp, lps の名前 digest, 型`。続いて kind 別:
  - DEF/OPAQUE: 値。THM/AXIOM: なし。
  - QUOT: `u32 n1`、`Eq` を依存に追加。
  - INDUCT: `u32 n1, u32 n2, u32 nall, all の名前, u32 nctors, ctor の名前` (all と ctor は依存に追加)。
  - CTOR: `n1 の名前, u32 n2, n3, n4` (n1 は依存)。
  - REC: `u32 n1..n4`、all は依存にだけ追加 (hash しない)、`u32 nrules`、各 `ctor 名, u32 nfields, rhs`。
- 依存は項中の CONST と PROJ の名前、NAT literal なら `Nat`。
- 閉包: root から LIFO でたどる。定数が odd なら指紋なし。処理前に `closure.n > 20000` なら指紋なし。名前 digest の `memcmp` 順 (同値なら `consts` の添字順) に並べ、`SHA-256(0x7E, u32 n, 各 name16 + local32)`。
- 照合: `PINS` に `name` と 64 桁 hex の両方が一致する行があれば真。root ごとに独立で、release の混在を許す。

`pins.inc` は 39 行: 4.34.0-rc2 が 12、4.35.0 が 9、4.37.0 が 5、4.38.0-rc1 が 13。そのまま定数表として移す。
生成は `tools/make-pins.sh` が `--print-pins` を使う。
SHA-256 本体は `sha256.cpp` (他グループ)。

## 7. order

### 7.1 順序確認 `file_order_is_replayable`

1. literal の代表値 (宣言番号+1 の最大): `nat` = Nat, zero, succ; `list` = List, cons, nil; `bytes` = ByteArray, Array, Array.mk, UInt8, UInt8.ofNat, list, nat; `str` = 3.1 なら String, String.ofList, Char, Char.ofNat, list, nat、3.2 なら String, bytes。
2. `crefs` の下位 32bit を解決値に書き換える。
3. レコード順に、`rows_end` より前の行が名指しした値の累積最大 `run` を持つ (到達可能性ではなくファイル先頭からの累積で、保守的)。
4. `TK_INDUCT`: `careful = 1`。`run > first + n` なら不順。block の safe 宣言の `rep_of` がすべて `[first, first+n)` 内かつ同一でなければ不順。
5. `TK_DECL`: `careful = run > first || (kind == QUOT && decl_p1(Eq) > first)`。`careful && safe` なら不順。

単一スレッドでは、`j = 0; run = 0` から `for t` で `while j < ncrefs && crefs[j]>>32 < rows_end` と進めるだけになる (`furthest` と二分探索は不要)。
計算量は O(ncrefs + ntasks + ndecls)。

不順なら閉路探索に進む。不順そのものは判定ではない。

### 7.2 依存グラフと閉路探索 `has_cycle`

- ノード: safe 宣言の代表 `rep_of`。inductive block (型、ctor、recursor) は `all` の先頭の型に潰れる。
- 辺:
  - inductive 代表: block の各型の型と、その ctor の型に現れる定数。
  - quot: `Eq` だけ (型は走査しない)。
  - axiom/def/thm/opaque: 型と値 (定理の証明も含む)。
  - 代表になれなかった ctor/rec: 辺なし。
  - NAT → `Nat`、STR → `String` (`P.str_by_oflist` なら `String.ofList, Char.ofNat, List.cons, List.nil, Nat` も)、BYTES → `ByteArray`。
  - PROJ は構造体式だけをたどる (構造体名は辺にしない)。MDATA はたどる。
- 自己辺: block が自分の型・ctor を指すのは無視。それ以外 (block が自分の recursor、def が自分) は閉路。
- 手順: 明示スタックの三色 DFS。
- 計算量: `seen` はノードごとに消すので、O(V + E + 各宣言が到達する異なる行数の総和)。行 DAG を宣言間で共有 memo しないため、最悪は宣言数×行数。
- 結果: 閉路があれば **reject**。format 3.1 で block 内の型の `all` が一致しないときは先に **decline** (`first_thread` では `g_escape` が無いので即 exit 2)。
- `supply_recursors` 内から呼ぶときは `prelude_admit` より前なので `P` は初期値 (early が走っていた場合を除く)。移植でもこの呼び出し順を保つ。

### 7.3 `quot_comes_out`

format 3.2 は常に真。
3.1 では、`Quot` があって safe でなければ偽。
`Quot.mk/lift/ind` があって `DK_QUOT` でなければ偽。
それらがあるのに `Quot` が quot 定数でない場合は、ほかの名前の quot 定数があれば真、無ければ偽。
偽は **reject** (`block_in_doubt` は見ない)。

## 8. implicit

### 8.1 生成する条件

- `G.bare_blocks` が真 (reader が rec を持たない block を見た)。
- 対象レコード: `TK_INDUCT && ntypes == 1 && nrecs == 0`、先頭宣言が safe、`n3 == 0` (nested でない)、`ext[0] == 1`、名前 `<T>.rec` が名前表にあり、その宣言が無い。
- 対象が無いか、`has_cycle()` が真なら何もしない (閉路は後段で reject される)。

### 8.2 生成と挿入

1. `G.decls` を `ndecls + missing` の容量の新配列にコピー (`original` は残る)。`>= NONE` なら decline。
2. 専用の `RK` を作り、`S.lv.imp` を `level_cap` サイズに差し替える (途中で level が増えるため)。
3. 対象ごとに `fuel = 1000000` で `check_task(task, 0)`。`KernelError`、`NeedNames`、`OutOfFuel`、decline はすべて黙って飛ばす。`env->find(name)` が `DK_REC` なら `ExportRec` で写す。写し中の decline は `lists` を巻き戻して飛ばす。
4. 成功時だけ `nnodes`、`nlevels` を更新し、`decl_of_name[name] = ndecls++`。後続の block が使える (例: Decidable の ctor 型が `Bool.rec` を要る)。
5. 末尾に積んだ rec を各 block の直後へ移し、`Task::first` を詰め直し、`nrecs++`。`j <= k` が常に成り立つので、同じ配列内で安全。
6. 全宣言の `decl_of_name` を作り直す。

生成行の性質: LAM/PI の `c` (束縛名と info) は 0、LET 名は登録されない。`F_COPY` なし、`rep = 0`。
NAT などの literal は、取り込み済みの行が無ければ decline する (`default` 分岐)。
生成に失敗した recursor を後で使うと、`unknown_constant` → `check_missing_recursor` により decline。

## 9. 移植上の危険箇所

| 種類 | 場所 | 対処 |
|---|---|---|
| threads | `order.h:25-29`; `check.cpp:654-701,935-953,982-984,1059-1086`; `report_both` の `pthread_create` (`:358-363`) | 直接呼び出しに。`fresh_thread` は新しいカーネルで呼ぶ |
| atomic / CAS | §2.1 の一覧; `check.cpp:482` (`__atomic_exchange_n`)、`:490,:528,:539,:885` | 普通の変数 |
| mutex / cond | `check.cpp:466-471,658-689,1014-1017,1077-1079` | 削除 |
| `thread_local` | `base.h:60-61,90` の `g_escape, g_decline_msg, g_stack_limit` (このグループは利用側) | 大域または effect handler |
| `setjmp` escape (`attempt`) | `check.cpp:210,237,821`; `prelude.cpp:814`; `implicit.cpp:163,177` | decline effect の handler。入れ子あり (`run_task` 内の `block_in_doubt` → `ref_answer`)。内側は内側だけを捕える。destructor は走らない前提 |
| C++ 例外との併用 | `check.cpp:157/196,238/241,822/825-826`; `prelude.cpp:815-820`; `implicit.cpp:164-170` | reject (`KernelError`)、`OutOfFuel`、`NeedNames`、decline の 4 種を区別する |
| プロセス終了 | `check.cpp:41` `_exit`; `decline` の handler 無し経路 | 最上位まで届く fatal effect |
| escape 後の状態 | `run_task`、`supply_recursors`、`Equations::eq` | カーネルは次の `begin_task` / `check_decl` で初期化される前提。`K.fuel` は必ず戻す |
| ポインタ演算 | `order.cpp:20,38` (`d - G.decls` → `G.decls` の添字); `implicit.cpp:136,149-151,173,195,199` (`G.decls`) | 添字 |
| 行の place | `prelude.cpp:24,31,61,…`; `order.cpp:209`; `implicit.cpp:101-104`; `check.cpp:559` | `G.nodes` の添字。place = 番号×3 を使うか番号にするかは全グループで統一する |
| level list ポインタ | `prelude.cpp:62,69,78,427,792-793,799`; `implicit.cpp:71-76` | level list プールの添字 |
| `ext` / `lps` ポインタ | `order.cpp:240-247,304-307`; `prelude.cpp:127-133,212-216,484,496-530`; `implicit.cpp:111-123` | 配列 + offset |
| `BN*`、`NameEnt::str` | `prelude.cpp:439,312` | bignum / byte 列の添字 |
| 構造体を配列視 | `check.cpp:906` (`WellKnown` を `u32[WKI_COUNT]`) | early ごと削除 |
| worker 配列内の算術 | `check.cpp:459,498-500` | 削除 |
| template / 関数引数 | `fast_try` (`:134`)、`in_parallel`、`attempt`; `Meanwhile::run/step`; `K.S.when_long` (`:209`) | ループ展開か削除。`when_long` は常に none |
| lambda capture | `prelude.cpp` の `add`, `type` (外の `dom`,`body` を書き換える) ほか | 引数と戻り値を明示する |
| unsigned の巻き戻り | `order.cpp:45-46` (`NONE+1 == 0`)、`:121` (`rep - T.first >= n`); `check.cpp:849` (`NONE - T.first`)、`:1094` (`ntasks*(ntasks-1)/2`、0 件で 0); `name_index` 系 | 明示的な wrap か条件分け |
| bit 詰め | `check.cpp:427`; `crefs` の `>>32`; `implicit.cpp:61,99-100` | 64bit 演算。`implicit` の行の sup mask は正確に写す (fast kernel が依存) |
| 反復順の依存 | `prelude.cpp:552-564` (LIFO)、`:568-571` (sort の tie)、`Equations` の実行順と cache | 順序を保つ |
| 再帰の深さ | `ExportRec::level/row` (`CHECK_STACK`); `level_value` (64); `level_dig` (512) | 深さ制限を同じ判定 (decline) に |
| CPUID / inline asm | `main.cpp:9-13,20-21,31-45` | stub |
| `getrusage`、時刻 | `main.cpp:54-57`; `check.cpp:77-81,585,976-979,1071`; `main.cpp:95,162` | stub |
| mmap / rlimit | `check.cpp:708-735`; `implicit.cpp:150,158-159,186`; `main.cpp:171` | 通常の可変配列。容量上限 (`level_cap`, `node_cap`) の decline は残す |
| prefetch | `check.cpp:544-572` | 削除 |
| `goto` | このグループには無い | — |

## 10. 性能・診断と意味論の区別

判定を変えずに stub にできるもの:

- `cpuid`、`processor`、`tell_caches`、`tell_times`、`tell`、`give_back_pages` の呼び出し。
- `cpu_ns`、`note_why`、`print_totals`、`WorkerState` の計測欄、`check_by_kernels` の `-v` 経路 (非 `-v` の 3 行と同じ呼び出し)、`g_trace` の出力。
- 各所の `-v` / verbose 出力、`name_to_string`。
- `rows_ahead`、`fetch_rows`、`fetch_parts`。
- スケジューラ全体と alone モード、`deepen_stack`、`fast_try` の予算分岐。

条件付きで省けるもの:

- early 検査 (`early_*`、`put_off`、`confirm_early`、`run_deep`、`check_meanwhile`): 最適化。省くと `PLU_COLD=0` と同じ。
- デバッグモード (`--show`、`--print-closure`、`--print-pins`、`--digest`、`--read-only`) と `PLU_BOTH` 一式 (`ref_answer` は `block_in_doubt` が使うので残す): 通常の判定には無関係。差分テストに使うなら移植する。
- `order.cpp:133-165` (`PLU_DEBUG` の再検証)。

**stub にしてはいけないもの**:

- `block_in_doubt`、`g_ordered` を条件とする `fast_typed`、`for_fast_kernel` の全条件。
- `check_export` 末尾の `saw_forward_ref` → `has_cycle`。
- `first_thread` の呼び出し順 (quot → supply → prelude → order → cycle)。
- スタック深さ・fuel・容量の上限による decline。
- `Equations::eq` の fuel 4000000、`supply_recursors` の fuel 1000000。step の数え方が違うと境界例の結果が変わる。
- fast kernel を外すこと (`PLU_FAST=0` 相当) は設計上判定を変えないが、reference 単独では資源不足で decline が増えうる。

件数と和の確認 (`check.cpp:1088-1095`) は単一ループでは常に成り立つので、assert に置き換えてよい。

## 11. 作業パッケージ (依存順)

外部の前提: store と reader (`G`、`WK`、`find_name_*`、`crefs`)、base (`decline` effect、fuel)、level、`RStore`/`RK`、`FK`、`sha256.cpp`。

| id | 内容 | 関数 (§5 の番号) | C++ 行数の目安 | 前提 |
|---|---|---|---|---|
| `prelude-1` | `Prelude` 型と `P`、形の読み取り | prelude 1-25 | 約 270 | store |
| `order-1` | 順序確認、依存グラフ、閉路、quot | order 1-19 | 約 370 | store、`prelude-1` (`P`) |
| `prelude-2` | `D16`、名前・level・項の digest | prelude 26-34 | 約 210 | `prelude-1`、sha256 |
| `prelude-3` | 定数と閉包の digest、`PINS`、照合、出力 | prelude 35-42 と `pins.inc` | 約 240 | `prelude-2` |
| `prelude-4` | `Equations` | prelude 43-60 | 約 165 | `prelude-1`、`RK`/`RStore` |
| `prelude-5` | `prelude_admit` | prelude 61-63 | 約 135 | `prelude-1,3,4` |
| `implicit-1` | recursor の補完 | implicit 1-6 | 約 205 | `order-1`、`RK` |
| `check-1` | 1 レコードの判定 | check 1, 4-13, 16-18 と `WorkerState`, `R_*` | 約 200 | `RK`、`FK` |
| `check-2` | 段取り、単一ループ、判定の集約 | check 36-37, 54-56, 58。21-35, 39-53, 57 は stub か削除として消し込む | 移植約 200 (削除対象約 450) | `check-1`、`order-1`、`prelude-5`、`implicit-1` |
| `check-3` | `PLU_BOTH` (任意)、`-v` 集計 (任意) | check 2-3, 14-15, 19-20, 38 | 約 180 | `check-1`、`order-1` |
| `main-1` | 引数、デバッグモード、終了コード、診断 stub | main 1-6 | 約 170 | `check-2`、`prelude-3`、reader |

## 件数

| ファイル | 一覧にした関数・メソッド・template・名前付き lambda |
|---|---|
| `main.cpp` | 6 |
| `check.h` | 0 (宣言のみ) |
| `check.cpp` | 58 |
| `order.h` | 2 |
| `order.cpp` | 17 |
| `prelude.h` | 3 |
| `prelude.cpp` | 60 |
| `implicit.cpp` | 6 |
| 合計 | 152 |
