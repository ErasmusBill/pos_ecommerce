from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, status

from config import settings


def _cipher() -> Fernet:
    key = settings.PAYMENT_CREDENTIAL_ENCRYPTION_KEY
    if not key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment credential encryption is not configured",
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment credential encryption key is invalid",
        ) from exc


def encrypt_paystack_secret(secret_key: str) -> str:
    return _cipher().encrypt(secret_key.encode("utf-8")).decode("ascii")


def decrypt_paystack_secret(ciphertext: str) -> str:
    try:
        return _cipher().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stored Paystack credentials cannot be decrypted",
        ) from exc
