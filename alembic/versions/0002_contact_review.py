"""Persist unresolved contact-preference reviews separately from permanent DNC."""

from alembic import op
import sqlalchemy as sa

revision = "0002_contact_review"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if inspector.has_table("contact_reviews"):
        # The app may already have bootstrapped this table. Adopt only the specific
        # known shape; never drop data or silently stamp an incompatible table.
        fields = {c["name"]: c for c in inspector.get_columns("contact_reviews")}
        base = {"id", "phone", "created_at", "resolved_at", "resolved_by", "evidence_ref"}
        refs = {"call_sid", "turn_index"}
        pk = inspector.get_pk_constraint("contact_reviews")["constrained_columns"]
        if set(fields) not in (base, base | refs) or pk != ["id"]:
            raise RuntimeError("Unrecognized contact-review schema; stop and inspect a backup")
        types = {
            "phone": (sa.String, 20),
            "resolved_by": (sa.String, 64),
            "evidence_ref": (sa.String, 120),
            "created_at": (sa.DateTime, None),
            "resolved_at": (sa.DateTime, None),
        }
        if refs <= set(fields):
            types.update(call_sid=(sa.String, 50), turn_index=(sa.Integer, None))
        for name, (kind, width) in types.items():
            datatype = fields[name]["type"]
            if not isinstance(datatype, kind) or (
                width and getattr(datatype, "length", None) != width
            ):
                raise RuntimeError(
                    "Unexpected contact-review column type; stop without replacing data"
                )
        id_type = fields["id"]["type"]
        if not (
            isinstance(id_type, sa.Uuid) or (isinstance(id_type, sa.CHAR) and id_type.length == 32)
        ):
            raise RuntimeError("Unexpected contact-review primary key type")
        if any(fields[k]["nullable"] for k in ("id", "phone", "created_at")):
            raise RuntimeError("Unexpected contact-review required column")
        if not all(fields[k]["nullable"] for k in ("resolved_at", "resolved_by", "evidence_ref")):
            raise RuntimeError("Unexpected contact-review optional column")
        indexes = {i["name"]: i for i in inspector.get_indexes("contact_reviews")}
        existing = indexes.get("ix_contact_reviews_phone")
        if existing and (existing["column_names"] != ["phone"] or existing["unique"]):
            raise RuntimeError("Unexpected contact-review phone index definition")
        if refs.isdisjoint(fields):
            # Older review records lacked provenance. Keep unknown as NULL; never
            # invent a source turn, guess it from a phone number, or release the hold.
            op.add_column("contact_reviews", sa.Column("call_sid", sa.String(50), nullable=True))
            op.add_column("contact_reviews", sa.Column("turn_index", sa.Integer(), nullable=True))
        if not existing:
            op.create_index("ix_contact_reviews_phone", "contact_reviews", ["phone"])
        return
    op.create_table(
        "contact_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("call_sid", sa.String(50), nullable=True),
        sa.Column("turn_index", sa.Integer(), nullable=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(64), nullable=True),
        sa.Column("evidence_ref", sa.String(120), nullable=True),
    )
    op.create_index("ix_contact_reviews_phone", "contact_reviews", ["phone"])


def downgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM contact_reviews")).scalar():
        raise RuntimeError(
            "Refusing to discard contact-review decisions; retain and reconcile first"
        )
    op.drop_table("contact_reviews")
