"""separate bom versions: BOMs get their own version stream, independent of routings

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19 15:59:38.419924

Existing BOM lines (attached to a routing version in 0002) are moved to a new BOM
version with the same number and status as their routing; the consuming operation
becomes the operation's sequence number.
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import openmes.core.db

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UTC_DT = openmes.core.db.UTCDateTime(timezone=True)

routing = sa.table(
    "routing",
    sa.column("id", sa.Uuid()),
    sa.column("site_id", sa.Uuid()),
    sa.column("material_id", sa.Uuid()),
    sa.column("version", sa.Integer()),
    sa.column("status", sa.String()),
    sa.column("notes", sa.Text()),
    sa.column("validated_at", UTC_DT),
    sa.column("validated_by_id", sa.Uuid()),
    sa.column("created_at", UTC_DT),
    sa.column("updated_at", UTC_DT),
)
routing_operation = sa.table(
    "routing_operation",
    sa.column("id", sa.Uuid()),
    sa.column("routing_id", sa.Uuid()),
    sa.column("sequence", sa.Integer()),
)
bom = sa.table(
    "bom",
    sa.column("id", sa.Uuid()),
    sa.column("site_id", sa.Uuid()),
    sa.column("material_id", sa.Uuid()),
    sa.column("version", sa.Integer()),
    sa.column("status", sa.String()),
    sa.column("notes", sa.Text()),
    sa.column("validated_at", UTC_DT),
    sa.column("validated_by_id", sa.Uuid()),
    sa.column("created_at", UTC_DT),
    sa.column("updated_at", UTC_DT),
)
bom_line = sa.table(
    "bom_line",
    sa.column("id", sa.Uuid()),
    sa.column("routing_id", sa.Uuid()),
    sa.column("operation_id", sa.Uuid()),
    sa.column("bom_id", sa.Uuid()),
    sa.column("operation_sequence", sa.Integer()),
)


def upgrade() -> None:
    op.create_table(
        "bom",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("validated_at", UTC_DT, nullable=True),
        sa.Column("validated_by_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", UTC_DT, nullable=False),
        sa.Column("updated_at", UTC_DT, nullable=False),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["material_definition.id"],
            name=op.f("fk_bom_material_id_material_definition"),
        ),
        sa.ForeignKeyConstraint(["site_id"], ["site.id"], name=op.f("fk_bom_site_id_site")),
        sa.ForeignKeyConstraint(
            ["validated_by_id"],
            ["user_account.id"],
            name=op.f("fk_bom_validated_by_id_user_account"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bom")),
        sa.UniqueConstraint("material_id", "version", name=op.f("uq_bom_material_id_version")),
    )
    with op.batch_alter_table("bom", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_bom_material_id"), ["material_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_bom_site_id"), ["site_id"], unique=False)

    with op.batch_alter_table("bom_line", schema=None) as batch_op:
        batch_op.add_column(sa.Column("bom_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("operation_sequence", sa.Integer(), nullable=True))

    # Move each routing version's BOM lines to a BOM version of the same number.
    conn = op.get_bind()
    routing_ids = conn.execute(sa.select(bom_line.c.routing_id).distinct()).scalars().all()
    for routing_id in routing_ids:
        source = conn.execute(sa.select(routing).where(routing.c.id == routing_id)).one()
        bom_id = uuid.uuid4()
        conn.execute(
            bom.insert().values(
                id=bom_id,
                site_id=source.site_id,
                material_id=source.material_id,
                version=source.version,
                status=source.status,
                notes=source.notes,
                validated_at=source.validated_at,
                validated_by_id=source.validated_by_id,
                created_at=source.created_at,
                updated_at=source.updated_at,
            )
        )
        conn.execute(
            bom_line.update().where(bom_line.c.routing_id == routing_id).values(bom_id=bom_id)
        )
    sequences = conn.execute(
        sa.select(bom_line.c.id, routing_operation.c.sequence).join(
            routing_operation, routing_operation.c.id == bom_line.c.operation_id
        )
    ).all()
    for line_id, sequence in sequences:
        conn.execute(
            bom_line.update().where(bom_line.c.id == line_id).values(operation_sequence=sequence)
        )

    with op.batch_alter_table("bom_line", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_bom_line_routing_id_routing"), type_="foreignkey")
        batch_op.drop_constraint(
            batch_op.f("fk_bom_line_operation_id_routing_operation"), type_="foreignkey"
        )
        batch_op.drop_constraint(batch_op.f("uq_bom_line_routing_id_component_id"), type_="unique")
        batch_op.drop_index(batch_op.f("ix_bom_line_routing_id"))
        batch_op.drop_column("routing_id")
        batch_op.drop_column("operation_id")
        batch_op.alter_column("bom_id", existing_type=sa.Uuid(), nullable=False)
        batch_op.create_index(batch_op.f("ix_bom_line_bom_id"), ["bom_id"], unique=False)
        batch_op.create_unique_constraint(
            batch_op.f("uq_bom_line_bom_id_component_id"), ["bom_id", "component_id"]
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_bom_line_bom_id_bom"), "bom", ["bom_id"], ["id"], ondelete="CASCADE"
        )


def downgrade() -> None:
    with op.batch_alter_table("bom_line", schema=None) as batch_op:
        batch_op.add_column(sa.Column("routing_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("operation_id", sa.Uuid(), nullable=True))

    # Attach BOM lines back to the routing version with the same number, if any.
    conn = op.get_bind()
    for b in conn.execute(sa.select(bom)).all():
        routing_id = conn.execute(
            sa.select(routing.c.id).where(
                routing.c.material_id == b.material_id, routing.c.version == b.version
            )
        ).scalar()
        if routing_id is None:
            conn.execute(bom_line.delete().where(bom_line.c.bom_id == b.id))
            continue
        conn.execute(
            bom_line.update().where(bom_line.c.bom_id == b.id).values(routing_id=routing_id)
        )
        for line in conn.execute(
            sa.select(bom_line.c.id, bom_line.c.operation_sequence).where(bom_line.c.bom_id == b.id)
        ).all():
            operation_id = conn.execute(
                sa.select(routing_operation.c.id).where(
                    routing_operation.c.routing_id == routing_id,
                    routing_operation.c.sequence == line.operation_sequence,
                )
            ).scalar()
            conn.execute(
                bom_line.update().where(bom_line.c.id == line.id).values(operation_id=operation_id)
            )

    with op.batch_alter_table("bom_line", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_bom_line_bom_id_bom"), type_="foreignkey")
        batch_op.drop_constraint(batch_op.f("uq_bom_line_bom_id_component_id"), type_="unique")
        batch_op.drop_index(batch_op.f("ix_bom_line_bom_id"))
        batch_op.drop_column("operation_sequence")
        batch_op.drop_column("bom_id")
        batch_op.alter_column("routing_id", existing_type=sa.Uuid(), nullable=False)
        batch_op.create_index(batch_op.f("ix_bom_line_routing_id"), ["routing_id"], unique=False)
        batch_op.create_unique_constraint(
            batch_op.f("uq_bom_line_routing_id_component_id"), ["routing_id", "component_id"]
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_bom_line_routing_id_routing"),
            "routing",
            ["routing_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_bom_line_operation_id_routing_operation"),
            "routing_operation",
            ["operation_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("bom", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_bom_site_id"))
        batch_op.drop_index(batch_op.f("ix_bom_material_id"))
    op.drop_table("bom")
