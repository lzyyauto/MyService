"""在加载应用前固定隔离配置，禁止读取开发者 .env 或调用真实服务。"""
import os
from unittest.mock import patch

from pydantic_settings import DotEnvSettingsSource

for key in list(os.environ):
    if key.startswith(("NOTION_", "BARK_", "ZUBE_", "POSTGRES_")) or key in (
        "DATABASE_URL", "ENABLE_PUBLIC_REQUEST_DUMP",
    ):
        os.environ.pop(key)
os.environ.update(POSTGRES_HOST="unit.invalid", POSTGRES_USER="unit",
                  POSTGRES_PASSWORD="unit", POSTGRES_DB="unit")

with patch.object(DotEnvSettingsSource, "_read_env_files", return_value={}):
    import app.core.config  # noqa: F401
