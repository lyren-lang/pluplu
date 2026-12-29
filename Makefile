LYREN ?= ../lyren
LYR ?= $(shell cat $(LYREN)/.work/boot-path)
build/check: $(wildcard *.lyr) .config.lyr
	mkdir -p build
	$(LYR) build --dialect full levels.lyr json.lyr  kernel.lyr closure.lyr main.lyr --out build/check
