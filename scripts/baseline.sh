#!/bin/sh
set -eu
mkdir -p .vendor/arena results
if ! test -d .vendor/pluplu; then
  git clone https://github.com/firstpair/pluplu .vendor/pluplu
fi
git -C .vendor/pluplu checkout bc3f25c52e401fc842412358f9f65b1663834224
make -C .vendor/pluplu clean
make -C .vendor/pluplu FTLC=g++
curl -fsSL https://arena.lean-lang.org/lean-arena-tests.tar.gz -o .vendor/tests.tar.gz
tar xzf .vendor/tests.tar.gz -C .vendor/arena
for j in 1 2 4 8; do
  for i in 1 2 3; do
    /usr/bin/time -v .vendor/pluplu/pluplu -j "$j" .vendor/arena/good/init-prelude.ndjson 2>"results/base-$j-$i"
  done
done
