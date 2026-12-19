"""Landed Agent: an AI job-search agent that helps you go from searching to landed."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("landed-agent")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0"

__all__ = ["__version__"]
