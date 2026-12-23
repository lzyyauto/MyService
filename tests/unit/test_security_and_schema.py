from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.security import get_current_user
from app.schemas.rest_record import RestRecordCreate, to_cn_timezone


def test_missing_credentials_returns_401() -> None:
    with pytest.raises(HTTPException) as error:
        get_current_user(credentials=None, db=MagicMock())

    assert error.value.status_code == 401


def test_valid_api_key_returns_user() -> None:
    user = SimpleNamespace(id="user-1")
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user

    result = get_current_user(
        credentials=SimpleNamespace(credentials="valid-key"),
        db=db,
    )

    assert result is user


def test_rest_type_rejects_out_of_range_values() -> None:
    with pytest.raises(ValidationError):
        RestRecordCreate(rest_type=2)


def test_timestamp_is_converted_to_china_timezone() -> None:
    converted = to_cn_timezone(0)

    assert converted.isoformat() == "1970-01-01T08:00:00+08:00"


def test_unknown_bearer_token_is_rejected():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    with pytest.raises(HTTPException) as error:
        get_current_user(credentials=SimpleNamespace(credentials="unknown-secret"), db=db)
    assert error.value.status_code == 401
    assert error.value.headers == {"WWW-Authenticate": "Bearer"}
    assert "unknown-secret" not in error.value.detail


def test_rest_response_round_trips_datetimes_and_epoch_seconds():
    from uuid import uuid4

    from app.schemas.rest_record import RestRecord, RestRecordInDB

    raw = dict(id=uuid4(), user_id="u", month_str="01月", rest_time=0,
               created_at=to_cn_timezone(60), updated_at=120)
    stored = RestRecordInDB(**raw)
    assert (stored.rest_time, stored.created_at, stored.updated_at) == (0, 60, 120)
    response = RestRecord(**raw)
    assert response.rest_time.isoformat() == "1970-01-01T08:00:00+08:00"
    assert response.created_at == raw["created_at"]
    assert response.model_dump(mode="json")["updated_at"] == "1970-01-01 08:02:00"
