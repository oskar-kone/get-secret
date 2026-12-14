SOURCES := bin/get-secret bin/set-secret tests
UV_RUN := uv run --no-project --with ruff --with mypy

# The version is stored once in VERSION and the author once in AUTHOR. They are
# injected into the generated files below. SOURCE_DATE_EPOCH makes builds
# reproducible.
VERSION := $(shell cat VERSION)
AUTHOR := $(shell cat AUTHOR)
EPOCH := $(or $(SOURCE_DATE_EPOCH),$(shell date +%s))
DATE := $(shell date -u -d @$(EPOCH) +"%B %Y")
RFC_DATE := $(shell date -u -R -d @$(EPOCH))
INJECT = sed -e 's|@VERSION@|$(VERSION)|g' -e 's|@AUTHOR@|$(AUTHOR)|g' -e 's|@DATE@|$(DATE)|g' -e 's|@RFC_DATE@|$(RFC_DATE)|g'
MAN := build/man/get-secret.1 build/man/set-secret.1
DEBIAN := debian/control debian/copyright debian/changelog
GENERATED := $(MAN) $(DEBIAN)

# Man page sources are man/*.1. Generated copies go to build/man/.
build/man/%.1: man/%.1 VERSION AUTHOR
	mkdir -p build/man
	$(INJECT) $< > $@
	! grep -n '@[A-Z_]*@' $@

# Debian control files come from debian/*.in with the same injection.
$(DEBIAN): debian/%: debian/%.in VERSION AUTHOR
	$(INJECT) $< > $@
	! grep -n '@[A-Z_]*@' $@

generate: $(GENERATED)

# LICENSE is a plain file, never generated. It is the only allowed copy of the
# author's e-mail address, so check that it matches AUTHOR.
check-license:
	grep -qF "$$(sed 's/.*<\(.*\)>.*/\1/' AUTHOR)" LICENSE

# Plain `make` lints the code and builds the Debian package, without running the
# unit tests. `make all` runs the tests first.
.DEFAULT_GOAL := deb

all:
	$(MAKE) test
	$(MAKE) deb

deb: lint generate
	dpkg-buildpackage -us -uc -b
	mkdir -p dist
	mv ../get-secret_*.deb ../get-secret_*.buildinfo ../get-secret_*.changes dist/
	lintian --profile debian --fail-on error,warning dist/get-secret_*.changes

test: ruff-format ruff-lint mypy unittest
lint: ruff-format-check ruff-lint mypy check-license
ruff-format:
	$(UV_RUN) ruff format $(SOURCES)
ruff-format-check:
	$(UV_RUN) ruff format --check $(SOURCES)
ruff-lint:
	$(UV_RUN) ruff check $(SOURCES)
mypy:
	$(UV_RUN) mypy bin/get-secret
	$(UV_RUN) mypy bin/set-secret
unittest:
	python3 -m unittest discover -s tests -p 'test_*.py'
clean:
	rm -rf build dist $(DEBIAN) .mypy_cache .ruff_cache __pycache__ */__pycache__
.PHONY: all generate check-license deb test lint ruff-format ruff-format-check ruff-lint mypy unittest clean
