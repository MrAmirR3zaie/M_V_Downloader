# Developer guide

## Setup

```bash
pip install -e ".[dev]"
pip install "cryptography>=42"   # optional, runs encryption tests
```

Source layout:

```
src/mediavault/     package modules
tests/              pytest tests
tools/obfuscate.py  protected wheel builder
docs/               documentation
```

## Tests

```bash
python -m pytest
```

Tests run offline. Tests for optional features skip when the extra is missing. Tests that
need ffmpeg use a fake ffmpeg script.

## Lint

```bash
ruff check src tests
```

## Build the protected wheel

```bash
python tools/obfuscate.py --mode source --wheel
python -m twine check dist/*
```

`tools/obfuscate.py` keeps the obfuscated module list in `DEFAULT_MODULES`. Add new modules
there so the protected wheel includes them.

## Docs

```bash
pip install ".[docs]"
mkdocs serve
mkdocs build
```

## Release

1. Update `__version__` in `src/mediavault/__init__.py`, `pyproject.toml` and the version
   assertion in `tests/test_more.py`.
2. Run tests and build the wheel.
3. Commit, tag `vX.Y.Z` and push the tag.
4. The publish workflow builds the wheel and uploads it to PyPI through Trusted Publishing.

## CI

- `.github/workflows/ci.yml`: tests on Ubuntu, macOS and Windows with Python 3.10, 3.11,
  3.12 and 3.13, plus protected wheel build and metadata check.
- `.github/workflows/publish.yml`: runs on `v*` tags and publishes to PyPI.
- `.github/workflows/docs.yml`: deploys MkDocs to GitHub Pages.

## Create documentation for new features

Add a page in `docs/`, add it to `nav` in `mkdocs.yml`, and mention it in
`docs/release-notes.md`.
