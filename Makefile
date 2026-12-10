# Distribution packagers can stage the same files with PREFIX=/usr and DESTDIR.
PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
DATADIR ?= $(PREFIX)/share
MANDIR ?= $(DATADIR)/man
DOCDIR ?= $(DATADIR)/doc/octowall
BASH_COMPLETION_DIR ?= $(DATADIR)/bash-completion/completions
SYSTEMD_USER_DIR ?= $(PREFIX)/lib/systemd/user

.PHONY: install uninstall test
install:
	install -Dm755 src/octowall.py "$(DESTDIR)$(BINDIR)/octowall"
	install -Dm644 completions/octowall "$(DESTDIR)$(BASH_COMPLETION_DIR)/octowall"
	install -d "$(DESTDIR)$(MANDIR)/man1" "$(DESTDIR)$(SYSTEMD_USER_DIR)"
	gzip -n -9 -c docs/octowall.1 > "$(DESTDIR)$(MANDIR)/man1/octowall.1.gz"
	chmod 644 "$(DESTDIR)$(MANDIR)/man1/octowall.1.gz"
	sed 's|@BINDIR@|$(BINDIR)|g' packaging/octowall.service.in > "$(DESTDIR)$(SYSTEMD_USER_DIR)/octowall.service"
	chmod 644 "$(DESTDIR)$(SYSTEMD_USER_DIR)/octowall.service"
	install -Dm644 LICENSE "$(DESTDIR)$(DOCDIR)/copyright"
	install -Dm644 README.md "$(DESTDIR)$(DOCDIR)/README.md"

uninstall:
	rm -f -- "$(DESTDIR)$(BINDIR)/octowall" "$(DESTDIR)$(BASH_COMPLETION_DIR)/octowall" \
		"$(DESTDIR)$(MANDIR)/man1/octowall.1.gz" "$(DESTDIR)$(SYSTEMD_USER_DIR)/octowall.service" \
		"$(DESTDIR)$(DOCDIR)/copyright" "$(DESTDIR)$(DOCDIR)/README.md"

test:
	python3 -m unittest discover -s tests -v
