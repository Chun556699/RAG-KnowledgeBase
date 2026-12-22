"""FastAPI request dependencies: ready container & BYOK per-request provider header parsing."""

from __future__ import annotations

import base64
import json

from fastapi import Header

from app.models.schemas import RuntimeProviderConfig
from app.services.container import ServiceContainer, get_container


async def get_ready_container() -> ServiceContainer:
    """Return initialized container and guarantee idempotent cold-start demo seeding."""
    container = get_container()
    await container.ensure_demo_seeded()
    return container


def parse_byok_header(
    x_verity_provider_config: str | None = Header(default=None),
) -> RuntimeProviderConfig | None:
    """Parse optional base64-encoded JSON BYOK provider config from request headers.

    Enables safe multi-visitor live demos on Vercel Serverless without storing one
    visitor's API key on shared server state.
    """
    if not x_verity_provider_config:
        return None
    try:
        raw_bytes = base64.b64decode(x_verity_provider_config.encode("ascii"))
        data = json.loads(raw_bytes.decode("utf-8"))
        return RuntimeProviderConfig(**data)
    except Exception:
        return None
