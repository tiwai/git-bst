# SPDX-License-Identifier: GPL-2.0-only
prefix ?= $(HOME)/.local
libdir ?= $(prefix)/lib/git-bst
bindir ?= $(prefix)/bin
mandir ?= $(prefix)/share/man

all:

install:
	install -d $(DESTDIR)$(libdir)/bst $(DESTDIR)$(bindir)
	install -m 755 git-bst $(DESTDIR)$(libdir)/git-bst
	install -m 644 bst/*.py $(DESTDIR)$(libdir)/bst/
	install -d $(DESTDIR)$(mandir)/man1
	install -m 644 git-bst.1 $(DESTDIR)$(mandir)/man1/git-bst.1
	ln -sf $(libdir)/git-bst $(DESTDIR)$(bindir)/git-bst

uninstall:
	rm -rf $(DESTDIR)$(libdir)
	rm -f $(DESTDIR)$(bindir)/git-bst $(DESTDIR)$(mandir)/man1/git-bst.1

test:
	python3 -m unittest discover -s t

.PHONY: all install uninstall test
