import pytest
from fastapi import HTTPException

from app.config import settings
from app.api.routes import settings as settings_routes


@pytest.mark.asyncio
async def test_settings_save_merges_blank_fields_and_never_writes_env(monkeypatch):
    from app.services import angel_live_feed, angel_one

    initial = {
        "angel_api_key": "old-api-key",
        "angel_client_id": "client-123",
        "angel_password": "old-password",
        "angel_totp_secret": "old-totp",
    }
    for field, value in initial.items():
        monkeypatch.setattr(settings, field, value)

    class Store:
        saved = None

        def save(self, credentials):
            self.saved = dict(credentials)

    store = Store()

    class Feed:
        def stop(self):
            return True

    class Session:
        invalidated = False

        async def apply_credential_change(self, credentials, persist):
            persist()
            self.invalidated = True
            for field, value in credentials.items():
                setattr(settings, field, value)

    feed = Feed()
    session = Session()
    monkeypatch.setattr(settings_routes, "default_angel_credential_store", lambda: store)
    monkeypatch.setattr(angel_live_feed, "angel_live_feed", feed)
    monkeypatch.setattr(angel_one, "angel_session", session)

    response = await settings_routes.save_angel_creds(
        settings_routes.AngelCredsPayload(angel_api_key="new-api-key")
    )

    expected = dict(initial, angel_api_key="new-api-key")
    assert store.saved == expected
    assert response == {"status": "saved", "keys": ["angel_api_key"]}
    assert session.invalidated is True
    assert settings.angel_api_key == "new-api-key"
    assert settings.angel_password == "old-password"


@pytest.mark.asyncio
async def test_settings_save_requires_complete_effective_credentials(monkeypatch):
    for field in (
        "angel_api_key",
        "angel_client_id",
        "angel_password",
        "angel_totp_secret",
    ):
        monkeypatch.setattr(settings, field, None)

    with pytest.raises(HTTPException) as exc:
        await settings_routes.save_angel_creds(
            settings_routes.AngelCredsPayload(angel_api_key="new-api-key")
        )

    assert exc.value.status_code == 400
