"""Vercel ASGI entrypoint exporting FastAPI `app`.

IMPORTANT:
- Vercel loads `api/index.py` via importlib without auto-adding `api/` to sys.path.
- Do NOT define a `handler` variable here; Vercel interprets `handler` as a legacy
  BaseHTTPRequestHandler and raises 500 for ASGI frameworks.
"""

from __future__ import annotations

import sys
from pathlib import Path

_API_DIR = Path(__file__).resolve().parent
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from app.main import app  # noqa: E402, F401
