"""Durable one-shot contact permission; no preexisting contact is granted by migration."""

from alembic import op
import sqlalchemy as sa

revision = "0003_contact_permission"
down_revision = "0002_contact_review"
branch_labels = None
depends_on = None


def _state_table(metadata: sa.MetaData) -> sa.Table:
    return sa.Table(
        "contact_states",
        metadata,
        sa.Column("phone", sa.String(20), primary_key=True),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("last_contact_ref", sa.String(80)),
        sa.Column("last_contact_at", sa.BigInteger()),
        sa.Column("active_call_sid", sa.String(50)),
        sa.CheckConstraint("revision >= 0", name="ck_contact_states_revision"),
        sa.CheckConstraint(
            "(last_contact_ref IS NULL AND last_contact_at IS NULL) OR "
            "(last_contact_ref IS NOT NULL AND last_contact_at IS NOT NULL)",
            name="ck_contact_states_marker",
        ),
    )


def _permission_table(metadata: sa.MetaData) -> sa.Table:
    table = sa.Table(
        "contact_permissions",
        metadata,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("deployment", sa.String(64), nullable=False),
        sa.Column("agent_id", sa.String(64), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("purpose", sa.String(40), nullable=False),
        sa.Column("issuer", sa.String(64), nullable=False),
        sa.Column("evidence_ref", sa.String(120), nullable=False),
        sa.Column("receipt_hash", sa.String(64), nullable=False),
        sa.Column("verifier_fingerprint", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("approved_by", sa.String(64), nullable=False),
        sa.Column("approved_at", sa.BigInteger(), nullable=False),
        sa.Column("review_of", sa.String(80)),
        sa.Column("consumed_at", sa.BigInteger()),
        sa.Column("consumed_by", sa.String(64)),
        sa.Column("call_sid", sa.String(50)),
        sa.Column("revoked_at", sa.BigInteger()),
        sa.Column("revoked_by", sa.String(64)),
        sa.Column("revoke_ref", sa.String(120)),
        sa.CheckConstraint("expires_at > issued_at", name="ck_contact_permission_expiry"),
        sa.CheckConstraint(
            "(consumed_at IS NULL AND consumed_by IS NULL AND call_sid IS NULL) OR "
            "(consumed_at IS NOT NULL AND consumed_by IS NOT NULL AND call_sid IS NOT NULL)",
            name="ck_contact_permission_consumption",
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL AND revoked_by IS NULL AND revoke_ref IS NULL) OR "
            "(revoked_at IS NOT NULL AND revoked_by IS NOT NULL AND revoke_ref IS NOT NULL)",
            name="ck_contact_permission_revocation",
        ),
    )
    sa.Index("ix_contact_permissions_phone", table.c.phone)
    return table


def _closure_table(metadata: sa.MetaData) -> sa.Table:
    table = sa.Table(
        "contact_session_closures",
        metadata,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("call_sid", sa.String(50), nullable=False),
        sa.Column("deployment", sa.String(64), nullable=False),
        sa.Column("issuer", sa.String(64), nullable=False),
        sa.Column("evidence_ref", sa.String(120), nullable=False),
        sa.Column("receipt_hash", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("reconciled_by", sa.String(64), nullable=False),
        sa.Column("reconciled_at", sa.BigInteger(), nullable=False),
    )
    sa.Index("ix_contact_session_closures_phone", table.c.phone)
    return table


def _adopt_or_create(conn, table) -> None:
    inspector = sa.inspect(conn)
    if not inspector.has_table(table.name):
        table.create(conn)
        return
    # Local startup may have bootstrapped the exact known ORM shape. Never
    # discard existing decisions or stamp a conflicting schema as compatible.
    actual = {c["name"]: c for c in inspector.get_columns(table.name)}
    if set(actual) != set(table.columns.keys()):
        raise RuntimeError("Unrecognized contact-permission schema; retain data and inspect backup")
    if inspector.get_pk_constraint(table.name)["constrained_columns"] != list(
        table.primary_key.columns.keys()
    ):
        raise RuntimeError("Unexpected contact-permission primary key")
    for column in table.columns:
        field = actual[column.name]
        observed = field["type"]
        expected = column.type
        if isinstance(expected, sa.Uuid):
            matches = isinstance(observed, sa.Uuid) or (
                isinstance(observed, sa.CHAR) and observed.length == 32
            )
        elif isinstance(expected, sa.BigInteger):
            matches = isinstance(observed, sa.BigInteger)
        else:
            matches = isinstance(observed, sa.String) and observed.length == expected.length
        if not matches or field["nullable"] != column.nullable:
            raise RuntimeError("Unexpected contact-permission column type or nullability")
    expected_checks = {i.name for i in table.constraints if isinstance(i, sa.CheckConstraint)}
    checks = {i["name"] for i in inspector.get_check_constraints(table.name)}
    if checks != expected_checks:
        raise RuntimeError("Unexpected contact-permission integrity constraints")
    indexes = {i["name"]: i for i in inspector.get_indexes(table.name)}
    for index in table.indexes:
        present = indexes.get(index.name)
        if (
            present is None
            or present["column_names"] != list(index.columns.keys())
            or present["unique"]
        ):
            raise RuntimeError("Unexpected contact-permission index")


def upgrade() -> None:
    conn = op.get_bind()
    metadata = sa.MetaData()
    _adopt_or_create(conn, _state_table(metadata))
    _adopt_or_create(conn, _permission_table(metadata))
    _adopt_or_create(conn, _closure_table(metadata))


def downgrade() -> None:
    conn = op.get_bind()
    if (
        conn.execute(sa.text("SELECT count(*) FROM contact_permissions")).scalar()
        or conn.execute(sa.text("SELECT count(*) FROM contact_states")).scalar()
        or conn.execute(sa.text("SELECT count(*) FROM contact_session_closures")).scalar()
    ):
        raise RuntimeError("Refusing to discard contact-permission audit and attempt history")
    op.drop_table("contact_session_closures")
    op.drop_table("contact_permissions")
    op.drop_table("contact_states")
