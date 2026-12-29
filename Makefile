LYREN ?= ../lyren
LYR ?= $(shell cat $(LYREN)/.work/boot-path)
build/check: $(wildcard *.lyr) .config.lyr
	mkdir -p build
	$(LYR) build --dialect full kernel.lyr main.lyr --out build/check
