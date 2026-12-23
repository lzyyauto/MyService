"""为历史 Alembic 链路补齐未版本化的 ``users`` 基表。

项目最早的数据库由 ``Base.metadata.create_all`` 初始化，之后才开始记录 Alembic
migration。因此历史 revision 会引用 ``users.id``，但仓库内没有创建 ``users`` 的
初始 migration。这个小型、幂等的兼容步骤只在该表缺失时创建它；绝不执行完整的
``create_all``，也不会修改已有用户数据或替代后续 Alembic migration。
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import URL

from app.core.config import settings
from app.models.user import User


def _database_url() -> URL:
    return settings.database_url


def ensure_legacy_users_table() -> None:
    """仅在空库缺少 ``users`` 时创建历史迁移所依赖的基础表。"""
    engine = create_engine(_database_url())
    try:
        User.__table__.create(bind=engine, checkfirst=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    ensure_legacy_users_table()
