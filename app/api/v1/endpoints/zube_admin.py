"""Zube 管理页面后端接口，无鉴权，仅限受控内网使用。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.core.config import settings
from app.services.zube_admin import (
    AdminStorageError,
    FeedEvaluateError,
    FeedNotFound,
    FeedValidationError,
    append_command_batch,
    compute_next_rev,
    create_feed,
    delete_command_rev,
    delete_feed,
    delete_message,
    evaluate_feed,
    list_command_entries,
    list_devices,
    load_board_for_admin,
    load_feeds,
    normalize_feed,
    save_board,
    save_message,
    update_feed,
)

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > 128 * 1024:
        raise HTTPException(status_code=413, detail="请求体过大")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=422, detail="请求体不是合法 JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请求体必须是 JSON 对象")
    return payload


def _feeds_path() -> Path:
    return Path(settings.ZUBE_FEEDS_PATH)


def _command_path() -> Path:
    return Path(settings.ZUBE_COMMAND_PATH)


def _state_dir() -> Path:
    return Path(settings.ZUBE_STATE_PATH)


@router.get("/overview", summary="获取 Zube 管理总览数据")
def overview() -> dict[str, Any]:
    try:
        return {
            "devices": list_devices(_state_dir()),
            "entries": list_command_entries(_command_path()),
            "nextRev": compute_next_rev(_command_path(), _state_dir()),
            "feeds": load_feeds(_feeds_path()),
            "board": load_board_for_admin(Path(settings.ZUBE_BOARD_PATH)),
            "messages": _read_messages_table(),
        }
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error), headers=_NO_STORE)


def _read_messages_table() -> dict[str, str]:
    path = Path(settings.ZUBE_MESSAGE_PATH)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as error:
        raise HTTPException(status_code=503, detail="文案表文件损坏，请手动检查 messages.json") from error
    if not isinstance(raw, dict) or not all(isinstance(v, str) for v in raw.values()):
        raise HTTPException(status_code=503, detail="文案表结构无效（应为 编号->字符串 的对象）")
    return dict(sorted(raw.items()))


@router.get("/messages", summary="获取编号文案表")
def get_messages() -> dict[str, Any]:
    return {"messages": _read_messages_table()}


@router.put("/messages/{key}", summary="新增或修改编号文案")
async def put_message(key: str, request: Request) -> dict[str, Any]:
    payload = await _json_body(request)
    try:
        save_message(Path(settings.ZUBE_MESSAGE_PATH), key, payload.get("text", ""))
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"messages": _read_messages_table()}


@router.delete("/messages/{key}", summary="删除编号文案")
def remove_message(key: str) -> dict[str, Any]:
    try:
        delete_message(Path(settings.ZUBE_MESSAGE_PATH), key)
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except FeedNotFound:
        raise HTTPException(status_code=404, detail="编号不存在")
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"messages": _read_messages_table()}


@router.get("/board", summary="获取留言板配置")
def get_board_config() -> dict[str, Any]:
    return load_board_for_admin(Path(settings.ZUBE_BOARD_PATH))


@router.put("/board", summary="保存留言板配置并立即刷新图片")
async def put_board(request: Request) -> dict[str, Any]:
    payload = await _json_body(request)
    try:
        board = save_board(
            Path(settings.ZUBE_BOARD_PATH),
            payload,
            font_path=settings.ZUBE_BOARD_FONT_PATH,
        )
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    except Exception as error:  # noqa: BLE001 - 绘制失败
        raise HTTPException(status_code=503, detail=f"留言板保存失败：{error}") from error
    return {"board": board, "imageUrl": "/api/zube/board"}


@router.get("/feeds", summary="获取自定义内容源列表")
def get_feeds() -> dict[str, Any]:
    try:
        return {"feeds": load_feeds(_feeds_path())}
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))


@router.post("/feeds", summary="新建自定义内容源", status_code=201)
async def post_feed(request: Request) -> dict[str, Any]:
    payload = await _json_body(request)
    try:
        feed = create_feed(_feeds_path(), payload)
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"feed": feed}


@router.post("/feeds/preview", summary="预览内容源输出（无需先保存）")
async def preview_feed(request: Request) -> Response:
    payload = await _json_body(request)
    existing = load_feeds(_feeds_path())
    incoming_slug = payload.get("slug")
    existing_slugs = {item["slug"] for item in existing if item["slug"] != incoming_slug}
    try:
        feed = normalize_feed(payload, existing_slugs=existing_slugs, default_tag=1)
        content_type, data = evaluate_feed(feed, font_path=settings.ZUBE_BOARD_FONT_PATH)
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error), headers=_NO_STORE)
    except FeedEvaluateError as error:
        raise HTTPException(status_code=503, detail=str(error), headers=_NO_STORE)
    return Response(
        content=data,
        media_type=content_type,
        headers={**_NO_STORE, "Content-Length": str(len(data))},
    )


@router.put("/feeds/{slug}", summary="更新自定义内容源")
async def put_feed(slug: str, request: Request) -> dict[str, Any]:
    payload = await _json_body(request)
    try:
        feed = update_feed(_feeds_path(), slug, payload)
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except FeedNotFound:
        raise HTTPException(status_code=404, detail="内容源不存在")
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"feed": feed}


@router.delete("/feeds/{slug}", summary="删除自定义内容源")
def remove_feed(slug: str) -> dict[str, Any]:
    try:
        delete_feed(_feeds_path(), slug)
    except FeedNotFound:
        raise HTTPException(status_code=404, detail="内容源不存在")
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"ok": True}


@router.get("/commands", summary="获取指令批次与下一个可用 rev")
def get_commands() -> dict[str, Any]:
    try:
        return {
            "entries": list_command_entries(_command_path()),
            "nextRev": compute_next_rev(_command_path(), _state_dir()),
        }
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))


@router.post("/commands", summary="追加下发指令批次（自动分配 rev）", status_code=201)
async def post_commands(request: Request) -> dict[str, Any]:
    payload = await _json_body(request)
    try:
        created = append_command_batch(_command_path(), payload, state_dir=_state_dir())
    except FeedValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"created": created, "nextRev": compute_next_rev(_command_path(), _state_dir())}


@router.delete("/commands/{rev}", summary="删除指定 rev 的指令批次")
def remove_commands(rev: int) -> dict[str, Any]:
    try:
        removed = delete_command_rev(_command_path(), rev)
    except FeedNotFound:
        raise HTTPException(status_code=404, detail="该 rev 批次不存在")
    except AdminStorageError as error:
        raise HTTPException(status_code=503, detail=str(error))
    return {"removed": removed}
