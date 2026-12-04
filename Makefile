# BrainPress — a blog written in brainfuck
PORT ?= 8080

all: bfi blog.bf

bfi: bfi.c
	$(CC) -O2 -Wall -o $@ $<

blog.bf: brainpress.py bfmacro.py
	python3 brainpress.py

run: all
	python3 server.py $(PORT)

test: all
	python3 test_e2e.py

clean:
	rm -f bfi blog.bf

.PHONY: all run test clean
