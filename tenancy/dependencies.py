import uuid
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.cache import CacheDep
from common.utils import decode_jwt_token
from dbconfig.db import get_session
from tenancy.models import Tenant, TenantMembership
from users.authorization import is_superadmin
from users.dependencies import get_current_user, optional_bearer_scheme


TENANT_ROLE_PERMISSIONS = {
    "staff": frozenset(
        {
            "catalog:read",
            "inventory:operate",
            "inventory:read",
            "discount:read",
            "discount:lookup",
            "discount:validate",
            "cart:manage",
            "storefront:cart",
            "sales:operate",
            "sales:read",
            "storefront:read",
            "payments:initiate",
            "payments:verify",
            "payments:read",
            "notifications:manage",
            "notifications:read",
            "storefront:media",
            "newsletter:read",
            "newsletter:subscribe",
        }
    ),
    "customer": frozenset(
        {
            "catalog:read",
            "discount:lookup",
            "discount:validate",
            "storefront:cart",
            "storefront:read",
            "payments:initiate",
            "payments:verify",
            "payments:reference",
            "newsletter:subscribe",
        }
    ),
}


def _guest_route_allowed(method: str, path: str) -> bool:
    if method == "GET" and path in {
        "/inventory/categories",
        "/inventory/products",
        "/services",
    }:
        return True
    if method == "GET" and path.startswith(
        ("/inventory/categories/", "/inventory/products/", "/services/")
    ):
        return True
    if method == "POST" and path == "/discount/validate":
        return True
    if method == "GET" and path.startswith("/discount/code/"):
        return True
    if path == "/cart" or path.startswith("/cart/items/"):
        return method in {"GET", "PATCH", "DELETE"}
    if path == "/cart/items" and method == "POST":
        return True
    if path == "/cart/checkout" and method == "POST":
        return True
    if method == "GET" and path.startswith(
        ("/sales/receipt/", "/sales/tracking/")
    ):
        return True
    if method == "POST" and path in {
        "/payments/initiate",
        "/payments/verify",
        "/payments/webhooks/paystack",
        "/payments/webhooks/stripe",
        "/newsletter/subscribe",
    }:
        return True
    if method == "GET" and path.startswith("/payments/reference/"):
        return True
    return False


def _required_tenant_permission(method: str, path: str) -> str | None:
    if path.startswith(("/inventory/categories", "/inventory/products")):
        if path.endswith(("/transactions", "/audits")):
            return "inventory:read"
        return "catalog:read" if method == "GET" else "catalog:manage"
    if path.startswith("/inventory/"):
        return "inventory:operate"
    if path.startswith("/services"):
        return "catalog:read" if method == "GET" else "catalog:manage"
    if path == "/discount/validate":
        return "discount:validate"
    if path.startswith("/discount/code/"):
        return "discount:lookup"
    if path.startswith("/discount") and method == "GET":
        return "discount:read"
    if path.startswith("/discount"):
        return "discount:manage"
    if path == "/cart/merge":
        return "cart:manage"
    if path.startswith("/cart"):
        return "storefront:cart"
    if path.startswith(("/sales/receipt/", "/sales/tracking/")):
        return "storefront:read"
    if path == "/sales/tags":
        return "sales:read" if method == "GET" else "sales:operate"
    if path.startswith("/sales"):
        if method == "GET":
            return "sales:read"
        return "sales:operate"
    if path.startswith("/payments/paystack/settings"):
        return "payments:manage"
    if path.startswith("/payments/webhooks/"):
        return "payments:webhook"
    if path == "/payments/initiate":
        return "payments:initiate"
    if path == "/payments/verify":
        return "payments:verify"
    if path.startswith("/payments/reference/"):
        return "payments:reference"
    if path.startswith("/payments/sale/"):
        return "payments:read"
    if path.startswith("/notifications"):
        return "notifications:manage" if method == "POST" and path == "/notifications" else "notifications:read"
    if path == "/newsletter/subscribe":
        return "newsletter:subscribe"
    if path.startswith("/newsletter/subscribers"):
        return "newsletter:read"
    if path.startswith("/tenants/") and (
        path.endswith("/storefront/logo") or path.endswith("/storefront/hero-image")
    ):
        return "storefront:media"
    return None


def _tenant_role_route_allowed(role: str, method: str, path: str) -> bool:
    if role in {"owner", "admin"}:
        return True
    permission = _required_tenant_permission(method, path)
    return permission is not None and permission in TENANT_ROLE_PERMISSIONS.get(
        role, frozenset()
    )


async def require_tenant_context(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: CacheDep,
    tenant_header: Annotated[
        str | None,
        Header(
            alias="X-Tenant-ID",
            description=(
                "Required for anonymous storefront requests; authenticated "
                "requests must match the access token's tenant_id."
            ),
        ),
    ] = None,
) -> AsyncGenerator[None, None]:
    credentials = await optional_bearer_scheme(request)
    header_tenant_id: uuid.UUID | None = None
    if tenant_header is not None:
        try:
            header_tenant_id = uuid.UUID(tenant_header)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="X-Tenant-ID must be a UUID",
            ) from exc

    tenant_id: uuid.UUID | None = None
    current_user = None
    if credentials is not None:
        payload = decode_jwt_token(credentials.credentials, expected_type="access")
        tenant_claim = payload.get("tenant_id")
        if tenant_claim is not None:
            try:
                tenant_id = uuid.UUID(str(tenant_claim))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid tenant claim",
                ) from exc
        current_user = await get_current_user(credentials, session, cache)
        if tenant_id is None:
            if header_tenant_id is None or not is_superadmin(current_user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Select a tenant before accessing tenant data",
                )
            tenant_id = header_tenant_id
        elif header_tenant_id is not None and header_tenant_id != tenant_id:
            if not is_superadmin(current_user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="X-Tenant-ID does not match the selected tenant in the access token",
                )
            # Platform superadmins may select a different tenant explicitly.
            tenant_id = header_tenant_id
        request.state.tenant_id = tenant_id
        session.info["tenant_id"] = tenant_id
    else:
        if header_tenant_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="X-Tenant-ID is required for public storefront requests",
            )
        if not _guest_route_allowed(request.method, request.url.path):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication is required for this tenant operation",
                headers={"WWW-Authenticate": "Bearer"},
            )
        tenant_id = header_tenant_id
        request.state.tenant_id = tenant_id
        session.info["tenant_id"] = tenant_id

    tenant = await session.get(Tenant, tenant_id)
    if tenant is None or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found or inactive",
        )

    if current_user is not None and not is_superadmin(current_user):
        membership = await session.scalar(
            select(TenantMembership).where(
                TenantMembership.user_id == current_user.id,
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.is_active.is_(True),
            )
        )
        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not an active member of this tenant",
            )
        role = membership.role.value
        if not _tenant_role_route_allowed(role, request.method, request.url.path):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your tenant role cannot perform this operation",
            )
        request.state.tenant_role = role
    else:
        request.state.tenant_role = "platform_admin" if current_user else "guest"

    try:
        yield
    finally:
        session.info.pop("tenant_id", None)
        for key in ("tenant_id", "tenant_role"):
            if hasattr(request.state, key):
                delattr(request.state, key)
