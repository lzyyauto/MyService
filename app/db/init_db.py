"""Web 启动只做结构检查。建表与升级由独立迁移入口负责。"""
from sqlalchemy import inspect

import app.models  # noqa: F401
from app.db.base_class import Base
from app.db.session import engine


def init_db() -> None:
    required = sorted(Base.metadata.tables)
    with engine.connect() as connection:
        actual = inspect(connection).get_multi_columns(filter_names=required)
        for name in required:
            columns = {c["name"] for c in actual.get((None, name), [])}
            missing = set(Base.metadata.tables[name].columns.keys()) - columns
            if missing:
                raise RuntimeError(f"{name} 缺少列 {sorted(missing)}，请检查迁移版本与历史表结构")
