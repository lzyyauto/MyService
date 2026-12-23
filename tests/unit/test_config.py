from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_template_can_start_with_only_required_values(tmp_path, monkeypatch):
    for key in ("POSTGRES_USER", "POSTGRES_HOST", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        monkeypatch.delenv(key, raising=False)
    template = Path(".env.example").read_text()
    config = tmp_path / "service.env"
    config.write_text(template)
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        Settings(_env_file=config)
    password = "p@ss:word%/test#123"
    config.write_text(template.replace("POSTGRES_PASSWORD=", f"POSTGRES_PASSWORD='{password}'")
                      + "\nMYSERVICE_BACKEND_IMAGE=app\nMYSERVICE_IMAGE_TAG=test\nWEB_DATA_DIR=/data\n")
    settings = Settings(_env_file=config)
    assert settings.database_url.password == password
    assert not settings.ENABLE_PUBLIC_REQUEST_DUMP
    assert password not in repr(settings) and password not in str(settings.model_dump())
    assert "WEB_DATA_DIR" not in settings.model_dump()


def test_database_sources_cannot_conflict_and_password_is_hidden():
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, DATABASE_URL="postgresql://u:private@host/db")
    assert "只能配置一组" in str(exc.value)
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("key", ["POSTGRES_PASWORD", "COLLECTION_AI_API_KEY", "TG_SESSION"])
def test_unknown_and_retired_dotenv_keys_are_rejected(tmp_path, key):
    config = tmp_path / "bad.env"
    config.write_text(f"{key}=do-not-log\n")
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=config)
    assert key in str(exc.value) and "do-not-log" not in str(exc.value)


def test_invalid_polling_is_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, NOTION_DELIVERY_POLL_INTERVAL_SECONDS=0)


@pytest.mark.parametrize("url, message", [
    ("postgresql://u:private@db:5433/demo", None),
    ("sqlite:///private", "仅支持 PostgreSQL"),
    ("private", "DATABASE_URL 格式错误"),
])
def test_standalone_database_url(monkeypatch, url, message):
    for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_DB"):
        monkeypatch.delenv(key)
    if message:
        with pytest.raises(ValidationError, match=message) as error:
            Settings(_env_file=None, DATABASE_URL=url)
        assert "private" not in str(error.value)
    else:
        config = Settings(_env_file=None, DATABASE_URL=url)
        db = config.database_url
        assert (db.host, db.port, db.database, db.username) == ("db", 5433, "demo", "u")
        assert "private" not in repr(config)
