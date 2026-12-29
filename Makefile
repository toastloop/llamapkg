PYTHON ?= python3
export PYTHONPATH := src

.PHONY: help test test-fast lint gui tui docs pkg check-tools bump clean

help:
	@echo "LlamaPkg development shortcuts:"
	@echo "  make test          Run full unit test suite (Qt6 offscreen + GTK4 + CLI + TUI)"
	@echo "  make test-fast     Run core & packaging tests quickly"
	@echo "  make lint          Run ruff linter (falls back to Python syntax check if ruff not installed)"
	@echo "  make gui           Launch LlamaPkg desktop GUI from source"
	@echo "  make tui           Launch LlamaPkg curses TUI from source"
	@echo "  make docs          Build static GitHub Pages docs site into ./site/"
	@echo "  make pkg           Build all available Linux packages into ./dist/"
	@echo "  make check-tools   Show available host packaging tools"
	@echo "  make bump VER=x.y.z  Atomically bump version across all 10 source & packaging files"
	@echo "  make clean         Remove local build/dist/cache artifacts"

test:
	QT_QPA_PLATFORM=offscreen $(PYTHON) -W error::ResourceWarning -m unittest discover -s tests -v

test-fast:
	QT_QPA_PLATFORM=offscreen PYTHONPATH=src:tests $(PYTHON) -W error::ResourceWarning -m unittest \
		test_cross_platform test_config_and_detect test_packaging -v

lint:
	@if command -v ruff >/dev/null 2>&1; then \
		ruff check src tests packaging/pyinstaller; \
	else \
		echo "ruff not installed locally; running Python bytecode compile check..."; \
		$(PYTHON) -m compileall -q src tests packaging/pyinstaller; \
	fi

gui:
	$(PYTHON) -m llamapkg gui

tui:
	$(PYTHON) -m llamapkg tui

docs:
	$(PYTHON) docs/build_site.py --out site

pkg:
	./packaging/build-packages.sh --clean

check-tools:
	./packaging/build-packages.sh --check-tools

bump:
	@test -n "$(VER)" || (echo "Usage: make bump VER=0.2.0" && exit 2)
	./packaging/bump-version.sh "$(VER)"

clean:
	rm -rf dist dist-* build build-* site *.egg-info .pytest_cache .ruff_cache
	find src tests -type d -name "__pycache__" -exec rm -rf {} +
