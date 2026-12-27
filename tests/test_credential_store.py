import os

import pytest

from app.services.credential_store import (
    AngelCredentialStore,
    CredentialStoreError,
    CREDENTIAL_FIELDS,
)


def _credentials():
    return {
        "angel_api_key": "api-key-sensitive",
        "angel_client_id": "client-123",
        "angel_password": "password-sensitive",
        "angel_totp_secret": "totp-sensitive",
    }


def test_credential_store_round_trip_encrypts_values_and_sets_private_permissions(tmp_path):
    data_path = tmp_path / "data" / ".angel-credentials.enc"
    key_path = tmp_path / "home" / ".config" / "nifty-pro" / "angel-credentials.key"
    store = AngelCredentialStore(data_path, key_path)

    store.save(_credentials())

    ciphertext = data_path.read_bytes()
    assert b"api-key-sensitive" not in ciphertext
    assert b"password-sensitive" not in ciphertext
    assert store.load() == _credentials()

    if os.name == "posix":
        assert data_path.stat().st_mode & 0o777 == 0o600
        assert key_path.stat().st_mode & 0o777 == 0o600
        assert key_path.parent.stat().st_mode & 0o077 == 0


def test_credential_store_rejects_incomplete_payload(tmp_path):
    store = AngelCredentialStore(
        tmp_path / "data" / "credentials.enc",
        tmp_path / "home" / "credentials.key",
    )

    with pytest.raises(ValueError):
        store.save({"angel_api_key": "only-one-field"})


def test_credential_store_fails_closed_when_ciphertext_is_corrupted(tmp_path):
    data_path = tmp_path / "data" / "credentials.enc"
    key_path = tmp_path / "home" / "credentials.key"
    store = AngelCredentialStore(data_path, key_path)
    store.save(_credentials())
    data_path.write_bytes(b"not-valid-fernet-ciphertext")

    with pytest.raises(CredentialStoreError):
        store.load()


def test_missing_encryption_key_does_not_create_replacement_key(tmp_path):
    data_path = tmp_path / "data" / "credentials.enc"
    key_path = tmp_path / "home" / "credentials.key"
    store = AngelCredentialStore(data_path, key_path)
    store.save(_credentials())
    key_path.unlink()

    with pytest.raises(CredentialStoreError):
        store.load()

    assert not key_path.exists()
    assert data_path.exists()
