from alembic import op
import sqlalchemy as sa


revision = "0001_campaigns"
down_revision = None


def upgrade():
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("remote_id", sa.Integer(), unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("countries", sa.JSON(), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
    )
    op.create_table(
        "streams",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id"), nullable=False),
        sa.Column("remote_id", sa.Integer(), unique=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("editable", sa.Boolean(), nullable=False),
        sa.Column("published", sa.JSON(), nullable=False),
        sa.Column("draft", sa.JSON()),
    )
    op.create_index("ix_streams_campaign_id", "streams", ["campaign_id"])


def downgrade():
    op.drop_table("streams")
    op.drop_table("campaigns")
