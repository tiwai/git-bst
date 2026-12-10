# SPDX-License-Identifier: GPL-2.0-only
prefix ?= $(HOME)/.local
libdir ?= $(prefix)/lib/git-bst
bindir ?= $(prefix)/bin
mandir ?= $(prefix)/share/man
localedir ?= $(prefix)/share/locale
LANGS = $(basename $(notdir $(wildcard po/*.po)))

all:

install:
	install -d $(DESTDIR)$(libdir)/bst $(DESTDIR)$(bindir)
	install -m 755 git-bst $(DESTDIR)$(libdir)/git-bst
	install -m 644 bst/*.py $(DESTDIR)$(libdir)/bst/
	install -d $(DESTDIR)$(mandir)/man1
	install -m 644 git-bst.1 $(DESTDIR)$(mandir)/man1/git-bst.1
	ln -sf $(libdir)/git-bst $(DESTDIR)$(bindir)/git-bst
	@if command -v msgfmt >/dev/null; then \
	  for l in $(LANGS); do \
	    d=$(DESTDIR)$(localedir)/$$l/LC_MESSAGES; \
	    install -d $$d && msgfmt -o $$d/git-bst.mo po/$$l.po || exit 1; \
	  done; \
	else echo "msgfmt not found: translations not installed" >&2; fi

uninstall:
	rm -rf $(DESTDIR)$(libdir)
	rm -f $(DESTDIR)$(bindir)/git-bst $(DESTDIR)$(mandir)/man1/git-bst.1
	for l in $(LANGS); do \
	  rm -f $(DESTDIR)$(localedir)/$$l/LC_MESSAGES/git-bst.mo; done

pot:
	xgettext --language=Python --from-code=UTF-8 --keyword=_ \
	  --keyword=ngettext:1,2 --add-comments=TRANSLATORS \
	  --package-name=git-bst -o po/git-bst.pot bst/*.py

update-po: pot
	for l in $(LANGS); do msgmerge -U --backup=none po/$$l.po po/git-bst.pot; done

test:
	python3 -m unittest discover -s t

.PHONY: all install uninstall pot update-po test
