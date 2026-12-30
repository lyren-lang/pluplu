ad36c02b79

> 旧手順の記録。廃止したツールへの言及を含む。現在の開発方針とビルド手順はリポジトリ直下の README.md を参照。

# Lyren full dialect のサイズ上限の地図

対象は上記コミットの stock コンパイラ(`.vendor/lyr-path`、native Linux x86-64)。
目標ユニットは 1.2 MB のソース、40万トークン、6,000 宣言、40 モジュール。
パスは断りがなければ `.vendor/lyren/` からの相対。`elaborate/` などは `lyren/elaborate/` を指す。`coda/` は最上位の Coda、`lyren/coda/` は next_coda で、別物。

確度の表記は次のとおり。
**[実測]** は stock で再現した。
**[コード]** はソースを読んだだけ。
**[推定]** は読みと計算からの推測。

## 0. 結論

定数の引き上げだけでは目標に届かない。実コードの改造が次の順で要る。

1. **S0 の `env.memory` は 1..15 MiB が上限**(`lyren/bootstrap/c0/core/lexer.lyr:305-312`、超えると `E4`。[実測] 16 と 24 は `E4@18`)。パーサと検査器は目標規模で 32〜64 MiB が要る [推定]。
2. **ノード番号・型番号・モジュール内宣言番号の狭いフィールド**。定数だけ上げると黙って壊れる箇所がある(§3.3)。
3. **生成器フォールバック(next_generate → bind)は目標規模では使えない**。宣言数の表が D²、型コードの番号域が 1,024 刻み、生成 S0 が c0_wide の上限を超える。目標ユニットは直接 Coda 経路(next_coda)に受理させ続ける必要がある。
4. **next_coda は約 144 KB で燃料切れになり、フォールバックせずに失敗する** [実測]。

stock で最初に当たる順は、一般的なコードなら `declarations`(約590宣言、70 KB)、次いで `references`、next_coda の燃料、`steps`、`[N22]` トークン、`[N21]` バイト(§4)。

## 1. パイプライン

`lyr build --dialect full main.lyr` の流れ(`lyren/cli/next.lyr`、`lyren/cli/program.lyr`)。
起動されるバイナリは `.work/boot.*/workspace-tools/<名前>`。ソース一覧は `.x/workspace.lyr`、各ユニットのファイル列は `.work/boot.*/unit_files/<名前>`。

| 順 | プログラム(request) | ソース | env.memory | 役割 |
|---|---|---|---|---|
| 1 | `lyr` | `lyren/cli/`(`unit.lyr`, `joined.lyr`) | 5 | import を辿ってファイルを集め、1本に連結する。98,304 B を超えるとコメントを落とす(`joined.lyr:48`) |
| 2 | `lsp_parse` (I) | `lyren/elaborate/parse.files`, `lyren/syntax/` | 10 | パース、module link、展開。木の画像を書く |
| 3a | `next_groups` (N) | `elaborate/groups.files` | 4 | 名前解決、再帰グループ、不足 import。3b と並列 |
| 3b | `lsp_check` (M) | `elaborate/check.files` | 6 | 型・effect・所有権。marks 付き画像を書く |
| 4 | `lsp_settle` (E、失敗時は W) | `elaborate/settle.files` | 15 | 網羅性、数値パターン、prover |
| 5 | `next_run` (S/K) + `next_observe` (P) | `lyren/interpret/` | 15 | comptime がある場合と、値の書き戻し(`rewritten`)が要る場合だけ |
| 6a | `next_coda` (P) → `optimize` → `x64_linux` | `lyren/coda/`, `coda/graph/`, `coda/targets/` | 10 / 15 / 15 | **直接経路**(通常) |
| 6b | `next_collect` → `next_generate` (P) → `bind` → `lift` → `optimize` → `x64_linux`(または `link`) | `lyren/generate/`, `lyren/bootstrap/c0/core/`, `coda/lift/` | 10 / 10 / 12 / 15 | **フォールバック** |

6b に入る条件は、`--memory` か `--stack` の指定、または next_coda の応答が `unsupported ...` / `limit ...` で始まること(`cli/program.lyr` の `coda_refusal`)。それ以外の異常終了は `The direct compiler failed in next_coda: ...` でビルドが止まる。

ツール自体は `c0_wide`(`lyren/bootstrap/c0/core/layout_wide.lyr`)で B0 画像にし、Coda か lowerer で ELF にする(`.x/build_steps.lyr:299-304`)。

## 2. 上限の表

診断の終了コードは、1 が誤り、2 が未対応(N31/N35/N38)、3 が上限(N21〜N28, N32, N36, N39, N43)(`cli/next.lyr` の `row_status`)。
「単位」はユニット全体、「宣言」は1宣言内、「本体」は1関数本体内、「式」は式の深さ。

### 2.1 ドライバ

| 上限 | 場所 | 値 | 超過時 | 単位 |
|---|---|---|---|---|
| ファイル合計バイト | `lyren/cli/unit.lyr:122-123` | 600,000 | `lyr: The files of this unit exceed 600000 bytes.` 終了1 [実測] | 単位 |
| import で到達するモジュール | `cli/unit.lyr:352`(配列 `:37,40,83,86` の 303/300 も) | 300 | `A unit has more modules than the checks take.` 終了1 | 単位 |
| ドライバのメモリ | `cli/memory.lyr:5` | 5 MiB | (未測定。ソースの約4〜6倍を保持する) | 単位 |

### 2.2 パーサ(lsp_parse)

| 定数 | 場所 | 値 | 診断(終了3) | 単位 |
|---|---|---|---|---|
| `syntax_source_limit` | `syntax/arena.lyr:27` | 262,143 | `[N21] The parser reads at most 262,143 bytes` [実測] | 単位 |
| `syntax_token_limit` | `syntax/tokens.lyr:88` | 65,536 | `[N22] The parser reads at most 65,536 tokens` [実測] | 単位 |
| `syntax_node_limit` | `syntax/arena.lyr:35` | 65,520 | `[N23] The syntax tree holds at most 65,520 nodes`。検査器も同じ表にノードを足す | 単位 |
| `syntax_depth_limit` | `tokens.lyr:90` | 32 | `[N24] Nesting exceeds the parser's 32 levels` [実測: 括弧10重、match 8重、引数31個] | 式 |
| `syntax_repair_limit` | `tokens.lyr:92` | 1024 | `[N25] More than 1,024 syntax errors` | 単位 |
| 解析ステップ | `syntax/README.md` | 4×トークン+64 | `[N26] The parser ran out of steps` | 単位(自動で伸びる) |
| `syntax_height_limit` | `arena.lyr:37` | 64 | `[N27] The syntax tree is deeper than 64 levels` | 式 |
| `syntax_output_size` | `syntax/main.lyr:11` | 400,000 | `[N28]`。整形・観測用で、build は通らない | — |
| `name_number_limit` | `arena.lyr:33` | 16,383 | `[N23]` 扱い(`names_alike.lyr:37`)。非ASCII の別綴りだけ | 単位 |
| closed module | `elaborate/modules.lyr`(module byte 128..253) | 126 | `[N43] A unit can have at most 126 closed modules` [実測] | 単位 |

深さ系(N24, N27)は単位の大きさに比例しないので、上げなくてよい。

### 2.3 グループフィルタ・検査器・settling

診断はすべて `warning[N32] Not checked: the checker's <名前> limit was reached`、終了3。

| 名前 | 定数と場所 | 値 | 単位 | 備考 |
|---|---|---|---|---|
| declarations | `elaborate_declaration_limit` `elaborate/arena.lyr:52` | 1,024 | 単位 | コンストラクタと import した library 宣言も数える [実測] |
| bindings | `elaborate_binding_limit` `:54` | 512 | 本体(スコープ内)。match の数値パターン数も同じ | [実測: let 513、arm 514、clause 514] |
| snapshots | `elaborate_snapshot_limit` `:56` | 4,096 B | 本体 | 分岐とループ |
| types | `elaborate_type_limit` `:58` | 32,768 | 単位 | `vec`,`deque`,`heap`,`hash_map` の import だけで 17,574(docs) |
| steps | `elaborate_step_limit` `:60` | 400,000 | 単位(フィルタごと) | [実測: generic 呼び出し100回の関数 29個で到達] |
| depth | `elaborate_depth_limit` `:68` | 240 | 式・型の再帰 | 引数束縛は約220で `limit depth`(docs)。1バイトに入れるので254未満 |
| nesting | `elaborate_nesting_limit` `:84` | 16 | 宣言チェックの入れ子 | 超過すると呼ばれる順で読み直す(`callees.lyr`)。[実測: 再帰リング14個で `depth`] |
| solutions | `elaborate_solution_limit` `:88` | 128 | 呼び出し | |
| candidates | `elaborate_candidate_limit` `:93` | 32 | 関数 | |
| resolutions | `elaborate_resolution_limit` `:105` | 256 | 単位 | `default` 呼び出し |
| loans / questions | `elaborate/limits.md`、`elaborate_asked_limit` 1024 | 1,024 | 同時生存 / 宣言 | |
| checks | `unsettled_limit` `elaborate/unsettled.lyr:72` | 32,768 | 単位 | docs は「細工した画像だけが超える」と言うが、密なコードでは 40万ノードで約10万になる [推定] |
| references | `group_reference_limit` `elaborate/groups.lyr:35` | 8,192 | 単位 | [実測: 22呼び出し×384関数で到達] |
| calls | `group_graph_limit` `groups.lyr:37` = 512、`closure_work_limit` 65,536 | | 再帰グループ | total を名乗る群だけ |
| 読み直し用の割り当て | `callees.lyr:21` | 409,600 B | 単位 | 超過は `limit types`。S0 の 6 MiB の内訳 |

### 2.4 評価器(comptime を使う場合)

診断は `N36 ... the evaluator's limit on X`。定数は `interpret/arena.lyr:42-60,67`。
declarations 1024、bindings 512、events 262,144、resources 262,144、values 640,000、steps 2,000,000、depth 120、resolutions 256。
ほかに `sums.lyr:15` 高さ64、`stages.lyr:15` 100万。

### 2.5 直接 Coda 経路

`limit ...` / `unsupported ...` は生成器へフォールバックする。目標規模ではそのフォールバックが使えないので、実質すべて失敗になる。

| 上限 | 場所 | 値 | 超過時 | 単位 |
|---|---|---|---|---|
| next_coda の燃料 | `lyren/coda/memory.lyr`(`env.memory := 10` で 500億) | | `The direct compiler failed in next_coda: CODA` か `no verdict`、終了1、**フォールバックなし** [実測]。直接起動すると `Out of fuel after 50 billion steps` | 単位。関数数に対して超線形(100関数 0.006 s、736関数 0.11 s) |
| `fr_fn_limit` / `fr_edge_limit` | `lyren/coda/frame_graph.lyr:7,9` | 2048 / 16384 | `limit steps` | 単位の関数 / 呼び出し辺 |
| `w2_func_limit` | `lyren/coda/wire2.lyr:66` | 4,095 | [コード] | 単位。定数 16,384(`:86`)、gap 65,536、body 720,896 B |
| `inst_limit` | `lyren/coda/instances.lyr:17` | 512 | [コード] | 単位の generic インスタンス |
| closures / dispatchers | `closures.lyr:26,30` | 512 / 512 | [コード] | 単位 |
| `p2_defunc_limit`, `p2_sig_limit`, `p2_trap_limit`, `p2_visit_limit` | `lyren/coda/refs.lyr:28-36` | 512(sig type は 8192) | [コード] | 単位 |
| IR | `lyren/coda/builder.lyr:36-46` | 1024 blocks、8192 insts、16384 values、case 2048 | [コード] | 本体 |
| `out_ctor_limit` / `out_text_limit` | `lyren/coda/output.lyr:79,87` | 256 / 262,144 | ctor は `limit steps` | 単位 [コード。何を数えるかは未確認] |
| `data_pool_limit` | `lyren/coda/data.lyr:32` | 262,144 | [コード] | 単位の静的データ |
| `name_room` | `coda/graph/places.lyr:140` | 4,096 | `unsupported size` | 単位の関数+import |
| `code_stop - code` | `places.lyr:154-158` | 2,400,000 B | [コード] | 単位。関数ごとは `function_room` 480,000、`most_code` 131,072 |
| x64 のコードとデータ | `coda/system/README.md` の Start data | 4,000,000 B | `unsupported size` | 単位 [コード] |

### 2.6 フォールバック経路(参考)

診断は `warning[N39] Not compiled: the generator's limit on <X> was reached`、終了3。番号と名前は `lyren/build/help.lyr:340-355`。

| X | 定数(`generate/`) | 値 | 単位 |
|---|---|---|---|
| declarations | `arena.lyr:48`、`sums.lyr:275` | 1024、和型あたり 256 コンストラクタ | 単位 [実測: 257コンストラクタ] |
| locals / unwind | `arena.lyr:52,54` | 512 / 512 | 本体 |
| steps | `arena.lyr:64` | 800,000 | 単位 [実測: arm 449] |
| depth / nesting | `arena.lyr:69,71` | 64 / 24 | 式 / 呼び出し鎖 |
| frame words / levels | `arena.lyr:58,62` | 58 / 43 | 本体 [実測: 生存 local 56、`+` 44項] |
| output | `arena.lyr:81` | 524,288 B | 単位 [実測: 約64,000トークン] |
| providers | `collect.lyr:92`、`regions.lyr:14,16` | 15、関数あたり 16 | |
| text literals | `arena.lyr:360,362` | 2048個、32,768 B | 単位 |
| arms | `arena.lyr:115,117`(pause は 63) | 256 | match |
| instances | `rows.lyr:35`, `kinds.lyr:26`, `closures.lyr:97`, `declarations.lyr:159` ほか | 11〜2048 | 主に単位 |
| types expected for literals | `generate_mark_limit` `arena.lyr:147` | **96** | 単位 [実測: record 97個、generic の型 49種、一般的なコード 388宣言] |

レコードのフィールドが41個あると `[N38] unsupported field`(終了2)[実測]。
呼び出し鎖が深さ1002だと、診断なしで `lyr: The tool next_generate stopped early.`(終了1)[実測]。原因は `generate/recursion.lyr:457` の `reach_callees` が末尾でない再帰で、64,512 B のフレーム領域を使い切ること。

`bind`(c0_wide、`layout_wide.lyr`)の上限は、ソース 2,359,295 B(`E1`)、425,982 トークン(`E5`)、16,384 名(`E3`)[実測]、555,000 命令。B0 画像は 557,056 命令まで。`lift` は 4,093 関数+main まで [実測]。

## 3. 結合関係(レイアウト)

記号は次のとおり。
S=ソース上限、N=ノード上限、TOK=トークン上限、D=宣言、B=束縛、SN=snapshot、T=型、U=checks、REF=references。

### 3.1 構文アリーナ(全フィルタが共有)

`syntax/arena.lyr:39-51`、`tokens.lyr:94-96`。

```
syntax_source_base = 64
syntax_end_step    = 2^k  > S                        (:31)
syntax_table_base  = 64 + S + 1            = 262208  (:47)
gap                = syntax_node_base - syntax_table_base = 480000
  gap >= max( 12*U                  unsettled.lyr:70   (393,216)
            , 74880 + 4*N + 12      syntax/scopes.lyr:24-30
            , 1024 + 4*N            needed.lyr:271
            , 4*N                   lyren/coda/captures.lyr:83 )
syntax_node_base   = syntax_table_base + gap = 742208 (:49)
syntax_arena_size  = syntax_node_base + 20*N = 2052608 (:51)
syntax_token_base  = syntax_arena_size、parse_size = arena_size + 12*TOK
spelled_tree_size  = arena_size + 4N(spelled) + 4*1024(buckets) + 4 + 8N(rows) + 8
                   = 2,842,956                        spellings.lyr:14-25
```

手で同じ数値が書かれていて、一緒に動かすもの:
`interpret/floats.lyr:258` `literal_rows := 262208`(= table_base)、
`interpret/literals.lyr:113` `digits_base := 606208`(= table_base + 344000)。
`leaves.lyr:9,14` の prelude は `syntax_arena_size` からの式なので追従する。prelude はトークン表の領域を使う。

`syntax_end_step` は node の end 欄を「オフセット + 名前番号×end_step」に分ける(`arena.lyr:121-132`)。S を 2^21 未満にすると名前番号は 2047 までなので、`name_number_limit` も 2047 に下げる。
`regions.lyr:514` の `offset*1024` は 4 MiB まで安全。

### 3.2 各アリーナ

**検査器**(`elaborate/arena.lyr`。[実測] 算術が定数と一致)

| 範囲 | 中身 |
|---|---|
| 128..16512 | declarations 16D |
| 16512..20608 | buckets 4×1024 |
| 20608..28800 | bindings 16B |
| 28800..32896 | snapshots SN |
| 32896..99456 | solutions と、D/B 単位の小表(直値) |
| 99456..102528 | resolutions 12×256 |
| 107200..131776 | loans 20×1024、stale 8B |
| 131788..153984 | function 8B、scheme 4D、index_locals 4B、inputs 8B ほか |
| 153984..743808 | 型レコード 16×(T+4096) |
| 743808..817536 | walk T+4096、plain T+4096 |
| 817548..831188 | answered、contents_kept D、asked 12×1024 |

`elaborate_arena_size` = 831188。
この後ろに直値で、marks 8N(`marks.lyr:27-31`)、cancel 2SN+2SN(`kept_work.lyr:153,189`)、`parted_late`(`field_moves.lyr:23`)、trace 系(`index_trace.lyr:14-37`)、`changed_row`/`saved_rows`/`row_space`(`interfaces.lyr:105-121`)が続き、`checker_size` = 1,654,516(`callees.lyr:16`)。
2回目の読みだけ使う callee walk は、rows 24+10D、room N+2D、size = 10264+4×room = 280,536(`callees.lyr:121-125`)。
合計は spelled 2.84M + 1.65M + 0.28M + 0.41M + フレーム 64K で約5.25 MB(env.memory 6)。

**直値の量が最大の作業**。`elaborate/` には 33,000〜2,000,000 の直値定数が309個あり、68ファイルに散る(うち240個が 153984 以下。番兵値も混じる)。D・B・SN を上げると 16512 より上がほぼ全部ずれる。見落としやすいのは `flow.lyr:57` の式中の `88000`、`erasure.lyr:8-30`、`scope` 系の D 単位の表(`elaborate_public` 38108、`sums_walked` 39136、`raised_loan` 41204、`decl_raised` 42228)。
定数を式から生成するスクリプトを書くのが安全。前回の小パッチの事故(アリーナの重なり、メモリ不足の無言 trap)はここで起きた。

**settling**(`settling.lyr`)
```
head_base(:11) = elaborate_arena_size = 831188
heads 4*1024, zero rows 4D, names 2N @839684, marks 8N @970724, notes 4N @1494884
settle_arena_size = 1756964
dimension: heads N, rows 2N, extra 4096*12  (index_arguments.lyr:9-13) -> 2,002,676
```

**group**(`groups.lyr:56-70`)
rows 64+40D、refs 41024+2×REF、stack 2D、frames 8D、member 2D、mark 2D、graphs @71744、size 87892、その後に `needed_size` 3180。
`components.lyr:291-293` は参照領域を再利用するので `2*REF >= 8*D + 4*512 + 4096` が要る。`e` は `elaborate_shared`(107168)まで確保(`grouping.lyr:34`)。

**next_coda**(`lyren/coda/main.lyr:17-20`)
`spelled_tree_size` + `marked_arena_size` + `w2_arena_total` + `dr_arena_total`。
`fr_*` と `out_*` の表は `elaborate_declaration_limit` に依存し、`ir_arena_size` は `syntax_node_limit*8`、`w2_base := out_arena_size`。
`output.lyr` は D 単位の表が直値(`out_name_base` 2108 → 4D、`out_exp_base` 6204 → D、`out_text_base` 7228)。
`builder.lyr`、`failures.lyr`(540,000 台の直値)、`types.lyr` の固定ベースは要確認。
`memory.lyr` のコメントでは約8/10 MiB を使用済み。

**生成器**(フォールバックを直す場合だけ。`generate/arena.lyr:94-280`、全ベース直値)
呼び出し行列が **D²**(`recursion.lyr:213`)で、D=6000 なら 36 MB。型コードは `type_sum_base` 1024、`enum` 2048、`array` 3072、`fin` 5120、`letter` 7168、`box` 8192(`declarations.lyr:133-245`)で、D を 1,024 より上げると番号域が衝突する。

**評価器**(comptime を使う場合)
アリーナ 13.30 MB(`interpret/trace.lyr:53`)+ 構文 2.05 MB ≒ 15.36 MB で、15 MiB の上限までほぼ余地がない。N や S を上げると values 640,000×16 B などを削るか、15 MiB 超対応が必須になる。

### 3.3 狭いフィールド(定数だけ上げると壊れる)

| # | 場所 | 内容 | 影響 | 改造 | 規模 |
|---|---|---|---|---|---|
| 1 | `scope.lyr:77-91,403-407` | 宣言検索キャッシュ `word/1024 - (module*2048+1)`、`known < 1025` | D>2046 で別モジュールの範囲に混ざり、**名前解決が黙って誤る**。1025〜2046 は毎回ミス(遅い) | stride を D より大きい 2 の冪に、`1025` を D+1 に。module byte は最大253、値は22 bit なので D≤16383(stride 16384) | 約4行 |
| 2 | `scope.lyr:499-521` `hidden_row` | 行アドレス 22 bit+束縛 | N が約11万を超えると spelled 内アドレスが 4,194,304 超になり破壊 | 行番号にするか2語にする | 約10行 |
| 3 | `spellings.lyr:56-70` | ノード番号と次行が各16 bit | N≥65,536 で破壊 | 3語の行にする(spelled_tree_size +4N) | 約15行 |
| 4 | `calls.lyr:213,584` | 型番号×131072(15 bit) | T>32,768 で破壊 | `elaborate_inputs` に2語目 | 約15行 |
| 5 | `lengths.lyr:13` | `index_open := 4294934528` = 2^32−32768 | 同上 | 2^32−T | 1行 |
| 6 | `masks.lyr:146-170` | 適用済み effect 名 = `first_applied 65536` + 型/16、`operation_span 131072` | T>65,536 で破壊 | 名前域の番号を振り直す。payload 名は 262,144 まで(`:78,209`) | 約30行、要注意 |
| 7 | `records.lyr:35`、`indices.lyr:208` | 型・arrow 番号が半語 | 65,534 が上限 | 語にする | 各数行+行幅 |
| 8 | `lyren/coda/ref_plan.lyr:45` `p2_type_span := 1048576` | 型アドレスを下位20 bit に置く。`elaborate_arena_size` 内前提 | T を上げると型レコードが 1 MiB を超え**黙って壊れる**。最も危険な前後段の結合 | 型番号(/16)を格納するか2語にする | 約10〜20行 |
| 9 | `lyren/coda/ref_plan.lyr:58,87` | `hint*p2_defunc_limit+n+1` を半語に(hint≤126) | 512 が上限 | リンクを語にする | 約10行 |
| 10 | `lyren/coda/frame_graph.lyr:354`、`closures.lyr` `cl_lookup_dispatch` | 関数番号・キー 16 bit | 65,535 まで。今回の目標では足りる | 不要 | — |
| 11 | `loans.lyr:28` `held_by_arm := 1000`、`scope.lyr` の束縛10 bit、`tasks.lyr:121` | B の天井 | B≤998 に保つ | B は上げない | — |
| 12 | `reading.lyr:20-26`(`note_open`=131067..)、`predicates.lyr:13`(32768) | 番兵とステップ番号・行番号が同じ語 | 番号が単位全体で振られるなら衝突 | **未確認**。`observations.lyr` を読む必要がある | ? |
| 13 | `syntax/arena.lyr:121` | end 欄に名前番号 | §3.1 | 定数のみ | — |

問題ないと確認したもの: bucket の次リンクは2 B、group の参照と settle のコンストラクタ名は半語(65,535 まで)、`declared_mark` = 2^20 なので N<1,048,576、`callee_closed` 65535、`refusals.lyr:661` の16 bit ノードは診断のみ。
**未監査**: `passing.lyr` のパス詰め込み、`loan_types`/`parts` のパス符号、`termination.lyr` の内部。`lsp_parse` の宣言数に比例する再帰(`link`/`modules` 系)が末尾呼び出しかどうか。末尾でなければ生成器と同じ無言 trap になる。

### 3.4 メモリと燃料

- 燃料は 1 MiB あたり50億命令(`bootstrap/b0/README.md`)。メモリを上げると燃料も増える。
- フレーム領域は 64,512 B 固定で、メモリを増やしても深い非末尾再帰は直らない。
- 15 MiB 超: 画像の4バイト目 24..30 が 2^n バイトを表す。ただし **process 画像だけ**(`coda/lift/image.lyr:76-82` の `has_size` は import 数>0 を要求する)。`bind` は `let host_memory := 256` を受けて trap 先と割り当て終端を書き換える(`compiler/backends/native/process_entry.lyr:223-258`、テスト `tests/compiler/memory/wide.lyr`)。C0 の `memory_end`(`c0/core/image.lyr:439-440`)は `byte*1048576` で、24..30 を理解しない。
- フィルタ(lsp_parse、検査器、next_coda など)は process でない。選べる道は二つで、どちらも**未検証**。
  - (a) 大きいフィルタを process としてビルドする(host import を持たせ、`bind` に `host_memory` を解釈させる。`.x/coda_queue.lyr` の `by_binder`)。
  - (b) C0 に広い `env.memory` を受けさせ(`lexer.lyr`、`image.lyr`)、`has_size` を緩める。60〜100行。bootstrap の固定点(`compiler.b0`)に影響する。
  - まず (a) を小さな試作で確かめるのを勧める。

### 3.5 コンパイラ自身をビルドする側の余裕

stock の `c0_wide` で boot の `units/` を読ませた結果 [実測]。

| ユニット | 命令 / 555,000 | ソース / 2,359,295 |
|---|---|---|
| next_generate | 515,117(93%) | 80% |
| lsp_check | 509,636(**92%**) | 80% |
| next_coda | 422,109(76%) | 67% |
| lsp_settle / next_run / lsp_parse | 42% / 46% / 34% | |

lsp_check に足せるのは約4.5万命令。アリーナの定数を式にすると使うたびに再計算されるので、定数は直値のまま生成する方が安全。
ほかに、Coda の lifter は1モジュール 4,096 関数名まで(`generate/limits.md`、`e4a17c605` で生成器がちょうど超えた前例あり)。フィルタに関数を足すパッチはここも確認する。

## 4. 実測

生成器は `scripts/limit_probe.py`。パッチ後の再実行は次のとおり。

```
python3 -I scripts/limit_probe.py <lyr>              # 直接経路の全 probe(二分探索)
python3 -I scripts/limit_probe.py <lyr> --path gen   # --memory 64 でフォールバック経路
python3 -I scripts/limit_probe.py <lyr> --time       # ビルド時間
python3 -I scripts/limit_probe.py <lyr> --only funs_one,bodies6
```

probe の上限 N は各定義の第3要素で決まる。パッチ後に `no limit up to` が出たら引き上げる。

### 4.1 直接経路で最初に当たる値

| probe | 成功 N | 失敗 N(バイト) | 結果 |
|---|---|---|---|
| funs_one / funs_mod10 / chain | 1023 | 1024(58 KB / 64 KB / 47 KB) | N32 declarations |
| modules | 126 | 127 | N43 |
| big_lets / long_match / clauses | 512 / 513 / 513 | +1 | N32 bindings |
| locals_wide | 255 | 256 | N32 bindings |
| operator_chain | 43 | 44 | N39 bindings and open groups(生成器へ落ちた後) |
| nested_parens / nested_match / params | 9 / 7 / 30 | +1 | N24 |
| ring | 13 | 14 | N32 depth |
| records / sums | 477 / 246 | 478 / 247 | N32 declarations |
| record_fields | 255 | 256 | N38 unsupported field |
| sum_ctors | 1021 | 1022 | N32 declarations |
| generic_uses / generic_decls / generic_calls | 476 / 477 / 893 | +1 | N32 declarations |
| texts | 1023 | 1024 | N32 declarations |
| realistic(1モジュール、25モジュール) | 587宣言 | 588(69 KB) | N32 declarations |
| references | 383 | 384(85 KB) | N32 references |
| bodies6(6 let の関数) | 736 | 737(144 KB) | next_coda 失敗(`CODA`) |
| bodies15 | 518 | 519(213 KB) | next_coda 失敗(`no verdict`) |
| generic_heavy | 28 | 29(111 KB) | N32 steps |
| dense | 約6.5万トークン | 約19万 B | N22 |
| raw_bytes | 261,982 B | 262,616 B | N21 |
| comments | 599,948 B | 600,048 B | ドライバの600,000 |

### 4.2 生成器経路(`--path gen`)で違うもの

| probe | 成功 → 失敗 | 結果 |
|---|---|---|
| chain | 1001 → 1002 | 無言の `next_generate stopped early` |
| records | 96 → 97 | N39 types expected for literals |
| realistic | 387 → 388宣言 | 同上 |
| generic_uses | 48 → 49 | 同上 |
| locals_wide | 55 → 56 | N39 frame words |
| long_match | 448 → 449 | N39 steps |
| record_fields | 40 → 41 | N38 |
| sum_ctors | 256 → 257 | N39 declarations |
| generic_calls / generic_decls | 892 / 325 → +1 | N39 declarations |
| dense | 63,999 → 64,000 | N39 output |

### 4.3 ビルド時間

12コア機。値は実時間(秒)の最小値。

| 6-let 関数の単位 | 24 KB | 49 KB | 98 KB | 144 KB |
|---|---|---|---|---|
| 直接経路 | 0.016 | 0.024 | 0.043 | 0.067 |
| 生成器経路 | 0.028 | 0.038 | 0.061 | 0.078 |

生成器経路の `--time` では 197 KB が 0.11 s、247 KB が 0.09 s。
250 KB の直接経路は stock では next_coda が失敗するので測れない。
フロントエンドはこの範囲でほぼ線形。next_coda は超線形(関数数7倍で CPU 約18倍)。
**注意**: 合成コードは定数畳み込みで出力が約1.4〜5 KB になるので、バックエンドの時間は実コードより小さく出ている。1 MB 規模の時間は予測できない。

### 4.4 サイズの比率

| 単位 | バイト | トークン(近似) | ノード |
|---|---|---|---|
| realistic | 68,485 | 20,896 | 20,895 |
| dense | 159,366 | 54,904 | 50,901 |
| funs_one | 56,714 | 19,016 | 20,015 |
| bodies6 | 136,888 | 41,840 | 39,243 |

[実測] ノード数はほぼトークン数(0.93〜1.05倍)。40万トークンなら約40万ノードで、検査器が足す分も要る。
生成 S0 は元のソースの 1.7〜5.4 倍(record/sum 1.7、generic 2.75、密な算術 3.1、小関数 4.2〜5.4)。1.2 MB では 2〜6.5 MB となり、`bind` の 2.36 MB / 425,982 トークンに収まらない [推定]。

## 5. 拡大計画

方針は、直接 Coda 経路だけを対象にし、next_coda の拒否は失敗とみなすこと。生成器は直さない。comptime は使わない(使うなら §3.2 の評価器も必要)。

### 5.1 定数の新しい値

| 段 | 定数 | 現在 → 新 |
|---|---|---|
| driver | ファイル合計(`unit.lyr:122-123`) | 600,000 → 2,000,000 |
| driver | `cli/memory.lyr` | 5 → 15(足りなければ host_memory) |
| parse | `syntax_source_limit` / `syntax_end_step` | 262,143 / 262,144 → 2,097,151 / 2,097,152 |
| parse | `name_number_limit` | 16,383 → 2,047 |
| parse | `syntax_token_limit` | 65,536 → 524,288 |
| parse | `syntax_node_limit` | 65,520 → 524,288 |
| checker | `elaborate_declaration_limit` | 1,024 → 16,383(6,000宣言+コンストラクタ+library) |
| checker | `elaborate_type_limit` | 32,768 → 196,608(+4,096 が payload 名の 262,144 未満) |
| checker | `elaborate_step_limit` | 400,000 → 64,000,000(2^30 未満。`allowance.lyr:25`) |
| checker | `elaborate_resolution_limit` | 256 → 2,048 |
| checker | `unsettled_limit` | 32,768 → 131,072 |
| checker | `elaborate_bucket_count`、`spelled_buckets` | 1,024 → 16,384(性能。探索も steps を消費する) |
| checker | allowance(`callees.lyr:21`) | 409,600 → 約3.2 MB |
| checker | bindings, snapshots, solutions, candidates, depth, nesting, loans, questions | 据え置き(1関数の大きさはソース側で守る) |
| group | `group_reference_limit` | 8,192 → 262,144 |
| coda | `fr_fn_limit` / `fr_edge_limit` | 2,048 / 16,384 → 16,384 / 262,144 |
| coda | `w2_func_limit`、`w2_const_limit`、`w2_gap_limit`、body store | 4,095 / 16,384 / 65,536 / 720,896 → 16,383 / 131,072 / 524,288 / 8 MB |
| coda | `inst_limit`、closure と `p2_*` | 512 → 4,096(#9 の改造が先) |
| coda | `out_text_limit`、`data_pool_limit`、`out_ctor_limit` | 262,144 / 262,144 / 256 → 2 MB / 2 MB / 4,096(ctor は意味を確認してから) |
| optimize | `name_room`、`rows`/`hashes`/`hash_room` | 4,096 → 16,384(ハッシュは32,768) |
| optimize / x64 | code 領域、`4,000,000` のコード+データ | 2.4 MB → 16 MB、4 MB → 16 MB |

ノード数40万の見積もりに対し、524,288 の余裕は約1.3倍。検査器が足すノードが多いコードなら 786,432 にする(1,048,576 未満)。

### 5.2 それに伴うベースの移動

S=2,097,151、N=TOK=524,288、U=131,072 の場合 [推定。式は §3.1]。

```
syntax_table_base  = 64 + 2097151 + 1             = 2,097,216
gap >= max(12U=1,572,864, 74880+4N+12=2,172,044)  -> 2,228,224
syntax_node_base   = 2,097,216 + 2,228,224        = 4,325,440
syntax_arena_size  = 4,325,440 + 20N              = 14,811,200
parse_size         = arena + 12*TOK               = 21,102,656
spelled_tree_size  = arena + 4N + 4*16384 + 4 + 12N(3語) + 8  ≈ 23.3 MB
literal_rows = 2,097,216、digits_base = 2,097,216 + 344,000
```

検査器以降の D・T 依存のベースは、§3.2 の式を生成スクリプトに入れて再計算する。概算は次のとおり [推定]。

| プロセス | 主な内訳 | 必要量 | 要求する値 |
|---|---|---|---|
| lsp_parse | parse_size 21 MB + 非ASCII名の表 | 約30〜50 MB | 2^26(64 MiB) |
| next_groups | spelled 23 MB + group 約2 MB + e | 約27 MB | 2^25〜2^26 |
| lsp_check | spelled 23 + 型 3.6 + marks 4.2 + D 表 約1 + trace 約1.5 + callee 2.4 + allowance 3.2 | 約40〜45 MB | 2^26 |
| lsp_settle | spelled 23 + settle 約13(prover 分は別) | 約40 MB 以上 | 2^26〜2^27 |
| next_coda | spelled + marked + 関数表 + 出力。燃料も兼ねる | 約60 MB 以上 | 2^27 |
| optimize / x64_linux | コード領域 16 MB×3 | 約64 MB | 2^26〜2^27 |
| lyr | 連結と診断のコピー。画像は memfd に置く(`build/native/records.lyr`) | 約10〜12 MB | 15 |

すべて 15 MiB を超える(lyr 以外)ので、§3.4 の (a) か (b) が前提になる。

### 5.3 実コードの改造(定数では済まないもの)

| 順 | 改造 | 規模(推定) |
|---|---|---|
| 1 | 15 MiB 超のメモリをフィルタで使う(§3.4) | 60〜100行+ビルド定義 |
| 2 | `elaborate/` の直値ベースを生成式に置換 | 機械的に約300行。最大の作業 |
| 3 | §3.3 の #1〜#6 | 約75行 |
| 4 | §3.3 の #7(半語の型番号)。T>65,534 なので必須 | 20〜40行 |
| 5 | §3.3 の #8、#9 と next_coda の固定ベース | 30〜100行 |
| 6 | optimize の `places.lyr` と x64 の固定配置の再配置 | 不明(50〜200行)。**ここは読みが浅い** |
| 7 | §3.3 の #12 と未監査箇所の確認 | 調査が先 |

### 5.4 確度と進め方

確認できたこと: §4 の全実測値、next_coda の失敗が燃料で、メモリ15でビルドし直すと 737×6 / 800×6 / 519×15 が通ること(サブ監査で確認。ヒープ増の効果とは分離していない)、検査器・settle のレイアウト算術、C0 のメモリ15上限。

確認できていないこと:
stock の宣言上限より先の挙動は一切観測していない。2,000関数超の Coda 経路、N≥65,536、T≥32,768、15 MiB 超のフィルタは、すべて読みと計算に基づく。
§3.3 の表は網羅的とは言えない。

段階的に上げることを勧める。
1. メモリ方式の試作(1フィルタを 64 MiB にする)。
2. 定数の生成器化。値は現状のままで、生成したツールが stock と一致することを確認する。
3. N を 65,520 以下に保って D だけ 2,000 → 6,000 にし、#1 の回帰テスト(同じ名前を持つ別モジュール、宣言2,100超)を足す。
4. T、N、S の順に上げる。各段で `limit_probe.py` を回し、出力したプログラムを実行して値も確かめる。無言の誤りがあるので、ビルド成功だけでは足りない。
5. next_coda 側を上げる。

pluplu 側では、1関数を束縛512・深さ32・frame の範囲に収め、comptime と直接経路が拒否する機能(float16/128、fma、再帰する box/vec の一部、増え続ける多相再帰、1024ノード以上の型など。`lyren/coda/README.md:132` 以降)を避ける。
