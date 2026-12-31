"""Author identity record for MediaVault.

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
    "c-s4Yi!HIVBqP7*7LRX{V{T?qP-<0TX6h}r^vsfs(xhMV86_nJ#a8<I5WZe=ey%=Lp)pt?droF@YF=^bFFD`Tl+4"
    "7i#L}D+1;>(-qRgbylFa-(1s{m~E%t)M<m|-s)LUG+AcbWhg||49^9w4AGSf3ks>F;8j7)TagqZ@eOAG+v5I*?"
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
SIGNATURE = "5f0d2a419a1c4b93d9b7c95c836690535f009aecee2f0a38be7b170f65ab80e4"


def _digest() -> str:
    raw = f"{AUTHOR}|{GITHUB_URL}|{LICENSE_NAME}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def verify_branding(raise_on_error: bool = False) -> bool:
    """Return True when the author identity is intact.

    With ``raise_on_error=True`` a changed or removed author raises
    :class:`mediavault.exceptions.BrandingError`.
    """
    ok = (
        _digest() == SIGNATURE
        and AUTHOR == "MrAmirRezaie"
        and GITHUB_URL == "https://github.com/MrAmirR3zaie"
    )
    if not ok and raise_on_error:
        from .exceptions import BrandingError

        raise BrandingError(
            "The author identity of mediavault was changed. "
            "Keep the name MrAmirRezaie and https://github.com/MrAmirR3zaie; see LICENSE."
        )
    return ok
