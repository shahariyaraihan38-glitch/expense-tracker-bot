from fastapi.testclient import TestClient

from app.bot import build_bot, build_dispatcher
from app.config import Settings, normalize_database_url
from app.main import create_app


def test_health_endpoint(db):
    app = create_app(Settings(bot_token=""), db=db)
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_dispatcher_builds_with_dummy_token(db):
    bot = build_bot("123456789:AAE-dummy-token-for-tests-only-000000")
    dp = build_dispatcher(db)
    assert bot is not None
    assert dp is not None


def test_database_url_normalization():
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql://u:p@h/db"
    assert normalize_database_url("postgresql://u:p@h/db") == "postgresql://u:p@h/db"
    assert normalize_database_url("sqlite:///./x.db") == "sqlite:///./x.db"
