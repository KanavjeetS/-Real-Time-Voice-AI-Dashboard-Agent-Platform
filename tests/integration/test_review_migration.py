"""Real SQLite Alembic: clean install, schema adoption, and guarded downgrade."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("schema", ["fresh", "bootstrapped", "older", "unknown"])
def test_upgrade_preserves_known_reviews_and_rejects_unknown(tmp_path: Path, schema: str) -> None:
    path = tmp_path / "synthetic.sqlite"
    env = {
        **os.environ,
        "DATABASE_URL": "sqlite+aiosqlite:///" + str(path),
        "PYTHONPATH": str(ROOT / "backend") + os.pathsep + str(ROOT),
    }

    def migrate(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed interpreter/module and test-only literal revisions
            [sys.executable, "-m", "alembic", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=25,
        )

    assert migrate("upgrade", "0001_initial_schema").returncode == 0
    with sqlite3.connect(path) as db:
        if schema == "bootstrapped":
            import sqlalchemy as sa

            from app.models.call import ContactReview

            engine = sa.create_engine("sqlite:///" + str(path))
            with engine.begin() as conn:
                ContactReview.metadata.tables["contact_reviews"].create(conn)
            engine.dispose()
        elif schema == "older":
            db.execute(
                "CREATE TABLE contact_reviews (id CHAR(32) NOT NULL PRIMARY KEY, "
                "phone VARCHAR(20) NOT NULL, created_at DATETIME NOT NULL, resolved_at DATETIME, "
                "resolved_by VARCHAR(64), evidence_ref VARCHAR(120))"
            )
        elif schema == "unknown":
            db.execute("CREATE TABLE contact_reviews (id INTEGER PRIMARY KEY, important TEXT)")
            db.execute("INSERT INTO contact_reviews VALUES (1,'preserve-me')")
        if schema in {"older", "bootstrapped"}:
            db.execute(
                "INSERT INTO contact_reviews (id, phone, created_at) "
                "VALUES (?, ?, CURRENT_TIMESTAMP)",
                (uuid.uuid4().hex, "+12025550100"),
            )
    result = migrate("upgrade", "head")
    if schema == "unknown":
        assert result.returncode != 0 and "Unrecognized contact-review schema" in result.stderr
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT important FROM contact_reviews").fetchone() == (
                "preserve-me",
            )
        return
    assert result.returncode == 0, result.stderr
    if schema == "fresh":
        assert migrate("downgrade", "0001_initial_schema").returncode == 0
        assert migrate("upgrade", "head").returncode == 0
    else:
        with sqlite3.connect(path) as db:
            assert db.execute(
                "SELECT phone,call_sid,turn_index,resolved_at FROM contact_reviews"
            ).fetchall() == [("+12025550100", None, None, None)]
        refused = migrate("downgrade", "0001_initial_schema")
        assert (
            refused.returncode != 0
            and "Refusing to discard contact-review decisions" in refused.stderr
        )
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT count(*) FROM contact_reviews").fetchone() == (1,)
            assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
                "0002_contact_review",
            )
