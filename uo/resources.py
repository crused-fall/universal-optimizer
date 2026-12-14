"""Shipped data always comes from this installation, never an arbitrary working directory."""
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parent
_BUNDLE = _PACKAGE / "_data"
INSTALLED = _BUNDLE.is_dir()
DATA = _BUNDLE if INSTALLED else _PACKAGE.parent
WORKSPACE = Path.cwd().resolve() if INSTALLED else _PACKAGE.parent


def resource(relative):
    """Read-only package files can be hardlinked to the installer's cache."""
    path = DATA / relative
    if (not path.is_relative_to(DATA) or path.resolve() != path or not path.is_file()
            or not INSTALLED and path.stat().st_nlink != 1):
        raise ValueError("missing or redirected optimizer resource")
    return path
