"""Zube 设备远程上报与下发接口的请求 Schema。"""

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt

DEVICE_ID_PATTERN = r"^zube-[0-9a-f]{12}$"
FINGERPRINT_PATTERN = r"^[0-9a-fA-F]{8}$"


class ZubeWifi(BaseModel):
    model_config = ConfigDict(extra="allow")

    ssid: Optional[str] = None
    rssi: Optional[float] = None
    ip: Optional[str] = None


class ZubeSys(BaseModel):
    model_config = ConfigDict(extra="allow")

    heap: Optional[float] = None
    psram: Optional[float] = None
    imu: Optional[bool] = None
    storage: Optional[bool] = None


class ZubeDisplay(BaseModel):
    model_config = ConfigDict(extra="allow")

    active: Optional[StrictInt] = None
    view: Optional[StrictInt] = Field(default=None, ge=1, le=8)


class ZubeLastCommand(BaseModel):
    model_config = ConfigDict(extra="allow")

    rev: Optional[StrictInt] = Field(default=None, ge=0)
    ok: Optional[bool] = None
    error: Optional[str] = None


class ZubeRemote(BaseModel):
    model_config = ConfigDict(extra="allow")

    rev: Optional[StrictInt] = Field(default=None, ge=0)
    last_command: Optional[ZubeLastCommand] = None
    pages: Optional[StrictInt] = Field(default=None, ge=0)
    max_pages: Optional[StrictInt] = Field(default=None, ge=0)
    total_pages: Optional[StrictInt] = Field(default=None, ge=0)
    max_total_pages: Optional[StrictInt] = Field(default=None, ge=0)
    full: Optional[bool] = None
    can_add: Optional[bool] = None
    full_reason: Optional[str] = None


class ZubePage(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: StrictInt
    type: Literal["status", "weather", "image", "request", "clock"]
    enabled: bool
    name: str
    tag: StrictInt = Field(default=0, ge=0, le=255)


class ZubeReportRequest(BaseModel):
    """完整上报或心跳请求。

    除 device_id、fingerprint 外均允许缺省；pages 在完整上报中也是可选的。
    未识别的字段保留，便于固件后续扩展。
    """

    model_config = ConfigDict(extra="allow")

    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN)
    name: Optional[str] = None
    fw: Optional[str] = None
    fingerprint: str = Field(..., pattern=FINGERPRINT_PATTERN)
    heartbeat: bool = False
    uptime: Optional[float] = Field(default=None, ge=0)
    wifi: Optional[ZubeWifi] = None
    sys: Optional[ZubeSys] = None
    display: Optional[ZubeDisplay] = None
    pages: Optional[list[ZubePage]] = None
    remote: Optional[ZubeRemote] = None
    # 心跳使用顶层 rev/last_command，完整上报使用 remote 内的同名字段。
    rev: Optional[StrictInt] = Field(default=None, ge=0)
    last_command: Optional[ZubeLastCommand] = None


class ZubeCommandRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN)
    fw: Optional[str] = None
    rev: StrictInt = Field(..., ge=0)


class ZubeReportResponse(BaseModel):
    ok: bool = True


class ZubeCommandResponse(BaseModel):
    ok: bool = True
    rev: Optional[int] = None
    command: Optional[dict[str, Any]] = None
