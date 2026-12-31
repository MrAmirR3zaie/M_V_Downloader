#!/usr/bin/env python3
"""Build a protected (obfuscated) copy of the mediavault package.

The author identity lives in ``_branding.py`` as a compressed marshal record.
Selected core modules can be stored as compressed marshal bytecode (or as
compressed source) behind a small loader, so the installed wheel does not
contain the plain source of those modules.

Usage:
    python tools/obfuscate.py --wheel            # marshal mode + wheel in dist/
    python tools/obfuscate.py --mode source      # compressed source + wheel
    python tools/obfuscate.py --branding-only    # refresh src/.../_branding.py

Notes:
    * Marshal bytecode is tied to the Python version that runs this script.
      Build the protected wheel with the oldest Python you want to support
      (for example Python 3.10) when you use ``--mode marshal``. For PyPI use
      ``--mode source`` so one wheel works on every Python version.
    * Keep the readable source tree as the master copy. Publish wheels built
      from ``build/obfuscated`` and keep the source distribution for yourself.
    * Obfuscation raises the cost of copying code. It is not a security
      boundary. The LICENSE file holds the legal terms of attribution.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import marshal
import shutil
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Iterable

AUTHOR = "MrAmirRezaie"
GITHUB_URL = "https://github.com/MrAmirR3zaie"
LICENSE_NAME = "MediaVault Attribution License"
PACKAGE_NAME = "mediavault"
COPYRIGHT_YEARS = "2024-2026"

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "mediavault"
DEFAULT_OUT = ROOT / "build" / "obfuscated"
DEFAULT_MODULES = (
    "downloader.py",
    "metadata.py",
    "utils.py",
    "config.py",
    "cli.py",
    "menu.py",
    "queue.py",
    "progress.py",
    "plugins.py",
    "subtitles.py",
    "extras.py",
    "notify.py",
    "updater.py",
    "ffmpeg_tools.py",
    "i18n.py",
    "server.py",
    "chunks.py",
    "summarize.py",
    "suggest.py",
    "output.py",
    "completion.py",
    "vault.py",
    "health.py",
    "aio.py",
    "autostart.py",
    "cloud.py",
    "crypto.py",
    "events.py",
    "presets.py",
    "quality.py",
    "retry.py",
    "rss.py",
    "storage.py",
    "sync.py",
    "tray.py",
    "webhook.py",
    "gui.py",
    "gui_ext.py",
    "player.py",
    "db.py",
    "auth.py",
    "library.py",
    "scheduler.py",
    "direct.py",
    "mediapro.py",
    "extractors.py",
    "workers.py",
    "oauth.py",
    "analytics.py",
    "backup.py",
    "torrent.py",
    "webui.py",
    "cli_ext.py",
)
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store", "*.egg-info")


def encode_blob(data: bytes) -> str:
    """Compress *data* and encode it with base85."""
    return base64.b85encode(zlib.compress(data, 9)).decode("ascii")


def format_blob_lines(blob: str, width: int = 88, indent: int = 4) -> str:
    pad = " " * indent
    chunks = [blob[i : i + width] for i in range(0, len(blob), width)] or [""]
    return "\n".join(f'{pad}"{chunk}"' for chunk in chunks)


def branding_digest(author: str, github: str, license_name: str) -> str:
    raw = "|".join((author, github, license_name)).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def branding_source() -> str:
    """Return the source of ``_branding.py`` with the encoded author record."""
    payload = {
        "author": AUTHOR,
        "github": GITHUB_URL,
        "license": LICENSE_NAME,
        "package": PACKAGE_NAME,
        "copyright": f"2024-2026 {AUTHOR}",
    }
    blob = encode_blob(marshal.dumps(payload, 4))
    signature = branding_digest(AUTHOR, GITHUB_URL, LICENSE_NAME)
    return f'''"""Author identity record for MediaVault.

The record is compressed and marshaled with the author name. The signature is
checked on import, so removing or replacing the author breaks the package.
"""

from __future__ import annotations

import base64
import hashlib
import marshal
import zlib
from typing import Any, Dict

__all__ = [
    "AUTHOR",
    "COPYRIGHT",
    "GITHUB_URL",
    "LICENSE_NAME",
    "PACKAGE_NAME",
    "SIGNATURE",
    "verify_branding",
]

_BLOB = (
{format_blob_lines(blob)}
)


def _load() -> Dict[str, Any]:
    data = marshal.loads(zlib.decompress(base64.b85decode(_BLOB)))
    if not isinstance(data, dict):
        raise RuntimeError("Invalid author record")
    return data


_DATA = _load()
AUTHOR = str(_DATA["author"])
GITHUB_URL = str(_DATA["github"])
LICENSE_NAME = str(_DATA["license"])
PACKAGE_NAME = str(_DATA["package"])
COPYRIGHT = str(_DATA["copyright"])
SIGNATURE = "{signature}"


def _digest() -> str:
    raw = f"{{AUTHOR}}|{{GITHUB_URL}}|{{LICENSE_NAME}}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def verify_branding(raise_on_error: bool = False) -> bool:
    """Return True when the author identity is intact.

    With ``raise_on_error=True`` a changed or removed author raises
    :class:`mediavault.exceptions.BrandingError`.
    """
    ok = (
        _digest() == SIGNATURE
        and AUTHOR == "{AUTHOR}"
        and GITHUB_URL == "{GITHUB_URL}"
    )
    if not ok and raise_on_error:
        from .exceptions import BrandingError

        raise BrandingError(
            "The author identity of mediavault was changed. "
            "Keep the name MrAmirRezaie and {GITHUB_URL}; see LICENSE."
        )
    return ok
'''


def loader_source(blob: str, mode: str) -> str:
    """Return the loader module source for one protected module."""
    if mode == "marshal":
        load_code = (
            "_payload = _zlib.decompress(_b64.b85decode(_BLOB))\n"
            "_code = _marshal.loads(_payload)\n"
            'exec(_code, globals())\n'
            "del _payload, _code\n"
        )
    else:
        load_code = (
            "_payload = _zlib.decompress(_b64.b85decode(_BLOB))\n"
            '_exec(compile(_payload.decode("utf-8"), __file__, "exec"), globals())\n'
            "del _payload\n"
        )
    return f'''# Protected module for MediaVault.
# Author: {AUTHOR} - {GITHUB_URL}
# Removing this notice or republishing without attribution breaches LICENSE.

import base64 as _b64
import marshal as _marshal
import sys as _sys
import zlib as _zlib

if _sys.version_info < (3, 9):  # pragma: no cover
    raise RuntimeError("mediavault needs Python 3.10 or newer")

_BLOB = (
{format_blob_lines(blob)}
)

_exec = exec
''' + load_code


def protect_module(source: Path, mode: str) -> str:
    """Encode one module and return the loader source that replaces it."""
    text = source.read_text(encoding="utf-8")
    if mode == "marshal":
        payload = marshal.dumps(compile(text, str(source.name), "exec"))
    else:
        payload = text.encode("utf-8")
    return loader_source(encode_blob(payload), mode)


def write_branding(package_dir: Path) -> Path:
    path = package_dir / "_branding.py"
    path.write_text(branding_source(), encoding="utf-8")
    return path


def obfuscate_package(
    out: Path,
    modules: Iterable[str] = DEFAULT_MODULES,
    mode: str = "marshal",
) -> Path:
    """Copy the package to *out* and protect the selected modules."""
    out = out.resolve()
    if out.exists():
        shutil.rmtree(out)
    target_pkg = out / "src" / "mediavault"
    shutil.copytree(PACKAGE, target_pkg, ignore=IGNORE)
    write_branding(target_pkg)

    protected = []
    for name in modules:
        module_path = target_pkg / name
        if not module_path.is_file():
            raise FileNotFoundError(f"Module not found: {name}")
        if name in ("__init__.py", "_branding.py"):
            raise ValueError(f"Cannot protect {name}: it is the package entry point")
        module_path.write_text(protect_module(PACKAGE / name, mode), encoding="utf-8")
        protected.append(name)

    for extra in ("pyproject.toml", "README.md", "LICENSE"):
        src = ROOT / extra
        if src.is_file():
            shutil.copy2(src, out / extra)

    (out / "PROTECTED.txt").write_text(
        "\n".join(
            [
                f"Package: {PACKAGE_NAME}",
                f"Author: {AUTHOR}",
                f"Project: {GITHUB_URL}",
                f"License: {LICENSE_NAME}",
                f"Mode: {mode}",
                "Protected modules: " + ", ".join(protected),
                "",
            ]
        ),
        encoding="utf-8",
    )
    return out


def build_wheel(staging: Path) -> Path:
    """Build a wheel from the protected staging directory into ``dist/``."""
    dist = ROOT / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "build",
        "--wheel",
        "--outdir",
        str(dist),
        str(staging),
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(ROOT))
    wheels = sorted(dist.glob("mediavault-*.whl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not wheels:
        raise RuntimeError("Wheel build finished but no wheel was found in dist/")
    return wheels[0]


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a protected mediavault package.")
    parser.add_argument("--mode", choices=["marshal", "source"], default="marshal",
                        help="Encoding for protected modules (default: marshal).")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="Staging directory (default: build/obfuscated).")
    parser.add_argument("--modules", nargs="+", default=list(DEFAULT_MODULES),
                        help="Module files inside mediavault to protect.")
    parser.add_argument("--branding-only", action="store_true",
                        help="Only regenerate src/mediavault/_branding.py.")
    parser.add_argument("--wheel", action="store_true",
                        help="Build the wheel after obfuscation.")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.branding_only:
        path = write_branding(PACKAGE)
        print(f"Wrote {path}")
        return 0

    staging = obfuscate_package(args.out, args.modules, args.mode)
    print(f"Protected package written to {staging} (mode: {args.mode})")
    if args.wheel:
        wheel = build_wheel(staging)
        print(f"Wheel: {wheel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
