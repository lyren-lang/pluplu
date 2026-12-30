# Lyren ネイティブ化ロードマップ（仮想メモリ層 `machine.lyr` 撤去計画）

## 目的

現在の `pluplu-lyr` は C++ の生ポインタ・型パニングをそのまま再現するため、すべてのデータ構造を [src/machine.lyr](../src/machine.lyr) のソフトウェア仮想メモリ（64KiB ページテーブル `m.pt` + `m.w : vec u64` + `ld*`/`st*` + `stack_alloc`）上に配置している。

この仮想メモリ層により、全 497 件の Arena スイートは **496/497 一致・12.45s（C++ `-O3` 比 3.15x）** まで改善した一方、残る 3x〜10x の差の大半が `ld*`/`st*` のページ変換・関数呼び出し・仮想スタック確保に起因している。

本計画では **全ステップで `make test-stock` 全通過・Arena 496/497 一致を維持** したまま、サブシステム単位で Lyren ネイティブのデータ構造（`vec`, `array`, レコード）へ段階的に移行し、最終的に `machine.lyr` の仮想メモリ層を完全撤去する。

並行して、ネイティブ化した実戦コードで顕在化した Coda コンパイラ／ランタイム側の性能課題（分岐あり小関数のインライン化、境界チェック除去、`fail` ABI、コールスタック上限等）は、最小ベンチマーク PR として `ubugeeei-prod/lyren` へ追加し、親 Issue [#3829](https://github.com/ubugeeei-prod/lyren/issues/3829) でトラックする。

---

## 段階的移行フェーズ

### Phase 1: 独立リーフ層（byte-for-byte リファレンステスト付き）
- **1.1 `sha256`**（[src/sha256.lyr](../src/sha256.lyr), [src/sha256_h.lyr](../src/sha256_h.lyr)）— **完了**
  - `gv_k256` と仮想スタック `w[64]` をネイティブ `array u32 64` へ移行、`rotr_u32` を純粋関数化。
  - 純粋ネイティブ圧縮関数 `sha256_compress_native` を提供しつつ、残りの `ram` 呼び出し元（[src/prelude.lyr](../src/prelude.lyr)）向けの境界ラッパーを維持。
  - `src/test/sha256_test.lyr` が C++ リファレンスと byte-for-byte 一致。
- **1.2 `Store.nodes`（`Row` テーブル）**（[src/store_h.lyr](../src/store_h.lyr), [src/machine.lyr](../src/machine.lyr), [src/reader_1.lyr](../src/reader_1.lyr)〜[src/reader_3.lyr](../src/reader_3.lyr), fast/ref/prelude/order/implicit/check/main 全 14 ファイル）— **完了**
  - `ram.nodes : vec u32`（`row * 2 + 0..5 = w, a, b, c, hi, rep`）へ完全移行。
  - 仮想メモリ上の `Store.nodes` ページ予約（`reserve_pages` / `want_large_pages` / `reader_pieces_add`）・`cached_nodes_p`・二重書き込みをすべて撤去。
  - 検証結果: `machine_test` / `base_test` / `bignum_test` / `sha256_test` 全通過、Arena + `found/` 全 497 件 **496/497 一致**（残り 1 件は既存の `args-before-unfold-tree.ndjson` の Coda コールスタック上限）。
  - 6 ケース合計（単スレッド）: `2894ms -> 2759ms`（`-4.7%`）。`init-prelude` は `128ms -> 115ms`、`ite-taken-branch` は `155ms -> 145ms`。
  - `-v` プロファイルから、`grind-field-kernel-cancel`（`read 6ms` / `check 915ms`）や `gf3-matrix-product`（`read 11ms` / `check 951ms`）では **95% 以上が `FK`（`Val` テーブル `fk_mem`・フレームスタック `fk_fsp`・ハッシュ表）** にあることが明確化。
- **1.3 `bignum`**（[src/bignum.lyr](../src/bignum.lyr), [src/bignum_h.lyr](../src/bignum_h.lyr)）
  - ネイティブ `bn_pool`（`limbs : vec u64` + `meta : vec bn_meta`）へ移行し、`bignum_test` で C++ と byte-for-byte 一致を検証。

### Phase 2: NDJSON リーダーと `Store` メタデータ
- **2a: `m.t : vec u8` 直接読み込み＋ファストパスゼロコピー化**（[src/machine.lyr](../src/machine.lyr), [src/reader_1.lyr](../src/reader_1.lyr), [src/reader_2.lyr](../src/reader_2.lyr), [src/reader_3.lyr](../src/reader_3.lyr)）— **完了**
  - `file_load` の仮想メモリコピー（`xmalloc` + `file_pages` + `m.file`）を撤去し、ネイティブ `m.t : vec u8` に 64 バイトゼロ終端パディングを追加して直接保持。
  - `file_ld8` / `file_ld64u` / `file_memchr` / `file_eq_bytes` / `file_copy_into` を `machine.lyr` に追加。
  - `reader_plan_memory`、`export_header`、`reader_parse_body`、`eq_lit_k` / `fast_num` / `fast_binfo`、`worker_fast_line*` / `worker_fast_decl*` をすべて `m.t` の 0 ベースファイルオフセット直読みへ移行（`worker_parse_general` はフォールバック行のみ 1 行単位で `w.buf` へコピーし、既存の一般 JSON パーサーを無変更で維持）。
  - `init-prelude.ndjson` の `read` 時間が **`44ms -> 22ms`（2.0x 高速化）**、全体 **`128ms -> 84.6ms`（-34%）**、`ite-taken-branch.ndjson` が **`155ms -> 115.8ms`（-25%）**。
- **2b: `Store` メタデータネイティブ化**（[src/reader_1.lyr](../src/reader_1.lyr)〜[src/reader_3.lyr](../src/reader_3.lyr), [src/order.lyr](../src/order.lyr), [src/implicit.lyr](../src/implicit.lyr), [src/prelude.lyr](../src/prelude.lyr)）
  - `Store` の `names` / `levels` / `decls` / `tasks` / `decl_of_name` をネイティブ `vec`＋レコードへ移行。

### Phase 3: fast kernel（最重要ホットパス）
- **3a: `FK::mem`（`Val` テーブル）ネイティブ `vec u32` 化**（[src/fk_val.lyr](../src/fk_val.lyr), [src/machine.lyr](../src/machine.lyr), [src/fast_h.lyr](../src/fast_h.lyr), [src/closed.lyr](../src/closed.lyr), [src/fast_eval.lyr](../src/fast_eval.lyr), [src/fast_whnf.lyr](../src/fast_whnf.lyr), [src/fast_tc.lyr](../src/fast_tc.lyr), [src/check.lyr](../src/check.lyr)）— **完了**
  - closed tier を `m.fk_c : vec u32`（`v << 1`）、open tier を `m.fk_o : vec u32`（`(v ^ OPEN) << 1`）へ 100% 移行し、仮想メモリ上の `FK::mem` ページ予約・`populate_pages`・`renew_pages`・`cached_fk_mem`・`fk_at` / `fk_rest` を完全撤去。
  - `check.lyr:start_others` のネスト実行（`-j 2`）でも `val_save_tiers` / `val_restore_tiers` で安全に退避・復元。
  - Phase 2a + 3a 合計検証結果: 4 単体テスト（`machine_test` / `base_test` / `bignum_test` / `sha256_test`）・COLD モード・`-j 2` モード全通過、Arena + `found/` 全 497 件 **496/497 一致（2.517s wall / 8t）**、6 ケース合計（単スレッド） **`2894ms -> 2759ms (Phase 1.2) -> 2634ms`（累計 -9.0%）**。
- **3b: `FK` 残り構造体（`NearLine` / `Tier.tab` / `Shut` / `Loose` / フレームスタック）ネイティブ化**
  - `NearLine` / `Tier.tab` / `Shut` / `Loose` / フレームスタックをネイティブ `vec` へ移行し、`fk_intern1` / `fk_mk_app*` / `fk_cached_value` 等の `stack_alloc` をローカル値・ネイティブ `array` へ置換。
  - `magma-list-deep-n36`・`grind-field-kernel-cancel`・`ite-taken-branch` で純粋な Lyren/Coda 性能を計測し、Coda 課題を抽出（`ubugeeei-prod/lyren` [#8112](https://github.com/ubugeeei-prod/lyren/pull/8112) で `vec u32` アクセサ DAG ウォークの最小ベンチマークを `#3829` に追加済み）。

### Phase 4: `Levels`・reference kernel と `machine.lyr` 廃止
- [src/level.lyr](../src/level.lyr), [src/ref_h.lyr](../src/ref_h.lyr), [src/ref_term.lyr](../src/ref_term.lyr), [src/ref_tc_1.lyr](../src/ref_tc_1.lyr), [src/ref_tc_2.lyr](../src/ref_tc_2.lyr), [src/ref_ind.lyr](../src/ref_ind.lyr), [src/ref_decl.lyr](../src/ref_decl.lyr), [src/check.lyr](../src/check.lyr), [src/main.lyr](../src/main.lyr)
- `RStore` / `IdTable` / `GenMap` / `Map64` / `Arena` / `RK` / `Ind` をネイティブ `vec`＋レコードへ移行。
- `ram`・`m.pt`・`m.w`・`ld*`/`st*`・`xmalloc`/`xfree`・仮想 `stack_alloc` を完全撤去。

---

## Coda コンパイラ／ランタイム側の観測課題（#3829 連携メモ）

移行・計測の過程で観測された課題（ネイティブ化後に再計測して最小ベンチマーク PR 化）：

1. **分岐あり小関数のインライン化**：現状 Coda は 1 基本ブロック・0 呼び出し・32 命令以下のみインライン展開。境界ガード付きアクセサ（`row_get_w` 等：`when i < vec.len m.nodes -> m.nodes[i]`）が分岐を含むためインライン展開されず、ネイティブ `vec u32` 移行後も関数呼び出し＋境界チェックのコストが残る。
2. **ループ内境界チェック除去**：`when i < vec.len xs` のガードをループ不変条件から除去できるとタイトな走査・bignum ループがさらに速くなる。
3. **`fail` ABI の軽量化**：エラー稀発パスを持つ関数のタグ付き戻り値＋毎回分岐のコスト削減。
4. **ネイティブコールスタック上限**：`args-before-unfold-tree.ndjson` で `Not completed: the call stack is full`（exit 3）となる深い再帰への対応。
5. **コンパイル時予算（`unsettled_limit` / 262KB ユニット上限）**：大規模モジュールで `when` ガードの連言数やユニットサイズが増えると `N30` / `N21` に達する問題。
6. **`std.vec` の `reserve` 不在・`vec.fill` の Coda 未対応**：`vec.reserve` がなく `vec.fill` も Coda 直接コンパイラで `unsupported clauses` になるため、64 要素ゼロ配列タイルを `vec.append` するワークアラウンドが必要。
