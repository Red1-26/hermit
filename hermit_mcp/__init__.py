"""MCP server for HBC inspection and patching.

Keep the package name separate from the ``mcp`` SDK. Importing it adds local
``_libhbc`` build paths to ``sys.path``; the server is loaded separately.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__all__ = ["ensure_libhbc_importable", "REPO_ROOT"]

REPO_ROOT = Path(__file__).resolve().parent.parent


def _candidate_dirs() -> list[Path]:
    out: list[Path] = []
    env = os.environ.get("HERMIT_LIBHBC")
    if env:
        out.append(Path(env).expanduser())
    out.append(REPO_ROOT / "build" / "bindings")
    return out


def ensure_libhbc_importable() -> None:
    """Add ``_libhbc`` search paths and the repository root to ``sys.path``.

    ``HERMIT_LIBHBC`` takes precedence over the local ``build/bindings`` path.
    """
    dirs = [*_candidate_dirs(), REPO_ROOT]
    missing = [str(p) for p in dirs if p.is_dir() and str(p) not in sys.path]
    for sp in reversed(missing):  # preserve search-path precedence
        sys.path.insert(0, sp)


ensure_libhbc_importable()
