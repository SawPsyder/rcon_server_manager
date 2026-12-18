import pytest
from sqlalchemy.engine import make_url

from app.config import Settings, get_settings
from app.main import _on_startup


@pytest.mark.parametrize(
    "secret", [" ", "change-me", "dev-secret-change-me", "change-me-to-a-long-random-string"]
)
def test_startup_rejects_placeholder_signing_keys(monkeypatch, secret):
    monkeypatch.setattr(get_settings(), "secret_key", secret)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        _on_startup()


def test_postgres_credentials_preserve_spaces_and_reserved_characters():
    settings = Settings(
        database_url="", postgres_host="db", postgres_user="a b", postgres_password="p +@:/%"
    )
    url = make_url(settings.resolved_database_url)
    assert url.username == settings.postgres_user
    assert url.password == settings.postgres_password
