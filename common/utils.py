import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from fastapi import HTTPException, status

from config import settings


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("utf-8"))
    except ValueError:
        return False


def hash_token(token: str) -> str:
    """Return a SHA-256 hex digest for storing reset tokens safely."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_reset_token() -> tuple[str, str]:
    """Generate a (raw_token, sha256_token_hash) pair for password resets."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_token(raw_token)


def generate_receipt_number(prefix: str = "SALE") -> str:
    """Generate a unique, human-readable receipt number (e.g. SALE-20261205-A3F9C102)."""
    date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
    suffix = secrets.token_hex(4).upper()
    return f"{prefix.upper()}-{date_part}-{suffix}"


def create_access_token(subject: str, extra_claims: dict[str, Any] | None = None) -> tuple[str, str]:
    """Create a signed JWT access token and return (encoded_jwt, jti)."""
    now = datetime.now(timezone.utc)
    jti = uuid.uuid4().hex
    payload: dict[str, Any] = {
        "sub": subject,
        "type": "access",
        "jti": jti,
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM), jti


def create_refresh_token(
    subject: str,
    extra_claims: dict[str, Any] | None = None,
) -> tuple[str, str, int]:
    """Create a signed JWT refresh token and return (encoded_jwt, jti, ttl_seconds)."""
    now = datetime.now(timezone.utc)
    jti = uuid.uuid4().hex
    ttl_seconds = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    payload: dict[str, Any] = {
        "sub": subject,
        "type": "refresh",
        "jti": jti,
        "iat": now,
        "exp": now + timedelta(seconds=ttl_seconds),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM), jti, ttl_seconds


def decode_jwt_token(token: str, expected_type: str | None = None) -> dict[str, Any]:
    """Decode and validate a JWT token, raising 401 on invalid/expired/wrong-type tokens."""
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if expected_type is not None and payload.get("type") != expected_type:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token type; expected {expected_type}",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload
