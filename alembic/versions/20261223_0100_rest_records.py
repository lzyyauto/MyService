"""将历史上由 Web 创建的休息表纳入迁移，已有数据原地保留。"""
from alembic import op
import sqlalchemy as sa

revision = "20261223_rest"
down_revision = "20261002_feishu"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    columns = [
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("rest_type", sa.Integer(), nullable=False),
        sa.Column("rest_time", sa.BigInteger(), nullable=False),
        sa.Column("month_str", sa.String(), nullable=False),
        sa.Column("wifi_name", sa.String()),
        sa.Column("latitude", sa.Float()),
        sa.Column("longitude", sa.Float()),
        sa.Column("city", sa.String()),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    ]
    if inspector.has_table("rest_records"):
        actual = {c["name"]: c for c in inspector.get_columns("rest_records")}
        mismatches = [
            c.name for c in columns if c.name not in actual
            or not isinstance(actual[c.name]["type"], type(c.type))
            or actual[c.name]["nullable"] != c.nullable
        ]
        if mismatches or inspector.get_pk_constraint("rest_records")["constrained_columns"] != ["id"]:
            raise RuntimeError(f"请人工核对 rest_records 主键及列定义 {mismatches}")
    else:
        op.create_table("rest_records", *columns)
    op.create_index("ix_rest_user_time_id", "rest_records", ["user_id", "rest_time", "id"])
    op.create_index("ix_sport_user_day_time_id", "sport_record",
                    ["user_id", "occurred_on", "occurred_at", "id"])


def downgrade():
    # 表可能在升级前已经存在，任何回退都不得删除用户数据。
    op.drop_index("ix_sport_user_day_time_id", table_name="sport_record")
    op.drop_index("ix_rest_user_time_id", table_name="rest_records")
