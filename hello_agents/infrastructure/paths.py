"""Stable product data locations, independent of service/repository modules."""

from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PRODUCT_ROOT / "memory_data"


def profile_directory() -> str:
    return str(DEFAULT_DATA_DIR / "profiles")
