LYR ?= $(shell cat .vendor/lyr-path)
SOURCES := $(wildcard src/*.lyr) src/.config.lyr

# Keep the real entry point and all transitive imports in the acceptance build.
.PHONY: all test test-stock test-isolated arena baseline
all: build/pluplu

build/pluplu: $(SOURCES) .vendor/lyr-path
	mkdir -p build
	cd src && "$(LYR)" build --dialect full entry.lyr --out ../build/pluplu

arena: build/pluplu
	python3 -I scripts/verdicts.py

baseline:
	sh scripts/baseline.sh

test: test-stock test-isolated

test-stock: test-proc test-options build/machine_test test-base test-bignum test-sha256
	./build/machine_test

.PHONY: test-proc
test-proc: build/proc_test
	printf 'MemTotal: 999 kB\nMemFree:  12345 kB\nNode 0, zone Normal 1 2 3 4 5 6 7 8 9 3 4\nNode 1, zone DMA 0 0 0 0 0 0 0 0 0 2 4\n' > build/proc-test.txt
	./build/proc_test

.PHONY: test-options
test-options: build/options_test tests/ref/options_ref.cpp
	$(CXX) -std=c++2b -O1 tests/ref/options_ref.cpp -o build/options_ref
	sh tests/ref/options.sh

build/%_test: src/test/%_test.lyr $(SOURCES) .vendor/lyr-path
	mkdir -p build
	cd src && "$(LYR)" build --dialect full test/$*_test.lyr --out ../$@

.PHONY: test-base test-bignum test-sha256
test-base test-bignum test-sha256: test-%: build/%_test tests/ref/%_ref.cpp
	$(CXX) -std=c++2b -O1 -I $(PLUPLU_SRC) tests/ref/$*_ref.cpp \
		$(PLUPLU_SRC)/base.cpp $(if $(filter-out base,$*),$(PLUPLU_SRC)/$*.cpp) \
		-o build/$*_ref -lpthread
	./build/$*_ref > build/$*_ref.out
	./build/$*_test > build/$*_test.out
	cmp build/$*_ref.out build/$*_test.out

# Temporary unit checks with partial dependencies. See notes/compiler-limits.md.
test-isolated: test-level
	python3 -I scripts/check.py --all --frozen

# level_ref includes level.cpp and reader.cpp to reach their internal helpers.
PLUPLU_SRC := .vendor/pluplu/src
LEVEL_REAL := store_h,base,base_h,level,level_h,lay_level,lay_level_h,lay_base_h,lay_store_h,globals,const_store_h,const_base_h,const_level

.PHONY: test-level
test-level:
	mkdir -p build
	$(CXX) -std=c++2b -O1 -ffunction-sections -fdata-sections -Wl,--gc-sections \
		-I $(PLUPLU_SRC) tests/ref/level_ref.cpp $(PLUPLU_SRC)/base.cpp \
		$(PLUPLU_SRC)/bignum.cpp -o build/level_ref -lpthread
	python3 -I scripts/check.py --build build/level_test --real $(LEVEL_REAL) test/level_test
	./build/level_ref --pairs > build/level_pairs.ref
	./build/level_test > build/level_pairs.out
	cmp build/level_pairs.ref build/level_pairs.out
