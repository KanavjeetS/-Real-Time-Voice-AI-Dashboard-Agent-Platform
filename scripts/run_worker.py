"""Local convenience wrapper: load ``.env`` and run the worker in ``backend/run_worker.py``.

This used to carry its own copy of the worker loop that never called ``init_db()``, so every
CRM job it processed was silently a no-op. It now delegates to the one real worker.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))
load_dotenv(REPO_ROOT / ".env")

from run_worker import main  # noqa: E402

if __name__ == "__main__":
    asyncio.run(main())
