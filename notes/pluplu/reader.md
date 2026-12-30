# pluplu `reader.cpp` 棚卸し

対象は `.vendor/pluplu/src/reader.cpp`(4258 行)。
lean4export の NDJSON(format 3.1 / 3.2)を読み、凍結ストア `G`(`store.h`)を作る。
以下の行番号はすべて `reader.cpp` のもの。

## 1. 目的と全体の流れ

### 1.1 フェーズ(実行順)

| # | フェーズ | 駆動関数 | 行 |
|---|---|---|---|
| 1 | open / fstat、`G.file_size`、`threads<1` は 1、巨大ファイル向け準備 | `read_export` | 3825-3843 |
| 2 | 容量の算出と配列確保。`g_copies`/`g_lists`/`g_params` を開く。番兵 `names[0]`、`levels[0]`、`level_flags[0]`。`PLU_READER=general` の判定 | `read_export` | 3845-3864 |
| 3 | チャンク数、`Worker`、`Chunk`、`parsed[]` の生成 | `read_export` | 3866-3873 |
| 4 | ヘッダ行で `G.format` を決定(サイズ 0 なら飛ばし、`format=32` のまま) | `header_format`, `looks_like_31` | 3875-3900, 2706-2795 |
| 5 | cold 判定と `open_cold`、`plan_memory`(`nchunks>1` のみ) | `Reader::on_disk/open_cold/plan_memory` | 3902-3911 |
| 6 | 並列パース。チャンクごとに行を読み、行を書き、属性と copy を計算する。順に fit し、late 行を settle する | `Reader::work` / `work_cold` → `parse_chunk` → `Worker::parse` | 3912-3920, 3625-3765, 2656-2697 |
| 7 | 後始末、misfit / failed なら reject | `read_export` | 3921-3937 |
| 8 | 件数の確定(`ndecls`, `ntasks`, `lines`, `bare_blocks`, `has_quot`, `nnames` 等) | `read_export` | 3938-3955 |
| 9 | 残りの late 行を settle、`level_flags &= LV_PARAM` | `Reader::settle` | 3956-3964 |
| 10 | `decls`/`tasks` を配置(cold では済み)。format 31 は `derive_classic_flags` | `read_export` | 3965-3999 |
| 11 | `lets`/`crefs` を連結(cold では済み) | `read_export` | 4001-4028 |
| 12 | 同じ綴りの名前の検出(twins か索引の作り直し) | `read_export`, `name_index_insert` | 4030-4058 |
| 13 | 重複名があれば全ての名前 id を正規の id に書き換える | `read_export` | 4059-4108 |
| 14 | well-known 名の付与 | `add_wellknown_names` | 4110-4111 |
| 15 | `decl_of_name` の作成と二重宣言の reject | `read_export` | 4113-4152 |
| 16 | verbose 出力、`return 0` | `read_export` | 4153-4169 |

`main.cpp` は `read_export` の戻り値(0 または 1)をそのまま使う。
decline はその場で `_exit(2)` する(reader のスレッドでは `g_escape == nullptr`)。

### 1.2 スレッドモデル

- **チャンク分割**: `CHUNK`(既定 2 MiB、環境変数 `PLU_CHUNK`)。チャンク `ci` は「先頭が `[ci*CHUNK, (ci+1)*CHUNK)` にある行」を持つ(3025, 3698-3759)。`ci*CHUNK-1` の 1 バイトから読み、最初の `\n` の次を最初の行とする。本文は `PIECE`(128 KiB)単位で読む。行が 1 本も始まらないチャンクは何も定義しない。
- **スレッド数**: `min(threads, nchunks)`(3867)。各スレッドは `next_chunk.fetch_add` でチャンクを取る(3664)。
- **書き込み**: 行は自分の id の位置へ直接書く。`Worker::put` は `__atomic_store_n` relaxed(`put_field`)で書き、属性語 `w` は `set_field` で release する。
- **claim**(kind 2 = 式のみ): 壊れたファイルで 2 スレッドが同じ行を書かないように、`claim_step()`(通常 256)行ずつ予約する(863-879, 3768-3821)。開始側は `ck->upto`、`ck->from[2]`、`R.starts++` の順に公開して他を見る。拡張側は `upto` を公開して `starts` の変化を見る。`look_around` は「後続チャンクの `from` がこちらの予約上限」「順序が逆なら `bad()`」「前のチャンクの `upto` がこちらの `first` を超える間は待つ」を行う。
- **名前とレベル**: claim はしない。最初の定義時に `from[k]` を公開してから `g_fitted[k]` を読み、`id < g_fitted[k]` なら `bad()`(857-858)。
- **copy 検出**: `Row::rep`/`Row::c` のリンクと `g_copies` を CAS で更新する。見つけた行の `F_READY` を `complete()` で待つ。
- **atomic な共有物**: `g_copies.slot`, `g_lists.slot`, `g_params.slot`, `G.name_index`, `g_name_index_bad`, `g_fitted[3]`, `Chunk::from/upto`, `Reader::{next_chunk, failed, parsed[], nfit, next_settle, fitting, nlate, begun, starts, rows_met, ...}`, `G.has_quot`。
- **つじつま合わせ**(`Reader::fit`, 3307-3345): `parsed[nfit] >= PARSED` の順に、フラグ `fitting` を取った 1 スレッドが処理する。
  - `ck.row_base = run[2]`。
  - kind ごとに、`known` なら `first == run[k]` でなければ misfit `"ids out of order"`、そして `run[k] = next[k]`。`known` でなく `pend[k] > run[k]` なら `"reference to a later row"`。
  - `g_fitted[k] = run[k]` を公開してから、後続チャンク(`< begun`)の `from[k]` が `<= run[k]`(0 以外)なら misfit。
  - このチャンクのレベルのうち `LV_READY` でないものを id 順に `level_attrs` で確定する。
  - `nfit++`。misfit なら `failed = true`。
  - `run` の初期値は `{1, 1, 0}`。
- **late 行**: 部品が `F_READY` でない行は `ck->late` に積む。fit 済みのチャンクから `Reader::settle` が `finish_list` → `settle_row` で仕上げる。
- **cold 経路**(`size >= 32 MiB` かつファイルがディスク上、または `PLU_COLD`): `Feed` の読み込みスレッドが先読みし、パースの合間に `Meanwhile::step` で先頭レコードを検査する。`Reader::place` が fit・settle 済みのチャンクから順に `G.decls` 等を埋める。

### 1.3 `-j 1` で実行した場合

**重要**: `-j 1` でもチャンク分割は行われる(`nchunks = ceil(size/CHUNK)`)。`work(0)` がチャンクを順に処理する。

- 各チャンクは、パース直後の `Done::~Done` → `fit()` で即座に fit される。次のループ先頭で `settle` される。
- claim は実質無効(`look_around` は自分しか見ない)。残る効果は「式 id が `node_cap` に達したら `beyond`」だけ。
- 正しいファイルでは late 行は 0。前のチャンクの行はすべて `F_READY` である。
- CAS は常に成功し、`wait_for_word` は呼ばれない。
- チャンク 0 は `known` が全て true(`next = {1,1,0}`)。チャンク 1 以降は、各 kind の最初の定義まで `known=false` で、参照は `pend` に記録される。
- cold 経路は `-j 1` でも有効になりうる(`Feed` は最大 16 の読み込みスレッドを作る)。移植では `PLU_COLD=0` 相当とする。

**移植の基準**: 逐次版は「チャンクが 1 つだけ(`PLU_CHUNK` が巨大)の C++」と同じにすればよい。全行を順に処理する単純ループになる。

```
全行: 1 行パース(参照は id < next[kind] でなければ bad)
      → 定義(id == next[kind] でなければ bad)→ 行を書く → すぐ finish
終了後: 重複名の統合 → well-known → decl_of_name と二重宣言検査
```

`BATCH`(32 行)による finish の遅延は結果に影響しない(finish の順は常に id 順)。
不要になるもの: claim / look_around、`g_fitted`、`from`/`upto`/`pend`、fit、late / settle、`wait_for_word`。

**壊れたファイルで残すべき検査**

- id の稠密性と単調性(names は 1 から、levels は 1 から、exprs は 0 から)。`define_slow` の `bad` と fit の misfit がこれに当たり、逐次版では「`id != next` なら reject」1 つになる。
- 前方参照と自己参照の禁止(`ref` と `pend`)。逐次版では「`ref >= next` なら reject」。参照検査はその行の define より前に行われるので、自己参照は reject。
- 容量: 次の式番号が `ROWS_MAX`(715827881)に達したら decline `"too many expressions"`。
- 二重宣言は**全行を読んだ後**に検査する(後方の構文エラーや decline が先に効く)。
- 判定の順序: `bad` はその行で停止して最終的に exit 1。decline は即 exit 2。逐次版ではファイル順で最初のエラーが勝つ。

**`-j 1` のマルチチャンクと単一チャンクの差(端のケース)**

1. チャンク k>0 の最初の id が飛んでいる場合、C++ はチャンク終了時の fit まで気付かない。同じチャンク内でその後に decline 要因があると exit 2 になる。単一チャンクなら即 exit 1。
2. `known=false` の状態で `id >= cap` を参照すると `beyond` に入る。`node_cap == ROWS_MAX`(約 12 GB 超)なら decline になる。単一チャンクでは `bad`。

## 2. 受理する入力形式

### 2.1 行と JSON の共通規則

- 行は `\n` で区切る。最終行の `\n` は省略可。空行は reject(`expect('{')` が失敗する)。サイズ 0 のファイルは受理(空環境)。BOM は reject。
- 1 行は 1 個の JSON オブジェクト(1917-1919, 2018-2019)。空白は SP(32)、TAB(9)、CR(13)のみ(1078)。オブジェクトの後は空白のみで、残りがあれば reject。
- オブジェクト(`members`, 1278-1302)とリスト(`elements`, 1304-1326): 末尾カンマ、先頭カンマ、連続カンマ、カンマ欠落はいずれも reject。空の `{}` `[]` は構文上可。
- **キー順は任意**。`in`/`il`/`ie` は payload の前でも後でもよい。
- **重複キー**: `once` で検査し reject(3.1 でも odd ではなく `bad`)。例外は `mdata.data` と `meta` の内部(後述)。
- **未知キー**(`key()`, 1259-1275): `"` と `:` を確認した後、`within > 1`(入れ子のオブジェクト)なら `odd()`、行のトップレベルなら `bad()`。`odd()` は `G.format < 32` で **decline**(`"written as only the reader of Lean 4.37 would take it"`)、それ以外は reject(45-48)。odd は即時なので、行の残りは見ない。
- 既知キーだがその場所で無効な場合: ペイロード内は `odd()`。トップレベルは reject(2015。payload の後なら 1931)。
- キーの照合は、まず生バイトで `key_of`(長さ 1..15、先頭 a-z)。不一致で `\` を含むなら `unescape` してから再照合する(エスケープで書いたキーも受理)。`unescape` 内の surrogate 異常は `odd()`。
- **文字列**(`str_close` 1140-1153, `string` 1237-1251): `"` で始まらなければ reject。0x20 未満の生バイトは reject。`\` の次が行末または 0x20 未満なら reject。0x7F は可。
  - エスケープは `\" \\ \/ \b \f \n \r \t \uXXXX`(16 進は大文字小文字可)。他は reject。`\u0000` は可。
  - `\u` の 4 桁不足や非 16 進は reject。
  - 単独の low surrogate、high の後に `\uXXXX` が続かない、続いた値が DC00..DFFF でない(非 16 進を含む)場合は **`odd()`**(3.1 は decline、3.2 は reject)。
  - 正しい surrogate pair は 1 つの 4 バイト UTF-8 になる。
  - エスケープ以外の区間は厳格な UTF-8(`valid_utf8`, 55-86): overlong、surrogate(D800-DFFF)、U+10FFFF 超、不完全な列は reject。
  - 走査は左から右。先に現れた異常が判定を決める。
- **自然数**(`nat_digits`, 1087-1105):
  - `[0-9]+` で、先頭ゼロ(`01`)は reject。
  - `-0` は 0(直後が数字なら reject)。その他の `-` は reject。
  - 直後が `.` `e` `E` なら `odd()`。ただし `-0.0` や `-0e1` はこの検査を通らず、後続の構文エラーで reject(3.1 でも)。
  - 数字がなければ reject。
- 数値の丸め: `nat()` は 20 桁以上を `2^64-1` に飽和(1111)。`nat32()` は `0xFFFFFFFF` に飽和。`nat_mod32()` は任意桁を mod 2^32。
- **真偽値**(`boolean`, 1133-1137): 文字列 `true`/`false` のみ。それ以外は reject。
- **任意値の読み飛ばし**(`skip_value`, 1352-1414。`meta` と `mdata.data` 専用):
  - 文字列、配列、オブジェクト、`null`/`true`/`false`、整数(`-?` + 先頭ゼロなし数字。負数可)。
  - 小数と指数は `odd()`。
  - 入れ子の深さが 4000 を超えたら **decline** `"JSON nested too deeply"`(4000 は可)。
  - 重複キー検査は `format < 32` かつ `meta` の外でのみ行う(つまり `mdata.data` 内)。重複は reject。1 オブジェクトのキーが 4002 個目で **decline** `"too many keys in an object"`(1347。4001 個まで可)。**3.2 では `data` 内の重複キーは通る**。

### 2.2 ヘッダ(1 行目)

`header_format`(2714-2795)は、この時点の `G.format`(既定 32)で行全体を `general_line` にかける。

- `general_line` が「meta ヘッダ」(`{"meta":{...}}` のみで `in`/`il`/`ie` なし)を返さないか、構文エラーの場合: 行に部分列 `"format":{"version":"3.1` があれば **decline**、なければ **reject**(3891-3897)。通常のデータ行が 1 行目なら reject。
- この段階の `odd()` は reject 扱い(format=32)。ネストやキー数の decline はそのまま exit 2。
- 2 回目の走査で `meta.format.version` を探し、個数 `found` を数える。
  - `meta.format` がオブジェクトでない: +2。`format.version` が文字列でない: +2。文字列の `version`: +1。
  - `meta` 内の重複キーは許される(同じ version が 2 回あれば `found == 2`)。
  - `found == 0`: **32**。`found != 1`: **decline** `"unknown export format version"`。
- version 文字列: `digits "." digits` に任意の後続。major/minor の読み取りは値が 1000 以上になった時点で打ち切る。`major == 3` で `minor <= 1` なら 31、`minor == 2` なら 32。それ以外と形式不正は **decline**。
- チャンク 0 は同じ行を再パースする(2661-2667)。2 行目以降に `meta` 行があれば reject(2691)。`meta` の値が `{` でなければ reject。

### 2.3 行の種類(`general_line`, 1912-2061)

索引キー: `in`(名前)、`il`(レベル)、`ie`(式)。値は `nat()`。2 個以上は reject(1925)。
payload キーはちょうど 1 個(2 個目は reject 1931、0 個は reject 2059)。
payload の種類と索引の対応が違えば reject(2022, 2030, 2034, 2053, 2056)。
参照 `idref(k)` は `nat()` の後に `ref(k, v)`。未定義の id(`>= next[k]`)は reject。

**名前**(`in` 必須)

| payload | フィールド(全て必須) | 備考 |
|---|---|---|
| `"str":{pre,str}` | `pre`: 名前参照。`str`: 文字列 | 2^30-1 バイト超は decline `"string too long"`(905。1012 の `"name too long"` には先に到達しない) |
| `"num":{pre,i}` | `pre`。`i`: `nat_digits`(任意精度、`-0` 可) | 19 桁以下は `NK_NUM`(u64)。20 桁以上は `NK_BIGNUM`(10 進文字列で保持) |

名前 0 は匿名で暗黙。`in` は 1 から連番。

**レベル**(`il` 必須、1 から連番。0 は `zero`)

| payload | 値 |
|---|---|
| `"succ": L` | レベル参照 |
| `"param": N` | 名前参照 |
| `"max": [L,L]`, `"imax": [L,L]` | ちょうど 2 要素(違えば reject 1945)。各要素は数字か `-` で始まる必要がある(1332) |

**式**(`ie` 必須、0 から連番)

| payload | フィールド(全て必須) | 備考 |
|---|---|---|
| `"bvar": n` | — | u32 に飽和 |
| `"sort": L` | レベル参照 | |
| `"const":{name,us}` | `name`: 名前。`us`: レベル id のリスト | |
| `"app":{fn,arg}` | 式参照 | |
| `"lam"` / `"forallE":{binderInfo,body,name,type}` | `binderInfo`: `default`=0 / `implicit`=1 / `strictImplicit`=2 / `instImplicit`=3(他は reject)。`name`: 名前 | |
| `"letE":{body,name,nondep,type,value}` | `nondep`: bool | `true` は `F_X` |
| `"proj":{idx,struct,typeName}` | `idx`: `nat32` 飽和。`struct`: 式。`typeName`: 名前 | |
| `"mdata":{data,expr}` | `data`: `{` で始まる任意オブジェクト(他は reject)。`expr`: 式 | |
| `"natVal": "digits"` | 文字列。エスケープ復号後に検査 | 3.1 のみ、数字の間に単独の `_` を許す(先頭、末尾、連続は不可)。違反と空は **reject**(3.2 の `_` も reject。odd ではない)。先頭ゼロ可 |
| `"strVal": "..."` | 文字列 | 長さ上限で decline |
| `"byteArrayVal": "hex"` | **format 32 のみ**(31 は reject 1985) | 偶数長、`[0-9a-f]` のみ(大文字は reject) |

**宣言**(索引キーがあれば reject)。共通フィールドは `name`(名前)、`type`(式)、`levelParams`(名前 id のリスト。ここでは重複を検査しない)。

| payload | 追加フィールド(必須) |
|---|---|
| `"axiom"` | `isUnsafe` |
| `"def"` | `value`, `all`(名前リスト), `hints`, `safety`(`safe`/`unsafe`/`partial`) |
| `"thm"` | `value`, `all` |
| `"opaque"` | `value`, `all`, `isUnsafe`(3.1 は省略可で SAFE。1688) |
| `"quot"` | `kind`(`type`/`ctor`/`lift`/`ind`) |
| `"inductive"` | `types`, `ctors`, `recs`(各々オブジェクトのリスト。空も可。要素が `{` でなければ reject) |

`hints`(1593-1622): 文字列 `"abbrev"` / `"opaque"`、または `{"regular": n}`(n は `nat_mod32`)。
オブジェクト形は手書きパースで、`{}` は reject、キーが `regular` でなければ `odd()`、値の後に `,` があれば `odd()`(重複 `regular` も含む)。他の型と他の文字列は reject。

`types` の要素: 共通 + `all`, `ctors`, `isRec`, `isUnsafe`, `numIndices`, `numNested`, `numParams`。

- format 32 は追加で `isImpredicative`, `isK`, `hasProjections`, `hasEta`, `hasLargeElim` が必須。31 にこれらがあれば **decline**(odd)。
- format 31 は追加で `isReflexive` が必須。32 にあれば **reject**(1733)。

`ctors` の要素: 共通 + `isUnsafe`, `numFields`, `numParams`, `cidx`, `induct`(名前)。

`recs` の要素: 共通 + `all`, `isUnsafe`, `k`, `numIndices`, `numMinors`, `numMotives`, `numParams`, `rules`。`rules` の要素は `{ctor(名前), nfields(nat32), rhs(式)}` の 3 つ必須。

`num*` と `cidx` はすべて `nat32` 飽和。block 内の相互整合性は reader では検査しない。

### 2.4 ファイル全体の判定

| 条件 | 結果 | 行 |
|---|---|---|
| open / fstat / pread の失敗、確保の失敗 | decline | 3829-3834, 3367 |
| `ncap >= 0x3FFFFFFF` または `lcap >= 0x7FFFFFFF`(約 32 GB) | decline `"export too large"` | 3847 |
| id 順の違反、前方参照、構文エラー | reject | 3934-3937 |
| `ndecls >= 0x7FFFFFFF`、`nlets >= 0xFFFFFFF0` | decline | 3949, 4004, 4013 |
| `nnames + WK_ROOM > name_cap` | decline `"name table full"` | 2865 |
| 同じ(統合後の)名前の宣言が 2 つ | reject `"a name is declared twice"` | 4117-4151 |
| 同じ綴りの名前 id が複数ある | **エラーではない**。最小 id に統合し `G.dup_names=true` | 4059-4108 |

その他の decline: cold 経路の `"too many declarations"`(3528, 3553)、`"too many lets or constants"`(3572)、`"cannot start a thread"`(3130)、`"cannot read the export"`(3188)、meanwhile 中の `export_let_name`(2915)。
`bn_from_decimal`、`Vec`、`Arena` も確保失敗で decline する。

### 2.5 高速経路と一般経路の違い

高速経路(2067-2654)は lean4export の出力そのままの形だけを受け、外れたら何もせず一般経路に回す。
`tests/text.py` は両者の一致を検査している。移植は一般経路だけでよい。
コード上の差は次の端のケースだけである。

- 高速 `natVal` は `keep_str` を通らないので、2^30 桁超で decline しない。一般経路は `hold` で decline する。
- 一般経路の `num.i` は 19 桁以下でも `hold`(コピー)するが、判定には影響しない。
- 高速経路は `ref` 検査を行末の確認後にまとめて行う。判定は同じ(reject)。

## 3. 型・定数

### 3.1 定数

| 名前 | 行 | 値と意味 |
|---|---|---|
| `KEYS`, `NKEYS`, `KT` | 107-125, 144 | キー文字列表と索引 |
| `PAD` | 159 | 64。データ後の 0 埋め |
| `g_general_only` | 161 | `PLU_READER=general` |
| `MARK_BITS`, `MIDDLE` | 358-359 | 6、`1<<25` |
| `VARIABLE` | 290 | `= NONE`。全 bvar の共通クラス |
| `g_meanwhile` | 286 | 読みながら検査中か |
| `g_name_room`, `g_name_index_bad` | 699-700 | 索引に入れる id の上限 `(mask>>2)*3`、探索失敗 |
| `PLU_NAME_TRIES` | 701-703 | 16384 |
| `g_fitted[3]` | 712 | fit 済みの id 上限 |
| `WK_ROOM` | 2824 | `WKI_COUNT+1` = 63(`WK_NAMES` 62 個 + `"Decidable"`) |
| `CHUNK`, `PIECE`, `FRONT` | 3025, 3037, 3038 | 2 MiB、128 KiB、64 |
| `G`, `WK`, `g_times` | 33-35 | 外部公開のグローバル |
| `g_copies`, `g_lists`, `g_params`, `g_stalls`, `g_stall` | 215, 235-236, 244, 252 | 表とデバッグ用 |
| マクロ `EQ`/`EQ8`/`EQ16`/`EQ24`/`SKIP` | 2116-2120 | リテラル比較と `p` の前進 |
| マクロ `END_ROW`/`END_ROW2` | 2170-2183 | `}` / `}}` + 改行(またはファイル末尾) |
| `PLU_TSAN` | 422-426 | サニタイザ用 |

### 3.2 型

- `ParseError`(39): 空の例外型。行内の reject。
- `Key : u8`(93-101): `kUnknown=0` 以下、キーの列挙。`KeyName {s, k}`(103-106)。
- `KeyTable`(128-143): `start[18][26]`(長さと先頭文字から添字+1)、`next[NKEYS]`、`len[NKEYS]`。
- `CopyTable`(180-214): `slot`(`hash上位32 << 32 | row+1`)、`mask`、`bytes`、`NEAR=8`、`FAR=32`。大きさは 1024 以上で `file_size/240` 以上の 2 冪。40 回の探索で空きがなければ `NONE`(copy なし扱い)。
- `ListTable`(220-234): `std::atomic<const u32*>* slot`、`mask`、`TRIES=16`。256 から `file_size/8192` まで(最大 2^20)。同じリストを 1 回だけ持つための best-effort。
- `Stalls`(245-251): `every, us, late, claims`(テスト用)。
- `Parts`(305-309): `ca, cb, cc`(部品のクラス。PROJ では `ca`=名前 id、`cb`=フィールド番号)、`inner`(binder の本体が束縛変数を読むか)、`x, y, z`(行から見た変数集合。binder 本体は 1 右シフト済み)。
- `Chunk`(714-732): `known[3]`(0=名前, 1=レベル, 2=式)、`first[3]`、`next[3]`、`pend[3]`、`from[3]`(atomic, `first+1`)、`upto`(atomic)、`decls`、`tasks`、`lets`(`ie<<32|name`)、`crefs`(`ie<<32|name or CREF_*`)、`row_base`、`twins`(`id<<32|other`)、`late`、`lines`、`failed`、`bare`、`quot`。
- `Between`(740-796, `VEC_TEXT`): 次の行頭定型文 `},"ie":ID}\n{"app":{"arg":` を事前生成する。`ID_MAX=999999999`、`s[64]`、`text`、`one`、`id`、`last`、`left`、`len`、`end`、`all`、`whole`。
- `Worker`(801-2065): `arena`、`reader`、`buf`、`sbuf`、`list`、`dtypes/dctors/drecs`、`ext`、`ck`、`data_end`、`at_file_end`、`depth`、`within`、`parsed_for`、`claimed`、`others_from`、`seen`、`unfinished`、`nfresh`、`fresh_id[32]`、`fresh_hash[32]`、`between`、`p`、`e`、`keys`、`in_header`。定数 `BATCH=32`。
- `Worker::Payload : u8`(1429): `P_NONE, P_NAME, P_LEVEL, P_EXPR, P_DECL, P_HEADER`。
- `Worker::Parsed`(1430-1439): `pl, tag, a, b, c, flags, lname, nkind, s, sn, list_at, list_n, copied`。
- `Worker::D`(1560-1569): `Decl d`(0 クリア、`value=NONE`)、`seen`、`all_at/n`、`lps_at/n`、`ctors_at/n`、`rules_at/n`。
- 無名 enum `S_*`(1570-1576): 必須キーの bit 0..26。
- `Lit`(2089-2093): `v[4]`、`m[4]`、`n`。
- `Spare`(3043-3057): `at, end`。不要になった copy 表の領域を再利用する。
- `Feed`(3066-3275): 定数 `MOST=256`, `NOT_YET`, `END`, `EDGE=4096`。`Slot {text, from, have, holds, next, vacant}`。他に fd、条件変数、統計。
- `Reader`(3277-3766): `fd, size, nchunks, chunks, next_chunk, failed, workers, parsed[]`(enum `PARSED=1, SETTLED=2`)、`nfit, next_settle, fitting, run[3], misfit, nlate, begun, starts, tables, rows, names_there, rows_there, rows_met, cold, some_there, look_first, feed, meanwhile, in_table, declared_twice, nplaced, placing, ndecls, ntasks, nlets, ncrefs, ready, nparsing`。
- `Reader::Piece {p, bytes, made}`(3380)、`Reader::Pieces : Vec<Piece>`(3381-3413, `next`, `whole`, `STEP=16 MiB`)。
- `Done`(3677-3688): `parse_chunk` 内の RAII。

### 3.3 ビット配置と不変条件

- **行の位置**: 行番号 `n` の「場所」は `row_at(n)=3n`(8 バイト単位)。式の `a/b/c`、`Decl.type/value`、rec rule の `rhs` は**場所**。`lets`/`crefs`/`Task::rows_end`/`nnodes` は**番号**。
- **`Row.w`**: bit0-3 tag、4 `F_READY`、5 `F_LPARAM`、7 `F_X`、8 `F_COPY`、9-30 変数 0..21 の使用、31 `SUP_OVF`(`hi != 0`)。
- **`Row.hi`**: bit0-30 は変数 22..52、31 は `HI_MORE`。
- `mask_of` は `sup(低 22 bit) | hi << 22`(u64。bit53 が `HI_MORE`)。
- **名前索引のスロット**: `hash上位32 << 32 | id+1`。0 は空き。
- **リンク**(`rep` / app の `c`): `(id - hang + MIDDLE) << 6 | mark`。
- **binder の `c`**: `name | binderInfo << 30`。名前 id は 2^30 未満。
- **`NameEnt.len_kind`**: 上位 2 bit が種類、下位 30 bit が長さ(`NK_NUM` は長さ 0)。
- **不変条件**: 部品の行 id は自分より小さい。copy でない行の `rep` と app 行の `c` は reader の内部データで、利用側は読まない。

## 4. 関数一覧

列は「名前 / 行 / シグネチャ / 内容 / 他ファイルの呼び出し / グローバル状態」。
`G` はストア、`Vec` は `base.h` の操作(push/append/clear 等)を表す。無名ラムダ(`members`/`elements`/`run_parallel` のコールバック等)は親に含める。

### 4.1 基盤と copy 検出

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `bad` | 40 | `[[noreturn]] void bad()` | `ParseError` を投げる | — | — |
| `odd` | 45-48 | `[[noreturn]] void odd()` | 31 は decline、32 は bad | `decline` | `G.format` |
| `valid_utf8` | 55-86 | `bool valid_utf8(const u8*, size_t)` | 厳格な UTF-8 検査(公開) | `load64` | — |
| `KeyTable::KeyTable` | 132-142 | `KeyTable()` | キーの索引を構築 | — | `KT` |
| `key_of` | 146-154 | `Key key_of(const u8*, size_t)` | バイト列を `Key` に | — | `KEYS,KT` |
| `put_field` | 164-166 | `template<T,U> void put_field(T&, U)` | relaxed store | — | — |
| `get_field` | 167 | `template<T> T get_field(const T&)` | relaxed load | — | — |
| `CopyTable::open` | 186-192 | `void open(u64 file_size)` | 表の確保 | `reserve_pages` | 自身 |
| `CopyTable::close` | 193-196 | `void close()` | 解放(呼び出し元なし。領域は `Spare` が再利用) | `release_pages` | 自身 |
| `CopyTable::find_or_put` | 199-213 | `template<F> u32 find_or_put(u64 h, u64 near, u32 id, F&& is)` | 一致行を探すか id を入れる | — | 自身 |
| `ListTable::open` | 224-229 | `void open(u64 file_size)` | 表の確保 | `reserve_pages` | 自身 |
| `ListTable::close` | 230-233 | `void close()` | 解放 | `release_pages` | 自身 |
| `Stalls::Stalls` | 247-250 | `Stalls()` | `PLU_STALL` を読む(debug) | `getenv,sscanf` | `g_stall` |
| `stall` | 253-262, 267 | `void stall(bool claim=false)` | debug の遅延挿入。通常は空 | `usleep` | `g_stalls`, static `asleep`, TLS `n` |
| `stall_chunk` | 263-265, 268 | `void stall_chunk(u64)` | 同上 | `usleep` | `g_stall` |
| `row_word` | 271 | `u32 row_word(u32 id)` | `w` の acquire 読み | `Rows::operator[]` | `G.nodes` |
| `wait_for_word` | 279-281 | `void wait_for_word(u32 q)` | `F_READY` まで待つ | `sched_yield` | `G.nodes` |
| `complete` | 282-285 | `u32 complete(u32 q)` | 完成を待って q を返す | — | `G.nodes` |
| `class_of` | 291-295 | `u32 class_of(u32 id, u32 w)` | 部品のクラス(bvar は `VARIABLE`、copy は `rep`) | `if_flag` | `G.nodes` |
| `is_class` | 296 | `bool is_class(u32, u32)` | クラスの比較 | — | `G.nodes` |
| `mask_of(id,w)` | 297-299 | `u64 mask_of(u32 id, u32 w)` | 使用変数の 53+ bit 集合 | `node_sup` | `G.nodes` |
| `mask_of(id)` | 300 | `u64 mask_of(u32 id)` | 同上 | — | `G.nodes` |
| `same_order(Parts)` | 312-327 | `bool same_order(Parts p, Parts q)` | 和集合で詰めた 3 集合が等しいか | `__builtin_ctzll` | — |
| `same_row` | 330-351 | `template<TAG> bool same_row(u32 q, const Parts&)` | 行 q が同じ構造か | `node_tag` | `G.nodes` |
| `parts_mark` | 360-376 | `template<Mask> u32 parts_mark(tag,ca,cb,cc,inner,x,y)` | 6 bit の指紋 | `_pext_u32/u64`(BMI2) | — |
| `make_link` | 377 | `u32 make_link(u32 hang,u32 id,u32 mark)` | リンク語の作成 | — | — |
| `in_reach` | 379 | `bool in_reach(u32 hang,u32 id)` | 距離が表現可能か(unsigned wrap) | — | — |
| `linked_row` | 380 | `u32 linked_row(u32 hang,u32 link)` | リンク先 id | — | — |
| `same_mark` | 381 | `bool same_mark(u32,u32)` | 下位 6 bit の一致 | — | — |
| `copy_in_table` | 383-396 | `template<TAG> u32 copy_in_table(u32 id,u32 hang,const Parts&)` | 順序不変ハッシュで表を引く | — | `g_copies` |
| `copy_of` | 400-415 | `template<TAG> u32 copy_of(u32 id,u32 hang,const Parts&)` | リンク → 表の順で最初の copy を探す | `__atomic_*`, `node_tag` | `G.nodes[].rep/.c` |
| `newest` | 416 | `u32 newest(u32 a,u32 b)` | i32 比較の max(`VARIABLE` = -1) | — | — |

### 4.2 行の仕上げ

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `set_field` | 427-442 | `template<LATE> void set_field(u32& dst,u32 was,u32 v)` | LATE は CAS、他は release store | `__atomic_*` | TSAN 時 static `busy` |
| `finish_row` | 446-559 | `template<LATE> bool finish_row(u32 id,u32 w,u32 a,u32 b,u32 c)` | tag ごとに属性(sup, hi, LPARAM)と copy を計算。部品未完なら false | `node_tag` | `G.nodes`, `G.level_flags` |
| `done`(lambda) | 452-456 | `(u32 word)->bool` | `hi` と `w\|word\|F_READY` を書く | — | 行 |
| `done_as`(lambda) | 458-466 | `(u32 word,u32 r)->bool` | `r!=id` なら `rep=r`, `F_COPY` | — | 行 |
| `finish_other` | 560-562 | `template<LATE> bool finish_other(...)` | `finish_row` の noinline 版 | — | 同上 |
| `same_order(u32×4)` | 570-577 | `bool same_order(u32 x,u32 y,u32 p,u32 q)` | 32 bit 版 | `_pext_u32` | — |
| `word_in` | 578 | `u32 word_in(const Rows,u32)` | acquire 読み | — | `nodes` |
| `class_in` | 579-583 | `u32 class_in(const Rows,u32 id,u32 w)` | `class_of` の分岐版 | — | `nodes` |
| `parts_of` | 586-588 | `template<TAG> Parts parts_of(ca,cb,x,y)` | APP/LAM/PI の `Parts` | — | — |
| `same_far` | 589-591 | `template<TAG> bool same_far(q,ca,cb,x,y)` | `same_row` に委譲 | — | — |
| `in_table` | 592-594 | `template<TAG> u32 in_table(id,hang,ca,cb,x,y)` | `copy_in_table` に委譲 | — | — |
| `same_in` | 596-605 | `template<TAG> bool same_in(nodes,q,ca,cb,x,y)` | 高速な構造一致 | `node_tag` | `nodes` |
| `copy_in` | 607-630 | `template<TAG> u32 copy_in(nodes,id,ca,cb,x,y)` | `copy_of` の APP/LAM/PI 版 | `__atomic_*` | `nodes[].rep/.c` |
| `finish_in` | 633-646 | `template<TAG,LATE> void finish_in(nodes,n,id,a,b,v,w)` | `hi` 不要の APP/LAM/PI を仕上げる | — | 行 |
| `finish` | 648-664 | `template<LATE> bool finish(const Rows,u32 id)` | 高速経路か `finish_other` へ振り分け | — | `nodes` |
| `finish_list` | 667-678 | `template<F> void finish_list(const u32*,u32 n,F&& rest)` | prefetch 付きで list を仕上げ、残りは `rest` | `Rows::fetch` | `G.nodes` |
| `settle_row` | 2994-3016 | `void settle_row(u32 root,Vec<u32>& stack)` | 部品優先で明示スタックにより仕上げる | `bug`, `node_tag`, `Vec` | `G.nodes` |
| `part`(lambda) | 3005-3007 | `(u32 k)` | 未完の部品を積む | `Vec::push` | — |

### 4.3 名前ハッシュと Worker の基本

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `name_key_hash` | 683-686 | `u64 name_key_hash(pre,kind,s,n,num)` | 名前のハッシュ | `hash3,hash_bytes,hash2` | — |
| `name_ent_hash` | 687-689 | `u64 name_ent_hash(const NameEnt&)` | 同上 | `name_kind,name_len` | — |
| `name_mark` | 690 | `u64 name_mark(u64 h,u32 id)` | 索引スロット値 | — | — |
| `name_ent_eq` | 691-695 | `bool name_ent_eq(const NameEnt&,const NameEnt&)` | pre と内容の一致 | `name_kind,name_len,memcmp` | — |
| `Between::set` | 752-775 | `void set(u32 to)` | 定型文を生成 | `vec::text` | 自身 |
| `Between::next` | 776-781 | `void next()` | ID を +1 | `vec::add` | 自身 |
| `Between::carry` | 783-791 | `void carry()` | 桁上がり | `vec::text` | 自身 |
| `Between::go_to` | 792-795 | `void go_to(u32 to)` | ID を合わせる | — | 自身 |
| `Worker::cap` | 817 | `u32 cap(int kind) const` | kind の容量 | — | `G.*_cap` |
| `Worker::beyond` | 821-824 | `void beyond(int kind)` | 容量超過: decline か bad | `decline` | `G.node_cap` |
| `Worker::ref` | 825-828 | `void ref(int kind,u64 id)` | 参照検査 | — | `ck` |
| `Worker::ref_slow` | 829-833 | `void ref_slow(int,u64)` | known なら bad、他は `pend` 更新 | — | `ck` |
| `Worker::define` | 834-841 | `void define(int,u64)` | 次の id の定義 | — | `ck, claimed` |
| `Worker::more` | 842-846 | `void more(int,u64)` | 容量検査と追加 claim | — | `claimed` |
| `Worker::define_slow` | 847-861 | `void define_slow(int,u64)` | チャンク最初の定義 | — | `ck, unfinished, g_fitted` |
| `Worker::keep_list` | 881-886 | `const u32* keep_list(const u32*,size_t)` | `[n, items]` を arena に複製 | `Arena::alloc` | `arena` |
| `Worker::keep_once` | 889-903 | `const u32* keep_once(const ListTable&,const u32*,size_t)` | 同じリストを共有 | `Arena::alloc` | `g_lists/g_params` |
| `Worker::keep_str` | 904-910 | `const Str* keep_str(const u8*,size_t)` | `Str` を複製。2^30-1 超は decline | `decline,Arena::alloc` | `arena` |

### 4.4 行の書き込み

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `Worker::put` | 918-931 | `void put(u64 ie,u32 w,u32 a,u32 b,u32 c)` | define して行を書く | `row_at,fetch,DCHECK` | `G.nodes` |
| `Worker::finish_rows` | 932-941 | `void finish_rows()` | 名前を索引し、未完行を finish。失敗は `late` | `row_at` | `G.nodes, ck->late` |
| `Worker::put_parts` | 943-949 | `void put_parts(ie,tag,flags,a,b,c)` | 式参照を場所に変換 | `row_at` | — |
| `Worker::put_ptr` | 950-953 | `void put_ptr(ie,w,const void*,c)` | ポインタを (a,b) に格納 | — | — |
| `Worker::put_const` | 954-959 | `void put_const(ie,name,us,n)` | レベル列を共有し `crefs` に記録 | `NO_LEVELS,Vec::push` | `g_lists, ck->crefs` |
| `Worker::put_nat` | 960-976 | `void put_nat(ie,digits,n)` | u64 なら即値、超えれば `BN*`+`F_X`。`crefs` | `bn_from_decimal,bn_fits_u64,bn_low` | `ck->crefs, arena` |
| `Worker::index_later` | 986-992 | `void index_later(u32 id,u64 h)` | 索引待ちに追加(`id<g_name_room`) | `__builtin_prefetch` | `fresh_*` |
| `Worker::index_names` | 993-1009 | `void index_names()` | 索引へ挿入、同ハッシュを `twins` に | `__atomic_*`, `Vec::push` | `G.name_index, g_name_index_bad` |
| `Worker::put_name` | 1011-1020 | `void put_name(in,pre,s,n)` | 文字列名を書く(`s` は arena) | `decline` | `G.names` |
| `Worker::put_name_num` | 1021-1038 | `void put_name_num(in,pre,digits,n)` | 数値名または bignum 名 | — | `G.names` |
| `Worker::put_level` | 1039-1046 | `void put_level(il,kind,a,b)` | レベルと仮フラグ | — | `G.levels, G.level_flags` |
| `Worker::level_attrs` | 1048-1058 | `static u8 level_attrs(kind,a,b)` | `LV_*` の計算 | — | `G.level_flags` |

### 4.5 JSON と payload

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `Worker::at` | 1076 | `u8 at() const` | 現在のバイト(終端は 0) | — | `p,e` |
| `Worker::ws` | 1077-1079 | `void ws()` | 空白を飛ばす | — | `p` |
| `Worker::expect` | 1080-1083 | `void expect(u8)` | 一致しなければ bad | — | `p` |
| `Worker::nat_digits` | 1087-1105 | `void nat_digits(const u8**,size_t*)` | 自然数の字句 | — | `p`, static `ZERO` |
| `Worker::nat` | 1107-1115 | `u64 nat()` | 飽和 u64 | — | — |
| `Worker::nat32` | 1116-1119 | `u32 nat32()` | 飽和 u32 | — | — |
| `Worker::nat_mod32` | 1120-1127 | `u32 nat_mod32()` | mod 2^32 | — | — |
| `Worker::idref` | 1128-1132 | `u32 idref(int kind)` | 数を読み `ref` | — | `ck` |
| `Worker::boolean` | 1133-1137 | `bool boolean()` | true/false | `memcmp` | `p` |
| `Worker::str_close` | 1140-1153 | `const u8* str_close(const u8*)` | 閉じ引用符を探す | — | `e` |
| `Worker::hexval` | 1154-1159 | `static int hexval(u8)` | 16 進 1 桁 | — | — |
| `Worker::hex4` | 1160-1169 | `static int hex4(const u8*,const u8*)` | 4 桁、失敗は -1 | — | — |
| `Worker::push_utf8` | 1170-1186 | `void push_utf8(u32)` | UTF-8 符号化 | `Vec::push` | `sbuf` |
| `Worker::unescape` | 1189-1235 | `bool unescape(const u8*,const u8*)` | 復号(surrogate 異常は odd) | `Vec` | `sbuf` |
| `Worker::string` | 1237-1251 | `void string(const u8**,size_t*)` | 文字列を読む | `memchr` | `p, sbuf` |
| `Worker::string_is` | 1252-1255 | `bool string_is(s,n,lit)` | 比較 | `strlen,memcmp` | — |
| `Worker::key` | 1259-1275 | `Key key()` | キーと `:` を読む | `memchr` | `p, sbuf, within` |
| `Worker::members` | 1278-1302 | `template<F> void members(F&&)` | オブジェクトの走査 | — | `p, within` |
| `Worker::elements` | 1304-1326 | `template<F> void elements(F&&)` | 配列の走査 | — | `p` |
| `Worker::id_list` | 1328-1336 | `size_t id_list(int kind)` | id 配列を `list` に追加 | `Vec::push` | `list` |
| `Worker::once` | 1337-1340 | `void once(u32& seen,u32 bit)` | 重複キー検査 | — | — |
| `Worker::new_key` | 1346-1351 | `void new_key(u32 first,s,n)` | 3.1 の重複キー検査 | `decline,memcmp,Vec` | `keys, arena` |
| `Worker::skip_value` | 1352-1414 | `void skip_value()` | 任意 JSON の検査と読み飛ばし(再帰) | `decline` | `depth, keys, in_header, G.format` |
| `Worker::binder_info_value` | 1416-1426 | `u32 binder_info_value()` | binderInfo → 0..3 | — | — |
| `Worker::hold` | 1441-1445 | `void hold(Parsed&)` | 文字列を arena へ | — | `arena` |
| `Worker::name_str` | 1447-1458 | `void name_str(Parsed&)` | `str` payload | — | — |
| `Worker::name_num` | 1459-1470 | `void name_num(Parsed&)` | `num` payload | — | — |
| `Worker::expr_app` | 1471-1482 | `void expr_app(Parsed&)` | `app` | — | — |
| `Worker::expr_binder` | 1483-1497 | `void expr_binder(Parsed&,u32 tag)` | `lam`/`forallE` | — | — |
| `Worker::expr_let` | 1498-1512 | `void expr_let(Parsed&)` | `letE` | — | — |
| `Worker::expr_const` | 1513-1525 | `void expr_const(Parsed&)` | `const` | — | `list` |
| `Worker::expr_proj` | 1526-1538 | `void expr_proj(Parsed&)` | `proj` | — | — |
| `Worker::expr_mdata` | 1539-1557 | `void expr_mdata(Parsed&)` | `mdata` | — | — |

### 4.6 宣言と 1 行の処理

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `Worker::D::D` | 1565-1568 | `D()` | `Decl` を 0 初期化 | `memset` | — |
| `Worker::common` | 1578-1588 | `bool common(D&,Key)` | name/type/levelParams | `row_at` | `list` |
| `Worker::finish_lps` | 1589-1592 | `void finish_lps(D&)` | `nlp`, `lps`(長さ語の次を指す) | — | `g_params` |
| `Worker::hints` | 1593-1622 | `void hints(D&)` | hints の読み取り | `memchr` | `sbuf` |
| `Worker::decl_axiom` | 1623-1635 | `void decl_axiom()` | axiom | — | `ck` |
| `Worker::decl_def` | 1636-1662 | `void decl_def()` | def | `row_at` | `ck, arena` |
| `Worker::decl_thm` | 1663-1677 | `void decl_thm()` | thm | `row_at` | `ck, arena` |
| `Worker::decl_opaque` | 1678-1694 | `void decl_opaque()` | opaque | `row_at` | `G.format` |
| `Worker::decl_quot` | 1695-1718 | `void decl_quot()` | quot | — | `ck` |
| `Worker::ind_type` | 1719-1780 | `void ind_type()` | 型 1 個を `dtypes` へ | `Arena::alloc,memcpy,Vec` | `G.format, ext` |
| `Worker::ind_ctor` | 1781-1799 | `void ind_ctor()` | ctor 1 個を `dctors` へ | `Vec` | `dctors` |
| `Worker::rec_rule` | 1800-1813 | `void rec_rule()` | 3 語を `list` へ | `row_at` | `list` |
| `Worker::ind_rec` | 1814-1853 | `void ind_rec()` | rec 1 個を `drecs` へ | `Arena::alloc,memcpy,Vec` | `ext` |
| `Worker::decl_inductive` | 1854-1897 | `void decl_inductive()` | block を 1 Task にまとめる(types, ctors, recs の順) | `Vec` | `ck` |
| `Worker::emit_single` | 1898-1908 | `void emit_single(Decl&)` | 単独宣言と `TK_DECL` Task | `Vec` | `ck` |
| `Worker::general_line` | 1912-2061 | `bool general_line(const u8*,const u8*)` | 1 行を解析して書く。meta なら true | `Arena::alloc,Vec` | `p,e,list,in_header,ck` |

### 4.7 高速経路、ループ、ヘッダ

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `lit_val` | 2070-2074 | `constexpr u64 lit_val(s,n,off)` | 8 バイト定数化 | — | — |
| `lit_mask` | 2075-2078 | `constexpr u64 lit_mask(n,off)` | マスク | — | — |
| `word_of` | 2080-2085 | `template<char...C> constexpr u64 word_of()` | 文字列を語に | — | — |
| `make_lit` | 2094-2102 | `template<N> constexpr Lit make_lit(const char(&)[N])` | `Lit` 生成 | — | — |
| `eq_lit` | 2103-2115 | `template<Lit L> bool eq_lit(const u8*)` | 最大 32 バイト比較 | `load64` | — |
| `eight_digits` | 2123-2127 | `u32 eight_digits(u64)` | SWAR 10 進変換 | — | — |
| `fast_num` | 2131-2154 | `bool fast_num(const u8*&,u32&)` | 10 桁までの u32 | `load64` | — |
| `fast_binfo` | 2157-2163 | `bool fast_binfo(const u8*&,u32&)` | binderInfo | — | — |
| `Worker::fast_line` | 2167-2417 | `bool fast_line(const u8*&)` | 定型の式・名前行 | `row_at` | `ck, data_end, at_file_end` |
| `Worker::fast_ids` | 2420-2433 | `bool fast_ids(const u8*&,u32& n)` | 数値配列 | `Vec::push` | `list` |
| `Worker::fast_decl` | 2435-2488 | `bool fast_decl(const u8*&)` | 定型の def/thm | `row_at` | `list, ck` |
| `Worker::app_lines` | 2493-2547(AVX2), 2611-2653(NEON) | `u32 app_lines(const u8*& q,const u8* limit,u32 most)` | app 行の連続を一括処理 | `vec::*, row_at, fetch` | `between, ck->next[2], G.nodes` |
| `Worker::binder_line` | 2552-2607 | `bool binder_line(const u8*&)` | lam/forallE 1 行(AVX2) | `vec::*, load64, load32` | 同上 |
| `Worker::parse` | 2656-2697 | `void parse(begin,limit,first_chunk)` | `[begin,limit)` で始まる行を処理 | `memchr` | `ck->lines, claimed, data_end` |
| `looks_like_31` | 2706-2712 | `bool looks_like_31(b,end)` | 3.1 の文言を探す | `memcmp` | — |
| `header_format` | 2714-2795 | `int header_format(Worker&,b,end)` | 31/32/0、不正は throw | `Vec` | `w.ck, w.p/e`(一時 `Chunk`) |

### 4.8 索引、well-known、公開検索

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `name_index_insert(id,h)` | 2802-2810 | `u32 name_index_insert(u32,u64)` | 挿入。既存同内容の id か `NONE` | `__atomic_*` | `G.name_index, G.names` |
| `name_index_insert(id)` | 2811 | `u32 name_index_insert(u32)` | ハッシュ計算版 | — | 同上 |
| `make_name_index` | 2814-2820 | `void make_name_index(u64 n)` | `(n+128)*2+16` 以上の 2 冪 | `reserve_pages` | `G.name_index(_mask)` |
| `name_wellknown` | 2825-2861 | `void name_wellknown(u32 base,bool all_read)` | 1 要素名、次に 2 要素名の順で id を決める | `strchr,strlen,memcmp`, `WK_NAMES` | `G.names, WK` |
| `add_wellknown_names` | 2864-2868 | `void add_wellknown_names()` | `nnames += WK_ROOM` | `decline` | `G.nnames` |
| `run_parallel` | 2870-2879 | `template<F> void run_parallel(int,F&&)` | 1 以下なら `f(0)` | `std::thread` | — |
| `name_stands` | 2884 | `static bool name_stands(u32)` | meanwhile 中は fit 済みのみ | — | `g_meanwhile, g_fitted` |
| `find_name_str` | 2886-2896 | `u32 find_name_str(pre,s,len)` | 文字列名の検索 | `memcmp` | `G.name_index, G.names` |
| `find_name_num` | 2898-2908 | `u32 find_name_num(pre,u64)` | 数値名の検索 | — | 同上 |
| `find_wellknown_names` | 2911 | `void find_wellknown_names()` | 読込中版(`name_cap-WK_ROOM` を基点) | — | `G, WK` |
| `export_let_name` | 2913-2926 | `u32 export_let_name(u32 gid)` | let の名前を二分探索。無ければ 0 | `row_number,decline` | `G.lets, g_meanwhile` |
| `find_name_path` | 2928-2942 | `u32 find_name_path(const char*)` | `"A.b.1"` を検索 | `strchr,strspn,strtoull` | — |
| `name_eq_content` | 2944-2959 | `bool name_eq_content(u32,u32)` | 名前を内容で比較 | `memcmp,name_kind,name_len` | `G.names` |
| `name_to_string` | 2961-2985 | `char* name_to_string(u32)` | 表示用文字列(malloc) | `Vec,snprintf` | `G.names` |

### 4.9 ドライバ(`claim_step` 以降)

| 名前 | 行 | シグネチャ | 内容 | 外部呼び出し | 状態 |
|---|---|---|---|---|---|
| `claim_step` | 3028-3034 | `static u32 claim_step()` | claim の単位 | `getenv`(debug) | `CHUNK` |
| `Spare::Spare` | 3045 | `Spare(u8*,size_t)` | 再利用領域 | — | — |
| `Spare::take` | 3046-3056 | `void* take(size_t)` | 収まれば切り出し、他は確保 | `reserve_pages` | 自身 |
| `Feed::slot` | 3096 | `Slot& slot(u64)` | リング位置 | — | `slots` |
| `Feed::open` | 3098-3131 | `void open(path,fd,size)` | スロットと読込スレッド | `reserve_pages,pthread_*,decline` | 自身 |
| `Feed::partly_there` | 3135-3139 | `void partly_there(int,u64)` | `mincore` 用 mmap | `sysconf,mmap` | `map` |
| `Feed::in_memory` | 3141-3153 | `size_t in_memory(from,want) const` | キャッシュ済み長 | `mincore` | `map` |
| `Feed::read` | 3156-3195 | `void read(u64,Slot&)` | チャンクと前後 4 KiB を読む | `pread,posix_fadvise,decline` | `fd,direct` |
| `Feed::read_ahead` | 3197-3216 | `void read_ahead()` | 読込スレッド本体 | `pthread_*,now_seconds` | 自身 |
| `Feed::take` | 3219-3226 | `u64 take()` | 次のチャンク / `NOT_YET` / `END` | — | `next_take` |
| `Feed::many_here` | 3229-3234 | `bool many_here(u64)` | 溜まり具合 | — | 同上 |
| `Feed::give_back` | 3235-3241 | `void give_back(u64)` | スロット返却 | `pthread_*` | `mutex` |
| `Feed::wait` | 3244-3259 | `void wait()` | 最大 1 ms 待つ | `clock_gettime,pthread_*` | `news,waited` |
| `Feed::wake` | 3260-3264 | `void wake()` | 起こす | `pthread_*` | `news` |
| `Feed::close` | 3266-3274 | `void close()` | 停止と join | `pthread_*,close` | 自身 |
| `Reader::is_next` | 3294-3297 | `bool is_next(const atomic<u64>&,u8) const` | 次のチャンクの状態 | — | `parsed` |
| `Reader::fit` | 3307-3345 | `void fit()` | 順に整合検査とレベルフラグ確定 | — | `run,misfit,failed,g_fitted,G.levels/level_flags` |
| `Reader::settle` | 3347-3358 | `void settle(Vec<u32>&)` | late 行を仕上げる | `Vec::release` | `next_settle,nlate,parsed` |
| `Reader::fill` | 3361-3373 | `size_t fill(Worker&,off,want,keep)` | pread と 0 埋め | `pread,decline,Vec::reserve` | `fd,w.buf` |
| `Reader::Pieces::add` | 3386-3393 | `void add(void*,size_t)` | 領域を 16 MiB 片に | `Vec::push` | 自身 |
| `Reader::Pieces::make_one` | 3395-3402 | `bool make_one()` | ページを用意 | `populate_pages` | `next` |
| `Reader::Pieces::wait` | 3404-3412 | `void wait(u64)` | 先頭 count 片を待つ | `usleep` | `whole` |
| `Reader::pieces_for` | 3421-3424 | `u64 pieces_for(u64,u64) const` | 必要片数の見積り | — | `rows_there,rows_met` |
| `Reader::plan_memory` | 3425-3462 | `void plan_memory(Worker&)` | 末尾 64 KiB から件数推定、索引作成、`g_name_room` | `large_pages_to_spare,want_large_pages` | `names_there,rows_there,G.name_index,g_name_room,g_times` |
| `last`(lambda) | 3429-3437 | `(key,len,other,most)->u64` | 末尾の最後の id+1 | `memcmp` | `w.buf` |
| `Reader::on_disk` | 3467(Apple), 3469-3506 | `bool on_disk()` | ページキャッシュに無いか | `mmap,mincore,syscall,munmap` | `some_there,g_times` |
| `place`(lambda) | 3471 | `(u32 i)->u64` | 調べる位置 | — | `size` |
| `Reader::most_lets` | 3523 | `u64 most_lets() const` | `size/40+16` | — | — |
| `Reader::most_crefs` | 3524 | `u64 most_crefs() const` | `size/20+16` | — | — |
| `Reader::open_cold` | 3525-3538 | `void open_cold(path)` | cold 用の上限配列と Feed | `reserve_pages,decline` | `G.decl_cap/decls/tasks/lets/crefs` |
| `Reader::begin_checking` | 3540-3551 | `void begin_checking(const Meanwhile*)` | 読込中検査の準備 | `reserve_pages` | `g_meanwhile,G.nnames/nlevels/nnodes/decl_of_name` |
| `Reader::place(Chunk&)` | 3552-3585 | `void place(Chunk&)` | チャンクの宣言を配置 | `derive_classic_flags,decline` | `G.decls/tasks/lets/crefs/decl_of_name/has_quot` |
| `Reader::place()` | 3588-3598 | `void place()` | SETTLED を順に配置 | — | `nplaced,placing` |
| `Reader::check_some` | 3599-3603 | `bool check_some(u32)` | `Meanwhile::step` | `Meanwhile::step` | `ready` |
| `Reader::may_go_on_checking` | 3610-3614 | `bool may_go_on_checking()` | 検査を続けるか | — | `nparsing` |
| `Reader::look_at_machine` | 3617-3623 | `void look_at_machine()` | 計測 | `lone_read,clock_rate` | `g_times` |
| `Reader::work_cold` | 3625-3655 | `void work_cold(u32)` | cold のスレッド本体 | `now_seconds` | 全体 |
| `Reader::work` | 3657-3668 | `void work(u32)` | 通常のスレッド本体 | — | `next_chunk` |
| `Reader::parse_chunk` | 3671-3765 | `void parse_chunk(Worker&,u64 ci,const Feed::Slot*)` | チャンクの行範囲を決め `parse`。`ParseError` を捕捉 | `memchr,memmove` | `begun,failed,ck` |
| `Done::~Done` | 3680-3687 | `~Done()` | `upto`, `rows_met`, `PARSED`, `fit()` | — | `parsed,rows_met` |
| `Worker::claim` | 3770-3791 | `void claim(u32 row)` | 行の予約 | — | `claimed,others_from,seen,R.starts` |
| `Worker::look_around` | 3794-3821 | `u32 look_around(u32 row,bool begins)` | 他チャンクの開始位置を調べる | `sched_yield` | `R.nfit/begun/parsed/failed,g_fitted` |
| `read_export` | 3825-4169 | `int read_export(path,threads,verbose,meanwhile)` | 全体の駆動(1 章) | `open,fstat,decline,_exit,expect_large_file,memory_counts,memory_free,large_pages_ready,reserve_pages,release_pages,derive_classic_flags,row_at,node_tag,binder_name,binder_info,now_seconds` | `G,g_times,g_copies,g_lists,g_params,g_meanwhile,g_name_room` |
| `work`(lambda) | 3914 | `(u32 t)` | `work_cold` を呼ぶ | — | `R` |
| `is_row` | 4172 | `bool is_row(size_t)` | debug: 行の開始位置か | — | `G.node_cap` |
| `store_digest` | 4178-4258 | `void store_digest(u64 out[2])` | ストア内容と copy クラスのダイジェスト | `name_kind,name_len,const_levels,node_ptr,node_u64,bn_hash,first_copy,row_at,row_number,Vec` | `G` |
| `word`(lambda) | 4180-4183 | `(u64)` | ハッシュに混ぜる | — | `h` |
| `words`(lambda) | 4184-4187 | `(const u32*,size_t)` | 長さと語列 | — | — |
| `bytes`(lambda) | 4188-4191 | `(const u8*,size_t)` | 長さとバイト列 | — | — |

## 5. ストアへの書き込み

| フィールド | 書く関数 | 意味 |
|---|---|---|
| `file_size` | `read_export` | ファイル長 |
| `format` | `read_export`(`header_format`) | 31 / 32。既定 32 |
| `name_cap`, `level_cap`, `node_cap` | `read_export` | `size/30+160`、`size/18+16`、`min(size/17+16, ROWS_MAX)` |
| `names` | `put_name`, `put_name_num`, `read_export`(0 番と dup 時の `pre`), `name_wellknown` | `pre` と種類・長さ、`str` か `num`。0 番は `{0,0,""}`。使われない WK 枠は 0 番の複製(索引にも入らない) |
| `nnames` | `read_export`(=`run[0]`), `add_wellknown_names` | 匿名、重複名、WK 63 枠を含む |
| `levels` | `put_level`, `read_export`(0 番、dup 時の PARAM の `a`) | `{kind, a, b}` |
| `nlevels` | `read_export`(=`run[1]`) | |
| `level_flags` | `put_level`, `fit`, `read_export`(3863, 3964) | 読込中は `LV_PARAM\|LV_READY`、最後に `&= LV_PARAM`。`SUCC` は子の複写、`MAX/IMAX` は OR、`PARAM` は `LV_PARAM` |
| `nodes.p` | `put`, `app_lines`, `binder_line`, `finish_row`, `finish_in`, `copy_of`, `copy_in`, `read_export`(dup 書き換え) | 下表 |
| `nnodes` | `read_export`(=`run[2]`) | 行数(番号) |
| `decls`, `ndecls` | `read_export` 3967-3988 / `place` | ファイル順。block 内は types, ctors, recs の順 |
| `tasks`, `ntasks` | 同上 | `first, ntypes, nctors, nrecs, rows_end, kind`。`rows_end` はその宣言より前に定義された式の数 |
| `decl_cap` | `open_cold` のみ | 通常経路は 0 |
| `decl_of_name` | `read_export` 4115-4151 / `begin_checking`, `place` | 名前 id → 宣言 id か `NONE`。大きさ `nnames` |
| `bare_blocks` | `read_export` 3945 | recursor の無い inductive がある |
| `has_quot` | `read_export` 3946 / `place` | quot 宣言がある(quot の `safety` は常に SAFE) |
| `dup_names` | `read_export` | 同じ綴りの名前 id があった |
| `name_index`, `name_index_mask` | `make_name_index`, `index_names`, `name_index_insert`, `read_export` | 内容 → id。dup 時は正規 id のみ |
| `lets`, `nlets` | `general_line`, `fast_line` → `read_export`/`place` | `(式番号<<32)\|binder 名`。番号順 |
| `crefs`, `ncrefs` | `put_const`, `put_nat`, `general_line`, `fast_line` → 同上 | `(式番号<<32)\|名前 id か CREF_NAT/STR/BYTES`。番号順。後で `order.cpp` が下位を宣言 id+1 に置き換える |
| `nlines` | `read_export` | 全行数(ヘッダ含む) |
| `WK` | `name_wellknown` | 各 well-known 名の id |
| `g_times` | `read_export`, `plan_memory`, `on_disk`, `look_at_machine` | 計測のみ |

### 5.1 行の内容(tag ごと)

| tag | a, b, c | `F_X` |
|---|---|---|
| `T_BVAR` | a=番号(飽和) | |
| `T_SORT` | a=レベル id | |
| `T_CONST` | a=名前 id、(b,c)=レベル列 `[n,l..]` へのポインタ(空は `NO_LEVELS`) | |
| `T_APP` | a=fn, b=arg(c は reader のリンク) | |
| `T_LAM`/`T_PI` | a=型, b=本体, c=名前\|info<<30 | |
| `T_LET` | a=型, b=値, c=本体(名前は `lets`) | nondep |
| `T_PROJ` | a=構造体名, b=番号, c=式 | |
| `T_NAT` | (a,b)=値、または `BN*` | u64 超 |
| `T_STR`/`T_BYTES` | (a,b)=`Str*` | |
| `T_MDATA` | a=式(data は捨てる) | |

### 5.2 読みながら計算する派生データ(`finish_row`)

- `F_READY`: 全行。
- **`F_LPARAM`**: SORT はレベルのフラグ、CONST はレベル列の OR、APP/LAM/PI/LET/PROJ/MDATA は部品の OR。
- **自由変数集合**(`sup` と `hi`):
  - BVAR `i`: `i<22` は bit i。22..52 は `hi` の bit `i-22` と `SUP_OVF`。53 以上は `HI_MORE` と `SUP_OVF`。
  - APP は OR。PROJ と MDATA は子の値。
  - LAM/PI は `ma | (mb>>1)`。LET は `ma | mb | (mc>>1)`。
  - いずれかの部品に `HI_MORE`(mask の bit53)がある binder/let では、`more` を含めて `m = 外側 | ((本体 & ~more)>>1) | more | ((本体 & more)>>1)` とし、`SUP_OVF` を必ず立てる(508-510, 527-529)。
  - loose bound variable の「範囲」は持たない(集合のみ)。
- **first copy**(`F_COPY` + `rep`): 対象は APP/LAM/PI/LET/PROJ/MDATA で、自由変数があり(PROJ/MDATA は子の値)、`HI_MORE` でない行のみ。閉じた行、BVAR、SORT、CONST、リテラルは対象外。
  - 同値条件: tag、部品のクラス(PROJ は名前と番号も)、`inner`、変数の相対順序が一致する。
  - binder 名、binderInfo、**let の nondep**、mdata の data は無視する。
  - `rep` は常に最初の行(copy でない行)の場所。
  - 移植では `(tag, ca, cb, cc, inner, pext(x,u), pext(y,u), pext(z,u))`(`u = x|y|z`)をキーにしたマップ 1 つで置き換えられる。C++ との差は、表が 40 スロットで溢れた場合にだけ出る(C++ は copy を見逃す)。名前は統合前の id で比較される点も同じにする。
- **定数行の「ノート」と let**: `crefs` と `lets`。
- **format 31 のフラグ補完**: `derive_classic_flags`(`store.h`)を型の `Decl` に適用する。
- **`Decl`**:
  - `n1..n4`: induct=(numParams, numIndices, numNested, 0)、ctor=(induct, cidx, numParams, numFields)、rec=(numParams, numIndices, numMotives, numMinors)、quot=(kind)。
  - `ext`: induct=`[nall, all.., nctors, ctors..]`、rec=`[nall, all.., nrules, (ctor,nfields,rhs)..]`、def/thm/opaque=`[nall, all..]`、他は null。
  - `flags`: `IF_*`、rec は `RF_K`。`value` は def/thm/opaque 以外 `NONE`。`hint`/`height` は def のみ。
  - `lps` は共有リストを指す。dup 書き換えは共有先を複数回書くが、`canon` は冪等なので問題ない。

## 6. 移植上の危険箇所

1. **行の場所 = 番号×3**(`row_at`, 920, 937, 945-947, 1580, 1806, 2198, 2224, 2480, 2520, 4072, 4253): 移植で番号に統一するかは、全ファイル共通の決定が必要。`store_digest` と C++ を照合するなら、出力時に 3 倍する。
2. **ポインタを行に詰める**(478, 951, 956, 2039 の `r.s - 4`, 2043): `(a,b)` はレベル列/`Str`/`BN` のプール添字にする。`r.s-4` は「`hold` で作った `Str` の先頭」なので、添字なら `hold` の結果をそのまま持てばよい。`lps = list + 1`(1591)は長さ語を飛ばしたポインタ。
3. **`union NameEnt{str,num}`** と `put_field(e.str, s)`: 直和型にする。
4. **入力バッファのポインタ演算**(2663, 2689, 3713-3758): 行の開始と終了のオフセットで置き換える。`memmove`(3758)は持ち越し。全体を配列に読めば不要。
5. **番兵依存と over-read**: `eq_lit`(2103-2115, 最大 32 B)、`fast_num`(2132)、`while (*p - '0' <= 9)`(2282, 2384)、`strVal`/`str` ループ(2295, 2401)、`*p == ']'`(2318)、`app_lines`/`binder_line`(2496, 2553, 2563 の `q-1`、2572 の `x+32`)、`plan_memory` の数字ループ(3433)。`PAD`/`FRONT` が前提。一般経路(1076 の `at()`)は境界検査済みなので、そちらだけ移植すれば消える。
6. **`at()` が終端で 0 を返す**: 生の NUL と区別しないが、どちらも reject になる。境界外アクセスにしないこと。
7. **unsigned wraparound**: `in_reach`(379)、`linked_row`/`make_link`(377-380)、`kind - T_APP <= T_PI - T_APP`(653)、`claimed - ck->next[2]`(2670)、`(u32)s[0]-'a'`(148)、`(u32)*p-'0'`(2140, 2282)、`nat_mod32`(1125)、`(i32)` 変換(293, 416, 601, 656)、`(u32)hi` 切り詰め。
8. **ハッシュの u64 乗算(mod 2^64)**: 384-392, 891, 4181。copy をマップ化すれば 384-392 は不要。`store_digest` を照合するなら 4178-4258 と `hash_bytes`、`bn_hash` の完全な一致が必要。
9. **53 bit を超えるシフト**: `mask_of` は u64。`x >> (64 - bits)`(2138)。`same_order`(317-325)は ctz と可変シフト。
10. **`std::atomic` / CAS / スレッド**(164-167, 203-206, 279, 404-405, 427-442, 898, 1000, 2807, 4142, 3066-3275): 逐次版はすべて平の読み書きになる。
11. **`mmap`/huge page/syscall**(3138, 3146, 3178, 3472, 3499): 全て性能用。`reserve_pages` は**ゼロ初期化**が前提(`names`, `levels`, `nodes`, `level_flags`、`g_name_room` の表)。移植では 0 埋めの伸長配列にする。
12. **`Spare`**(3965): copy 表の領域に `decls`/`lets`/`crefs`/`decl_of_name` を置く。`order.cpp:166` はそのため解放しない。移植では普通の確保でよい。
13. **例外**: `ParseError`(捕捉は 3761, 3893 の 2 箇所)は effect にする。`decline` は `_exit(2)` で脱出する(`setjmp` は reader では使われない。`g_escape == nullptr`)。
14. **RAII**: `Done`(3677)、`Vec` のデストラクタ。
15. **template / lambda 引数**: `find_or_put`, `members`, `elements`, `finish_list`, `run_parallel`、`template<u32 TAG>` 群。高階関数がなければ tag の分岐にする。`members` のコールバックは親の局所変数(`seen` 等)を書き換える。
16. **再帰**: `skip_value` は深さ 4000 まで再帰する。移植先のスタックが足りるか確認する(明示スタックにするなら decline の閾値を保つ)。`settle_row` は明示スタック。
17. **可変バッファを指す戻り値**: `string()` の結果は `sbuf` か行を指し、次の呼び出しで無効(1236)。`hints` の 1608 も `sbuf` を使う。
18. **SIMD**(`vec.h`、2492-2653): スカラの意味は「定型行かを一度に検査して数値を取る」だけ。移植しない。`_pext_*`(365-369, 573)の無い側の実装(372-373, 575)もある。
19. **`general_line` の副作用順**: `put_nat` は define より前に `crefs` へ push する(961)。宣言は索引キー検査(2053)より前に `ck` へ追加される。いずれも失敗時は全体が reject なので無害。
20. **`header_format` は一時 `Chunk` に本当に書き込む**(2716-2719): 1 行目が式行だと行 0 に書いてから reject する。移植では「ヘッダでなければ reject」で、書かなくてよい。ただし判定は「1 行目を format 32 の厳格さで解析したときの結果」に合わせる(解析中の decline は exit 2 になる。例: 未知の版より前に `string too long`)。
21. **環境変数**: `PLU_CHUNK`, `PLU_PIECE`, `PLU_POOL`, `PLU_READER`, `PLU_COLD`, `PLU_FEED`, `PLU_STALL`, `PLU_CLAIM`。移植しない。

## 7. 性能専用か意味を持つか

**性能専用(省くか単純ループにしてよい。判定は変わらない)**

- チャンク分割、スレッド、claim / look_around、`g_fitted`、fit の並行処理、late / settle(逐次で順に finish する場合)。
- `Feed`、cold 経路、`Meanwhile`(`place`, `begin_checking`, `check_some` 等)。先行検査を移植しないことが前提。`check.cpp` 側の担当者と合意が必要。
- `Pieces`, `plan_memory`, large page、prefetch、`Spare`、計測(`g_times`)。
- 高速経路と SIMD 全体(2.5 の端のケースを除く)。
- `ListTable` による共有(`keep_once`)。コメントによれば fast kernel が「アドレスが同じなら同じ列」という近道に使うだけである。移植側の kernel が添字比較をするなら、共有の有無は速度にしか影響しない。
- `name_index` のバッチ挿入、`twins`、`g_name_room`、`PLU_NAME_TRIES`。結果は「全名を id 順に索引し、重複を調べる」と同じ。

**意味を持つ(省けない)**

- 全ての構文検査と reject / decline の区別、decline の閾値(文字列 2^30-1、深さ 4000、キー 4001、`ROWS_MAX`、ファイルサイズ上限)。
- id の稠密性と後方参照の検査。
- `F_LPARAM`、`sup`/`hi`(kernel が使う)。
- copy 検出(`first_copy`): kernel のキャッシュと def-eq の近道(`fast_tc.cpp:888`)に使う。見逃しは安全だが、**偽の一致は健全性を壊す**。fast kernel の資源上限次第では、省くと decline が増える可能性があるので、保守的には実装する。
- 重複名の統合、WK 名、`decl_of_name` と二重宣言の reject、`derive_classic_flags`、`lets`/`crefs`/`rows_end`(`order.cpp` が使う)。

## 8. 作業パッケージ

依存順に並べる。`[C]` は逐次版で大きく縮む、`[X]` は移植しない(チェック表には残す)。
外部の前提は全体として `store.h` の型、`base.h` の `Vec`/arena/`decline`。

| id | 内容と関数 | C++ 行の目安 | 前提 |
|---|---|---|---|
| reader-1 | 基盤とキー: `bad`, `odd`, `valid_utf8`, `KeyTable::KeyTable`, `key_of`(`Key`, `KEYS`) | 120 | `decline` |
| reader-2 | JSON 字句: `at`, `ws`, `expect`, `nat_digits`, `nat`, `nat32`, `nat_mod32`, `boolean`, `str_close`, `hexval`, `hex4`, `push_utf8`, `unescape`, `string`, `string_is`, `key`, `once` | 210 | reader-1 |
| reader-3 `[C]` | id 管理と保持: `ListTable::open/close`, `cap`, `beyond`, `ref`, `ref_slow`, `define`, `more`, `define_slow`, `idref`, `claim`, `look_around`, `claim_step`, `keep_list`, `keep_once`, `keep_str`, `put_field`, `get_field`, `Chunk` 型 | 220 | reader-1 |
| reader-4 | 構造走査: `members`, `elements`, `id_list`, `new_key`, `skip_value`, `binder_info_value` | 145 | reader-2, 3 |
| reader-5 `[C]` | copy 検出: `CopyTable::open/close/find_or_put`, `row_word`, `wait_for_word`, `complete`, `class_of`, `is_class`, `mask_of`×2, `same_order`×2, `same_row`, `parts_mark`, `make_link`, `in_reach`, `linked_row`, `same_mark`, `copy_in_table`, `copy_of`, `newest`, `stall`, `stall_chunk`, `Stalls::Stalls` | 260 | `store.h` の `Row` |
| reader-6 `[C]` | 行の仕上げ: `set_field`, `finish_row`, `done`, `done_as`, `finish_other`, `word_in`, `class_in`, `parts_of`, `same_far`, `in_table`, `same_in`, `copy_in`, `finish_in`, `finish`, `finish_list`, `settle_row`, `part` | 290 | reader-5 |
| reader-7 | 名前索引と検索: `name_key_hash`, `name_ent_hash`, `name_mark`, `name_ent_eq`, `name_index_insert`×2, `make_name_index`, `name_stands`, `find_name_str`, `find_name_num`, `find_name_path`, `name_eq_content`, `name_to_string`, `export_let_name`, `name_wellknown`, `add_wellknown_names`, `find_wellknown_names` | 230 | `wk.h`, `hash_bytes`, `decline` |
| reader-8 | 行の書き込み: `put`, `finish_rows`, `put_parts`, `put_ptr`, `put_const`, `put_nat`, `index_later`, `index_names`, `put_name`, `put_name_num`, `put_level`, `level_attrs` | 145 | reader-3, 6, 7、`bignum.cpp` の `bn_from_decimal` |
| reader-9 | 名前と式の payload: `hold`, `name_str`, `name_num`, `expr_app`, `expr_binder`, `expr_let`, `expr_const`, `expr_proj`, `expr_mdata`(`Parsed`) | 130 | reader-4 |
| reader-10 | 単独宣言: `D::D`, `common`, `finish_lps`, `hints`, `decl_axiom`, `decl_def`, `decl_thm`, `decl_opaque`, `decl_quot`, `emit_single` | 180 | reader-3, 4 |
| reader-11 | inductive: `ind_type`, `ind_ctor`, `rec_rule`, `ind_rec`, `decl_inductive` | 180 | reader-10 |
| reader-12 | 行の分配とループ: `general_line`, `parse` | 195 | reader-8, 9, 11 |
| reader-13 | ヘッダ: `looks_like_31`, `header_format` | 90 | reader-12 |
| reader-14 `[C]` | チャンクの駆動: `run_parallel`, `is_next`, `fit`, `settle`, `fill`, `work`, `parse_chunk`, `Done::~Done`(逐次版は「全行ループと `ParseError` の捕捉」) | 190 | reader-6, 12 |
| reader-15 | 全体と後処理: `read_export`(容量、ヘッダ、判定、`decls`/`lets`/`crefs`、重複名の書き換え、`decl_of_name`), `work` ラムダ, `Spare::Spare`, `Spare::take` | 370 | reader-7, 13, 14、`derive_classic_flags` |
| reader-16 | テスト支援: `store_digest`, `word`, `words`, `bytes`, `is_row` | 90 | reader-15、`hash_bytes`, `bn_hash`, `first_copy` |
| reader-17 `[X]` | 高速経路と SIMD: `lit_val`, `lit_mask`, `word_of`, `make_lit`, `eq_lit`, `eight_digits`, `fast_num`, `fast_binfo`, `fast_line`, `fast_ids`, `fast_decl`, `Between::set/next/carry/go_to`, `app_lines`, `binder_line` | 600 | 必要なら reader-8, 10 の後 |
| reader-18 `[X]` | cold 読み込みと記憶域: `Feed::slot/open/partly_there/in_memory/read/read_ahead/take/many_here/give_back/wait/wake/close`, `Pieces::add/make_one/wait`, `pieces_for`, `plan_memory`, `last`, `on_disk`, `place`(lambda), `most_lets`, `most_crefs`, `open_cold`, `begin_checking`, `place(Chunk&)`, `place()`, `check_some`, `may_go_on_checking`, `look_at_machine`, `work_cold` | 560 | 移植しない |

注: `plan_memory` は `g_name_room` を設定するが、逐次版では索引を最後に(または逐次で)作るので不要。

## 関数数

4 章の表の行数は **208** 個(オーバーロードは別の行。`#if` による同名の別実装は 1 行にまとめた。名前付きラムダ、コンストラクタ、デストラクタを含む。無名ラムダとマクロは含まない)。
