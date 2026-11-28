from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_ok():
    with patch("app.main.get_conn") as mock_conn:
        mock_conn.return_value.__enter__.return_value.execute.return_value = None
        r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_db_down():
    with patch("app.main.get_conn", side_effect=RuntimeError("down")):
        r = client.get("/health")
    assert r.status_code == 503
