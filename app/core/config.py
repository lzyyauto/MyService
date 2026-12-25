"""应用只读取运行参数。Compose 专用变量由部署层处理。"""
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

_COMPOSE_KEYS = set("""
MYSERVICE_BACKEND_IMAGE MYSERVICE_FRONTEND_IMAGE MYSERVICE_IMAGE_TAG
MYSERVICE_DATA_DIR WEB_DATA_DIR MYSERVICE_PORT FRONTEND_PORT PORT
""".split())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8", case_sensitive=True, hide_input_in_errors=True,
    )
    POSTGRES_USER: str = ""
    POSTGRES_PASSWORD: str = Field(default="", repr=False, exclude=True)
    POSTGRES_DB: str = ""
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    DATABASE_URL: str | None = Field(default=None, repr=False, exclude=True)

    NOTION_TOKEN: str | None = Field(default=None, repr=False, exclude=True)
    NOTION_SLEEP_DATABASE_ID: str | None = None
    NOTION_WAKE_DATABASE_ID: str | None = None
    NOTION_DELIVERY_POLL_INTERVAL_SECONDS: int = Field(default=5, gt=0)
    NOTION_DELIVERY_RETRY_DELAY_SECONDS: int = Field(default=30, gt=0)
    NOTION_DELIVERY_LEASE_SECONDS: int = Field(default=300, gt=0)
    BARK_BASE_URL: str = "https://api.day.app"
    BARK_DEFAULT_DEVICE_KEY: str | None = Field(default=None, repr=False, exclude=True)

    ENABLE_PUBLIC_REQUEST_DUMP: bool = False
    ZUBE_STATE_PATH: str = "data/zube"
    ZUBE_COMMAND_PATH: str = "data/zube/commands.json"
    ZUBE_MESSAGE_PATH: str = "data/zube/messages.json"
    ZUBE_IMAGE_DIR: str = "data/images"
    ZUBE_BOARD_PATH: str = "data/zube/board.json"
    ZUBE_BOARD_REFRESH_SECONDS: int = Field(default=60, ge=0)
    ZUBE_BOARD_FONT_PATH: str | None = None
    ZUBE_FEEDS_PATH: str = "data/zube/feeds.json"

    @model_validator(mode="before")
    @classmethod
    def filter_deployment_keys(cls, values):
        return {k: v for k, v in values.items() if k not in _COMPOSE_KEYS}

    @model_validator(mode="after")
    def check_connection(self):
        if self.DATABASE_URL:
            if any(key.startswith("POSTGRES_") for key in self.model_fields_set):
                raise ValueError("DATABASE_URL 与 POSTGRES_* 只能配置一组")
            if self.database_url.get_backend_name() != "postgresql":
                raise ValueError("仅支持 PostgreSQL")
        else:
            for key in ("POSTGRES_HOST", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
                if not getattr(self, key):
                    raise ValueError(f"缺少 {key}")
        return self

    @property
    def database_url(self) -> URL:
        if self.DATABASE_URL:
            try:
                return make_url(self.DATABASE_URL)
            except Exception:
                raise ValueError("DATABASE_URL 格式错误") from None
        return URL.create(
            "postgresql+psycopg2", username=self.POSTGRES_USER, password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST, port=self.POSTGRES_PORT, database=self.POSTGRES_DB,
        )


settings = Settings()
