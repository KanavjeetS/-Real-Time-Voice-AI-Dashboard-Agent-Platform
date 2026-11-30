"""B1 keyword baseline.

The implementation is the app's offline intent classifier
(backend/app/services/offline_intent.py). Since 2026-11-30 the two are one
function, so this baseline and the app's offline path score identically by design.
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services.offline_intent import classify  # noqa: E402

__all__ = ["classify"]
