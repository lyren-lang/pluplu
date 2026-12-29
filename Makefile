LYREN ?= ../lyren
LYR ?= $(shell cat $(LYREN)/.work/boot-path)
build/check: levels.lyr json.lyr tables.lyr kernel.lyr closure.lyr inductive.lyr main.lyr .config.lyr
	mkdir -p build
	$(LYR) build --dialect full levels.lyr json.lyr tables.lyr kernel.lyr closure.lyr inductive.lyr main.lyr --out build/check

.PHONY: test arena baseline bench
test: build/check
	python3 tests/mutations.py

arena: build/check
	python3 scripts/arena.py --strict

baseline:
	sh scripts/baseline.sh

bench: build/check
	python3 scripts/bench.py 1000 local

build/profile: levels.lyr json.lyr profile.lyr .config.lyr
	mkdir -p build
	$(LYR) build --dialect full levels.lyr json.lyr profile.lyr --out build/profile
