#!/bin/sh
set -eu
compare_options() {
  env -i "$@" ./build/options_ref > build/options_ref.out
  env -i "$@" ./build/options_test > build/options_test.out
  diff -u build/options_ref.out build/options_test.out
}
compare_options
compare_options PLU_FAST=0abc PLU_BOTH= PLU_TRACE=0 PLU_READER=general PLU_POOL=0 PLU_SEARCH= PLU_PARTS=1x PLU_COLD=2 \
  PLU_PB=18446744073709551615,18446744073709551616,-1 PLU_STEPS=18446744073709551616 PLU_VALUES=1,2,3 PLU_EVC=1,2,3,4,5,6 PLU_FEED=3,7
compare_options PLU_FAST= PLU_BOTH=0 PLU_READER=generalx PLU_PARTS=0 PLU_COLD=0 PLU_CHUNK=16384 PLU_PIECE=1024 \
  PLU_LARGE='  +7x' PLU_VALUE_CAP=-2 PLU_STEPS=0 PLU_PB='2, -3,4' PLU_EVC='9,8,7,' PLU_VALUES='-2,4294967297' PLU_FEED=,3
compare_options PLU_COLD=3 PLU_STEPS=-18446744073709551615 PLU_CHUNK=bad PLU_VALUES='1 ,2' PLU_EVC= PLU_FEED=2,3,4
