"""Zube 设备公开上报与下发接口，不要求鉴权。"""

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError

from app.core.config import settings
from app.schemas.zube import (
    ZubeCommandRequest,
    ZubeReportRequest,
    ZubeReportResponse,
)
from app.services.zube import (
    MAX_COMMAND_BODY_BYTES,
    MAX_POLL_RESPONSE_BYTES,
    MAX_REPORT_BODY_BYTES,
    ImageAssetError,
    ImageNotFound,
    MessageKeyNotFound,
    MessageTableError,
    device_state_file,
    load_device_state,
    load_message,
    load_named_image,
    normalize_message,
    record_report,
    select_command,
)

logger = logging.getLogger(__name__)
from app.services.zube_admin import (
    FeedEvaluateError,
    evaluate_feed,
    load_feeds,
)
from app.services.zube_board import BoardUnavailable, get_board_image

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
        state_dir=Path(settings.ZUBE_STATE_PATH),
    )
    return ZubeReportResponse()


@router.post(
    "/commands",
    summary="返回 Zube 设备待处理的下发指令批次",
    description=(
        "公开接口，不要求鉴权。读取 ZUBE_COMMAND_PATH 指向的 JSON 数组，"
        "按 device_id 定向（不指定则面向所有设备）返回 rev 大于设备已处理版本的最小 rev 批次，"
        "统一以 commands 数组返回；容量已满的新增批次会被跳过。"
        "没有指令或指令文件异常时返回 200 和空指令。"
    ),
)
async def poll_commands(request: Request) -> dict[str, Any]:
    payload = await _read_json_object(request, MAX_COMMAND_BODY_BYTES)
    try:
        command_request = ZubeCommandRequest.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=_validation_detail(error))

    state_dir = Path(settings.ZUBE_STATE_PATH)
    device = load_device_state(device_state_file(state_dir, command_request.device_id))
    selected = select_command(
        Path(settings.ZUBE_COMMAND_PATH),
        command_request.device_id,
        command_request.rev,
        device,
    )
    if selected is None:
        return {"ok": True, "command": None}
    rev, commands = selected
    response = {"ok": True, "rev": rev, "commands": commands}
    encoded = json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_POLL_RESPONSE_BYTES:
        logger.error("Zube 下发响应超过 %s 字节，本次返回空指令（device=%s）", MAX_POLL_RESPONSE_BYTES, command_request.device_id)
        return {"ok": True, "command": None}
    return response


_NO_STORE = {"Cache-Control": "no-store"}

_MESSAGE_SUMMARY = "按编号返回 Zube 请求页文字"
_MESSAGE_DESCRIPTION = (
    "公开接口，不要求鉴权。每次请求读取 ZUBE_MESSAGE_PATH 指向的 JSON 文案表，"
    "按字符串编号精确匹配并返回 {\"message\": \"...\"}。"
    "编号不存在返回 404；文案表缺失或无效返回 503。"
)
_IMAGE_SUMMARY = "按名称返回 Zube 请求页图片"
_IMAGE_DESCRIPTION = (
    "公开接口，不要求鉴权。每次请求从 ZUBE_IMAGE_DIR 读取指定文件名对应的图片，"
    "直接返回完整图片二进制并设置对应 Content-Type。"
    "文件不存在或名称无效返回 404；文件超限或格式不受支持返回 503。"
)
_BOARD_SUMMARY = "返回 Zube 请求页留言板图片"
_BOARD_DESCRIPTION = (
    "公开接口，不要求鉴权。按 ZUBE_BOARD_REFRESH_SECONDS 间隔读取 "
    "ZUBE_BOARD_PATH 指向的留言板 JSON，内容变化时绘制 240×240 PNG；"
    "内容未变化时复用缓存。留言板不可用时返回 503。"
)


def _message_response(key: str, method: str) -> Response:
    try:
        text = load_message(Path(settings.ZUBE_MESSAGE_PATH), key)
    except MessageKeyNotFound:
        raise HTTPException(
            status_code=404,
            detail="文案编号不存在",
            headers=_NO_STORE,
        )
    except MessageTableError:
        raise HTTPException(
            status_code=503,
            detail="文案暂不可用",
            headers=_NO_STORE,
        )

    payload = json.dumps(
        {"message": normalize_message(text)},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    media_type = "application/json; charset=utf-8"
    headers = {**_NO_STORE, "Content-Length": str(len(payload))}
    if method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=headers)
    return Response(content=payload, media_type=media_type, headers=headers)


def _image_response(name: str, method: str) -> Response:
    try:
        data, media_type = load_named_image(Path(settings.ZUBE_IMAGE_DIR), name)
    except ImageNotFound:
        raise HTTPException(
            status_code=404,
            detail="图片不存在",
            headers=_NO_STORE,
        )
    except ImageAssetError:
        raise HTTPException(
            status_code=503,
            detail="图片暂不可用",
            headers=_NO_STORE,
        )

    headers = {**_NO_STORE, "Content-Length": str(len(data))}
    if method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=headers)
    return Response(content=data, media_type=media_type, headers=headers)


def _board_response(method: str) -> Response:
    try:
        data = get_board_image(
            Path(settings.ZUBE_BOARD_PATH),
            refresh_seconds=settings.ZUBE_BOARD_REFRESH_SECONDS,
            font_path=settings.ZUBE_BOARD_FONT_PATH,
        )
    except BoardUnavailable:
        raise HTTPException(
            status_code=503,
            detail="留言板暂不可用",
            headers=_NO_STORE,
        )

    media_type = "image/png"
    headers = {**_NO_STORE, "Content-Length": str(len(data))}
    if method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=headers)
    return Response(content=data, media_type=media_type, headers=headers)


@router.get(
    "/message/{key}",
    summary=_MESSAGE_SUMMARY,
    description=_MESSAGE_DESCRIPTION,
)
@router.post(
    "/message/{key}",
    summary=_MESSAGE_SUMMARY,
    description=_MESSAGE_DESCRIPTION,
)
def message(key: str, request: Request) -> Response:
    return _message_response(key, request.method)


@router.head("/message/{key}", include_in_schema=False)
def message_head(key: str) -> Response:
    return _message_response(key, "HEAD")


@router.get(
    "/image/{name}",
    summary=_IMAGE_SUMMARY,
    description=_IMAGE_DESCRIPTION,
)
@router.post(
    "/image/{name}",
    summary=_IMAGE_SUMMARY,
    description=_IMAGE_DESCRIPTION,
)
def image(name: str, request: Request) -> Response:
    return _image_response(name, request.method)


@router.head("/image/{name}", include_in_schema=False)
def image_head(name: str) -> Response:
    return _image_response(name, "HEAD")


@router.get(
    "/board",
    summary=_BOARD_SUMMARY,
    description=_BOARD_DESCRIPTION,
)
@router.post(
    "/board",
    summary=_BOARD_SUMMARY,
    description=_BOARD_DESCRIPTION,
)
def board(request: Request) -> Response:
    return _board_response(request.method)


@router.head("/board", include_in_schema=False)
def board_head() -> Response:
    return _board_response("HEAD")


@router.get(
    "/feed/{slug}",
    summary="按标识返回自定义内容源（240×240 图片或文字 JSON）",
    description="公开接口，不要求鉴权。按管理页面配置的内容源实时求值，返回 PNG 图片或 message JSON。",
)
@router.post("/feed/{slug}", include_in_schema=False)
@router.head("/feed/{slug}", include_in_schema=False)
def feed(slug: str, request: Request) -> Response:
    try:
        items = load_feeds(Path(settings.ZUBE_FEEDS_PATH))
    except Exception:
        raise HTTPException(status_code=503, detail="内容源配置不可用", headers=_NO_STORE)
    item = next((entry for entry in items if entry.get("slug") == slug), None)
    if item is None:
        raise HTTPException(status_code=404, detail="内容源不存在", headers=_NO_STORE)
    try:
        media_type, data = evaluate_feed(item, font_path=settings.ZUBE_BOARD_FONT_PATH)
    except FeedEvaluateError as error:
        raise HTTPException(status_code=503, detail=str(error), headers=_NO_STORE)
    headers = {**_NO_STORE, "Content-Length": str(len(data))}
    if request.method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=headers)
    return Response(content=data, media_type=media_type, headers=headers)
