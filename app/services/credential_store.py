"""Encrypted, file-backed storage for Angel One credentials managed in Settings.

The encryption key is stored separately from the ciphertext with owner-only
permissions. This avoids plaintext credentials in .env, the application DB,
logs, API responses, and ordinary data-file backups.
"""
import json
import os
import tempfile
from pathlib import Path
from typing import Dict, Optional

from cryptography.fernet import Fernet, InvalidToken


CREDENTIAL_FIELDS = (
    "angel_api_key",
    "angel_client_id",
    "angel_password",
    "angel_totp_secret",
)


class CredentialStoreError(RuntimeError):
    """Raised when the encrypted credential store cannot be read or written."""


class AngelCredentialStore:
    def __init__(self, data_path: Path, key_path: Optional[Path] = None):
        self.data_path = Path(data_path)
        self.key_path = Path(key_path) if key_path else (
            Path.home() / ".config" / "nifty-pro" / "angel-credentials.key"
        )

    def _fernet(self, create: bool = True) -> Fernet:
        self.key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.key_path.parent, 0o700)
        except OSError:
            pass

        if not create and not self.key_path.exists():
            raise CredentialStoreError("Credential encryption key is missing")

        try:
            fd = os.open(
                str(self.key_path),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError:
            pass
        else:
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(Fernet.generate_key())
                    handle.flush()
                    os.fsync(handle.fileno())
            except Exception:
                try:
                    self.key_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

        try:
            os.chmod(self.key_path, 0o600)
            key = self.key_path.read_bytes()
            return Fernet(key)
        except Exception as exc:
            raise CredentialStoreError("Credential encryption key is unavailable") from exc

    def load(self) -> Optional[Dict[str, str]]:
        if not self.data_path.exists():
            return None
        try:
            encrypted = self.data_path.read_bytes()
            payload = json.loads(self._fernet(create=False).decrypt(encrypted).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Invalid credential payload")
            result = {
                field: payload.get(field)
                for field in CREDENTIAL_FIELDS
                if isinstance(payload.get(field), str) and payload.get(field)
            }
            if set(result) != set(CREDENTIAL_FIELDS):
                raise ValueError("Stored credential set is incomplete")
            return result
        except (InvalidToken, UnicodeDecodeError, ValueError, OSError) as exc:
            raise CredentialStoreError("Stored Angel One credentials cannot be decrypted") from exc

    def save(self, credentials: Dict[str, str]) -> None:
        if set(credentials) != set(CREDENTIAL_FIELDS) or not all(
            isinstance(credentials.get(field), str) and credentials[field]
            for field in CREDENTIAL_FIELDS
        ):
            raise ValueError("All Angel One credential fields are required")

        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        encrypted = self._fernet().encrypt(
            json.dumps(
                {field: credentials[field] for field in CREDENTIAL_FIELDS},
                separators=(",", ":"),
            ).encode("utf-8")
        )

        fd, temp_name = tempfile.mkstemp(
            prefix=".angel-credentials-", suffix=".tmp",
            dir=str(self.data_path.parent),
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(encrypted)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.data_path)
            os.chmod(self.data_path, 0o600)
            try:
                dir_fd = os.open(str(self.data_path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except Exception as exc:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise CredentialStoreError("Unable to save encrypted Angel One credentials") from exc


def default_angel_credential_store() -> AngelCredentialStore:
    from app.config import settings

    database_path = Path(settings.sqlite_db_path).expanduser()
    return AngelCredentialStore(database_path.resolve().parent / ".angel-credentials.enc")


def load_saved_angel_credentials() -> bool:
    """Load saved credentials over environment defaults; return whether found."""
    from app.config import settings

    credentials = default_angel_credential_store().load()
    if not credentials:
        return False
    for field in CREDENTIAL_FIELDS:
        if credentials.get(field):
            setattr(settings, field, credentials[field])
    return True
