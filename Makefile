SOURCES := bin/get-secret bin/set-secret get_secret tests
UV_RUN := uv run --no-project --with ruff --with mypy

deb:
	dpkg-buildpackage -us -uc -b
	mkdir -p dist
	mv ../get-secret_*.deb ../get-secret_*.buildinfo ../get-secret_*.changes dist/

test: ruff-format ruff-lint mypy unittest
lint: ruff-format-check ruff-lint mypy unittest
ruff-format:
	$(UV_RUN) ruff format $(SOURCES)
ruff-format-check:
	$(UV_RUN) ruff format --check $(SOURCES)
ruff-lint:
	$(UV_RUN) ruff check $(SOURCES)
mypy:
	$(UV_RUN) mypy bin/get-secret get_secret
	$(UV_RUN) mypy bin/set-secret get_secret
unittest:
	python3 -m unittest discover -s tests -p 'test_*.py'
clean:
	rm -rf dist .mypy_cache .ruff_cache __pycache__ */__pycache__
.PHONY: deb test lint ruff-format ruff-format-check ruff-lint mypy unittest clean
