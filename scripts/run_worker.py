from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))
load_dotenv(REPO_ROOT / ".env")

from app.core.logging import configure_logging  # noqa: E402
from app.workers.queue import dequeue  # noqa: E402
from app.workers.tasks import handle_job  # noqa: E402

configure_logging()


async def main() -> None:
    """Run Redis worker loop."""
    print("AI Calling Agent worker started — waiting for jobs...")
    while True:
        job = await dequeue(timeout_sec=5)
        if job:
            try:
                await handle_job(job)
            except Exception as exc:
                print(f"Job failed: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
