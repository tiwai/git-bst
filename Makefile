# SPDX-License-Identifier: GPL-2.0-only
prefix ?= $(HOME)/.local
libdir ?= $(prefix)/lib/git-bst
bindir ?= $(prefix)/bin

all:

install:
	install -d $(DESTDIR)$(libdir)/bst $(DESTDIR)$(bindir)
	install -m 755 git-bst $(DESTDIR)$(libdir)/git-bst
	install -m 644 bst/*.py $(DESTDIR)$(libdir)/bst/
	ln -sf $(libdir)/git-bst $(DESTDIR)$(bindir)/git-bst

uninstall:
	rm -rf $(DESTDIR)$(libdir)
	rm -f $(DESTDIR)$(bindir)/git-bst

test:
	python3 -m unittest discover -s t

.PHONY: all install uninstall test
