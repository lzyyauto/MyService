"""仅用合成配置展开生产定义，不启动生产实例，不读取本地 .env。"""
import json
import os
import subprocess

import pytest

pytestmark = pytest.mark.functional


@pytest.mark.parametrize("external", [True, False])
def test_compose_role_environment_and_mounts(external):
    name = "docker-compose.external-postgres.yml" if external else "docker-compose.yml"
    env = {k: os.environ[k] for k in ("PATH", "HOME", "DOCKER_CONFIG") if k in os.environ}
    env.update(POSTGRES_HOST="pg.invalid", POSTGRES_PORT="6543", POSTGRES_DB="unit",
               POSTGRES_USER="unit", POSTGRES_PASSWORD="test-only", NOTION_TOKEN="test-only",
               MYSERVICE_DATA_DIR="/old-data", WEB_DATA_DIR="/web-data",
               MYSERVICE_PORT="28080", FRONTEND_PORT="28081", PORT="8100")
    raw = subprocess.check_output(
        ["docker", "compose", "--env-file", os.devnull, "-f", name, "config", "--format", "json"],
        env=env,
    )
    services = json.loads(raw)["services"]
    assert set(services) == {"web", "migrate", "notion-delivery", "frontend"} | (set() if external else {"db"})
    assert set(services["migrate"]["environment"]) == {
        "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "POSTGRES_PORT", "POSTGRES_HOST",
    }
    for role in ("migrate", "web", "notion-delivery"):
        values = services[role]["environment"]
        assert values["POSTGRES_HOST"] == ("pg.invalid" if external else "db")
        assert values["POSTGRES_PORT"] == ("6543" if external else "5432")
        assert "WEB_DATA_DIR" not in values
    assert "NOTION_SLEEP_DATABASE_ID" not in services["notion-delivery"]["environment"]
    assert set(services["frontend"]["environment"]) == {"BACKEND_UPSTREAM", "NGINX_ENVSUBST_FILTER"}
    assert services["web"]["volumes"][0]["source"] == "/web-data"
    assert [p["published"] for p in services["web"]["ports"]] == ["28080" if external else "8100"]
    assert services["frontend"]["ports"][0]["published"] == "28081"
    for name in ("web", "notion-delivery"):
        assert services[name]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
