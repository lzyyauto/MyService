import app.models  # noqa: F401
from app.db.base_class import Base


def test_only_active_models_are_registered() -> None:
    assert set(Base.metadata.tables) == {
        "sport_record",
        "notion_database_mappings",
        "notion_deliveries",
        "notion_ingest_events",
        "notion_select_option_mappings",
        "rest_records",
        "users",
    }
