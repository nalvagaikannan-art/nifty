from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
import asyncio
import logging

from app.config import settings
from app.schemas import (
    SettingsConfigResponse,
    SettingsHealthResponse,
    SettingsAngelSaveResponse,
)
from app.services.credential_store import (
    CREDENTIAL_FIELDS,
    CredentialStoreError,
    default_angel_credential_store,
)
from app.utils import health_metrics

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/config", response_model=SettingsConfigResponse)
async def get_config():
    return {
        "ai_provider": settings.ai_provider,
        "cache_ttl": settings.cache_ttl,
        "log_level": settings.log_level,
        "angel_configured": bool(getattr(settings, "angel_api_key", None)),
        "angel_client_id": getattr(settings, "angel_client_id", None),
        "zerodha_configured": bool(
            getattr(settings, "kite_api_key", None) and getattr(settings, "kite_access_token", None)
        ),
    }


@router.get("/health", response_model=SettingsHealthResponse)
async def get_health():
    """Rolling data-source health for the last ~50 calls in this process."""
    metrics = health_metrics.snapshot()
    return {
        "sources": metrics,
        "alert_webhook_configured": bool(settings.alert_webhook_url),
        "redis_configured": bool(settings.redis_url),
        "database": "postgres" if settings.database_url else "sqlite",
    }


class AngelCredsPayload(BaseModel):
    angel_api_key: Optional[str] = None
    angel_client_id: Optional[str] = None
    angel_password: Optional[str] = None
    angel_totp_secret: Optional[str] = None


@router.post("/angel", response_model=SettingsAngelSaveResponse)
async def save_angel_creds(payload: AngelCredsPayload):
    """Save Angel One credentials encrypted at rest; never write .env or log values.

    AppAuthMiddleware protects this route with the application's HTTP Basic Auth.
    Blank fields mean "keep the currently configured value".
    """
    updates = {
        field: value.strip()
        for field, value in payload.model_dump(exclude_none=True).items()
        if isinstance(value, str) and value.strip()
    }
    if not updates:
        raise HTTPException(status_code=400, detail="Enter at least one credential to update.")

    credentials = {
        field: updates.get(field) or getattr(settings, field, None)
        for field in CREDENTIAL_FIELDS
    }
    missing = [field for field, value in credentials.items() if not value]
    if missing:
        raise HTTPException(
            status_code=400,
            detail="Complete all four Angel One fields before saving. Existing configured values are retained when a field is left blank.",
        )

    # Stop the old feed before switching credentials. If a worker cannot stop,
    # fail closed rather than leave a socket using the previous account.
    from app.services.angel_live_feed import angel_live_feed
    from app.services.angel_one import angel_session

    try:
        stopped = await asyncio.to_thread(angel_live_feed.stop)
        if not stopped:
            raise HTTPException(
                status_code=503,
                detail="Angel One live feed did not stop cleanly. Credentials were not changed; retry after the feed is stopped.",
            )

        default_angel_credential_store().save(credentials)
        await angel_session.invalidate_for_credential_change()

        for field, value in credentials.items():
            setattr(settings, field, value)

        logger.info(
            "Angel One credentials updated through authenticated Settings; fields=%s",
            ",".join(sorted(updates)),
        )
        return {"status": "saved", "keys": sorted(updates)}
    except HTTPException:
        raise
    except (CredentialStoreError, OSError, ValueError):
        logger.exception("Angel One credential store update failed")
        raise HTTPException(
            status_code=500,
            detail="Credentials could not be saved securely. Existing active settings were not changed.",
        )
    except Exception as exc:
        logger.error(
            "Angel One credential update failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Credential update failed. Existing settings were not intentionally changed.",
        )
