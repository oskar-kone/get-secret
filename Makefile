SOURCES := bin/get-secret bin/set-secret tests
UV_RUN := uv run --no-project --with ruff --with mypy

# The version is stored once in VERSION and the author once in AUTHOR. They are
# injected into the generated files. SOURCE_DATE_EPOCH makes builds reproducible.
VERSION := $(shell cat VERSION)
AUTHOR := $(shell cat AUTHOR)
EPOCH := $(or $(SOURCE_DATE_EPOCH),$(shell date +%s))
DATE := $(shell date -u -d @$(EPOCH) +"%B %Y")
RFC_DATE := $(shell date -u -R -d @$(EPOCH))
INJECT = sed -e 's|@VERSION@|$(VERSION)|g' -e 's|@AUTHOR@|$(AUTHOR)|g' -e 's|@DATE@|$(DATE)|g' -e 's|@RFC_DATE@|$(RFC_DATE)|g'

# Everything generated lives in build/. The sources stay clean.
STAGE := build/get-secret-$(VERSION)

# Plain `make` lints the code and builds the Debian package, without running the
# unit tests. `make all` runs the tests first.
.DEFAULT_GOAL := deb

all:
	$(MAKE) test
	$(MAKE) deb

# Stage a copy of the sources in build/ with the generated files injected: the
# man pages (sources man/*.1) and debian/control, copyright and changelog
# (sources debian/*.in). dpkg-buildpackage runs in the staged tree, so all of its
# output (debian/files, substvars, the .deb) stays in build/ too.
stage:
	rm -rf build
	mkdir -p $(STAGE)/man $(STAGE)/debian
	cp -a bin docs README.md LICENSE $(STAGE)/
	cp -a debian/. $(STAGE)/debian/
	rm -f $(STAGE)/debian/*.in
	find $(STAGE) -name __pycache__ -prune -exec rm -rf {} +
	for f in get-secret set-secret; do $(INJECT) man/$$f.1 > $(STAGE)/man/$$f.1; done
	for f in control copyright changelog; do $(INJECT) debian/$$f.in > $(STAGE)/debian/$$f; done
	! grep -rn '@[A-Z_]*@' $(STAGE)/man $(STAGE)/debian

deb: lint stage
	cd $(STAGE) && dpkg-buildpackage -us -uc -b
	lintian --profile debian --fail-on error,warning build/get-secret_$(VERSION)_*.changes

# LICENSE is a plain file, never generated. It is the only allowed copy of the
# author's e-mail address, so check that it matches AUTHOR.
check-license:
	grep -qF "$$(sed 's/.*<\(.*\)>.*/\1/' AUTHOR)" LICENSE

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

# Remove everything generated: the build tree and the tool caches.
clean:
	rm -rf build .mypy_cache .ruff_cache __pycache__ bin/__pycache__ tests/__pycache__

.PHONY: all stage deb check-license test lint ruff-format ruff-format-check ruff-lint mypy unittest clean
