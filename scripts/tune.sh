#!/bin/bash
set -euo pipefail
root=${LYREN:-../lyren}
stock=$(readlink -f "$(cat "$root/.work/boot-path")")
mkdir -p .vendor build
tuned=$(mktemp -d .vendor/lyren.XXXXXX)
cp -a "$(dirname "$stock")/." "$tuned/"
patch -p1 "$tuned/std/text.lyr" < patches/lyren-ascii-search.patch
make -B LYR="$stock" build/check build/profile
cp build/check build/stock
cp build/profile build/profile-stock
for file in "$root"/tests/next/text/*.lyr; do
    args=(exec --dialect full --native)
    if [[ $file == */text_laws.lyr ]]; then
        args+=("$root/tests/next/laws.lyr")
    fi
    expected=0
    if [[ $file == */kept.lyr ]]; then expected=1; fi
    a=0
    b=0
    "$stock" "${args[@]}" "$file" >build/stock.out 2>&1 || a=$?
    "$tuned/lyr" "${args[@]}" "$file" >build/tuned.out 2>&1 || b=$?
    [[ $a == "$expected" && $b == "$expected" ]] || { cat build/stock.out build/tuned.out; exit 1; }
    cmp build/stock.out build/tuned.out
    echo "matched $file"
done
make -B LYR="$tuned/lyr" build/check build/profile
make test
