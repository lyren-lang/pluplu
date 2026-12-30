# Lyren の制限と分割の解消手順

> 旧手順の記録。廃止したツールへの言及を含む。現在の開発方針とビルド手順はリポジトリ直下の README.md を参照。

この移植では、実用規模の C++ プログラムを関数やファイルの対応を保ったまま Lyren で書けるかを検証する。新しい制限に当たったら、標準の Lyren で再現し、バージョン、コマンド、診断、必要な規模を Lyren 側に報告する。同じ Issue があればそこに再現情報を追記する。報告後に分割が必要になった場合は、元のファイルと関数、分割先、戻す条件をここに記録する。コンパイラや実行ファイルを書き換える方法は採用しない。

## 全体ビルドを止めている制限

2026-12-30、Linux x86-64、pluplu `bc3f25c`、Lyren `0815a0f4de`。標準の `./x boot` で作ったコンパイラを使用。

```sh
make -B all
# cd src && "$LYR" build --dialect full entry.lyr --out ../build/pluplu
# error[N21] The parser reads at most 262,143 bytes.
```

[Lyren #7673](https://github.com/ubugeeei-prod/lyren/issues/7673) に [CLI での再現結果と独立した最小例](https://github.com/ubugeeei-prod/lyren/issues/7673#issuecomment-8206192824) を追記した。ドライバーの上限は 600,000 から 3,000,000 バイトに上がった。約 2.36 MB の実際の CLI が次にパーサーの N21 で停止することも[追記済み](https://github.com/ubugeeei-prod/lyren/issues/7673#issuecomment-8211247031)。依存先も合算されるため、制限解除の判定には実際のエントリーポイントを使う。

## ループの復元

[Lyren #7902](https://github.com/ubugeeei-prod/lyren/issues/7902) に、import した loop を Coda で直接ビルドできない最小例を報告した。#7550 の修正後も生成器に切り替わる。最小例が Coda で動いたら、base.h の Map64::slot/get と base.cpp の Map64::grow に map64_probe、map64_rehash の処理を戻す。Pool::take に machine.lyr の pool_size_for を戻す。base.cpp の lone_read と clock_rate に lone_read_loop と clock_rate_loop を戻し、large_pages_ready の buddy_skip、buddy_digits、buddy_orders、buddy_pages も見直す。options.lyr の skip_spaces、unsigned_digits、scan_fields は libc の数値変換に対応する。既存の末尾再帰ヘルパーも元のループと照合し、復元後は make -B test で比較する。

## 大きな関数をビルドできない場合

[Lyren #7910](https://github.com/ubugeeei-prod/lyren/issues/7910) に、level_test.lyr の everything に置換ケースを含めると x64_linux が unsupported size を返し、続く next_generate が 500 億ステップで止まることを報告した。[6,366 バイトの再現例](https://github.com/ubugeeei-prod/lyren/issues/7910#issuecomment-8211517749) では 109 から 110 に増やすと同じバックエンド診断が出る。内部で同じ判定に当たるかは未確認。

報告後にテスト内の置換処理を C++ テストと同じ substitute 関数に切り出した。修正後は src/test/level_test.lyr の everything の末尾に substitute の本体を戻して make test-level を実行し、単一関数でも 3,239 行が一致することを確認する。本番の Levels はこのために変更していない。

## 戻す対象

| 元の C++ | 現在の Lyren | 統合を試した結果 | 戻す先 |
| --- | --- | --- | --- |
| reader.cpp | reader_1、reader_2、reader_3 | 依存先を絞った個別検査でも N21（262,143 バイト） | reader.lyr |
| ref_tc.cpp | ref_tc_1、ref_tc_2 | 同じく N21。上限は依存先込み | ref_tc.lyr |

どちらも #7673 の対象。元の 8 分割と 4 分割をそれぞれ 3 分割と 2 分割に減らした。bignum、check、fast_eval、fast_tc、fast_whnf、level、prelude、ref_ind は元のファイル単位に統合済み。

1. Lyren 更新時に、各行のファイルを C++ の順にまとめて検査する。reader の両方の部分にある worker_members_next と worker_elements_next は、公開範囲と実装を照合してから統合する。
2. 統合できた行を scripts/skeleton.py の PART_LINES から外す。対応表 notes/pluplu/protos.txt と呼び出し元の import を更新し、古い分割ファイルを取り除く。2 行とも戻ったら分割処理を削除する。
3. 関数内の分割も見直す。[N24 の報告 #7637](https://github.com/ubugeeei-prod/lyren/issues/7637) と [N32 の修正 #7636](https://github.com/ubugeeei-prod/lyren/issues/7636) を参照。深さ対策だけで切り出した処理は元の関数に戻して再検査する。C++ のラムダやマクロに対応する補助関数とは区別する。
4. `make test-level` は一時的に scripts/check.py の `--real` で依存先を限定している。通常の `lyr build --dialect full test/level_test.lyr` が通ったら test-stock に移し、LEVEL_REAL を削除する。個別チェックのスタブを本番に含めない。
5. `make -B all` が標準のまま成功したら `make arena` で C++ 版との終了値を照合する。未比較、タイムアウト、異常終了を成功として扱わない。全体の検証が終わるまでは移植完了としない。

## 検証の範囲

`make test-stock` は machine、options、proc、base、bignum、sha256 を通常の import でビルドする。`make test-isolated` は level の比較とモジュールごとの型検査を行う。level の比較対象は tests/ref/level_ref.cpp の `--pairs` に含まれる正規化、全 2,500 組の比較、置換、世代番号の一周、未定義パラメーターと内部テーブルの照合。試験的に別々の実行ファイルを結合した結果は破棄した。その実行時に観測した異常は標準コンパイラの不具合として扱わず、通常ビルドが通った時点で再検証する。
