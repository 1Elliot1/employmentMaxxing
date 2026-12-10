"""EmploymentMaxxing: a local job-search app that ranks postings by how likely they are to be real."""

from importlib.metadata import PackageNotFoundError, version

APP_NAME = "EmploymentMaxxing"
PACKAGE_NAME = "employmentmaxxing"

try:
    __version__ = version(PACKAGE_NAME)
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled tree
    __version__ = "0.0.0"

__all__ = ["APP_NAME", "PACKAGE_NAME", "__version__"]
