"""Pytest fixtures providing isolated temporary SQLite databases & Vercel entrypoint loader."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure `api/` is importable identically to Vercel runtime
_API_DIR = Path(__file__).resolve().parent.parent / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from app.config import Settings  # noqa: E402
from app.services.container import ServiceContainer, reset_container  # noqa: E402


@pytest.fixture()
def isolated_container(tmp_path: Path) -> ServiceContainer:
    settings = Settings(
        data_dir=str(tmp_path / "data"),
        auto_seed_demo=False,
        vector_backend="sqlite",
    )
    return reset_container(settings)


@pytest.fixture()
def seeded_container(tmp_path: Path) -> ServiceContainer:
    settings = Settings(
        data_dir=str(tmp_path / "data_seeded"),
        auto_seed_demo=True,
        vector_backend="sqlite",
    )
    return reset_container(settings)
