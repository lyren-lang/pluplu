# 再帰の深さ: pluplu が要る量と Lyren が出せる量

2026-12-30 測定。pluplu `bc3f25c`、Lyren `ad36c02b79`。

## Lyren 側の上限

ファイルを読むプログラムは generator 経路でビルドされる ([lyren-language.md](lyren-language.md) §0)。
この経路の呼び出しフレームは、プログラムのメモリ量に関係なく **全部で 64,512 バイト**。

- 出どころは bootstrap の呼び出し規約。フレームポインタが 2 バイトで、メモリの先頭 65,536 バイトにフレームを置く
  (`lyren/bootstrap/c0/core/calling-convention.md` の Frames、`lyren/bootstrap/c0/core/image.lyr` の `frame_bytes := 64512`)。
- 同じ値が `coda/lift/runtime.lyr`、`lyren/compiler/backends/native/abi/x64.lyr`、
  `lyren/compiler/backends/native/slot_cases.lyr` にもある。B0 のオペランドスタックと戻り番地スタックは各 4,096 個で、
  「フレームより先に尽きない」ことがこの 64,512 から導かれている。定数 1 個の変更では済まない。
- 1 フレームは 16〜248 バイト。小さい関数で約 4,000 段、局所値の多い関数で約 260 段。
- 尽きると `Not completed: the call stack is full` で exit 3。末尾呼び出しはフレームを取らない。
- `--stack KIB` は上限を広げるものではなく、「この量で足りると示せなければビルドしない」契約。

直接 Coda 経路 (`through Coda`) は本物のスタックを使い 100 万段まで動くが、ファイルや stdin を読むプログラムは
この経路に乗らない。

## pluplu が実際に使う量

`CHECK_STACK` の地点で C スタックの使用量を記録する計測版 (ソースを `/tmp` に複製して `base.h` のマクロに数行足した
もの。リポジトリには入れていない) を Arena 492 件に通した。`-j 1`。

| 最大使用量 | 既定 (fast + ref) | `PLU_FAST=0` (ref のみ) |
|---|---:|---:|
| 16 KiB 以下 | 455 | 454 |
| 32 KiB 以下 | 460 | 461 |
| 64 KiB 以下 | 466 | 465 |
| 256 KiB 以下 | 478 | 475 |
| 1 MiB 以下 | 486 | 485 |
| 8 MiB 以下 | 491 | 489 |
| 64 MiB 以下 | 492 | 491 |

中央値は約 3.7 KB。最大は ref のみで 285 MB (`good/perf/discarded-argument-chain`)、既定で 10.5 MB
(`good/perf/args-before-unfold-tree`)。pluplu の既定のスタックは 1 スレッド 1,024 MB (`main.cpp:105`)。

C++ のフレームと B0 のフレームは大きさが違うので、バイト数は目安。計測は `CHECK_STACK` のある関数でしか取っていない。

## 帰結

- 上限をそのままにすると、Arena の約 26〜38 件 (5〜8%) は pluplu が受理・拒否する所で「スタック不足で保留」になる。
  ほとんどは `perf/` の、深い再帰をわざと作る入力。
- pluplu と同じ判定にするには、フレーム領域を広げるパッチ (フレームポインタの幅の変更) か、直接 Coda 経路で
  ファイルを読めるようにするパッチが要る。どちらも定数の変更ではなくコードの変更。
- 再帰を明示スタックに書き直す案は取らない。相互再帰する 46 関数 (`ref_tc.cpp`) の構造が pluplu と変わり、
  1:1 でなくなる。
- 移植版は深さを自分で数え、尽きる前に pluplu の `decline("recursion too deep")` と同じ経路で保留する。
  exit 3 で落ちると Arena では異常終了の扱いになる。
