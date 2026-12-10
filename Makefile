# Distribution packagers can stage the same files with PREFIX=/usr and DESTDIR.
PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
LIBEXECDIR ?= $(PREFIX)/libexec/octowall
DATADIR ?= $(PREFIX)/share
MANDIR ?= $(DATADIR)/man
DOCDIR ?= $(DATADIR)/doc/octowall
BASH_COMPLETION_DIR ?= $(DATADIR)/bash-completion/completions
SYSTEMD_USER_DIR ?= $(PREFIX)/lib/systemd/user

VERSION := $(file <VERSION)

.PHONY: install uninstall test
install:
	install -Dm644 src/octowall.py "$(DESTDIR)$(LIBEXECDIR)/octowall.py"
	install -d "$(DESTDIR)$(BINDIR)"
	sed -e 's|@LIBEXECDIR@|$(LIBEXECDIR)|g' -e 's|@VERSION@|$(VERSION)|g' bin/octowall.in > "$(DESTDIR)$(BINDIR)/octowall"
	chmod 755 "$(DESTDIR)$(BINDIR)/octowall"
	install -Dm644 completions/octowall "$(DESTDIR)$(BASH_COMPLETION_DIR)/octowall"
	install -d "$(DESTDIR)$(MANDIR)/man1" "$(DESTDIR)$(SYSTEMD_USER_DIR)"
	sed 's|@VERSION@|$(VERSION)|g' docs/octowall.1 | gzip -n -9 -c > "$(DESTDIR)$(MANDIR)/man1/octowall.1.gz"
	chmod 644 "$(DESTDIR)$(MANDIR)/man1/octowall.1.gz"
	sed 's|@BINDIR@|$(BINDIR)|g' packaging/octowall.service.in > "$(DESTDIR)$(SYSTEMD_USER_DIR)/octowall.service"
	chmod 644 "$(DESTDIR)$(SYSTEMD_USER_DIR)/octowall.service"
	install -Dm644 LICENSE "$(DESTDIR)$(DOCDIR)/copyright"
	install -Dm644 README.md "$(DESTDIR)$(DOCDIR)/README.md"

uninstall:
	rm -f -- "$(DESTDIR)$(BINDIR)/octowall" "$(DESTDIR)$(LIBEXECDIR)/octowall.py" "$(DESTDIR)$(BASH_COMPLETION_DIR)/octowall" \
		"$(DESTDIR)$(MANDIR)/man1/octowall.1.gz" "$(DESTDIR)$(SYSTEMD_USER_DIR)/octowall.service" \
		"$(DESTDIR)$(DOCDIR)/copyright" "$(DESTDIR)$(DOCDIR)/README.md"

test:
	python3 -m unittest discover -s tests -v
