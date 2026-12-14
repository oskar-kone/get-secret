SOURCES := bin/get-secret bin/set-secret tests
UV_RUN := uv run --no-project --with ruff --with mypy

# Plain `make` only builds the Debian package. `make all` also runs the tests first.
.DEFAULT_GOAL := deb

all:
	$(MAKE) test
	$(MAKE) deb

deb:
	dpkg-buildpackage -us -uc -b
	mkdir -p dist
	mv ../get-secret_*.deb ../get-secret_*.buildinfo ../get-secret_*.changes dist/
	lintian --profile debian --fail-on error,warning dist/get-secret_*.changes

test: ruff-format ruff-lint mypy unittest
lint: ruff-format-check ruff-lint mypy unittest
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
	rm -rf dist .mypy_cache .ruff_cache __pycache__ */__pycache__
.PHONY: all deb test lint ruff-format ruff-format-check ruff-lint mypy unittest clean
