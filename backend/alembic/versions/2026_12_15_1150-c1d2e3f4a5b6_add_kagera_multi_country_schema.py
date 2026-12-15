"""add kagera multi-country schema

Revision ID: c1d2e3f4a5b6
Revises: b9e8d7c6f5a4
Create Date: 2026-12-15 11:50:00.000000

"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, None] = "b9e8d7c6f5a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Wetlands: waterbody_type + generic GEOMETRY(Geometry, 4326)
    op.add_column(
        "wetlands",
        sa.Column(
            "waterbody_type",
            sa.String(length=20),
            nullable=False,
            server_default="WETLAND",
        ),
    )
    op.execute(
        "ALTER TABLE wetlands "
        "ALTER COLUMN geom TYPE geometry(Geometry, 4326) "
        "USING geom::geometry(Geometry, 4326)"
    )

    # 2. Sites & SpatialBoundaries: canonical country column + index
    op.add_column(
        "sites",
        sa.Column("country", sa.String(length=50), nullable=True),
    )
    op.create_index("ix_sites_country", "sites", ["country"], unique=False)

    op.add_column(
        "spatial_boundaries",
        sa.Column("country", sa.String(length=50), nullable=True),
    )
    op.create_index(
        "ix_spatial_boundaries_country",
        "spatial_boundaries",
        ["country"],
        unique=False,
    )

    # 3. FormKoboSource: 3-to-1 Kobo asset mapping table
    op.create_table(
        "form_kobo_sources",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("form_id", sa.Integer(), nullable=False),
        sa.Column("kobo_asset_id", sa.String(length=255), nullable=False),
        sa.Column("country", sa.String(length=50), nullable=True),
        sa.Column(
            "basin_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column("label", sa.String(length=255), nullable=True),
        sa.Column(
            "field_map",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["form_id"], ["form.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["basin_id"], ["basins.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_form_kobo_sources_id",
        "form_kobo_sources",
        ["id"],
        unique=False,
    )
    op.create_index(
        "ix_form_kobo_sources_form_id",
        "form_kobo_sources",
        ["form_id"],
        unique=False,
    )
    op.create_index(
        "ix_form_kobo_sources_kobo_asset_id",
        "form_kobo_sources",
        ["kobo_asset_id"],
        unique=True,
    )
    op.create_index(
        "ix_form_kobo_sources_country",
        "form_kobo_sources",
        ["country"],
        unique=False,
    )

    # 4. WhatsAppSession: channel_number, country, backfill & unique key
    op.add_column(
        "whatsapp_sessions",
        sa.Column(
            "channel_number",
            sa.String(length=30),
            nullable=True,
            comment="Receiving Twilio WhatsApp To number",
        ),
    )
    op.add_column(
        "whatsapp_sessions",
        sa.Column(
            "country",
            sa.String(length=50),
            nullable=True,
            comment="Resolved country for this WhatsApp channel",
        ),
    )
    op.execute(
        "UPDATE whatsapp_sessions "
        "SET channel_number = 'legacy' "
        "WHERE channel_number IS NULL"
    )
    op.create_index(
        "ix_whatsapp_sessions_channel_number",
        "whatsapp_sessions",
        ["channel_number"],
        unique=False,
    )
    op.create_unique_constraint(
        "uq_whatsapp_sessions_phone_channel",
        "whatsapp_sessions",
        ["phone_number", "channel_number"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_whatsapp_sessions_phone_channel",
        "whatsapp_sessions",
        type_="unique",
    )
    op.drop_index(
        "ix_whatsapp_sessions_channel_number",
        table_name="whatsapp_sessions",
    )
    op.drop_column("whatsapp_sessions", "country")
    op.drop_column("whatsapp_sessions", "channel_number")

    op.drop_index(
        "ix_form_kobo_sources_country", table_name="form_kobo_sources"
    )
    op.drop_index(
        "ix_form_kobo_sources_kobo_asset_id", table_name="form_kobo_sources"
    )
    op.drop_index(
        "ix_form_kobo_sources_form_id", table_name="form_kobo_sources"
    )
    op.drop_index("ix_form_kobo_sources_id", table_name="form_kobo_sources")
    op.drop_table("form_kobo_sources")

    op.drop_index(
        "ix_spatial_boundaries_country", table_name="spatial_boundaries"
    )
    op.drop_column("spatial_boundaries", "country")

    op.drop_index("ix_sites_country", table_name="sites")
    op.drop_column("sites", "country")

    op.execute(
        "DELETE FROM wetlands "
        "WHERE GeometryType(geom) NOT IN ('POLYGON', 'MULTIPOLYGON')"
    )
    op.execute(
        "ALTER TABLE wetlands "
        "ALTER COLUMN geom TYPE geometry(MultiPolygon, 4326) "
        "USING ST_Multi(geom)::geometry(MultiPolygon, 4326)"
    )
    op.drop_column("wetlands", "waterbody_type")
