"""Actual SQLite Alembic contact-permission migration and preservation checks."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path
from typing import cast

import pytest
import sqlalchemy as sa

from app.models.call import ContactPermission, ContactSessionClosure, ContactState

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("shape", ["fresh", "bootstrapped", "unknown"])
def test_permission_migration_preserves_nonempty_and_refuses_loss(
    tmp_path: Path, shape: str
) -> None:
    path = tmp_path / "permission.sqlite"
    env = {
        **os.environ,
        "DATABASE_URL": "sqlite+aiosqlite:///" + str(path),
        "PYTHONPATH": str(ROOT / "backend") + os.pathsep + str(ROOT),
    }

    def migrate(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed local interpreter and test DB
            [sys.executable, "-m", "alembic", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    assert migrate("upgrade", "0002_contact_review").returncode == 0
    ident = uuid.uuid4()
    if shape == "bootstrapped":
        engine = sa.create_engine("sqlite:///" + str(path))
        with engine.begin() as conn:
            for model in (ContactState, ContactPermission, ContactSessionClosure):
                cast(sa.Table, model.__table__).create(conn)
            conn.execute(
                sa.insert(ContactState).values(
                    phone="+12025550105",
                    revision=1,
                    last_contact_ref="grant:" + str(ident),
                    last_contact_at=1234,
                )
            )
            conn.execute(
                sa.insert(ContactPermission).values(
                    id=ident,
                    phone="+12025550105",
                    deployment="default",
                    agent_id="00000000-0000-0000-0000-000000000001",
                    channel="voice",
                    purpose="loan_followup",
                    issuer="voice-contact-verifier",
                    evidence_ref="test-migration",
                    receipt_hash="a" * 64,
                    verifier_fingerprint="b" * 64,
                    issued_at=1200,
                    expires_at=1300,
                    approved_by="named-approver",
                    approved_at=1220,
                    consumed_at=1234,
                    consumed_by="operator",
                    call_sid="CA" + ident.hex,
                )
            )
        engine.dispose()
    elif shape == "unknown":
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE contact_states (id INTEGER PRIMARY KEY, important TEXT)")
            db.execute("INSERT INTO contact_states VALUES (1,'preserve')")
    run = migrate("upgrade", "head")
    if shape == "unknown":
        assert run.returncode != 0 and "Unrecognized contact-permission schema" in run.stderr
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT important FROM contact_states").fetchone() == ("preserve",)
        return
    assert run.returncode == 0, run.stderr
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0003_contact_permission",
        )
        rows = db.execute("SELECT consumed_at, call_sid FROM contact_permissions").fetchall()
        if shape == "fresh":
            assert rows == []  # no historical contact permission manufactured
        else:
            assert rows == [(1234, "CA" + ident.hex)]
            assert db.execute("SELECT last_contact_ref FROM contact_states").fetchone() == (
                "grant:" + str(ident),
            )
    downgrade = migrate("downgrade", "0002_contact_review")
    if shape == "fresh":
        assert downgrade.returncode == 0
        assert migrate("upgrade", "head").returncode == 0
    else:
        assert (
            downgrade.returncode != 0
            and "Refusing to discard contact-permission" in downgrade.stderr
        )
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT count(*) FROM contact_permissions").fetchone() == (1,)
