"""Entry script used by PyInstaller to build a single-file executable."""

from mediavault.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
