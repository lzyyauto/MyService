"""Zube 设备公开上报与下发接口，不要求鉴权。"""

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from app.core.config import settings
from app.schemas.zube import (
    ZubeCommandRequest,
    ZubeReportRequest,
    ZubeReportResponse,
)
from app.services.zube import (
    MAX_COMMAND_BODY_BYTES,
    MAX_REPORT_BODY_BYTES,
    record_report,
    select_command,
)

router = APIRouter()


async def _read_json_object(request: Request, limit_bytes: int) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > limit_bytes:
        raise HTTPException(status_code=413, detail="请求体过大")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=422, detail="请求体不是合法 JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请求体必须是 JSON 对象")
    return payload


def _validation_detail(error: ValidationError) -> list[dict[str, Any]]:
    """只返回字段位置和错误类型，不回显可能含敏感内容的输入值。"""
    return [
        {
            "loc": list(item.get("loc", ())),
            "msg": item.get("msg", ""),
            "type": item.get("type", ""),
        }
        for item in error.errors()
    ]


@router.post(
    "/report",
    response_model=ZubeReportResponse,
    summary="接收 Zube 设备完整上报或心跳",
    description="公开接口，不要求鉴权。完整上报保存设备快照；心跳只更新在线信息并保留上一次完整上报。",
)
async def report_device(request: Request) -> ZubeReportResponse:
    payload = await _read_json_object(request, MAX_REPORT_BODY_BYTES)
    try:
        report = ZubeReportRequest.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=_validation_detail(error))

    source_ip = request.client.host if request.client else None
    record_report(
        payload,
        source_ip=source_ip,
        state_path=Path(settings.ZUBE_STATE_PATH),
    )
    return ZubeReportResponse()


@router.post(
    "/commands",
    summary="返回 Zube 设备待处理的下发指令",
    description=(
        "公开接口，不要求鉴权。读取 ZUBE_COMMAND_PATH 指向的 JSON 文件，"
        "只返回 rev 大于设备已处理版本的最小 rev 指令；没有指令时返回 command=null。"
        "指令文件异常时只记录服务端日志，对外仍返回 200 和空指令。"
    ),
)
async def poll_commands(request: Request) -> dict[str, Any]:
    payload = await _read_json_object(request, MAX_COMMAND_BODY_BYTES)
    try:
        command_request = ZubeCommandRequest.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=_validation_detail(error))

    selected = select_command(
        Path(settings.ZUBE_COMMAND_PATH),
        command_request.rev,
    )
    if selected is None:
        return {"ok": True, "command": None}
    rev, command = selected
    return {"ok": True, "rev": rev, "command": command}
