from app.core.config import settings
from app.main import create_app


def test_only_active_http_routes_are_registered(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ENABLE_PUBLIC_REQUEST_DUMP", False)
    application = create_app()
    public_paths = {
        "/",
        "/api/v1/notion-ingest/",
        "/api/v1/notion-ingest/mappings",
        "/api/v1/notion-ingest/mappings/{database_id}",
        "/api/v1/rest-records/",
        "/api/v1/rest-records/annual-summary/{year}",
        "/api/v1/rest-records/annual-summary/{year}/table",
        "/api/v1/rest-records/sessions",
        "/api/v1/rest-records/sessions/{anchor_record_id}",
        "/api/v1/sport-records/",
        "/api/zube/board",
        "/api/zube/feed/{slug}",
        "/api/zube/admin/board",
        "/api/zube/admin/commands",
        "/api/zube/admin/commands/{rev}",
        "/api/zube/admin/feeds",
        "/api/zube/admin/feeds/{slug}",
        "/api/zube/admin/feeds/preview",
        "/api/zube/admin/messages",
        "/api/zube/admin/messages/{key}",
        "/api/zube/admin/overview",
        "/api/zube/commands",
        "/api/zube/image/{name}",
        "/api/zube/message/{key}",
        "/api/zube/report",
    }
    assert set(application.openapi()["paths"]) == public_paths
    assert {route.path for route in application.routes} == public_paths | {
        "/docs", "/redoc", "/api/v1/openapi.json",
    }


def test_public_request_dump_is_registered_only_when_enabled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ENABLE_PUBLIC_REQUEST_DUMP", True)

    enabled_app = create_app()

    assert "/api/v1/public-request-dump/" in {route.path for route in enabled_app.routes}
    assert "/api/v1/public-request-dump/" in enabled_app.openapi()["paths"]
