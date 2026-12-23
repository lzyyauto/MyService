"""用隔离的会话和结构快照验证应用启动，禁止连接真实数据库。"""
import logging
import runpy
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, MetaData

from app import main
from app.db import init_db, session
from app.db.base_class import Base


def test_startup_serves_public_home_and_docs(monkeypatch):
    check = MagicMock()
    monkeypatch.setattr(main, "init_db", check)
    for name in ("uvicorn.access", "sqlalchemy.engine"):
        monkeypatch.setattr(logging.getLogger(name), "level", logging.INFO)

    with TestClient(main.create_app()) as client:
        check.assert_called_once_with()
        assert client.get("/").json() == {"message": "欢迎使用 Z 收集系统 API"}
        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "/api/v1/openapi.json" in docs.text
        assert client.get("/api/v1/openapi.json").json()["info"]["title"] == "Z 收集系统"
        assert logging.getLogger("sqlalchemy.engine").level == logging.WARNING


@pytest.mark.parametrize("missing", [None, "table", "column"])
def test_startup_requires_active_columns(monkeypatch, missing):
    columns = {
        (None, name): [{"name": col.name} for col in table.columns]
        for name, table in Base.metadata.tables.items()
    }
    if missing == "table":
        del columns[None, "users"]
    elif missing == "column":
        columns[None, "users"] = [c for c in columns[None, "users"] if c["name"] != "api_key"]

    engine, inspector = MagicMock(), MagicMock()
    inspector.get_multi_columns.return_value = columns
    monkeypatch.setattr(init_db, "engine", engine)
    monkeypatch.setattr(init_db, "inspect", lambda connection: inspector)
    if missing:
        with pytest.raises(RuntimeError, match="users 缺少列 .*api_key"):
            init_db.init_db()
    else:
        init_db.init_db()
    inspector.get_multi_columns.assert_called_once_with(filter_names=sorted(Base.metadata.tables))
    engine.connect.return_value.__exit__.assert_called_once()


def test_request_session_closes_on_error(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(session, "SessionLocal", lambda: db)
    dependency = session.get_db()
    assert next(dependency) is db
    with pytest.raises(ValueError, match="aborted"):
        dependency.throw(ValueError("aborted"))
    db.close.assert_called_once_with()


def test_default_table_name_uses_separate_metadata():
    class SampleRecord(Base):
        metadata = MetaData()
        id = Column(Integer, primary_key=True)

    assert SampleRecord.__table__.name == "samplerecord"
    assert "samplerecord" not in Base.metadata.tables


def test_migration_entrypoint_only_bootstraps_users():
    with patch("sqlalchemy.create_engine") as factory, patch("app.models.user.User.__table__.create") as create:
        runpy.run_path("app/db/migration_baseline.py", run_name="__main__")
    create.assert_called_once_with(bind=factory.return_value, checkfirst=True)
    factory.return_value.dispose.assert_called_once_with()
