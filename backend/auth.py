"""Lightweight JWT authentication and anonymous sandbox dependency for FastAPI."""

from __future__ import annotations

from dataclasses import dataclass
import time

from fastapi import Header, HTTPException
import jwt

try:
    from .config import get_settings
    from .tiers import TIER_QUOTAS, TierName
except ImportError:
    from config import get_settings
    from tiers import TIER_QUOTAS, TierName


@dataclass(frozen=True)
class UserContext:
    """Authenticated (or anonymous sandbox) caller identity and subscription tier."""

    user_id: str
    tier: TierName
    is_anonymous: bool = False


def create_access_token(
    user_id: str,
    tier: TierName = "free",
    expires_in_s: int = 3600,
) -> str:
    """Mint an HS256 JWT access token signed with the configured ``JWT_SECRET``."""
    settings = get_settings()
    now = int(time.time())
    payload = {
        "sub": user_id,
        "tier": tier,
        "iat": now,
        "exp": now + expires_in_s,
    }
    return str(jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256"))


def get_current_user(
    authorization: str | None = Header(default=None),
) -> UserContext:
    """FastAPI dependency validating Bearer JWTs or falling back to anonymous ``free`` sandbox."""
    settings = get_settings()

    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise HTTPException(
                status_code=401,
                detail="Invalid Authorization header format. Expected 'Bearer <token>'.",
            )
        try:
            payload = jwt.decode(
                token.strip(),
                settings.JWT_SECRET,
                algorithms=["HS256"],
            )
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(status_code=401, detail="Access token has expired.") from exc
        except jwt.InvalidTokenError as exc:
            raise HTTPException(status_code=401, detail="Invalid access token.") from exc

        user_id = str(payload.get("sub") or "").strip()
        raw_tier = str(payload.get("tier") or "free").lower()
        if not user_id:
            raise HTTPException(status_code=401, detail="Token missing 'sub' claim.")
        tier: TierName = raw_tier if raw_tier in TIER_QUOTAS else "free"  # type: ignore[assignment]
        return UserContext(user_id=user_id, tier=tier, is_anonymous=False)

    if settings.ALLOW_ANON_SANDBOX:
        return UserContext(user_id="anon-sandbox", tier="free", is_anonymous=True)

    raise HTTPException(status_code=401, detail="Authentication required.")
