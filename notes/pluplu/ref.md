# pluplu reference kernel 棚卸し (ref.*)

> 旧手順の記録。廃止したツールへの言及を含む。現在の開発方針とビルド手順はリポジトリ直下の README.md を参照。

対象は `.vendor/pluplu/src/` の `ref.h`, `ref_term.cpp`, `ref_tc.cpp`, `ref_ind.h`, `ref_ind.cpp`, `ref_decl.cpp`, `ref_dbg.cpp`。
行番号はすべてこの時点のソースのものです。

## 1. 目的と全体の構成

reference kernel は Lean 4.38 の型検査器を規則どおりに実装したもので、reject を決めるのはこのカーネルです(`format` が 31 のときは 4.37 の規則)。
worker ごとに 1 個の `RK` があり、その中の `RStore S` がタスク専用の hash-consed な項ストアを持ちます。

| ファイル | 役割 |
|---|---|
| `ref.h` | 型定義(`RStore`, `RK`, `Overlay`, `FVarDecl`, `Lit`)と小さな inline 関数 |
| `ref_term.cpp` | 項の構築と hash-consing、置換(instantiate / lift / lower / abstract / lparams)、export からの import |
| `ref_tc.cpp` | 環境参照、型推論、whnf、定義的等価(lazy delta とキャッシュ)、native 簡約 |
| `ref_ind.h` / `ref_ind.cpp` | 帰納型: 事前検査、nested inductive の除去と復元、recursor 生成 |
| `ref_decl.cpp` | 宣言の種類ごとの検査、quotient、ファイル記載との照合。**外部からの入口** |
| `ref_dbg.cpp` | デバッグ用の項の印字(`g_trace`) |

`ref.h` が宣言だけしている `supply_recursors` は `implicit.cpp` の関数で、対象外です。

### 1.1 1 つの宣言の一生

外部の呼び出し元は次の 4 つです。

- `check.cpp`: `check_by_kernels` (:156 付近) と `ref_answer` が `K.check_task(t, typed)` を呼びます。`early_block` は `early=true`, `fuel=EARLY_FUEL`, `S.most=EARLY_NODES` を設定して呼びます。
- `implicit.cpp` `supply_recursors`: `fuel=1000000` で `check_task` を呼び、`K.env->find` で生成された recursor を取り出します。
- `prelude.cpp` `Equations`: `begin_task(NONE,false)` の後、`K.is_def_eq` を直接使います(`fuel=4000000`)。
- `main.cpp` の `--show`: `begin_task`, `S.import`, `dbg_term`。

呼び出し鎖は次のとおりです。

```
RK::check_task(task, typed)                                   ref_decl.cpp:388
 ├ TK_DECL  (axiom / def / thm / opaque)   begin_task, cur_is_block=false
 │   └ check_plain
 │       ├ check_constant_val : lparams 重複 → S.import(type) → check → infer_type_core(false) → ensure_sort
 │       ├ thm  : is_prop(type)
 │       ├ axiom: ここで終了
 │       └ check(value) → is_def_eq(val_type, type)          (opaque も def と同じ経路)
 ├ TK_DECL  (quot)   begin_task → check_quot → check_eq_type, 4 定数の型を組んで S.eq で照合
 └ TK_INDUCT
     ├ 型ごと  check_induct_record : `all` の一貫性。block 先頭の型だけが check_block を実行
     │    └ check_block(task,T,false)   NeedNames を捕まえたら check_block(task,T,true)
     │         ├ begin_task, find_marks, cur_is_block/cur_block, hidden に block の名前を登録
     │         ├ IndDecl を構築 (S.import)
     │         ├ ref_add_inductive → Ind::run
     │         │    ├ check_no_loose_bvars / check_no_nested_aux / check_uniform_ind_occs
     │         │    ├ elim_nested (→ replace_if_nested)
     │         │    ├ add_inductive_fn: check_inductive_types → init_projs_eta →
     │         │    │     4.38: init_K_target, check_large_elim, init_elim_level, check_constructors,
     │         │    │           declare_inductive_types, declare_constructors
     │         │    │     4.37: check_constructors, declare_*, elim_only_at_universe_zero, init_elim_level, init_K_target
     │         │    │   → mk_rec_infos → declare_recursors → check_recursors
     │         │    └ nested があれば restore_nested / process_rec で ov_new を作り再検査 (check, check_next)
     │         └ compare_ctor / compare_rec : 生成物とファイル記載を照合
     ├ ctor ごと  check_ctor_record  (型に列挙されているかだけ)
     └ rec ごと   check_rec_record   (名前の形だけ。中身は check_block が照合済み)
```

`safety != SAFE` の宣言は検査も参照もされません。
`typed` は「ファイル記載のうち型が正しいと既に分かっている段階」(1: 型, 2: constructor も, 3: recursor も)で、`check_inductive_types`, `check_constructors`, `typed_recursor`, `run` の再検査で check を省くためだけに使います。

## 2. 型と状態

### 2.1 定数と小さな型

| 名前 | 定義場所 | 内容 |
|---|---|---|
| `E` (`ref.h:13`) | u32 | worker ストアの項 id |
| `Lv` | u32 (`level.h`) | worker ストアのレベル id。同じ id は構造的に同じレベル |
| `LOCAL_TASK` (`ref.h:220`) | `0xFFFFFFFE` | `Decl::task` の値。type/value/規則右辺が export 行ではなくストアの項であることを示す |
| `NONE` | `0xFFFFFFFF` | 無効値 |
| `LBool` (`ref.h:240`) | `L_FALSE=0, L_TRUE=1, L_UNDEF=2` | 3 値 |
| `RK::Status` (`ref.h:373`) | `ST_CONTINUE, ST_UNKNOWN, ST_EQUAL, ST_DIFF` | lazy delta の 1 歩の結果 |
| `NeedNames` (`ref.h:31`) | 空の例外型 | binder 名を区別して block をやり直す |
| `OutOfFuel` (`ref.h:34`) | 空の例外型 | step 予算またはストア上限の超過 |
| `MAX_LBR` (`ref_term.cpp:5`) | `(1<<20)-1` | bvar 範囲の上限 |
| `RStore::MANY` (`ref.h:71`) | `1<<13` | この番号の項を作るとき `when_long()` を呼ぶ |
| `RStore::ALL` (`ref.h:72`) | `0x0FFFFFF0` | `most` の既定値 |
| `NAT_MAX_SIZE` (`ref_tc.cpp:13`) | 128 MiB | nat のバイト数上限 |
| `NatOp` 局所 enum (`ref_tc.cpp:1057`) | `ADD..SHR, GET` | `ADD..SHR` は `prelude.h` の `OP_*` と同じ順(`P.op((u32)op)` が依存) |

マクロは `C_(id)` (`ref_tc.cpp:11`, `wk_const(WKI_id, WK.id)`) と `MEMO_KEY(e,off) = off<<32 \| e` (`ref_term.cpp:328`, `ref_ind.cpp:7`) の 2 つです。

### 2.2 項の表現

項 id `E` は `RStore::n` (`Vec<Node>`) の添字で、`Node{u32 w,a,b,c}` です。
`w` は bit 0-3 が tag、bit 5 が `F_LPARAM`、bit 6 が `F_FVAR`、bit 7 が `F_X`(tag 固有)、bit 8 以降が loose bvar range(lbr)です。

| tag | a | b | c | F_X / lbr |
|---|---|---|---|---|
| `T_BVAR` 0 | index | 0 | 0 | lbr = index+1 |
| `T_SORT` 1 | Lv | 0 | 0 | |
| `T_CONST` 2 | 名前 id | `lpool` の offset | 0 | |
| `T_APP` 3 | 関数 | 引数 | 0 | lbr = max |
| `T_LAM` 4 / `T_PI` 5 | 型 | 本体 | name \| info<<30 | lbr = max(dom, body-1) |
| `T_LET` 6 | 型 | 値 | 本体 | F_X = nondep。名前は `let_name[e]`(names_matter のみ) |
| `T_PROJ` 7 | 構造体名 | field index(`0xFFFFFFFF` は飽和値) | 対象 | lbr は子を継承 |
| `T_NAT` 8 | 下位 32bit / `lits` 添字 | 上位 32bit | 0 | F_X = 大きい値 |
| `T_STR` 9, `T_BYTES` 10 | `lits` 添字 | 0 | 0 | |
| `T_MDATA` 11 | 子 | 0 | 0 | lbr は子を継承 |
| `T_FVAR` 12 | `fvars` 添字 | 0 | 0 | `F_FVAR` |

**レベル列**は `lpool[off] = n` の後に n 個の `Lv` が並びます。offset 0 は空列です。`lcons` で内容を hash-cons するので、同じ列は同じ offset になります(`check_uniform_ind_occs` が `b` の一致比較に使います)。
**リテラル**の中身は `lits` の `Lit{u32 kind; u32 pad; const void* p; u64 h}` で、`p` は `BN*` か `Str*` です。内容で hash-cons します。`p` の指す先は export ストアか `S.arena` です。

**hash-cons のキー**は次のとおりです(表は 2 段構え)。

- `T_APP`: `(a,b)` だけで決まります。`first_app[max(f,a)]` に「その子を新しい側に持つ最初の適用」を置き、最初の 1 個は `cons` に**入れません**(0 は空の印)。2 個目以降が `cons` に入ります。
- その他: `(w & (15\|F_X), a, b, c, d)`。`names_matter` でない束縛子は `c` を比較にもハッシュにも使わないので、ノードには**最初に作られた binder 名**が残ります。
- `T_LET` の `d`(名前)は、eq では `names_matter` のときだけ比較し、`node_hash` には常に渡し、表の拡張時の rehash では `names_matter` でなければ 0 を渡します (`ref_term.cpp:85`)。`names_matter` でないとき `d` は常に 0(`infer_let` が 0 を渡し、`import` と `rebuild` も同じ)という不変条件に依存しています。移植でも保ってください。
- `T_FVAR`: `new_local` のたびに新しい id なので常に新規ノードです。

**names matter モード**は nested inductive 用です。
`names_matter == true` の間は binder 名と注釈が項の同一性に含まれ、`cls[e]` が「名前を無視すれば等しい項」の代表 id を持ちます。
代表は `set_class` が `erased_key`(子を `cls` に置換し binder の `c` を落とす)と `cons_cls` で決めます。
`S.key(e)` は Lean の表が使うキーで、このモードでは `cls[e]`、通常は `e` です。`S.eq` も同様です。
ただし `c_rule`, `c_unequal`(このモードでは無効), memo 群, `imp` は生の `E` をキーにします。

**lbr** は作成時に子から計算し、置換の早期打ち切りに使います。
**自由変数**は `fvars` の `FVarDecl{E type; E value(NONE なら let でない); u32 name_info; u32 run; u32 at}` です。
binder を開くときは `new_local` し、閉じるときは `mark_bound` で `run=abs_run, at=位置` の印を付けて `abs_rec` が bvar に変換します。局所文脈の push/pop はなく、`fvars` はタスク中ずっと増え続けます。

### 2.3 構造体

**`RStore`** (`ref.h:40-212`):
`arena`(256 KiB ブロック), `names`, `lv`, `n`, `first_app`, `cons`(`IdTable`), `names_matter`, `cls`, `let_name`, `cons_cls`, `lpool`, `lcons`, `lits`, `litcons`, `fvars`, `imp`(export 行 id → 項), `memo_inst/lift/lower/abs/lp/has`, 置換中の状態 `sub`(生ポインタ) `sub_n` `sub_start` `sub_rev` `shift_start` `shift_d` `abs_run` `abs_n` `has_idx`, `most`(項数上限), `when_long`(コールバック)。
内部型 `RStore::Binders{Vec<E> fv, types}` (`ref.h:181`) は共通 binder 列とその抽象済み型です。

**`Overlay`** (`ref.h:222`): `Vec<const Decl*> ds`(登録順)、`GenMap by_name`(名前 → 添字+1)。

**`RK`** (`ref.h:246-405`):

| フィールド | 型 | 意味 |
|---|---|---|
| `S` | `RStore` | 項ストア |
| `format` | int=32 | 31 なら 4.37 の規則 |
| `cur_task` | u32 | 検査中のレコード番号。自分の名前は見えない |
| `cur_is_block`, `cur_block` | bool, u32 | inductive block 検査中か、先頭型の宣言番号 |
| `hidden` | `GenMap` | 定義中なので見えない export の名前 |
| `typed` | u32 | 1.1 参照 |
| `env`, `ov_main` | `Overlay*`, `Overlay` | kernel が作った定数(先に引く) |
| `ov_new`, `ov_tmp` | `Overlay` | nested 復元後の環境 / constructor 検査用の一時環境 |
| `quot_init` | bool | quot 簡約を有効にする |
| `saw_forward_ref` | bool | 後ろのレコードを参照した(読むのは外部) |
| `early` | bool | ファイル読込中の検査(前方参照を不可にする) |
| `marks` | `BlockNames{nested,outParam,semiOutParam,optParam,autoParam}` | `find_marks` が設定 |
| `c_*`, `sized_list`, `list_size` | | 2.4 |
| `eager_reduce` | bool | `eagerReduce` 引数の検査中 |
| `fuel` | u64=~0 | step 予算 |
| `check_lparams`, `lparams`, `nlparams` | | `check` 中の universe パラメータ検査 |
| `stk`, `lstk` | `Vec<E>`, `Vec<Lv>` | 引数/binder の作業スタック(base を覚えて `n` を戻す使い方) |
| `wkc[96]` | E | タスク内で 1 回作る well-known 定数 |
| `c_visit`, `c_replace` | `GenMap` | `any` / `replace` の作業表 |
| `failed_decl` | `const Decl*` | エラーメッセージ用 |

内部型 `RK::Lambdas{Vec<E> doms, fvs; const u32* lps; u32 nlps}` (`ref.h:314`) は `check_next` が項をまたいで持つ状態です。

**`ref_ind.h`**:
`IT{u32 name; E type; u32 c0, nc; bool impred, is_k, projs, eta, large, is_rec_hint, reflexive_hint}`(`c0..c0+nc` は `cname`/`ctype` の範囲。`*_hint` は `check_block` が設定しますが `Ind` は読みません)。
`IndDecl{const u32* lps; u32 nlp, nparams; Vec<IT> types; Vec<u32> cname; Vec<E> ctype}`。
`Ind` (`ref_ind.cpp:11`, 無名 namespace) は `K,S,D` の参照に加え、`en_params, aux_expr, aux_name, lvls, next_idx, classic, nnested, nindices, result_level, is_not_zero, impred, large_elim, K_target, params, ind_cnsts, has_projs, has_eta, elim_level, rec_infos, idx_flat, minor_flat` を持ちます。
`RecInfo{E C; E major; u32 i0, ni; u32 m0, nm}` (`ref_ind.cpp:402`) の `i0,ni` は `idx_flat`、`m0,nm` は `minor_flat` の範囲です。
1 回の `ref_add_inductive` で作って捨てます。

`Decl` (`store.h`) は kernel も同じ形で作ります。`ext` は inductive が `[nall, all.., nctors, ctors..]`、recursor が `[nall, all.., nrules, (ctor,nfields,rhs)..]` で、`n1..n4` の意味は `store.h` のコメントのとおりです。

### 2.4 キャッシュ

すべて `GenMap`(世代番号で O(1) クリア)です。「new_tc」は `begin_task` からも呼ばれます。

| 名前 | キー | 値 | 書く条件 | クリア |
|---|---|---|---|---|
| `c_infer[0/1]` | `S.key(e)`([0]=検査済み, [1]=infer_only) | 型 | 常に(未登録なら) | new_tc |
| `c_whnf_core` | `S.key(e)` | 結果 | `update_cache && !cheap_rec && !cheap_proj`。**読みは cheap でも行う** | new_tc |
| `c_whnf` | `S.key(e)` | 結果 | `whnf` の終了時 | new_tc |
| `c_success` | `pair_key(key t, key s)`(順序なし) | 1 | `is_def_eq` が真を返したとき | new_tc |
| `c_failure` | 同上 | 1 | lazy delta の同一頭の引数比較が失敗したとき | new_tc |
| `c_unequal` | `(t<<32)\|s`(順序あり、生 id) | 1 | `is_def_eq` が偽で、`cur_task!=NONE && !cur_is_block && !eager_reduce && !names_matter` かつ両方が適用 | new_tc |
| `c_unfold` | `S.key(定数項)` | 展開結果 | レベル引数あり、または閉じた let 連鎖の展開 | new_tc |
| `c_unit_like` | `S.key(t)` | 0/1 | `is_unit_like` | new_tc |
| `sized_list`, `list_size` | (直近の 1 件) | list 項と長さ | `reduce_length` | new_tc は `sized_list=NONE` のみ |
| `c_major` | recursor 名 | major の inductive 名(NONE 可) | `major_induct` | begin_task のみ |
| `c_rule` | `(固定引数まで適用した項<<32) \| (rule - rules)` | フィールド待ちの本体 | export の rec かつ固定部が閉じている | begin_task のみ |
| `wkc[]` | `WKI_*` | 定数項 | `wk_const` | begin_task のみ |
| `c_visit` | `e` または `MEMO_KEY` | 1 | `any_rec`, `uniform_rec` | 各走査の前 |
| `c_replace` | `MEMO_KEY(e,offset)` | 結果 | `replace_rec` | `replace` の前 |
| `S.memo_inst/lift/lower/has` | `MEMO_KEY(e,offset)` | 結果 | 各操作 | 操作の呼び出しごと |
| `S.memo_abs` | `MEMO_KEY(e,offset)` | 結果 | `abs_rec` | `under_binders` ごと |
| `S.memo_lp` | `e` | 結果 | `lp_rec` | `instantiate_lparams` ごと |
| `S.imp` | export 行 id | 項 | `import` | `S.reset` |

### 2.5 状態の寿命

- **worker ごと**(`RK::init` / `check.cpp` の `new_ref_kernel`): `RK` と各配列・表の容量、`format`, `quot_init`, `saw_forward_ref`。
- **タスクごと**(`begin_task(task, names_apart)`): `S.reset`(arena, names, lv, 項、表、`fvars`, `imp` をすべて破棄)、`cur_task`, `hidden`, `ov_main`, `env`, `stk`, `lstk`, `c_major`, `c_rule`, `wkc`, および `new_tc`。`Decl`・`ext`・文字列などは `S.arena` にあるので、次の `begin_task` までしか有効ではありません(`implicit.cpp` は次の前にコピーします)。
- **begin_task が触らないもの**: `typed`, `early`, `fuel`, `cur_is_block`, `cur_block`, `marks`, `failed_decl`, `S.most`, `S.when_long`, `list_size`, `abs_run`。呼び出し側が設定します(`check_task`/`check_block`/`check.cpp`)。`check_block` は `begin_task` の後で `cur_is_block=true` にします。
- **type_checker ごと**(`new_tc`): 2.4 の「new_tc」行と `eager_reduce`, `check_lparams`, `lparams`。`Ind` は `whnf` / `infer_type` / `is_def_eq` のたびに `new_tc` します。
- **arena の mark/release**: `reduce_nat` (`ref_tc.cpp:1131-1184`) だけです。`BEQ/BLE` は結果の前に、その他は新しいリテラルが `lits` に増えなかったときに解放します。`is_nat_succ`, `inductive_reduce_rec` の `bn_pred` は解放しません。

## 3. 関数一覧

凡例: 「他ファイル呼出」は本体の字面から機械抽出したもので、同じファイル内の呼び出しと `ref.h` の読み取り専用アクセサ(`tag`, `app_fn`, `key`, `eq`, `const_lvls` など)、`Vec`/`GenMap`/`IdTable` の操作は省いています。
「変更する状態」の `S` は項ストア(intern)への追加を指します。
名前付き lambda は `親::名` で載せています。`IdTable` の eq/rehash などの無名 lambda は親の関数に含めます(6 節)。

### `ref.h` (47 件)

| 関数 | 行 | シグネチャ | 内容 | 他ファイル呼出 | 変更する状態 |
|---|---|---|---|---|---|
| `RStore::word` | ref.h:83-86 | `FORCE_INLINE u32 word(E e) const` | ノード語 w を読む(DCHECK 付き) | - | - |
| `RStore::tag` | ref.h:87-87 | `FORCE_INLINE u32 tag(E e) const` | w の下位 4 bit の tag | - | - |
| `RStore::lbr` | ref.h:88-88 | `FORCE_INLINE u32 lbr(E e) const` | loose bvar range (w>>8) | - | - |
| `RStore::has_loose_bvars` | ref.h:89-89 | `FORCE_INLINE bool has_loose_bvars(E e) const` | lbr != 0 | - | - |
| `RStore::has_lparam` | ref.h:90-90 | `FORCE_INLINE bool has_lparam(E e) const` | F_LPARAM | - | - |
| `RStore::has_fvar` | ref.h:91-91 | `FORCE_INLINE bool has_fvar(E e) const` | F_FVAR | - | - |
| `RStore::of` | ref.h:92-95 | `FORCE_INLINE const Node& of(E e, [[maybe_unused]] u32 t) const` | tag を検査して Node の参照を返す | - | - |
| `RStore::of_binder` | ref.h:96-99 | `FORCE_INLINE const Node& of_binder(E e) const` | T_LAM/T_PI の Node の参照 | - | - |
| `RStore::key` | ref.h:101-101 | `FORCE_INLINE u32 key(E e) const` | Lean の表が使うキー: names_matter なら cls[e]、そうでなければ e | - | - |
| `RStore::eq` | ref.h:102-102 | `FORCE_INLINE bool eq(E a, E b) const` | Lean の `==`: a==b か(names_matter のとき)cls が同じ | - | - |
| `RStore::is_app` | ref.h:103-103 | `FORCE_INLINE bool is_app(E e) const` | tag==T_APP | - | - |
| `RStore::app_fn` | ref.h:104-104 | `FORCE_INLINE E app_fn(E e) const` | 適用の関数部 | - | - |
| `RStore::app_arg` | ref.h:105-105 | `FORCE_INLINE E app_arg(E e) const` | 適用の引数 | - | - |
| `RStore::bind_dom` | ref.h:106-106 | `FORCE_INLINE E bind_dom(E e) const` | 束縛子の型 | - | - |
| `RStore::bind_body` | ref.h:107-107 | `FORCE_INLINE E bind_body(E e) const` | 束縛子の本体 | - | - |
| `RStore::bind_ni` | ref.h:108-108 | `FORCE_INLINE u32 bind_ni(E e) const` | binder name \| info<<30 | - | - |
| `RStore::const_name` | ref.h:109-109 | `FORCE_INLINE u32 const_name(E e) const` | 定数の名前 id | - | - |
| `RStore::const_lvls` | ref.h:110-110 | `FORCE_INLINE const u32* const_lvls(E e) const` | lpool 内のレベル列 [n,l1..ln] への生ポインタ | - | - |
| `RStore::sort_level` | ref.h:111-111 | `FORCE_INLINE Lv sort_level(E e) const` | Sort のレベル | - | - |
| `RStore::is_const` | ref.h:112-112 | `FORCE_INLINE bool is_const(E e, u32 name) const` | 指定名の定数か | - | - |
| `RStore::is_const0` | ref.h:113-113 | `FORCE_INLINE bool is_const0(E e, u32 name) const` | 指定名かつレベル引数なしの定数か | - | - |
| `RStore::get_app_fn` | ref.h:114-117 | `E get_app_fn(E e) const` | 適用の頭 | - | - |
| `RStore::get_app_num_args` | ref.h:118-122 | `u32 get_app_num_args(E e) const` | 引数の個数 | - | - |
| `RStore::is_nat_lit` | ref.h:128-128 | `bool is_nat_lit(E e) const` | tag==T_NAT | - | - |
| `RStore::nat_is_small` | ref.h:129-129 | `bool nat_is_small(E e) const` | F_X が無い(64bit 以内) | - | - |
| `RStore::nat_small` | ref.h:130-133 | `u64 nat_small(E e) const` | (a,b) から u64 を組む | - | - |
| `RStore::nat_big` | ref.h:134-137 | `const BN* nat_big(E e) const` | lits[a].p を BN* にする | - | - |
| `RStore::str_value` | ref.h:140-143 | `const Str* str_value(E e) const` | STR/BYTES の Str* | - | - |
| `RStore::mk_lam` | ref.h:153-153 | `E mk_lam(u32 name_info, E dom, E body)` | mk_binder(T_LAM) | RStore::mk_binder | S(intern) |
| `RStore::mk_pi` | ref.h:154-154 | `E mk_pi(u32 name_info, E dom, E body)` | mk_binder(T_PI) | RStore::mk_binder | S(intern) |
| `RStore::local` | ref.h:165-165 | `FORCE_INLINE const FVarDecl& local(E fvar) const` | fvar 項から FVarDecl の参照 | - | - |
| `RStore::instantiate` | ref.h:170-170 | `E instantiate(E e, const E* subst, u32 k)` | instantiate_core(start=0, rev=false): bvar i := subst[i] | RStore::instantiate_core | S.memo_inst, sub* |
| `RStore::instantiate1` | ref.h:171-171 | `E instantiate1(E e, E s)` | bvar 0 := s(引数 s のアドレスを渡す) | RStore::instantiate_core | S.memo_inst, sub* |
| `RStore::instantiate_rev` | ref.h:172-172 | `E instantiate_rev(E e, const E* subst, u32 k)` | bvar i := subst[k-i-1] | RStore::instantiate_core | S.memo_inst, sub* |
| `RStore::update` | ref.h:186-189 | `E update(E e, u32 a, u32 b, u32 c)` | 子を差し替えた項(同じなら e)。Node をコピーしてから rebuild | RStore::rebuild | S(intern) |
| `Overlay::clear` | ref.h:225-225 | `void clear()` | ds と by_name を空にする | - | Overlay |
| `Overlay::add` | ref.h:226-229 | `void add(const Decl* d)` | Lean の add_core。後の登録が前を置き換える(ds には両方残る) | - | Overlay |
| `Overlay::find` | ref.h:230-233 | `const Decl* find(u32 name)` | 名前で引く。無ければ null | - | - |
| `Overlay::copy_from` | ref.h:234-237 | `void copy_from(Overlay& o)` | clear して o の ds を順に add | - | Overlay |
| `RK::tick` | ref.h:282-284 | `FORCE_INLINE void tick()` | fuel を 1 減らし 0 で out_of_fuel | out_of_fuel | fuel |
| `RK::ci_type` | ref.h:299-299 | `E ci_type(const Decl* d)` | 宣言の型。LOCAL_TASK なら E そのもの、他は export 行を import | RStore::import | S.imp |
| `RK::ci_value` | ref.h:300-300 | `E ci_value(const Decl* d)` | 同じく value | RStore::import | S.imp |
| `RK::ci_rule_rhs` | ref.h:301-301 | `E ci_rule_rhs(const Decl* d, u32 rhs)` | 同じく recursor 規則の右辺 | RStore::import | S.imp |
| `RK::infer` | ref.h:309-309 | `E infer(E e)` | type_checker::infer (infer_only=true) | RK::infer_type_core | c_infer |
| `RK::whnf_core` | ref.h:318-320 | `E whnf_core(E e, bool cheap_rec = false, bool cheap_proj = false)` | whnf_core_cached(update_cache=true) | RK::whnf_core_cached | c_whnf_core |
| `RK::ensure_sort` | ref.h:323-323 | `E ensure_sort(E e)` | ensure_sort_core | RK::ensure_sort_core | - |
| `RK::ensure_type` | ref.h:324-324 | `E ensure_type(E e)` | infer して ensure_sort_core | RK::ensure_sort_core | c_infer |

### `ref_term.cpp` (53 件)

| 関数 | 行 | シグネチャ | 内容 | 他ファイル呼出 | 変更する状態 |
|---|---|---|---|---|---|
| `RStore::init` | ref_term.cpp:7-11 | `void RStore::init()` | names.arena 設定、Levels 初期化、reset(false) | Levels::init | S 全体 |
| `RStore::reset` | ref_term.cpp:13-31 | `void RStore::reset(bool keep_names_apart)` | タスク開始時にすべて忘れる。lpool[0]=0(空レベル列) | Arena::reset, Names::reset, Levels::reset | arena,names,lv,n,first_app,cons,cons_cls,lcons,litcons,names_matter,cls,let_name,lpool,lits,fvars,imp |
| `is_binder_tag` | ref_term.cpp:36-36 | `static FORCE_INLINE bool is_binder_tag(u32 t)` | T_LAM か T_PI | - | - |
| `app_hash` | ref_term.cpp:40-42 | `static FORCE_INLINE u64 app_hash(E f, E a)` | 適用ノードのハッシュ(上位 32bit) | - | - |
| `RStore::node_hash` | ref_term.cpp:44-49 | `u64 RStore::node_hash(u32 w, u32 a, u32 b, u32 c, u32 d) const` | hash-cons のキーのハッシュ。names_matter でない束縛子は c を無視 | hash3 (base) | - |
| `erased_key` | ref_term.cpp:53-64 | `static FORCE_INLINE void erased_key(const Node& x, const u32* cls, u32 out[4])` | 子をクラス id に置換し binder 名を落とした 4 語キー | - | out |
| `RStore::cls_hash` | ref_term.cpp:66-70 | `u64 RStore::cls_hash(u32 id) const` | erased_key のハッシュ(cons_cls の rehash 用) | hash3 (base) | - |
| `RStore::add_node` | ref_term.cpp:72-88 | `FORCE_INLINE E RStore::add_node(u32 where, Node x, u32 let)` | 新ノードを追加し cons に登録。上限 most の検査、MANY 番目で when_long | out_of_fuel, decline (base), node_tag (store) | n,first_app,let_name,cls,cons,cons_cls |
| `RStore::intern` | ref_term.cpp:90-108 | `E RStore::intern(u32 w, u32 a, u32 b, u32 c, u32 d)` | 一般の hash-consing(APP 以外と names_matter の束縛子) | - | cons と add_node の対象 |
| `RStore::set_class` | ref_term.cpp:110-122 | `void RStore::set_class(E id)` | binder 名を無視した同値類の代表を cls[id] に決める | hash3 (base) | cls,cons_cls |
| `RStore::mk_bvar` | ref_term.cpp:124-127 | `E RStore::mk_bvar(u32 i)` | i>=MAX_LBR は decline。lbr=i+1 | decline (base) | S |
| `RStore::mk_sort` | ref_term.cpp:129-131 | `E RStore::mk_sort(Lv l)` | Sort l。F_LPARAM を付ける | Levels::has_param | S |
| `RStore::intern_levels` | ref_term.cpp:133-150 | `u32 RStore::intern_levels(const Lv* ls, u32 k)` | レベル列を lpool に hash-cons し offset を返す | hash_bytes (base) | lpool,lcons |
| `RStore::mk_const` | ref_term.cpp:152-170 | `E RStore::mk_const(u32 name, const Lv* ls, u32 nls)` | 定数。ls が lpool 内を指すなら先にコピー | Levels::has_param | lpool,lcons,S |
| `RStore::mk_app` | ref_term.cpp:172-194 | `E RStore::mk_app(E f, E a)` | 適用。first_app の 1 スロット近道、次に cons | node_tag (store) | first_app,cons,n |
| `RStore::mk_app_n` | ref_term.cpp:196-199 | `E RStore::mk_app_n(E f, const E* args, u32 k)` | 左から順に適用 | - | S |
| `RStore::mk_rev_app` | ref_term.cpp:201-204 | `E RStore::mk_rev_app(E f, const E* rev_args, u32 k)` | 逆順配列の引数を適用 | - | S |
| `RStore::mk_binder` | ref_term.cpp:206-212 | `E RStore::mk_binder(u32 t, u32 name_info, E dom, E body)` | LAM/PI。lbr と flag を計算して intern | - | S |
| `RStore::mk_let` | ref_term.cpp:214-222 | `E RStore::mk_let(u32 name, E type, E val, E body, bool nondep)` | let。F_X=nondep、name は names_matter 時のみ意味を持つ | - | S |
| `RStore::mk_proj` | ref_term.cpp:224-227 | `E RStore::mk_proj(u32 sname, u32 idx, E e)` | 射影。lbr と flag は子から | - | S |
| `RStore::mk_mdata` | ref_term.cpp:229-232 | `E RStore::mk_mdata(E e)` | mdata | - | S |
| `RStore::mk_fvar` | ref_term.cpp:234-234 | `E RStore::mk_fvar(u32 id)` | fvar ノード | - | S |
| `RStore::new_local` | ref_term.cpp:236-244 | `E RStore::new_local(u32 name_info, E type, E value)` | local_ctx::mk_local_decl。FVarDecl を追加 | decline (base) | fvars,S |
| `RStore::intern_lit` | ref_term.cpp:246-272 | `u32 RStore::intern_lit(u32 kind, const void* p)` | 大 nat/文字列/bytes の中身を内容で hash-cons | bn_hash (bignum), hash_bytes (base), bn_eq (bignum) | lits,litcons |
| `RStore::mk_nat_u64` | ref_term.cpp:274-274 | `E RStore::mk_nat_u64(u64 v)` | 小さい nat リテラル | - | S |
| `RStore::mk_nat` | ref_term.cpp:276-279 | `E RStore::mk_nat(const BN* b)` | BN から。u64 に収まれば小表現(b はタスク中生存が必要) | bn_fits_u64 (bignum), bn_low (bignum) | lits,S |
| `RStore::mk_str` | ref_term.cpp:281-281 | `E RStore::mk_str(const Str* s)` | 文字列リテラル | - | lits,S |
| `RStore::mk_bytes` | ref_term.cpp:282-282 | `E RStore::mk_bytes(const Str* s)` | bytes リテラル | - | lits,S |
| `RStore::nat_value` | ref_term.cpp:284-287 | `const BN* RStore::nat_value(E e, Arena& a) const` | リテラルを BN に(小なら arena に確保) | bn_from_u64 (bignum) | a(arena) |
| `RStore::get_app_args` | ref_term.cpp:289-302 | `E RStore::get_app_args(E e, Vec<E>& args) const` | 引数を適用順に args へ追加し頭を返す | - | args |
| `RStore::get_app_rev_args` | ref_term.cpp:304-310 | `E RStore::get_app_rev_args(E e, Vec<E>& args) const` | 引数を逆順に追加し頭を返す | - | args |
| `RStore::rebuild` | ref_term.cpp:315-326 | `E RStore::rebuild(E e, const Node& x, u32 a, u32 b, u32 c)` | 子が変わったときだけ作り直す | - | S |
| `RStore::inst_rec` | ref_term.cpp:332-348 | `FORCE_INLINE E RStore::inst_rec(E e, u32 offset)` | 置換の再帰入口。閉じた部分と bvar を即答 | CHECK_STACK (base) | S |
| `RStore::inst_open` | ref_term.cpp:350-381 | `NOINLINE E RStore::inst_open(E e, u32 offset)` | 置換の非葉ノード。memo_inst (e,offset) | - | memo_inst,S |
| `RStore::instantiate_core` | ref_term.cpp:383-417 | `E RStore::instantiate_core(E e, u32 start, const E* subst, u32 k, bool rev)` | instantiate / instantiate_rev 本体。浅い適用は再帰せず直接組む。sub* を退避・復元 | - | sub,sub_n,sub_start,sub_rev,memo_inst,S |
| `instantiate_core::arg` | ref_term.cpp:389-393 | `auto arg = [&](E x)` | (名前付き lambda) bvar ノードを置換値にする | - | - |
| `RStore::lift_rec` | ref_term.cpp:419-454 | `E RStore::lift_rec(E e, u32 offset)` | lift の再帰 | CHECK_STACK (base) | memo_lift,S |
| `RStore::lift_loose_bvars` | ref_term.cpp:456-463 | `E RStore::lift_loose_bvars(E e, u32 start, u32 d)` | lift_loose_bvars。上限超過は decline | decline (base) | shift_start,shift_d,memo_lift |
| `RStore::lower_rec` | ref_term.cpp:465-500 | `E RStore::lower_rec(E e, u32 offset)` | lower の再帰 | CHECK_STACK (base) | memo_lower,S |
| `RStore::lower_loose_bvars` | ref_term.cpp:502-508 | `E RStore::lower_loose_bvars(E e, u32 start, u32 d)` | lower_loose_bvars | - | shift_start,shift_d,memo_lower |
| `RStore::has_rec` | ref_term.cpp:510-529 | `bool RStore::has_rec(E e, u32 offset)` | has_loose_bvar の再帰 | CHECK_STACK (base) | memo_has |
| `RStore::has_loose_bvar` | ref_term.cpp:531-536 | `bool RStore::has_loose_bvar(E e, u32 idx)` | bvar idx が自由に現れるか | - | has_idx,memo_has |
| `RStore::abs_rec` | ref_term.cpp:538-575 | `E RStore::abs_rec(E e, u32 offset)` | fvar を bvar に置き換える再帰(run/at の印で判定) | CHECK_STACK (base) | memo_abs,S |
| `RStore::mark_bound` | ref_term.cpp:578-589 | `void RStore::mark_bound(const E* fv, u32 k)` | fv[0..k) に (abs_run, 位置) の印を付ける | - | abs_run,fvars[].run/at |
| `RStore::under_binders` | ref_term.cpp:592-597 | `E RStore::under_binders(E e, u32 k)` | 印の付いた先頭 k 個について抽象 | - | abs_n,memo_abs |
| `RStore::abstract` | ref_term.cpp:599-603 | `E RStore::abstract(E e, const E* fv, u32 k)` | abstract(e, fvars) | - | mark_bound と under_binders の対象 |
| `RStore::mk_binding` | ref_term.cpp:605-626 | `E RStore::mk_binding(bool is_lambda, const E* fv, u32 k, E body, bool remove_dead_let)` | local_ctx::mk_pi / mk_lambda。let 変数は mk_let(remove_dead_let なら不要な let を除去) | - | 印,memo,S |
| `RStore::share_binders` | ref_term.cpp:628-636 | `void RStore::share_binders(Binders& b)` | 共通の binder 列の抽象型を一度だけ計算 | - | b.types,印 |
| `RStore::mk_binding(Binders)` | ref_term.cpp:638-653 | `E RStore::mk_binding(bool is_lambda, Binders& b, const E* fv, u32 k, E body)` | b の binder に続けて fv を束縛(PLU_DEBUG は素の版と照合) | decline (base) | b.fv(一時的に追加して戻す),印 |
| `RStore::lp_rec` | ref_term.cpp:655-711 | `E RStore::lp_rec(E e)` | universe パラメータ置換の再帰(memo_lp、binder は深さ不要) | CHECK_STACK (base), Levels::subst | memo_lp,S,lv |
| `RStore::instantiate_lparams` | ref_term.cpp:713-718 | `E RStore::instantiate_lparams(E e, const u32* ps, const Lv* ls, u32 k)` | instantiate_lparams | Levels::begin_subst | lv の置換状態,memo_lp |
| `RStore::cheap_beta_reduce` | ref_term.cpp:720-734 | `E RStore::cheap_beta_reduce(E e)` | Lean の cheap_beta_reduce | - | S |
| `RStore::import` | ref_term.cpp:740-793 | `E RStore::import(u32 gid)` | export の行 gid をストアの項にする(memo imp) | CHECK_STACK (base), node_tag (store), Levels::import, const_levels (store), export_let_name (reader), node_ptr (store), node_u64 (store), bug (base) | imp,S,lv |

### `ref_tc.cpp` (83 件)

| 関数 | 行 | シグネチャ | 内容 | 他ファイル呼出 | 変更する状態 |
|---|---|---|---|---|---|
| `out_of_fuel` | ref_tc.cpp:9-9 | `void out_of_fuel()` | OutOfFuel を throw | - | - |
| `nat_size_in_bytes` | ref_tc.cpp:16-16 | `static FORCE_INLINE u64 nat_size_in_bytes(const BN* b)` | lean_nat_size_in_bytes | - | - |
| `RK::init` | ref_tc.cpp:18-21 | `void RK::init()` | S.init、env=ov_main | RStore::init | S,env |
| `RK::begin_task` | ref_tc.cpp:23-35 | `void RK::begin_task(u32 task, bool names_apart)` | タスクごとの初期化 | RStore::reset | S(reset),cur_task,hidden,ov_main,env,stk,lstk,c_major,c_rule,wkc,new_tc の対象 |
| `RK::new_tc` | ref_tc.cpp:37-52 | `void RK::new_tc()` | Lean の新しい type_checker: キャッシュと検査状態を空に | - | c_infer,c_whnf_core,c_whnf,sized_list,c_success,c_unequal,c_failure,c_unfold,c_unit_like,eager_reduce,check_lparams,lparams,nlparams |
| `RK::wk_const` | ref_tc.cpp:54-57 | `E RK::wk_const(u32 which, u32 name)` | レベル引数なしの well-known 定数(タスク内で 1 回生成) | RStore::mk_const | wkc,S |
| `RK::find` | ref_tc.cpp:62-80 | `const Decl* RK::find(u32 name)` | environment::find。overlay、次に export。自己・hidden・unsafe・block の rec を隠す | Overlay::find, rep_of (order) | saw_forward_ref |
| `RK::get` | ref_tc.cpp:82-86 | `const Decl* RK::get(u32 name)` | find、無ければ unknown_constant | RK::unknown_constant | - |
| `RK::check_name` | ref_tc.cpp:88-90 | `void RK::check_name(u32 name)` | 既に見えるなら reject | kfail (level) | - |
| `RK::has_eta` | ref_tc.cpp:92-95 | `bool RK::has_eta(u32 name)` | IF_ETA を持つ inductive か | - | - |
| `RK::instantiate_type_lparams` | ref_tc.cpp:97-102 | `E RK::instantiate_type_lparams(const Decl* d, const Lv* ls, u32 n)` | instantiate_type_lparams(レベル数検査) | kfail (level), RK::ci_type, RStore::instantiate_lparams | S |
| `RK::instantiate_value_lparams` | ref_tc.cpp:104-109 | `E RK::instantiate_value_lparams(const Decl* d, const Lv* ls, u32 n)` | instantiate_value_lparams | kfail (level), RK::ci_value, RStore::instantiate_lparams | S |
| `RK::ensure_sort_core` | ref_tc.cpp:114-119 | `E RK::ensure_sort_core(E e)` | ensure_sort_core | kfail (level) | c_whnf など |
| `RK::ensure_pi_core` | ref_tc.cpp:121-126 | `E RK::ensure_pi_core(E e)` | ensure_pi_core | kfail (level) | c_whnf など |
| `RK::check_level` | ref_tc.cpp:128-132 | `void RK::check_level(Lv l)` | 未定義 universe パラメータの検査 | Levels::undef_param, kfail (level) | - |
| `RK::infer_constant` | ref_tc.cpp:134-153 | `E RK::infer_constant(E e, bool infer_only)` | infer_constant。レベル列をコピーしてから型を instantiate | kfail (level) | S |
| `RK::infer_lambda` | ref_tc.cpp:155-169 | `E RK::infer_lambda(E e, bool infer_only)` | infer_lambda | RStore::instantiate_rev, RStore::new_local, RStore::cheap_beta_reduce, RStore::mk_binding | stk,fvars,c_infer |
| `RK::infer_pi` | ref_tc.cpp:171-192 | `E RK::infer_pi(E e, bool infer_only)` | infer_pi(imax を右から畳む) | RStore::instantiate_rev, RStore::new_local, Levels::mk_imax, RStore::mk_sort | stk,lstk,fvars |
| `is_eager_reduce` | ref_tc.cpp:195-197 | `static bool is_eager_reduce(RStore& S, E e)` | `eagerReduce _ _` の形か | - | - |
| `RK::infer_app` | ref_tc.cpp:199-234 | `E RK::infer_app(E e, bool infer_only)` | infer_app(検査時は is_def_eq、infer_only は telescope をまとめて instantiate) | kfail (level), RStore::instantiate1, RStore::get_app_args, RStore::instantiate_rev | stk,eager_reduce |
| `RK::infer_let` | ref_tc.cpp:236-255 | `E RK::infer_let(E e, bool infer_only)` | infer_let。値を持つ local を作り mk_binding(remove_dead_let) | RStore::instantiate_rev, kfail (level), RStore::new_local, RStore::cheap_beta_reduce, RStore::mk_binding | stk,fvars |
| `RK::infer_proj` | ref_tc.cpp:257-312 | `E RK::infer_proj(E e, bool infer_only)` | infer_proj。format<32 は Lean 4.37 の Prop 制限 | kfail (level), RStore::get_app_args, RStore::instantiate1, RStore::mk_proj | stk |
| `RK::infer_lit` | ref_tc.cpp:316-341 | `E RK::infer_lit(E e)` | リテラルの型。prelude の条件を満たさなければ reject/decline | kfail (level), decline (base) | wkc |
| `RK::infer_type_core` | ref_tc.cpp:343-370 | `E RK::infer_type_core(E e, bool infer_only)` | infer_type_core。cache c_infer[infer_only] | kfail (level), CHECK_STACK (base), RK::tick, RStore::mk_sort, Levels::succ, bug (base) | c_infer,fuel |
| `RK::check` | ref_tc.cpp:372-384 | `E RK::check(E e, const u32* lps, u32 nlps)` | type_checker::check(lparams を検査しつつ推論) | - | check_lparams,lparams,nlparams(復元) |
| `RK::check_next` | ref_tc.cpp:389-423 | `void RK::check_next(E e, const u32* lps, u32 nlps, Lambdas& before)` | 同じ lambda 列で始まる項を続けて検査。前の項の binder を再利用 | RStore::instantiate_rev, RStore::new_local | check_lparams 等(復元),before,fvars |
| `RK::check_ignore_undefined_universes` | ref_tc.cpp:425-431 | `E RK::check_ignore_undefined_universes(E e)` | 未定義レベルを無視して check(どこからも呼ばれていない) | - | check_lparams(復元) |
| `RK::is_prop` | ref_tc.cpp:433-436 | `bool RK::is_prop(E e)` | 型の sort が 0 に正規化されるか | RK::infer, Levels::normalizes_to_zero | c_infer |
| `RK::string_lit_bytes` | ref_tc.cpp:441-441 | `E RK::string_lit_bytes(E e)` | 文字列を bytes リテラルに(4.38 の String.0) | RStore::mk_bytes | S |
| `RK::string_lit_to_constructor` | ref_tc.cpp:444-466 | `E RK::string_lit_to_constructor(E e)` | 4.37: String.ofList [Char.ofNat ..](UTF-8 を後ろから復号) | RStore::mk_app, RStore::mk_const, RStore::mk_nat_u64 | S |
| `RK::byte_array_lit_data` | ref_tc.cpp:468-481 | `E RK::byte_array_lit_data(E e)` | bytes リテラルを Array.mk (List UInt8) に | RStore::mk_app, RStore::mk_const, RStore::mk_nat_u64 | S |
| `RK::major_induct` | ref_tc.cpp:487-503 | `u32 RK::major_induct(const Decl* rec)` | recursor の型から major の inductive 名を読む | RK::ci_type | c_major |
| `RK::to_cnstr_when_K` | ref_tc.cpp:505-526 | `E RK::to_cnstr_when_K(const Decl* induct, u32 nparams, E e, bool cheap_rec, bool cheap_proj)` | to_cnstr_when_K | RK::infer, RK::whnf_core, RStore::get_app_args, RStore::mk_const, RStore::mk_app_n | stk |
| `RK::to_cnstr_when_structure` | ref_tc.cpp:528-564 | `E RK::to_cnstr_when_structure(const Decl* induct, const Decl* rec, E e, bool cheap_rec, bool cheap_proj)` | to_cnstr_when_structure (eta 展開) | RK::infer, RK::whnf_core, kfail (level), RStore::get_app_args, RStore::mk_const, RStore::mk_app_n, RStore::mk_app, RStore::mk_proj | stk |
| `RK::inductive_reduce_rec` | ref_tc.cpp:566-708 | `bool RK::inductive_reduce_rec(E e, bool cheap_rec, bool cheap_proj, E* out)` | inductive_reduce_rec (iota)。閉じた固定引数は c_rule で共有 | RK::check_missing_recursor, RStore::get_app_args, RK::tick, RK::infer, RK::whnf_core, RStore::mk_nat_u64, RStore::mk_nat, bn_pred (bignum), RK::ci_rule_rhs, kfail (level), RStore::instantiate_lparams, RStore::instantiate_core, RStore::get_app_rev_args, RStore::instantiate, RStore::instantiate_rev, RStore::mk_app_n | stk,c_rule,c_major,fuel |
| `inductive_reduce_rec::body` | ref_tc.cpp:650-667 | `auto body = [&]()` | (名前付き lambda) 規則右辺の lambda を剥がし lparams を代入(rec, rule, rec_fn, nfixed, nfields を捕捉) | RK::ci_rule_rhs, kfail (level), RStore::instantiate_lparams | S |
| `RK::quot_reduce_rec` | ref_tc.cpp:710-743 | `bool RK::quot_reduce_rec(E e, E* out)` | quot_reduce_rec (Quot.lift/ind) | RStore::get_app_args, RStore::mk_app, RStore::mk_app_n | stk |
| `RK::reduce_recursor` | ref_tc.cpp:745-750 | `bool RK::reduce_recursor(E e, bool cheap_rec, bool cheap_proj, E* out)` | quot(quot_init 時)→ inductive | - | - |
| `RK::reduce_proj_core` | ref_tc.cpp:752-791 | `bool RK::reduce_proj_core(E c, u32 sname, u32 idx, E* out)` | reduce_proj_core(リテラルの射影も) | - | - |
| `RK::reduce_proj` | ref_tc.cpp:793-800 | `bool RK::reduce_proj(E e, bool cheap_rec, bool cheap_proj, E* out)` | reduce_proj (cheap_proj なら whnf_core) | RK::whnf_core | - |
| `RK::nat_translation` | ref_tc.cpp:809-841 | `E RK::nat_translation(E fn, E arg)` | pluplu 独自: `fun x => f (f x)` の塔を Nat.add に短絡 | CHECK_STACK (base), RStore::mk_bvar, RK::whnf_core, RStore::new_local, RStore::instantiate1, RStore::mk_app, RStore::mk_nat_u64 | fvars,S |
| `RK::beta` | ref_tc.cpp:845-864 | `E RK::beta(E f, u32 base, bool cheap)` | 逆順に積まれた引数を leading lambda にまとめて代入 | Prelude::op, RStore::mk_bvar, RStore::instantiate, RStore::mk_rev_app | S |
| `RK::whnf_core_cached` | ref_tc.cpp:866-928 | `E RK::whnf_core_cached(E e, bool cheap_rec, bool cheap_proj, bool update_cache)` | whnf_core(beta/iota/proj/zeta)。cache c_whnf_core | CHECK_STACK (base), RK::tick, RK::whnf_core, RStore::get_app_rev_args, RStore::mk_rev_app, RStore::instantiate1, bug (base) | c_whnf_core,stk,fuel |
| `RK::is_delta` | ref_tc.cpp:930-937 | `const Decl* RK::is_delta(E e)` | is_delta(DK_DEF でレベル数一致。thm は展開しない) | - | - |
| `RK::unfold_definition_core` | ref_tc.cpp:939-991 | `bool RK::unfold_definition_core(E e, E* out)` | 定数の展開(c_unfold)。閉じた let 連鎖は export 行から直接代入 | node_tag (store), RK::tick, RStore::import, RStore::instantiate_rev | c_unfold,stk,fuel |
| `RK::unfold_definition` | ref_tc.cpp:993-1007 | `bool RK::unfold_definition(E e, E* out, bool cheap)` | unfold_definition(適用なら beta まで) | RStore::get_app_rev_args, RStore::mk_rev_app | stk |
| `RK::is_nat_lit_ext` | ref_tc.cpp:1012-1012 | `bool RK::is_nat_lit_ext(E e)` | リテラルか Nat.zero | - | wkc |
| `nat_val` | ref_tc.cpp:1015-1018 | `static const BN* nat_val(RStore& S, E e)` | リテラル/Nat.zero の BN 値 | bn_from_u64 (bignum), RStore::nat_value | S.arena |
| `RK::reduce_nat` | ref_tc.cpp:1020-1187 | `bool RK::reduce_nat(E e, E* out)` | reduce_nat(succ、二項演算、ByteArray.size/getAsNat!) | RStore::mk_nat_u64, bn_succ (bignum), RStore::nat_value, kfail (level), RStore::mk_nat, Prelude::op, Arena::mark, bn_add (bignum), bn_sub (bignum), bn_mul (bignum), bn_fits_u64 (bignum), bn_low (bignum), bn_pow (bignum), bn_gcd (bignum), bn_mod (bignum), bn_div (bignum), Arena::release_to, bn_eq (bignum), bn_cmp (bignum), bn_and (bignum), bn_or (bignum), bn_xor (bignum), bn_is_zero (bignum), bn_shl (bignum), bn_from_u64 (bignum), bn_shr (bignum), bug (base) | S,S.arena(mark/release),lits |
| `RK::reduce_length` | ref_tc.cpp:1194-1232 | `bool RK::reduce_length(E e, E* out)` | pluplu 独自: List.length を歩いて数える(sized_list 記憶) | RK::whnf_core, RStore::mk_nat_u64, RK::tick, RStore::mk_app | sized_list,list_size,fuel |
| `RK::reduce_list` | ref_tc.cpp:1234-1314 | `bool RK::reduce_list(E e, E* out)` | pluplu 独自: List.length/concat/set/getD/get の native 簡約 | Prelude::list_op, Prelude::list_arity, RK::tick, RK::whnf_core, RStore::mk_app, RStore::mk_const, RStore::mk_nat_u64 | stk,fuel |
| `reduce_list::link` | ref_tc.cpp:1248-1248 | `auto link = [&](E p)` | (名前付き lambda) 同じ List.concat 呼び出し(fa)か | - | - |
| `RK::whnf` | ref_tc.cpp:1316-1355 | `E RK::whnf(E e)` | whnf。whnf_core → list → nat → delta のループ。cache c_whnf | CHECK_STACK (base), RK::tick, RK::whnf_core | c_whnf,fuel |
| `RK::is_def_eq_binding` | ref_tc.cpp:1360-1389 | `bool RK::is_def_eq_binding(E t, E s)` | is_def_eq_binding(未使用変数は dontcare) | RStore::instantiate_rev, RStore::new_local | stk,fvars |
| `RK::is_def_eq_levels` | ref_tc.cpp:1391-1404 | `bool RK::is_def_eq_levels(const u32* l1, const u32* l2)` | レベル列の is_equiv | Levels::is_equiv | lv(norm cache) |
| `is_lit_tag` | ref_tc.cpp:1406-1406 | `static FORCE_INLINE bool is_lit_tag(u32 t)` | NAT/STR/BYTES | - | - |
| `RK::quick_is_def_eq` | ref_tc.cpp:1408-1423 | `LBool RK::quick_is_def_eq(E t, E s)` | quick_is_def_eq | Levels::is_equiv | - |
| `RK::is_def_eq_args` | ref_tc.cpp:1425-1432 | `bool RK::is_def_eq_args(E t, E s)` | 引数を右から比較、両方の適用が同時に尽きること | - | - |
| `RK::eta_expand_iota_reduce_recursor` | ref_tc.cpp:1434-1468 | `bool RK::eta_expand_iota_reduce_recursor(E s, E* out)` | 4.38: 引数不足の recursor を eta 展開して iota | kfail (level), RK::infer, RStore::new_local, RStore::instantiate1, RStore::mk_app_n, RStore::mk_binding | stk,fvars |
| `RK::try_eta_expansion_core` | ref_tc.cpp:1471-1483 | `bool RK::try_eta_expansion_core(E t, E s)` | try_eta_expansion_core | RK::infer, RStore::mk_lam, RStore::mk_app, RStore::mk_bvar | - |
| `RK::try_eta_struct_core` | ref_tc.cpp:1486-1520 | `bool RK::try_eta_struct_core(E t, E s)` | try_eta_struct_core | RK::infer, RStore::new_local, RStore::instantiate1, RStore::mk_app_n, RStore::get_app_args, RStore::mk_proj | stk,fvars |
| `RK::is_def_eq_app` | ref_tc.cpp:1522-1540 | `bool RK::is_def_eq_app(E t, E s)` | is_def_eq_app | RStore::get_app_args | stk |
| `RK::is_def_eq_proof_irrel` | ref_tc.cpp:1542-1547 | `LBool RK::is_def_eq_proof_irrel(E t, E s)` | is_def_eq_proof_irrel | RK::infer | - |
| `pair_key` | ref_tc.cpp:1549-1551 | `static FORCE_INLINE u64 pair_key(u32 a, u32 b)` | 順序なしの 64bit 対キー | - | - |
| `RK::failed_before` | ref_tc.cpp:1553-1553 | `bool RK::failed_before(E t, E s)` | c_failure を引く | - | - |
| `RK::cache_failure` | ref_tc.cpp:1554-1554 | `void RK::cache_failure(E t, E s)` | c_failure に登録 | - | c_failure |
| `RK::succeeded_before` | ref_tc.cpp:1555-1558 | `bool RK::succeeded_before(E t, E s)` | c_success を引く | - | - |
| `RK::cache_success` | ref_tc.cpp:1559-1559 | `void RK::cache_success(E t, E s)` | c_success に登録 | - | c_success |
| `RK::try_unfold_proj_app` | ref_tc.cpp:1561-1571 | `bool RK::try_unfold_proj_app(E e, E* out)` | 頭が射影なら whnf_core | RK::whnf_core | - |
| `compare_hints` | ref_tc.cpp:1574-1586 | `static int compare_hints(const Decl* a, const Decl* b)` | Lean の compare(reducibility_hints) | - | - |
| `RK::lazy_delta_reduction_step` | ref_tc.cpp:1588-1641 | `RK::Status RK::lazy_delta_reduction_step(E& t_n, E& s_n)` | lazy_delta_reduction_step。展開できないと decline | decline (base), RK::whnf_core | t_n,s_n(参照),c_failure |
| `lazy_delta_reduction_step::step` | ref_tc.cpp:1594-1598 | `auto step = [&](E e)` | (名前付き lambda) unfold_definition(cheap) 後に cheap proj の whnf_core | decline (base), RK::whnf_core | - |
| `RK::is_nat_zero` | ref_tc.cpp:1643-1645 | `bool RK::is_nat_zero(E t)` | Nat.zero かリテラル 0 | - | - |
| `RK::is_nat_succ` | ref_tc.cpp:1647-1665 | `bool RK::is_nat_succ(E t, E* pred)` | succ 形なら pred を返す | RStore::mk_nat_u64, RStore::mk_nat, bn_pred (bignum) | pred,S.arena |
| `RK::is_def_eq_offset` | ref_tc.cpp:1667-1675 | `LBool RK::is_def_eq_offset(E t, E s)` | is_def_eq_offset | - | - |
| `RK::lazy_delta_reduction` | ref_tc.cpp:1677-1694 | `LBool RK::lazy_delta_reduction(E& t_n, E& s_n)` | lazy_delta_reduction | RK::tick | t_n,s_n,fuel |
| `RK::lazy_delta_proj_reduction` | ref_tc.cpp:1697-1715 | `bool RK::lazy_delta_proj_reduction(E& t_n, E& s_n, u32 sname, u32 idx)` | lazy_delta_proj_reduction | RK::tick | t_n,s_n,fuel |
| `RK::is_unit_like` | ref_tc.cpp:1717-1725 | `bool RK::is_unit_like(E t)` | unit-like 判定の memo | - | c_unit_like |
| `RK::is_unit_like_core` | ref_tc.cpp:1729-1779 | `bool RK::is_unit_like_core(E t)` | 構造体の全フィールドが Prop か unit-like か(telescope 込み) | RStore::new_local, RStore::instantiate1, RStore::get_app_args, kfail (level), RK::ci_type, RStore::instantiate_lparams, RStore::instantiate_rev | stk,fvars |
| `RK::is_def_eq_unit_like` | ref_tc.cpp:1781-1797 | `bool RK::is_def_eq_unit_like(E t, E s)` | unit-like の eta (4.37 はフィールド 0 個のみ) | RK::infer, kfail (level) | - |
| `RK::is_def_eq_core` | ref_tc.cpp:1799-1856 | `bool RK::is_def_eq_core(E t, E s)` | is_def_eq_core(Lean の順序どおり) | CHECK_STACK (base), RK::tick, RK::whnf_core | fuel |
| `RK::try_string_lit_expansion_core` | ref_tc.cpp:1858-1862 | `LBool RK::try_string_lit_expansion_core(E t, E s)` | 4.37: 文字列リテラル対 String.ofList | - | - |
| `RK::is_def_eq` | ref_tc.cpp:1864-1875 | `bool RK::is_def_eq(E t, E s)` | is_def_eq。成功は c_success、pluplu 独自の否定 memo c_unequal | - | c_success,c_unequal |

### `ref_ind.cpp` (69 件)

| 関数 | 行 | シグネチャ | 内容 | 他ファイル呼出 | 変更する状態 |
|---|---|---|---|---|---|
| `Ind::Ind` | ref_ind.cpp:15-15 | `explicit Ind(RK& k, IndDecl& d) : K(k), S(k.S), D(d)` | K,S,D を束ね classic=format<32 | - | Ind |
| `Ind::any_rec` | ref_ind.cpp:21-42 | `template <class F> bool any_rec(E e, F& pred)` | 部分項に pred が真のものがあるか(c_visit で既訪を除く) | CHECK_STACK (base), RK::tick | K.c_visit,fuel |
| `Ind::any` | ref_ind.cpp:43-46 | `template <class F> bool any(E e, F&& pred)` | c_visit を空にして any_rec | - | K.c_visit |
| `Ind::replace_rec` | ref_ind.cpp:49-92 | `template <class F> E replace_rec(E e, u32 offset, F& f)` | Lean の replace。(e,offset) で memo | CHECK_STACK (base), RK::tick, RStore::update | K.c_replace,fuel,S |
| `Ind::replace` | ref_ind.cpp:93-96 | `template <class F> E replace(E e, F&& f)` | c_replace を空にして replace_rec | - | K.c_replace |
| `Ind::without_mark` | ref_ind.cpp:106-116 | `E without_mark(E e)` | outParam 等の 1 段を剥ぐ | - | - |
| `Ind::consume_type_annotations` | ref_ind.cpp:117-128 | `E consume_type_annotations(E e)` | 定義的に等しい範囲で型注釈を剥ぐ | - | new_tc(is_def_eq 経由) |
| `Ind::check_no_loose_bvars` | ref_ind.cpp:133-135 | `void check_no_loose_bvars(E e)` | loose bvar があれば reject | kfail (level) | - |
| `Ind::check_no_nested_aux` | ref_ind.cpp:137-145 | `void check_no_nested_aux(E e)` | 予約接頭辞 _nested の使用を reject | Names::is_prefix_of, kfail (level) | c_visit |
| `Ind::is_ind_name` | ref_ind.cpp:147-151 | `bool is_ind_name(u32 name, u32 ntypes)` | block の型名か(先頭 ntypes 個) | - | - |
| `Ind::uniform_rec` | ref_ind.cpp:155-199 | `void uniform_rec(E t, u32 offset, u32 nparams, u32 lvl_list, u32 ntypes)` | 型の出現が block のレベルとパラメータに適用されているか | CHECK_STACK (base), RK::tick, kfail (level) | c_visit,fuel |
| `Ind::check_uniform_ind_occs` | ref_ind.cpp:201-215 | `void check_uniform_ind_occs()` | 全 constructor 型に uniform_rec(dontcare 定数でレベル列 id を得る) | Levels::param, RStore::mk_const | c_visit,S |
| `Ind::mk_unique_name` | ref_ind.cpp:226-232 | `u32 mk_unique_name(u32 n)` | 未使用の補助名 | Names::append_index_after, RK::find | next_idx,names |
| `Ind::get_params` | ref_ind.cpp:235-243 | `E get_params(E type, u32 nparams, Vec<E>& params)` | 先頭 nparams の binder を local で開く | kfail (level), RStore::new_local, RStore::instantiate1 | params(出力),fvars |
| `Ind::replace_params` | ref_ind.cpp:245-247 | `E replace_params(E e, const Vec<E>& As)` | As を en_params に置き換える | RStore::instantiate_rev, RStore::abstract | - |
| `Ind::instantiate_pi_params` | ref_ind.cpp:249-255 | `E instantiate_pi_params(E e, u32 nparams, const E* params)` | Pi を nparams 剥いで代入 | kfail (level), RStore::instantiate_rev | S |
| `Ind::has_binder` | ref_ind.cpp:257-262 | `bool has_binder(E e)` | 項に LAM/PI/LET があるか | - | c_visit |
| `Ind::is_nested_inductive_app` | ref_ind.cpp:266-288 | `const Decl* is_nested_inductive_app(E e)` | is_nested_inductive_app | RK::find, RStore::get_app_args, kfail (level) | c_visit |
| `Ind::replace_if_nested` | ref_ind.cpp:290-372 | `bool replace_if_nested(const Vec<E>& As, E e, E* out)` | replace_if_nested。補助型と constructor を D に追加。NeedNames を throw | RStore::get_app_args, RStore::mk_app_n, RStore::mk_const, RK::get, kfail (level), Names::concat, RStore::instantiate_lparams, RK::ci_type, RStore::mk_binding, Names::replace_prefix | aux_expr,aux_name,D.types,D.cname,D.ctype,next_idx |
| `Ind::elim_nested` | ref_ind.cpp:374-388 | `void elim_nested()` | elim_nested_inductive_fn 本体 | kfail (level), Levels::param, RStore::mk_binding | en_params,lvls,D.ctype(と replace_if_nested の対象) |
| `Ind::mk_local_decl` | ref_ind.cpp:411-413 | `E mk_local_decl(u32 name, E type, u32 info = 0)` | 型注釈を除いた local | RStore::new_local | fvars |
| `Ind::mk_local_decl_for` | ref_ind.cpp:414-416 | `E mk_local_decl_for(E t)` | Pi の domain から local | RStore::new_local | fvars |
| `Ind::whnf` | ref_ind.cpp:418-421 | `E whnf(E t)` | new_tc して K.whnf | RK::new_tc, RK::whnf | K の全キャッシュ |
| `Ind::infer_type` | ref_ind.cpp:422-425 | `E infer_type(E t)` | new_tc して K.infer | RK::new_tc, RK::infer | K の全キャッシュ |
| `Ind::is_def_eq` | ref_ind.cpp:426-429 | `bool is_def_eq(E a, E b)` | new_tc して K.is_def_eq | RK::new_tc, RK::is_def_eq | K の全キャッシュ |
| `Ind::mk_pi(Vec)` | ref_ind.cpp:430-430 | `E mk_pi(const Vec<E>& fv, E e)` | fv を Pi で束縛 | RStore::mk_binding | S |
| `Ind::mk_pi(ptr)` | ref_ind.cpp:431-431 | `E mk_pi(const E* fv, u32 n, E e)` | 同上(ポインタ版) | RStore::mk_binding | S |
| `Ind::mk_lambda(Vec)` | ref_ind.cpp:432-432 | `E mk_lambda(const Vec<E>& fv, E e)` | fv を lambda で束縛 | RStore::mk_binding | S |
| `Ind::mk_lambda(ptr)` | ref_ind.cpp:433-433 | `E mk_lambda(const E* fv, u32 n, E e)` | 同上(ポインタ版) | RStore::mk_binding | S |
| `Ind::mk_app` | ref_ind.cpp:434-434 | `E mk_app(E f, const Vec<E>& a)` | Vec の引数を適用 | RStore::mk_app_n | S |
| `Ind::mk_rec_name` | ref_ind.cpp:435-435 | `u32 mk_rec_name(u32 I)` | I.rec | Names::str | names |
| `Ind::get_param_type` | ref_ind.cpp:436-436 | `E get_param_type(u32 i)` | params[i] の型 | - | - |
| `Ind::new_decl` | ref_ind.cpp:438-445 | `Decl* new_decl()` | arena に LOCAL_TASK の Decl を確保(0 埋め) | Arena::make | S.arena |
| `Ind::check_inductive_types` | ref_ind.cpp:447-505 | `void check_inductive_types()` | check_inductive_types | RK::check_name, RK::new_tc, RK::check, RStore::instantiate1, kfail (level), RK::ensure_sort, Levels::is_not_zero, Levels::normalizes_to_zero, Levels::is_equiv, RStore::mk_const | nindices,params,ind_cnsts,result_level,is_not_zero,impred,large_elim |
| `Ind::is_ind_occ` | ref_ind.cpp:507-512 | `bool is_ind_occ(E e)` | block の型の定数か | - | - |
| `Ind::has_ind_occ` | ref_ind.cpp:513-515 | `bool has_ind_occ(E t)` | 出現があるか | - | c_visit |
| `Ind::is_rec` | ref_ind.cpp:517-528 | `bool is_rec()` | いずれかの constructor 引数型に出現 | - | c_visit |
| `Ind::is_valid_ind_app(t,i)` | ref_ind.cpp:530-540 | `bool is_valid_ind_app(E t, u32 i)` | is_valid_ind_app(型 i) | RStore::get_app_args | c_visit |
| `Ind::is_valid_ind_app(t)` | ref_ind.cpp:541-545 | `u32 is_valid_ind_app(E t)` | どの型の有効な適用か(番号か NONE) | - | c_visit |
| `Ind::is_rec_argument` | ref_ind.cpp:547-554 | `u32 is_rec_argument(E t)` | is_rec_argument | RStore::instantiate1 | fvars |
| `Ind::check_positivity` | ref_ind.cpp:556-570 | `void check_positivity(E t)` | check_positivity(末尾再帰) | CHECK_STACK (base), kfail (level), RStore::instantiate1 | fvars |
| `Ind::check_constructors` | ref_ind.cpp:572-618 | `void check_constructors()` | check_constructors。型を axiom とした ov_tmp で検査 | Overlay::copy_from, RK::check_name, Overlay::add, kfail (level), RK::new_tc, RK::check, RStore::instantiate1, RK::ensure_type, Levels::geq | K.env(一時差替),K.ov_tmp,fvars |
| `Ind::is_reflexive` | ref_ind.cpp:622-635 | `bool is_reflexive()` | 4.37 の isReflexive | RStore::instantiate1 | fvars |
| `Ind::elim_only_at_universe_zero` | ref_ind.cpp:638-667 | `bool elim_only_at_universe_zero()` | 4.37 の elim_only_at_universe_zero | RK::new_tc, RK::ensure_type, Levels::normalizes_to_zero, RStore::instantiate1, RStore::get_app_args | fvars |
| `Ind::init_projs_eta` | ref_ind.cpp:669-699 | `void init_projs_eta()` | projs/eta の決定と 4.38 タグの検査 | kfail (level) | has_projs,has_eta |
| `Ind::init_K_target` | ref_ind.cpp:701-736 | `void init_K_target()` | init_K_target | Levels::normalizes_to_zero, kfail (level) | K_target |
| `Ind::check_large_elim` | ref_ind.cpp:738-750 | `void check_large_elim()` | 4.38: large elimination タグの検査 | kfail (level) | - |
| `Ind::init_elim_level` | ref_ind.cpp:752-768 | `void init_elim_level()` | init_elim_level | Names::append_index_after, Levels::param | elim_level,names,lv |
| `Ind::all_names` | ref_ind.cpp:770-774 | `const u32* all_names()` | 型名配列を arena に作る(呼び出し元なし) | Arena::make | S.arena |
| `Ind::declare_inductive_types` | ref_ind.cpp:776-802 | `void declare_inductive_types()` | declare_inductive_types | RK::check_name, Arena::make, Overlay::add | K.env,S.arena |
| `Ind::declare_constructors` | ref_ind.cpp:804-831 | `void declare_constructors()` | declare_constructors | kfail (level), RK::check_name, Overlay::add | K.env,S.arena |
| `Ind::get_I_indices` | ref_ind.cpp:834-841 | `u32 get_I_indices(E t, Vec<E>& indices)` | get_I_indices | kfail (level), RStore::get_app_args | indices(出力) |
| `Ind::mk_rec_infos` | ref_ind.cpp:843-924 | `void mk_rec_infos()` | mk_rec_infos(motive, major, minor) | RStore::instantiate1, RStore::mk_sort, Names::append_index_after, RStore::mk_const, RStore::mk_app, Names::append_after, Names::replace_prefix | rec_infos,idx_flat,minor_flat,fvars |
| `Ind::elim_is_param` | ref_ind.cpp:926-926 | `bool elim_is_param()` | elim_level が param か | Levels::kind | - |
| `Ind::rec_levels` | ref_ind.cpp:928-931 | `void rec_levels(Vec<Lv>& out)` | recursor のレベル引数 | - | out |
| `Ind::rec_lparams` | ref_ind.cpp:932-942 | `const u32* rec_lparams(u32* n)` | recursor の universe パラメータ名 | Arena::make | S.arena |
| `Ind::mk_rec_rules` | ref_ind.cpp:947-993 | `void mk_rec_rules(u32 d_idx, RStore::Binders& first, const Vec<E>& minors, u32& minor_idx, Vec<u32>& rules)` | mk_rec_rules (ctor,nfields,rhs を追加) | RStore::instantiate1, RStore::mk_const, RStore::mk_app, RStore::mk_binding(Binders) | minor_idx,rules,fvars |
| `Ind::collect` | ref_ind.cpp:995-998 | `void collect(Vec<E>& Cs, Vec<E>& minors)` | 全 motive と minor を集める | - | Cs,minors |
| `Ind::declare_recursors` | ref_ind.cpp:1000-1040 | `void declare_recursors()` | declare_recursors | RStore::share_binders, RStore::mk_app, RStore::mk_app_n, RStore::mk_binding(Binders), RK::check_name, Arena::make, Overlay::add | K.env,S.arena,fvars,印 |
| `Ind::typed_recursor` | ref_ind.cpp:1044-1047 | `bool typed_recursor(u32 name)` | ファイル記載の rec が既に型検査済みか | stored_decl (order) | - |
| `Ind::check_recursors` | ref_ind.cpp:1051-1097 | `void check_recursors()` | 生成した recursor の型と計算規則の型保存を検査 | RK::get, RK::new_tc, RK::check, RK::ci_type, RStore::mk_const, RStore::instantiate1, RStore::mk_app, RK::infer, RK::whnf, RK::is_def_eq, dbg_term, kfail (level) | K のキャッシュ |
| `Ind::add_inductive_fn` | ref_ind.cpp:1099-1125 | `void add_inductive_fn()` | add_inductive_fn の順序制御(4.37/4.38) | kfail (level) | large_elim と各段階の状態 |
| `Ind::aux2nested` | ref_ind.cpp:1131-1135 | `E aux2nested(u32 name)` | 補助型名 → 元の入れ子出現 | - | - |
| `Ind::nested_if_aux_constructor` | ref_ind.cpp:1139-1147 | `bool nested_if_aux_constructor(Overlay& aux_env, u32 c, E* nested, u32* auxI)` | 補助型の constructor か | Overlay::find | nested,auxI |
| `Ind::restore_constructor_name` | ref_ind.cpp:1149-1157 | `u32 restore_constructor_name(Overlay& aux_env, u32 cnstr_name)` | restore_constructor_name | kfail (level), Names::replace_prefix | names |
| `Ind::restore_nested` | ref_ind.cpp:1159-1208 | `E restore_nested(E e, Overlay& aux_env, const Vec<u32>* rec_from, const Vec<u32>* rec_to)` | restore_nested(パラメータを開き replace して閉じる) | kfail (level), RStore::new_local, RStore::instantiate1, RStore::mk_const, RStore::get_app_args, RStore::instantiate_rev, RStore::abstract, RStore::mk_app_n, Names::replace_prefix | fvars,c_replace,S |
| `Ind::run` | ref_ind.cpp:1213-1341 | `void run()` | environment::add_inductive。事前検査、nested 除去、追加、復元、再検査 | Overlay::clear, Overlay::find, Names::append_index_after, Arena::make, kfail (level), RK::check_name, Overlay::add, RK::new_tc, RK::check, RK::get, RK::check_next | K.env,ov_main,ov_new,hidden,nnested |
| `Ind::run::process_rec` | ref_ind.cpp:1258-1288 | `auto process_rec = [&](u32 rec_name)` | (名前付き lambda) 補助 block の rec を復元・改名して new_env へ | Overlay::find, kfail (level), Arena::make, RK::check_name, Overlay::add | new_env,new_rec_names,S.arena |
| `ref_add_inductive` | ref_ind.cpp:1346-1349 | `void ref_add_inductive(RK& K, IndDecl& D)` | Ind を作り run | - | (run の対象) |

### `ref_decl.cpp` (22 件)

| 関数 | 行 | シグネチャ | 内容 | 他ファイル呼出 | 変更する状態 |
|---|---|---|---|---|---|
| `stored` | ref_decl.cpp:10-10 | `static const Decl* stored(u32 name)` | stored_decl の別名 | stored_decl (order) | - |
| `same_list` | ref_decl.cpp:12-16 | `static bool same_list(const u32* a, const u32* b, u32 n)` | u32 配列の一致 | - | - |
| `RK::check_constant_val` | ref_decl.cpp:21-30 | `void RK::check_constant_val(const Decl* d)` | check_constant_val(lparams 重複、型が型であること) | kfail (level), RStore::import, RK::check, RK::ensure_sort | S,キャッシュ |
| `RK::check_plain` | ref_decl.cpp:32-40 | `void RK::check_plain(const Decl* d)` | axiom/def/thm/opaque の検査 | RStore::import, RK::is_prop, kfail (level), RK::check, RK::is_def_eq | S,キャッシュ |
| `check_eq_type` | ref_decl.cpp:45-71 | `static void check_eq_type(RK& K)` | quot.cpp の check_eq_type | RK::get, kfail (level), RStore::mk_sort, Levels::param, RStore::new_local, RStore::mk_binding, RStore::mk_pi, RK::ci_type, RStore::mk_const, RStore::mk_app | fvars |
| `stray` | ref_decl.cpp:78-81 | `[[noreturn]] static void stray(const RK& K, const char* why)` | 4.38 は reject、format<32 は decline | decline (base), kfail (level) | - |
| `mentioned` | ref_decl.cpp:83-83 | `static bool mentioned(u32 name)` | ファイルに(unsafe でも)その名があるか | - | - |
| `RK::check_quot` | ref_decl.cpp:85-157 | `void RK::check_quot(const Decl* d)` | Quot 4 定数を kernel の形と照合 | kfail (level), Levels::param, RStore::mk_sort, RStore::mk_pi, RStore::mk_app, RStore::mk_const, RStore::new_local, RStore::mk_binding, Levels::mk_max, RStore::import | fvars,S |
| `check_quot::arrow` | ref_decl.cpp:102-102 | `auto arrow = [&](E a, E b)` | (名前付き lambda) 非依存 Pi | RStore::mk_pi | S |
| `check_quot::app2` | ref_decl.cpp:103-103 | `auto app2 = [&](E f, E a, E b)` | (名前付き lambda) 2 引数適用 | RStore::mk_app | S |
| `check_quot::app3` | ref_decl.cpp:104-104 | `auto app3 = [&](E f, E a, E b, E c)` | (名前付き lambda) 3 引数適用 | RStore::mk_app | S |
| `RK::check_induct_record` | ref_decl.cpp:168-208 | `void RK::check_induct_record(u32 task, const Decl* T)` | block の `all` 一貫性を検査し、先頭型なら check_block(NeedNames で再試行) | kfail (level) | (check_block の対象) |
| `compare_ctor` | ref_decl.cpp:210-218 | `static void compare_ctor(RK& K, const Decl* gen, const Decl* st)` | 生成 constructor とファイル記載の照合 | kfail (level), RStore::import | S |
| `compare_rec` | ref_decl.cpp:220-238 | `static void compare_rec(RK& K, const Decl* gen, const Decl* st)` | 生成 recursor とファイル記載の照合 | kfail (level), RStore::import | S |
| `RK::find_marks` | ref_decl.cpp:240-247 | `void RK::find_marks()` | _nested/outParam 等の名前 id(early 時はある分だけ) | find_name_path (reader) | marks |
| `RK::check_block` | ref_decl.cpp:249-327 | `void RK::check_block(u32 task, const Decl* T, bool names_apart)` | block 検査: hidden 設定、IndDecl 構築、ref_add_inductive、照合 | RK::begin_task, Names::str, kfail (level), RStore::import, ref_add_inductive, Overlay::find, decline (base) | begin_task の対象,cur_is_block,cur_block,hidden,marks |
| `RK::check_ctor_record` | ref_decl.cpp:330-337 | `void RK::check_ctor_record(const Decl* C)` | constructor が型に列挙されているか | kfail (level) | - |
| `type_of_recursor` | ref_decl.cpp:342-362 | `static const Decl* type_of_recursor(u32 name)` | `I.rec` / `I.rec_N` の名から I を得る | name_kind (store), name_len (store) | - |
| `RK::check_rec_record` | ref_decl.cpp:364-366 | `void RK::check_rec_record(const Decl* R)` | recursor 名が妥当か | kfail (level) | - |
| `RK::check_missing_recursor` | ref_decl.cpp:368-372 | `void RK::check_missing_recursor(u32 name)` | ファイルに無い recursor が使われたら decline | rep_of (order), decline (base) | - |
| `RK::unknown_constant` | ref_decl.cpp:374-384 | `void RK::unknown_constant(u32 name)` | decline か reject(常に戻らない) | decline (base), kfail (level) | - |
| `RK::check_task` | ref_decl.cpp:388-430 | `void RK::check_task(u32 task, u32 typed_steps)` | **入口**: 1 レコードの全宣言を検査 | RK::begin_task, kfail (level) | typed,failed_decl,begin_task の対象 |

### `ref_dbg.cpp` (4 件)

| 関数 | 行 | シグネチャ | 内容 | 他ファイル呼出 | 変更する状態 |
|---|---|---|---|---|---|
| `put_name` | ref_dbg.cpp:6-16 | `static void put_name(RStore& S, u32 id, FILE* f)` | 名前を出力 | Names::ent, name_kind (store), name_len (store) | stderr |
| `put_level` | ref_dbg.cpp:18-33 | `static void put_level(RStore& S, Lv l, FILE* f)` | レベルを出力 | Levels::offset, Levels::base | stderr |
| `put` | ref_dbg.cpp:35-98 | `static void put(RStore& S, E e, FILE* f, int depth)` | 項を出力(深さ 40 で打ち切り) | RStore::get_app_args | stderr |
| `dbg_term` | ref_dbg.cpp:100-104 | `void dbg_term(RStore& S, const char* label, E e)` | ラベル付きで 1 行出力 | - | stderr |

`ref_ind.h` には関数定義がありません(`ref_add_inductive` の宣言のみ。定義は `ref_ind.cpp`)。

## 4. 再帰構造

### 4.1 相互再帰と自己再帰

次の一覧は関数本体の呼び出しから Tarjan 法で求めた強連結成分です(名前による解決。3 節の表にある関数が対象)。

- 46 関数: `RK::infer`, `RK::whnf_core`, `RK::ensure_sort_core`, `RK::ensure_pi_core`, `RK::infer_lambda`, `RK::infer_pi`, `RK::infer_app`, `RK::infer_let`, `RK::infer_proj`, `RK::infer_type_core`, `RK::is_prop`, `RK::to_cnstr_when_K`, `RK::to_cnstr_when_structure`, `RK::inductive_reduce_rec`, `RK::quot_reduce_rec`, `RK::reduce_recursor`, `RK::reduce_proj_core`, `RK::reduce_proj`, `RK::nat_translation`, `RK::beta`, `RK::whnf_core_cached`, `RK::unfold_definition`, `RK::reduce_nat`, `RK::reduce_length`, `RK::reduce_list`, `RK::whnf`, `RK::is_def_eq_binding`, `RK::quick_is_def_eq`, `RK::is_def_eq_args`, `RK::eta_expand_iota_reduce_recursor`, `RK::try_eta_expansion_core`, `RK::try_eta_struct_core`, `RK::is_def_eq_app`, `RK::is_def_eq_proof_irrel`, `RK::try_unfold_proj_app`, `RK::lazy_delta_reduction_step`, `lazy_delta_reduction_step::step`, `RK::is_def_eq_offset`, `RK::lazy_delta_reduction`, `RK::lazy_delta_proj_reduction`, `RK::is_unit_like`, `RK::is_unit_like_core`, `RK::is_def_eq_unit_like`, `RK::is_def_eq_core`, `RK::try_string_lit_expansion_core`, `RK::is_def_eq`
- 2 関数: `RStore::inst_rec`, `RStore::inst_open`
- 1 関数: `RStore::lift_rec`
- 1 関数: `RStore::import`
- 1 関数: `RStore::lp_rec`
- 1 関数: `RStore::lower_rec`
- 1 関数: `RStore::has_rec`
- 1 関数: `RStore::abs_rec`
- 1 関数: `Ind::any_rec`
- 1 関数: `Ind::replace_rec`
- 1 関数: `Ind::uniform_rec`
- 1 関数: `Ind::check_positivity`
- 1 関数: `put_level`
- 1 関数: `put`

大きい成分は型検査器の中核で、`infer` ↔ `whnf` / `whnf_core` ↔ `is_def_eq` がすべて 1 つに閉じています。
移植では、この 46 関数のシグネチャを最初にまとめて決める必要があります。
主な経路は次のとおりです。

- infer → whnf: `ensure_sort_core`, `ensure_pi_core`, `infer_proj`
- infer → is_def_eq: `infer_app`, `infer_let`
- whnf_core → whnf / infer / is_def_eq: `reduce_recursor` (`to_cnstr_when_K` は `infer` と `is_def_eq`), `reduce_proj`, `nat_translation`
- whnf → whnf_core, `reduce_list`, `reduce_nat`, `unfold_definition`
- is_def_eq_core → whnf_core, whnf, infer, `lazy_delta_reduction`, eta 群, `is_unit_like`
- lazy delta → `quick_is_def_eq` → `is_def_eq_binding` → `is_def_eq`

成分の外にありながら中から呼ばれる主な関数は `infer_constant`, `infer_lit`, `unfold_definition_core`, `is_delta`, `find`/`get`(→ `unknown_constant` → `check_missing_recursor`)、`RStore` の全操作です。
`ref_ind.cpp` と `ref_decl.cpp` は kernel を一方向に呼ぶだけで、逆向きの呼び出しはありません。

### 4.2 深さの上限

深さのカウンタはありません。
`CHECK_STACK()` は C スタックの残量(`g_stack_limit`、スレッドのスタック末尾から 256 KiB 手前)を見て、超えたら `decline("recursion too deep")` します。
箇所は 5 節末尾の一覧のとおりです(他に `level.cpp` の `Names::concat/replace_prefix/cmp` など)。
移植先で明示的な深さ予算にする場合、C++ の受理範囲はフレームの大きさで決まるので一致させることはできません。

予算を入れる対象は次の再帰すべてです。

| 再帰 | ガード | 深さを決めるもの |
|---|---|---|
| `inst_rec`/`inst_open`, `lift_rec`, `lower_rec`, `has_rec`, `abs_rec`, `lp_rec`, `import` | 各 `_rec`/`import` に CHECK_STACK | 項の深さ |
| `any_rec`, `replace_rec`, `uniform_rec`, `check_positivity` | CHECK_STACK | 項の深さ、`check_positivity` は whnf 後の telescope 長 |
| 中核の 46 関数 | `infer_type_core`, `whnf_core_cached`, `whnf`, `is_def_eq_core`, `nat_translation` | 項の深さと簡約の長さ |
| `whnf` の `T_MDATA` (`ref_tc.cpp:1321`) | **CHECK_STACK の前**に再帰 | mdata の連なり |
| `is_unit_like` ↔ `is_unit_like_core` (`ref_tc.cpp:1774`) | 直接のガードなし。毎回 `is_prop` → `infer_type_core` が先に呼ばれて検査される | フィールドの型の入れ子 |
| `put_level` (`ref_dbg.cpp`) | なし(デバッグのみ) | レベルの深さ |
| `put` (`ref_dbg.cpp:36`) | 深さ 40 で打ち切り | - |

`get_app_fn` などはループです。`nat_translation` は `depth<64` と内側 8 回の上限があります。

### 4.3 step 予算とその他の上限

- `fuel` は `tick()` ごとに 1 減り、0 で `OutOfFuel` です。既定は `~0` で、通常の worker は**無制限**です。設定するのは `check.cpp` `early_block` (`1<<20`)、`prelude.cpp` (4,000,000)、`implicit.cpp` (1,000,000) です。`tick` の箇所は 5 節末尾にあります。
- `S.most`: 項数の上限。`add_node` で超えると、`most<ALL` なら `out_of_fuel()`、そうでなければ `decline("term store too large")` です。
- 停止を保証しないループ: `whnf`, `lazy_delta_*`, `reduce_length`, `reduce_list` は `tick` だけが歯止めです。`mk_unique_name` と `init_elim_level` の `for(;;)` は未使用名が見つかれば終わります。
- decline になる上限: `MAX_LBR`、項数、局所変数数、`NAT_MAX_SIZE`(これは decline ではなく **reject**)、`Vec`/表の容量、メモリ、`Names`/`Levels`/bignum の上限(`level.cpp`, `bignum.cpp`)。

## 5. エラー(reject と decline)

### 5.1 仕組み

| 種類 | 発生 | 機構 | 捕捉する場所 | 結果 |
|---|---|---|---|---|
| reject | `kfail(msg)` (`level.cpp:6`) | C++ 例外 `KernelError{msg}` | `check.cpp` `check_by_kernels` (:196): `reject_now`。format<32 で怪しい block があれば `decline`。`ref_answer` (:241): R_REJECT | 終了コード 1 |
| decline | `decline(fmt,..)` (`base.cpp:21`)、`stack_exhausted` | `g_escape` があれば `leave` → `_longjmp`(デストラクタは走らない)。無ければ `_exit(2)` | `attempt(g_escape, ..)`: `run_task`, `ref_answer`, `early_block`, `prelude` の `eq`, `implicit` | そのレコードを諦めて他は続行。終了コード 2 |
| やり直し | `throw NeedNames{}` (`ref_ind.cpp:314`) | C++ 例外 | `check_induct_record` (`ref_decl.cpp:204`)。`prelude.cpp:819`, `implicit.cpp:168` にも catch | `names_apart=true` で block を最初から。2 回目は `!S.names_matter` が偽なので投げない |
| 予算切れ | `out_of_fuel()` (`ref_tc.cpp:9`) | C++ 例外 `OutOfFuel` | `early_block`, `prelude` `eq`, `implicit` のみ(予算を設定した側) | 「まだ受理しない」扱い |
| bug | `bug(..)` | `abort` | なし | 異常終了 |

`check_induct_record` の 2 回目の `check_block` は catch ブロックの外で呼びます(longjmp で抜ける可能性があるため、`ref_decl.cpp:200-207`)。
移植先で effect にするなら、reject / decline / NeedNames / OutOfFuel の 4 種を区別する必要があります。

**脱出後の状態**は巻き戻されません。`stk`/`lstk` の残り、`env` が `ov_tmp`/`ov_new` のまま、`eager_reduce`/`check_lparams` の立ちっぱなしなどは、次の `begin_task` が直します。
例外は `prelude.cpp` の `eq` で、`begin_task` せずに同じ `RK` を使い続けます(`fuel` だけ戻します)。

### 5.2 発生箇所一覧

`dependencies` 由来の decline(`export_let_name` の "the name of a let is not known yet"(読込中)、`Names`/`Levels`/bignum/容量/メモリ)は以下に含みません。
`ref_decl.cpp` の 181, 197, 180, 196 行のメッセージは直前の `why` 変数、308/309 行は 304-307 行の `why`(numIndices / nested 数 / isRec / isReflexive)です。
308 行は対象が `Quot` のときに常に reject し、それ以外は `stray` です。

**`kfail` の呼び出し箇所**

- `ref_tc.cpp` `RK::check_name`: 89 "constant already declared"
- `ref_tc.cpp` `RK::instantiate_type_lparams`: 98 "universe level count mismatch"
- `ref_tc.cpp` `RK::instantiate_value_lparams`: 105 "universe level count mismatch"
- `ref_tc.cpp` `RK::ensure_sort_core`: 118 "type expected"
- `ref_tc.cpp` `RK::ensure_pi_core`: 125 "function expected"
- `ref_tc.cpp` `RK::check_level`: 130 "undefined universe level parameter"
- `ref_tc.cpp` `RK::infer_constant`: 138 "incorrect number of universe levels"
- `ref_tc.cpp` `RK::infer_app`: 209 "application type mismatch"; 211 "application type mismatch"
- `ref_tc.cpp` `RK::infer_let`: 244 "let value type mismatch"
- `ref_tc.cpp` `RK::infer_proj`: 260 "invalid projection"; 264 "invalid projection"; 266 "invalid projection"; 268 "invalid projection"; 272 "invalid projection"; 273 "invalid projection"; 276 "invalid projection"; 278 "invalid projection"; 292 "invalid projection"; 299 "invalid projection"; 301 "invalid projection"; 308 "invalid projection"; 310 "invalid projection"
- `ref_tc.cpp` `RK::infer_lit`: 319 "number literal, but Nat is not Lean's Nat"; 321 "numeral too large"; 325 "string literal, but String is not Lean's String"; 337 "byte array literal, but ByteArray is not Lean's ByteArray"
- `ref_tc.cpp` `RK::infer_type_core`: 344 "loose bound variable"
- `ref_tc.cpp` `RK::to_cnstr_when_structure`: 544 "recursor without types"; 552 "constructor expected"; 557 "structure type lacks parameters"
- `ref_tc.cpp` `inductive_reduce_rec::body`: 653 "recursor rule is not a function of its arguments"
- `ref_tc.cpp` `RK::reduce_nat`: 1046 "numeral too large"; 1141 "exponent does not fit 32 bits"; 1144 "numeral too large"; 1169 "shift does not fit 32 bits"; 1171 "numeral too large"; 1181 "numeral too large"
- `ref_tc.cpp` `RK::eta_expand_iota_reduce_recursor`: 1444 "recursor type has no major premise"
- `ref_tc.cpp` `RK::is_unit_like_core`: 1749 "structure without a constructor"; 1751 "constructor expected"; 1755 "universe level count mismatch"; 1767 "constructor type lacks parameters"
- `ref_tc.cpp` `RK::is_def_eq_unit_like`: 1789 "structure without a constructor"; 1791 "constructor expected"
- `ref_ind.cpp` `Ind::check_no_loose_bvars`: 134 "loose bound variable in an inductive declaration"
- `ref_ind.cpp` `Ind::check_no_nested_aux`: 144 "declaration uses the reserved prefix _nested"
- `ref_ind.cpp` `Ind::uniform_rec`: 176 "invalid occurrence of a datatype being declared"
- `ref_ind.cpp` `Ind::get_params`: 237 "incorrect number of parameters in an inductive declaration"
- `ref_ind.cpp` `Ind::instantiate_pi_params`: 251 "invalid nested inductive datatype, ill-formed declaration"
- `ref_ind.cpp` `Ind::is_nested_inductive_app`: 286 "nested inductive datatype parameters cannot contain local variables"
- `ref_ind.cpp` `Ind::replace_if_nested`: 327 "invalid nested inductive datatype, ill-formed declaration"; 328 "invalid nested inductive datatype, universe level count"; 351 "invalid nested inductive datatype, universe level count"; 369 "invalid nested inductive datatype, ill-formed declaration"
- `ref_ind.cpp` `Ind::elim_nested`: 375 "empty inductive declaration"
- `ref_ind.cpp` `Ind::check_inductive_types`: 466 "parameters of all inductive datatypes must match"; 477 "number of parameters mismatch in inductive datatype declaration"; 490 "inductive datatype marked as impredicative must always live in Prop"; 494 "mutually defined inductive types must live in the same universe"; 497 "mutually defined inductive types must all have the same impredicativity tag"; 499 "mutually defined inductive types must all have the same large elimination tag"
- `ref_ind.cpp` `Ind::check_positivity`: 562 "non positive occurrence of the datatypes being declared"; 568 "non valid occurrence of the datatypes being declared"
- `ref_ind.cpp` `Ind::check_constructors`: 591 "duplicate constructor name"; 600 "constructor argument does not match inductive datatype parameters"; 607 "universe level of a constructor argument is too big for the inductive datatype"; 614 "invalid return type for a constructor"
- `ref_ind.cpp` `Ind::init_projs_eta`: 683 "type cannot have eta with no projections"; 688 "type cannot have projections: it doesn't have exactly one constructor"; 689 "types cannot have projections: it has indices"; 690 "impredicative types cannot have projections"; 693 "recursive types cannot be eta-expandable"
- `ref_ind.cpp` `Ind::init_K_target`: 722 "type is incorrectly marked as K-like: flags differ in the block"; 725 "type is incorrectly marked as K-like: mutual types cannot be K-like"; 727 "type is incorrectly marked as K-like: it doesn't always live in Prop"; 728 "type is incorrectly marked as K-like: it does not have exactly 1 constructor"; 733 "type is incorrectly marked as K-like: its constructor has arguments"
- `ref_ind.cpp` `Ind::check_large_elim`: 740 "large elimination: impredicative types only eliminate to Prop"; 742 "large elimination: mutually recursive inductive predicates only eliminate to Prop"; 747 "large elimination: one constructor, but neither K-like nor eta-expandable"; 749 "large elimination: it can live in Prop but has more than one constructor"
- `ref_ind.cpp` `Ind::declare_constructors`: 816 "constructor has fewer arguments than parameters"
- `ref_ind.cpp` `Ind::get_I_indices`: 836 "ill-formed inductive datatype"
- `ref_ind.cpp` `Ind::check_recursors`: 1093 "generated recursor computation rule is not type-preserving"
- `ref_ind.cpp` `Ind::add_inductive_fn`: 1102 "duplicate universe level parameter"
- `ref_ind.cpp` `Ind::restore_constructor_name`: 1153 "failed to restore nested inductive types: not a constructor of an auxiliary type"; 1155 "failed to restore nested inductive types"
- `ref_ind.cpp` `Ind::restore_nested`: 1164 "failed to restore nested inductive types, fewer binders than parameters"; 1185 "failed to restore nested inductive types, auxiliary type is not applied to all parameters"; 1195 "failed to restore nested inductive types, auxiliary constructor is not applied to all parameters"; 1199 "failed to restore nested inductive types"
- `ref_ind.cpp` `Ind::run::process_rec`: 1263 "failed to restore nested inductive types"
- `ref_decl.cpp` `RK::check_constant_val`: 26 "duplicate universe level parameter"
- `ref_decl.cpp` `RK::check_plain`: 35 "theorem type is not a proposition"; 39 "the value's type does not match the declared type"
- `ref_decl.cpp` `check_eq_type`: 48 "quot: the environment does not have the 'Eq' type"; 49 "quot: unexpected number of universe parameters at 'Eq'"; 51 "quot: unexpected number of constructors for 'Eq'"; 57 "quot: 'Eq' has an unexpected type"; 61 "quot: unexpected type for the constructor of 'Eq'"; 69 "quot: unexpected type for the constructor of 'Eq'"
- `ref_decl.cpp` `stray`: 80
- `ref_decl.cpp` `RK::check_quot`: 95 "a quotient constant is declared as something else"; 154 "invalid quotient constant: universe parameters"; 155 "invalid quotient constant: kind"; 156 "invalid quotient constant: type"
- `ref_decl.cpp` `RK::check_induct_record`: 175 "inductive type with an empty `all` field"; 181; 197
- `ref_decl.cpp` `compare_ctor`: 212 "invalid constructor: universe parameters"; 213 "invalid constructor: inductive type"; 214 "invalid constructor: index"; 215 "invalid constructor: number of parameters"; 216 "invalid constructor: number of fields"; 217 "invalid constructor: type"
- `ref_decl.cpp` `compare_rec`: 222 "invalid recursor: universe parameters"; 223 "invalid recursor: `all` field"; 224 "invalid recursor: number of parameters"; 225 "invalid recursor: number of indices"; 226 "invalid recursor: number of motives"; 227 "invalid recursor: number of minor premises"; 228 "invalid recursor: K flag"; 231 "invalid recursor: number of rules"; 232 "invalid recursor: type"; 234 "invalid recursor: constructor of a rule"; 235 "invalid recursor: number of fields of a rule"; 236 "invalid recursor: right-hand side of a rule"
- `ref_decl.cpp` `RK::check_block`: 269 "a listed constructor is not a stored constructor"; 302 "invalid inductive type"; 308; 314 "no such constructor"; 324 "a recursor's name is declared as something else"
- `ref_decl.cpp` `RK::check_ctor_record`: 332 "no such constructor: its inductive type is not stored"; 336 "no such constructor: its inductive type does not list it"
- `ref_decl.cpp` `RK::check_rec_record`: 365 "no such recursor"
- `ref_decl.cpp` `RK::unknown_constant`: 383 "unknown constant"
- `ref_decl.cpp` `RK::check_task`: 407 "unexpected record"

**`stray` の呼び出し箇所**

- `ref_decl.cpp` `stray`: 78
- `ref_decl.cpp` `RK::check_quot`: 90 "not a quotient constant"
- `ref_decl.cpp` `RK::check_induct_record`: 174 "inductive type is not listed in its own `all` field"; 180; 186 "invalid inductive type: `all` fields of a block differ"; 188 "invalid inductive type: universe parameters of a block differ"; 189 "invalid inductive type: numbers of parameters of a block differ"; 196
- `ref_decl.cpp` `RK::check_block`: 309

**`decline` の呼び出し箇所**

- `ref_term.cpp` `RStore::add_node`: 73 "term store too large"
- `ref_term.cpp` `RStore::mk_bvar`: 125 "bound variable index too large"
- `ref_term.cpp` `RStore::new_local`: 237 "too many local variables"
- `ref_term.cpp` `RStore::lift_loose_bvars`: 458 "bound variable index too large"
- `ref_term.cpp` `RStore::mk_binding(Binders)`: 649 "shared binders gave another term"
- `ref_tc.cpp` `RK::infer_lit`: 327 "string literal with a String type that is not a known Lean release's"; 339 "byte array literal with a ByteArray type that is not a known Lean release's"
- `ref_tc.cpp` `lazy_delta_reduction_step::step`: 1596 "definition unavailable during reduction"
- `ref_decl.cpp` `stray`: 79 "%s; Lean 4.37 might not mind"
- `ref_decl.cpp` `RK::check_block`: 322 "a recursor is not stated with its block"
- `ref_decl.cpp` `RK::check_missing_recursor`: 371 "a recursor is used that the file does not state"
- `ref_decl.cpp` `RK::unknown_constant`: 381 "a quotient constant is used that the file does not state"

**`throw` の呼び出し箇所**

- `ref_tc.cpp`: `out_of_fuel` 9
- `ref_ind.cpp`: `Ind::replace_if_nested` 314

**`out_of_fuel` の呼び出し箇所**

- `ref.h`: `RK::tick` 283
- `ref_term.cpp`: `RStore::add_node` 73
- `ref_tc.cpp`: `out_of_fuel` 9

**`bug` の呼び出し箇所**

- `ref_term.cpp`: `RStore::import` 789
- `ref_tc.cpp`: `RK::infer_type_core` 364; `RK::whnf_core_cached` 920; `RK::reduce_nat` 1179

**`CHECK_STACK` の呼び出し箇所**

- `ref_term.cpp`: `RStore::inst_rec` 335; `RStore::lift_rec` 422; `RStore::lower_rec` 468; `RStore::has_rec` 513; `RStore::abs_rec` 540; `RStore::lp_rec` 657; `RStore::import` 742
- `ref_tc.cpp`: `RK::infer_type_core` 345; `RK::nat_translation` 810; `RK::whnf_core_cached` 867; `RK::whnf` 1327; `RK::is_def_eq_core` 1800
- `ref_ind.cpp`: `Ind::any_rec` 22; `Ind::replace_rec` 50; `Ind::uniform_rec` 156; `Ind::check_positivity` 557

**`tick` の呼び出し箇所**

- `ref.h`: `RK::tick` 282
- `ref_tc.cpp`: `RK::infer_type_core` 346; `RK::inductive_reduce_rec` 600; `RK::whnf_core_cached` 868; `RK::unfold_definition_core` 978; `RK::reduce_length` 1214; `RK::reduce_list` 1252, 1299; `RK::whnf` 1332; `RK::lazy_delta_reduction` 1679; `RK::lazy_delta_proj_reduction` 1699; `RK::is_def_eq_core` 1801
- `ref_ind.cpp`: `Ind::any_rec` 34; `Ind::replace_rec` 53; `Ind::uniform_rec` 161

## 6. 移植上の落とし穴

### 6.1 可変配列への生ポインタと参照

| 対象配列 | 箇所 | 内容と対処 |
|---|---|---|
| `S.n` | `ref.h:92-99` が `const Node&` を返す。`rebuild` は `const Node&` 引数 (`ref_term.cpp:315`) | 現在の呼び出しは `Node x = n[e]` のコピーを渡している(336, 423, 469, 541, 658; `ref.h:187`)。**移植でも値コピー**にする。`add_node` 内の rehash (`:84`) は push 後に読む |
| `lpool` | `const_lvls` (`ref.h:110`) | ポインタを `mk_const` に渡す: `ref_tc.cpp:520, 558`、`ref_ind.cpp:1173, 1201`。`mk_const` は `ls >= lpool.d && ls < lpool.d+lpool.cap` という**ポインタ範囲比較**でコピーを取る (`ref_term.cpp:155-167`)。index 版では常にコピーすればよい |
| `lpool` | `ref_term.cpp:141-145` | `ls` が `lpool` 内を指していると `reserve` で無効になる。呼び出し元は `mk_const` のコピーに依存 |
| `lpool` | `ref_tc.cpp:136-151, 283-288, 660-665, 957, 1624, 1754-1763, 1828`、`ref_dbg.cpp:43-46` | 拡張しうる操作(import, instantiate)の前にコピー済み、または後で `const_lvls(e)` を読み直す。2 本のポインタを持ったまま `lv.is_equiv` (`:1391-1404`) は `lpool` を伸ばさない |
| `stk` | `stk.d + base` を渡す: `ref_tc.cpp:158,164,166,174,181,224,230,239,240,250,252,521,559,677,690,695,700,703,739,862,863,911,981,984,1002,1366,1367,1375,1385,1386,1459,1462,1505,1506,1770` | 受け手は `instantiate*`, `mk_binding`, `mk_app_n`, `mk_rev_app`。`RStore` は `stk` に触れないので呼び出し中は安定。index 版は `(配列, base, 個数)` を渡す |
| `stk` | `beta` (`:845-864`) | `nat_translation` が `whnf_core` で `stk` を伸ばす。`:860` は値渡し、`:862-863` で `stk.d` を読み直している |
| `stk` 以外 | `S.sub` (`ref.h:62`) は置換中ずっと呼び出し元の配列を指す | 指し先は `stk`, `args`, `params`, `en_params`, `As`, `fvs`, `b.fv`、`instantiate1` では**引数変数 `s` のアドレス** (`ref.h:171`) |
| `fvars` | `local()` が参照を返す (`ref.h:165`)。`abs_rec:544`, `mark_bound:580,585` は参照 | `mk_binding`/`share_binders` は値コピー (`:611,632,644`)。`new_local` を挟んで参照を持たないこと |
| `D.types`, `D.cname`, `D.ctype` | `replace_if_nested` が `:357-367` で push | `elim_nested:378-386` は添字で読み直している。移植でも `IT` の値を `replace` をまたいで保持しない |
| `GenMap` の slot | `find`/`slot` の返す `u32*` | すべて直後に読むか書く(`ref_ind.cpp:31-33, 158-160` は再帰の**前**に `*slot=1`)。再帰後の結果は `put`/`slot` し直す (`ref_tc.cpp:366-368` など) |
| `rec_first` | `ref_ind.cpp:981-982` の `E& rec_pre` | 参照経由の遅延初期化。0 を「未設定」に使う(適用項の id は 0 にならない) |

### 6.2 ポインタ演算・punning・生メモリ

- `Decl::ext` のオフセット計算: `ref_tc.cpp:269, 511, 549, 578, 1748, 1788`、`ref_ind.cpp:346, 1239, 1265, 1297, 1313`、`ref_decl.cpp:50, 191, 229-230, 266, 310, 333`。(配列, offset) にする。
- `rule = rules + 1 + 3*i` と `(u32)(rule - rules)` (`ref_tc.cpp:626-630, 674`)。キャッシュキーに差が入る。
- `T - G.decls` (`ref_decl.cpp:253`)、`rep_of(d) == cur_block` (`ref_tc.cpp:74`): 宣言はポインタではなく番号にする。
- `find_marks` は構造体 `marks` を `u32*` に punning して添字で書く (`ref_decl.cpp:241-246`)。
- `WK.id` と `WKI_id` の対 (`wkc[96]`, `WKI_COUNT<=96` が前提)。
- `memset` で `Decl` を 0 初期化 (`ref_ind.cpp:440`)、`*d = *rec_info` の構造体コピー (`:1282, 1294, 1319`)。`Arena::make` は未初期化なので `all_names` などは全要素を書く。
- `memcmp`: レベル列 (`ref_term.cpp:138`)、文字列 (`:261`)、lparams (`ref_tc.cpp:400`)、"rec"/"rec_" (`ref_decl.cpp:350-351`)。
- `Lit::p` は `const void*` で `BN*`/`Str*` にキャストする (`ref_term.cpp:249,251,258,259`, `ref.h:136,142`)。移植では直和型にする。
- `NameEnt` の union (`str`/`num`): `ref_dbg.cpp:13-14`, `ref_decl.cpp:349`。
- `Str` のバイトを直接読む: `ref_tc.cpp:452-461`(UTF-8 の後ろ向き復号)、`:478, 1085`。
- ビット詰め: `name | info<<30` (`ref_ind.cpp:412`)、`& 0x3FFFFFFFu` (`ref_term.cpp:616`, `ref_ind.cpp:913`)、`we & ~0xFFu` で lbr を継承 (`ref_term.cpp:226,231`)。
- export の行を直接読む: `import` (`ref_term.cpp:743-789`、定数のレベル列は `(b,c)` のポインタ)と、`unfold_definition_core` の let 連鎖 (`ref_tc.cpp:969-984`、`G.nodes[row]` を `import` せずに辿る)。
- テンプレートと lambda: `any_rec/any/replace_rec/replace` (`ref_ind.cpp:21-96`、利用は 138, 258, 282, 383, 514, 1169)。`IdTable::find/add` の eq/rehash コールバック (`ref_term.cpp:83-86, 95-105, 115-121, 137-148, 184-187, 255-270`)。`when_long` は関数ポインタ (`ref.h:74`)。
- `goto done` (`ref_tc.cpp:493, 500`)。`alloca`/VLA はありません。
- スレッドローカルとグローバル: `g_escape`, `g_stack_limit` (thread_local)、`g_trace`, `G`, `P`, `WK`。

### 6.3 整数の番兵とオーバーフロー

- `NONE=0xFFFFFFFF`。射影の index `0xFFFFFFFF` は「飽和した値」で無効扱いです (`ref_tc.cpp:260, 795, 1705, 1834`)。
- `first_app` は 0 を空の印にします (`ref_term.cpp:179-181`)。最初の項 id 0 は適用にならないことが前提です。
- `ref_term.cpp:579` の `++abs_run == 0` は一周したときの全クリアです。`GenMap`/`IdTable` の世代も同様です。
- u64 に広げて比較している箇所: `ref_tc.cpp:276, 589, 782`、`ref_term.cpp:458`。
- nat の小数値演算は `__builtin_add_overflow`/`mul_overflow` (`ref_tc.cpp:1101, 1107`) で、溢れたら bignum 経路に落ちます。`SHR` は `b>=64` を別扱い (`:1117`)。`nat_translation` は `~0ull >> depth` と `<< depth` (`:832-835`)。
- `--fuel == 0` は既定値 `~0` で実質無制限です (`ref.h:283`)。
- 逆順ループ `for (u32 i = m+k; i-- > 0;)` (`ref_term.cpp:643`, `ref_ind.cpp:170, 187`)。
- `ref_ind.cpp:454` の `D.types.n - nnested`、`:918` の `replace_prefix(.., 0)`。
- 64bit キー: `MEMO_KEY`, `pair_key`, `c_unequal`, `c_rule`。`GenMap` はキー 0 を許します(`Map64` は許しませんが ref では使いません)。

### 6.4 順序と状態への依存

- `IdTable` の結果は「最初に入った項が残る」ことに依存します。`names_matter` でない binder 名と、`cls` の代表がこれで決まります。binder 名は `new_local`、recursor の `_ih` 名、nested の比較に流れます。
- C++ の引数評価順は未規定なので、`mk_app(mk_app(..), mk_app(..))` の形では id の採番順がコンパイラ依存です。判定は id の大小に依存しません(`pair_key` は対称)。
- `is_def_eq` の評価順(`||` の短絡、`is_def_eq_core` の各段)は `fvars` の採番、キャッシュ、decline の有無に影響するので、そのまま移してください。
- `mark_bound` の印は次の `mark_bound` まで有効で、`mk_binding` と `share_binders` は 1 回印を付けて `under_binders` を `k` を変えて何度も呼びます。間に `abstract` を挟んではいけません。
- `instantiate_core` は `sub*` を退避しますが `memo_inst` は退避しません。`lift` と `lower` は `shift_start/shift_d` を共有します。
- `c_replace`/`c_visit` は再入不可です。`replace` の lambda は `any` (`c_visit`) を呼びますが `replace` は呼びません。
- `c_infer` のキーは `check_lparams`/`lparams` を含みません(Lean と同じ)。`c_whnf_core` は cheap フラグでも読みます (`ref_tc.cpp:881`)。
- `Overlay::add` は置き換え前の要素も `ds` に残します。`check_block` は `env->ds` を登録順に走査します (`ref_decl.cpp:318`)。
- `run` は `env == ov_new` のまま返ります(nested のとき)。`check_block` はその `env` を照合に使います。
- 使われていないもの: `RK::check_ignore_undefined_universes`、`Ind::all_names`、`IT::is_rec_hint/reflexive_hint`(設定のみ)、`ref_term.cpp` の `Lit::pad`。移植の要否は判断が必要です。

## 7. 作業パッケージ

上から順に依存が解決します。行数は C++ の範囲です。
外部の前提(他の棚卸し対象)は次のとおりです: `base`(`Vec`, `GenMap`, `IdTable`, hash, decline)、`level`(`Names`, `Levels`, `kfail`)、`bignum`、`store`(`G`, `Node`, `Decl`)、`reader`(`export_let_name`, `find_name_path`)、`order`(`stored_decl`, `rep_of`)、`prelude`(`P`)、`wk`(`WK`)。

| id | 範囲(行数) | 関数 | 前提 |
|---|---|---|---|
| `ref-term-1` | `ref.h:1-405`, `ref_ind.h:1-24` (429、大半は宣言) | 全型定義(`RStore`, `RK`, `Overlay`, `FVarDecl`, `Lit`, `IT`, `IndDecl`)と `ref.h` の 47 関数 | base, store, level。`RK`/`RStore` のメソッドは宣言のみ |
| `ref-term-2` | `ref_term.cpp:1-311` (310) | `init`, `reset`, hash-consing, `set_class`, 全 `mk_*`, `new_local`, `intern_lit`, `nat_value`, `get_app_args/rev_args` | ref-term-1, level, bignum |
| `ref-term-3` | `ref_term.cpp:313-536` (224) | `rebuild`, inst/lift/lower/has_loose | ref-term-2 |
| `ref-term-4` | `ref_term.cpp:538-793` (256) | abstract, `mk_binding` 2 種, `share_binders`, lparams, `cheap_beta_reduce`, `import` | ref-term-3, store, `export_let_name` |
| `ref-dbg-1` | `ref_dbg.cpp:1-104` (104) | `put_name`, `put_level`, `put`, `dbg_term` | ref-term-2 |
| `ref-tc-1` * | `ref_tc.cpp:1-153` (153) | `init`, `begin_task`, `new_tc`, `wk_const`, `find`, `get`, `check_name`, `has_eta`, lparams 代入, `ensure_sort/pi_core`, `check_level`, `infer_constant`, `out_of_fuel` | ref-term-4, order。`unknown_constant`(ref-decl-2) |
| `ref-tc-2` * | `ref_tc.cpp:155-312` (158) | `infer_lambda/pi/app/let/proj`, `is_eager_reduce` | ref-tc-1。中核成分 |
| `ref-tc-3` * | `ref_tc.cpp:314-481` (168) | `infer_lit`, `infer_type_core`, `check`, `check_next`, `check_ignore_undefined_universes`, `is_prop`, リテラル→constructor | ref-tc-1, prelude |
| `ref-tc-4` * | `ref_tc.cpp:483-708` (226) | `major_induct`, `to_cnstr_when_K/structure`, `inductive_reduce_rec` | ref-tc-1, bignum。`check_missing_recursor`(ref-decl-2) |
| `ref-tc-5` * | `ref_tc.cpp:710-928` (219) | `quot_reduce_rec`, `reduce_recursor`, `reduce_proj_core`, `reduce_proj`, `nat_translation`, `beta`, `whnf_core_cached` | ref-tc-1 |
| `ref-tc-6` * | `ref_tc.cpp:930-1007, 1189-1355` (245) | `is_delta`, `unfold_definition(_core)`, `reduce_length`, `reduce_list`, `whnf` | ref-tc-1, prelude |
| `ref-tc-7` * | `ref_tc.cpp:1009-1187` (179) | `is_nat_lit_ext`, `nat_val`, `reduce_nat` | ref-tc-1, bignum, prelude |
| `ref-tc-8` * | `ref_tc.cpp:1357-1571` (215) | binding/levels/quick/args, eta 群, `is_def_eq_app`, proof irrel, 成功・失敗キャッシュ, `try_unfold_proj_app` | ref-tc-1 |
| `ref-tc-9` * | `ref_tc.cpp:1573-1875` (303) | lazy delta, offset, unit-like, `is_def_eq_core`, `is_def_eq` | ref-tc-8 |
| `ref-decl-1` | `ref_decl.cpp:1-157` (157) | `stored`, `same_list`, `check_constant_val`, `check_plain`, `check_eq_type`, `stray`, `mentioned`, `check_quot` | ref-tc-*。`stray` は ref-decl-2 も使う |
| `ref-ind-1` | `ref_ind.cpp:1-215` (215) | `Ind` の状態、走査 (`any`/`replace`)、型注釈、事前検査、uniform 出現 | ref-term-4, ref-tc-*(`is_def_eq`)。`Ind::is_def_eq` (426) の署名 |
| `ref-ind-2` | `ref_ind.cpp:217-388` (172) | nested inductive の除去 | ref-ind-1 |
| `ref-ind-3` | `ref_ind.cpp:390-667` (278) | 補助メソッド、`check_inductive_types`、positivity、`check_constructors`、4.37 の reflexive / elim | ref-ind-1 |
| `ref-ind-4` | `ref_ind.cpp:669-831` (163) | projs/eta、K、large elim、elim level、型と constructor の登録 | ref-ind-3 |
| `ref-ind-5` | `ref_ind.cpp:833-1097` (265) | rec info、規則、recursor の生成と検査 | ref-ind-3, ref-ind-4 |
| `ref-ind-6` | `ref_ind.cpp:1099-1350` (252) | `add_inductive_fn`、nested の復元、`run`、`ref_add_inductive` | ref-ind-2 から 5 |
| `ref-decl-2` | `ref_decl.cpp:159-430` (272) | block の照合、`find_marks`、`check_block`、ctor/rec レコード、missing recursor、`check_task` | ref-ind-6, ref-decl-1 |

合計 22 パッケージです。

**署名を先に合意するもの**

- `*` の付いた `ref-tc-1` から `ref-tc-9` は互いに呼び合います(4.1 の 46 関数。`ref-tc-1` は `ensure_*` が成分内)。どれかを書き始める前に、`RK` の全メソッド署名、`RK` のフィールド、`stk` の受け渡し規約(base と個数)、reject/decline/OutOfFuel の表し方を確定してください。`ref-term-1` の成果物にするのが自然です。
- `ref-tc-1`/`ref-tc-4` は `ref-decl-2` の `unknown_constant` / `check_missing_recursor` を呼びます(後方参照なので署名のみ先行)。
- `ref-ind-*` は `Ind` のフィールドと `RecInfo`、`IndDecl` を共有します。`ref-ind-1` で状態レコードを確定してください。

## 8. 関数の件数

| ファイル | 関数数 |
|---|---|
| `ref.h` | 47 |
| `ref_term.cpp` | 53 |
| `ref_tc.cpp` | 83 |
| `ref_ind.h` | 0 |
| `ref_ind.cpp` | 69 |
| `ref_decl.cpp` | 22 |
| `ref_dbg.cpp` | 4 |
| 合計 | 278 |

名前付き lambda 8 個(`ref_term.cpp` 1, `ref_tc.cpp` 3, `ref_ind.cpp` 1, `ref_decl.cpp` 3)と `Ind` のコンストラクタを含みます。宣言だけのもの(プロトタイプ)は数えていません。

