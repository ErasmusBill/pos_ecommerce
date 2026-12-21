import asyncio
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select

import cart.models  # noqa: F401
import discount.models  # noqa: F401
import inventory.models  # noqa: F401
import notification.models  # noqa: F401
import payments.models  # noqa: F401
import sales.models  # noqa: F401
import tenancy.models  # noqa: F401
import users.models  # noqa: F401
from inventory.models import Category
from tenancy.constants import DEFAULT_TENANT_ID
from tenancy.models import Tenant


def test_tenant_scope_filters_reads_updates_and_deletes() -> None:
    async def run() -> None:
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)

        tenant_a = DEFAULT_TENANT_ID
        tenant_b = UUID("00000000-0000-0000-0000-000000000002")
        async with factory() as session:
            session.add_all(
                [
                    Tenant(id=tenant_a, name="Tenant A", slug="tenant-a"),
                    Tenant(id=tenant_b, name="Tenant B", slug="tenant-b"),
                ]
            )
            await session.commit()

            assert (await session.scalars(select(Category))).all() == []
            session.info["tenant_id"] = tenant_a
            category = Category(name="Tenant A category")
            session.add(category)
            await session.commit()
            category_id = category.id

        async with factory() as session:
            session.info["tenant_id"] = tenant_b
            assert (await session.scalars(select(Category))).all() == []
            result = await session.execute(
                update(Category)
                .where(Category.id == category_id)
                .values(name="cross-tenant update")
            )
            assert result.rowcount == 0
            result = await session.execute(
                delete(Category).where(Category.id == category_id)
            )
            assert result.rowcount == 0

        async with factory() as session:
            session.info["tenant_id"] = tenant_b
            session.add(Category(name="wrong tenant", tenant_id=tenant_a))
            with pytest.raises(ValueError, match="another tenant"):
                await session.flush()
            await session.rollback()

        async with factory() as session:
            session.add(Category(name="missing tenant"))
            with pytest.raises(ValueError, match="tenant context"):
                await session.flush()
            await session.rollback()

        await engine.dispose()

    asyncio.run(run())


def test_login_selects_tenant_and_refresh_rechecks_membership(
    client: TestClient,
) -> None:
    second_tenant = client.post(
        "/tenants",
        json={"name": "Second Shop", "slug": "second-shop"},
    )
    assert second_tenant.status_code == 201
    second_tenant_id = second_tenant.json()["id"]

    first_tenant = client.post(
        "/tenants",
        json={"name": "Third Shop", "slug": "third-shop"},
    )
    assert first_tenant.status_code == 201
    first_tenant_id = first_tenant.json()["id"]

    from unittest.mock import patch

    with patch("users.services.send_activation_email_task.delay") as activation:
        created = client.post(
            "/users",
            headers={"Authorization": ""},
            json={
                "first_name": "Tenant",
                "last_name": "User",
                "email": "tenant-user@example.com",
                "password": "strongpassword",
            },
        )
    assert created.status_code == 201
    user_id = created.json()["data"]["id"]
    activation_token = activation.call_args.args[1]
    assert client.post(
        "/users/activate", json={"token": activation_token}
    ).status_code == 200

    for tenant_id in (second_tenant_id, first_tenant_id):
        response = client.post(
            f"/tenants/{tenant_id}/members",
            json={"user_id": user_id, "role": "staff"},
        )
        assert response.status_code == 201

    ambiguous_login = client.post(
        "/users/login",
        json={
            "email": "tenant-user@example.com",
            "password": "strongpassword",
        },
    )
    assert ambiguous_login.status_code == 409
    assert len(ambiguous_login.json()["detail"]["tenants"]) == 2

    selected_login = client.post(
        "/users/login",
        json={
            "email": "tenant-user@example.com",
            "password": "strongpassword",
            "tenant_id": second_tenant_id,
        },
    )
    assert selected_login.status_code == 200
    tokens = selected_login.json()["data"]
    assert tokens["tenant_id"] == second_tenant_id

    staff_headers = {
        "Authorization": f"Bearer {tokens['access_token']}",
        "X-Tenant-ID": second_tenant_id,
    }
    forbidden_catalog_change = client.post(
        "/inventory/categories",
        headers=staff_headers,
        json={"name": "Staff cannot manage catalog"},
    )
    assert forbidden_catalog_change.status_code == 403
    forbidden_payment_config = client.put(
        "/payments/paystack/settings",
        headers=staff_headers,
        json={"secret_key": "sk_test_staff_cannot_configure", "currency": "GHS"},
    )
    assert forbidden_payment_config.status_code == 403
    staff_shift = client.post(
        "/sales/shifts/open",
        headers=staff_headers,
        json={"cashier_id": user_id, "opening_float": "0.00"},
    )
    assert staff_shift.status_code == 201

    refreshed = client.post(
        "/users/token/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["data"]["tenant_id"] == second_tenant_id

    revoked = client.delete(
        f"/tenants/{second_tenant_id}/members/{user_id}"
    )
    assert revoked.status_code == 204
    revoked_access = client.get(
        "/inventory/categories", headers=staff_headers
    )
    assert revoked_access.status_code == 403
    unavailable_refresh = client.post(
        "/users/token/refresh",
        json={"refresh_token": refreshed.json()["data"]["refresh_token"]},
    )
    assert unavailable_refresh.status_code == 403


def test_business_data_is_isolated_by_selected_tenant(client: TestClient) -> None:
    guest_headers = {
        "Authorization": "",
        "X-Tenant-ID": str(DEFAULT_TENANT_ID),
    }
    assert client.get(
        "/inventory/categories", headers=guest_headers
    ).status_code == 200
    assert client.post(
        "/inventory/categories",
        headers=guest_headers,
        json={"name": "Guest cannot create categories"},
    ).status_code == 401

    tenant_response = client.post(
        "/tenants",
        json={"name": "Isolated Shop", "slug": "isolated-shop"},
    )
    tenant_id = tenant_response.json()["id"]
    login = client.post(
        "/users/login",
        json={
            "email": "test-admin@example.com",
            "password": "test-admin-password",
            "tenant_id": tenant_id,
        },
    )
    assert login.status_code == 200
    tenant_token = login.json()["data"]["access_token"]
    tenant_headers = {
        "Authorization": f"Bearer {tenant_token}",
        "X-Tenant-ID": tenant_id,
    }

    created = client.post(
        "/inventory/categories",
        headers=tenant_headers,
        json={"name": "Private category"},
    )
    assert created.status_code == 201

    default_categories = client.get("/inventory/categories").json()["data"]["items"]
    tenant_categories = client.get(
        "/inventory/categories", headers=tenant_headers
    ).json()["data"]["items"]
    assert all(item["name"] != "Private category" for item in default_categories)
    assert any(item["name"] == "Private category" for item in tenant_categories)


def test_platform_admin_can_edit_tenants_and_account_status(
    client: TestClient,
) -> None:
    tenant = client.post(
        "/tenants",
        json={"name": "Before Edit", "slug": "before-edit"},
    )
    assert tenant.status_code == 201
    tenant_id = tenant.json()["id"]

    updated = client.patch(
        f"/tenants/{tenant_id}",
        json={"name": "After Edit", "slug": "after-edit"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "After Edit"
    assert updated.json()["slug"] == "after-edit"

    duplicate = client.patch(
        f"/tenants/{tenant_id}",
        json={"slug": "default"},
    )
    assert duplicate.status_code == 409

    from unittest.mock import patch

    with patch("users.services.send_activation_email_task.delay"):
        created = client.post(
            "/users",
            json={
                "first_name": "Managed",
                "last_name": "Account",
                "email": "managed-account@example.com",
                "password": "strongpassword",
            },
        )
    assert created.status_code == 201
    user_id = created.json()["data"]["id"]
    activated = client.patch(
        f"/users/{user_id}/status",
        json={"is_active": True},
    )
    assert activated.status_code == 200
    assert activated.json()["data"]["is_active"] is True
    assert activated.json()["data"]["is_email_verified"] is True

    assert client.post(
        f"/tenants/{DEFAULT_TENANT_ID}/members",
        json={"user_id": user_id, "role": "staff"},
    ).status_code == 201
    login = client.post(
        "/users/login",
        json={
            "email": "managed-account@example.com",
            "password": "strongpassword",
            "tenant_id": str(DEFAULT_TENANT_ID),
        },
    )
    assert login.status_code == 200
    staff_headers = {
        "Authorization": f"Bearer {login.json()['data']['access_token']}",
        "X-Tenant-ID": str(DEFAULT_TENANT_ID),
    }

    denied_tenant_edit = client.patch(
        f"/tenants/{tenant_id}",
        headers=staff_headers,
        json={"name": "Staff Edit"},
    )
    assert denied_tenant_edit.status_code == 403
    denied_status_change = client.patch(
        f"/users/{user_id}/status",
        headers=staff_headers,
        json={"is_active": False},
    )
    assert denied_status_change.status_code == 403

    deactivated = client.patch(
        f"/users/{user_id}/status",
        json={"is_active": False},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["data"]["is_active"] is False
    assert client.get(
        "/inventory/categories",
        headers=staff_headers,
    ).status_code == 403
    assert client.post(
        "/users/token/refresh",
        json={"refresh_token": login.json()["data"]["refresh_token"]},
    ).status_code == 403

    admin_id = client.get("/users/me").json()["data"]["id"]
    last_superuser = client.patch(
        f"/users/{admin_id}/status",
        json={"is_active": False},
    )
    assert last_superuser.status_code == 409


def test_customer_role_is_limited_to_storefront_routes(
    client: TestClient,
) -> None:
    category_id = client.post(
        "/inventory/categories",
        json={"name": "Customer-visible category"},
    ).json()["data"]["id"]
    created = client.post(
        "/users",
        json={
            "first_name": "Storefront",
            "last_name": "Customer",
            "email": "storefront-customer@example.com",
            "password": "strongpassword",
            "is_active": True,
        },
    )
    assert created.status_code == 201
    user_id = created.json()["data"]["id"]
    assert client.post(
        f"/tenants/{DEFAULT_TENANT_ID}/members",
        json={"user_id": user_id, "role": "customer"},
    ).status_code == 201

    login = client.post(
        "/users/login",
        json={
            "email": "storefront-customer@example.com",
            "password": "strongpassword",
            "tenant_id": str(DEFAULT_TENANT_ID),
        },
    )
    assert login.status_code == 200
    customer_headers = {
        "Authorization": f"Bearer {login.json()['data']['access_token']}",
        "X-Tenant-ID": str(DEFAULT_TENANT_ID),
    }

    assert client.get(
        "/inventory/products",
        headers=customer_headers,
    ).status_code == 200
    assert client.post(
        "/inventory/products",
        headers=customer_headers,
        json={
            "name": "Customer cannot manage catalog",
            "quantity": 1,
            "cost_price": "1.00",
            "selling_price": "2.00",
            "category_id": category_id,
        },
    ).status_code == 403
    assert client.get(
        "/sales/dashboard",
        headers=customer_headers,
    ).status_code == 403
    assert client.get(
        "/discount",
        headers=customer_headers,
    ).status_code == 403
    assert client.get(
        f"/payments/sale/{DEFAULT_TENANT_ID}",
        headers=customer_headers,
    ).status_code == 403


def test_storefront_resolves_tenant_and_returns_only_public_products(
    client: TestClient,
) -> None:
    default_category = client.post(
        "/inventory/categories",
        json={"name": "Default storefront category"},
    ).json()["data"]
    default_product = client.post(
        "/inventory/products",
        json={
            "name": "Default tenant item",
            "quantity": 5,
            "cost_price": "4.00",
            "selling_price": "9.00",
            "category_id": default_category["id"],
        },
    ).json()["data"]

    tenant_response = client.post(
        "/tenants",
        json={"name": "Storefront Shop", "slug": "storefront-shop"},
    )
    assert tenant_response.status_code == 201
    tenant_id = tenant_response.json()["id"]
    login = client.post(
        "/users/login",
        json={
            "email": "test-admin@example.com",
            "password": "test-admin-password",
            "tenant_id": tenant_id,
        },
    )
    assert login.status_code == 200
    client.headers.update(
        {
            "Authorization": f"Bearer {login.json()['data']['access_token']}",
            "X-Tenant-ID": tenant_id,
        }
    )

    category = client.post(
        "/inventory/categories",
        json={"name": "Storefront-only category"},
    ).json()["data"]
    active_product = client.post(
        "/inventory/products",
        json={
            "name": "Storefront active item",
            "quantity": 8,
            "cost_price": "5.00",
            "selling_price": "12.00",
            "category_id": category["id"],
        },
    ).json()["data"]
    inactive_product = client.post(
        "/inventory/products",
        json={
            "name": "Storefront inactive item",
            "quantity": 0,
            "cost_price": "3.00",
            "selling_price": "7.00",
            "is_active": False,
            "category_id": category["id"],
        },
    ).json()["data"]

    resolved = client.get(
        "/tenants/resolve/storefront-shop",
        headers={"Authorization": "", "X-Tenant-ID": ""},
    )
    assert resolved.status_code == 200
    resolved_data = resolved.json()
    assert resolved_data["id"] == tenant_id
    assert resolved_data["name"] == "Storefront Shop"
    assert resolved_data["slug"] == "storefront-shop"
    assert resolved_data["storefront_currency"] == "GHS"
    assert "tenant_memberships" not in resolved_data
    assert "is_active" not in resolved_data

    guest_headers = {"Authorization": "", "X-Tenant-ID": tenant_id}
    catalog = client.get(
        "/inventory/products?is_active=false&low_stock_only=true",
        headers=guest_headers,
    )
    assert catalog.status_code == 200
    items = catalog.json()["data"]["items"]
    assert [item["name"] for item in items] == ["Storefront active item"]
    assert not {
        "sku",
        "barcode",
        "cost_price",
        "quantity",
        "reorder_level",
        "is_active",
    } & items[0].keys()

    detail = client.get(
        f"/inventory/products/{active_product['id']}",
        headers=guest_headers,
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["name"] == "Storefront active item"
    assert "cost_price" not in detail.json()["data"]

    assert client.get(
        f"/inventory/products/{default_product['id']}",
        headers=guest_headers,
    ).status_code == 404
    assert client.get(
        f"/inventory/products/{inactive_product['id']}",
        headers=guest_headers,
    ).status_code == 404
    assert client.get(
        f"/inventory/lookup/{active_product['sku']}",
        headers=guest_headers,
    ).status_code == 401


def test_storefront_settings_patch_clear_and_reads(client: TestClient) -> None:
    tenant_id = str(DEFAULT_TENANT_ID)
    initial = client.patch(
        f"/tenants/{tenant_id}/storefront",
        json={
            "storefront_announcement": "Free delivery this week",
            "storefront_hero_title": "Fresh arrivals",
            "storefront_button_shape": "pill",
            "storefront_catalog_background_color": "#f8fafc",
            "storefront_product_card_radius": 14,
            "storefront_catalog_columns": 4,
            "storefront_footer_phone": "+233 20 123 4567",
            "storefront_footer_location": "Accra, Ghana",
            "storefront_footer_instagram_url": "https://instagram.com/shop",
            "storefront_footer_facebook_url": "http://facebook.com/shop",
            "storefront_footer_tiktok_url": "https://tiktok.com/@shop",
            "storefront_footer_whatsapp_url": "https://wa.me/233201234567",
        },
    )
    assert initial.status_code == 200
    initial_data = initial.json()
    assert initial_data["storefront_announcement"] == "Free delivery this week"
    assert initial_data["storefront_catalog_background_color"] == "#F8FAFC"
    assert initial_data["storefront_catalog_columns"] == 4

    partial = client.patch(
        f"/tenants/{tenant_id}/storefront",
        json={
            "storefront_announcement": None,
            "storefront_product_card_background_color": None,
            "storefront_catalog_title": "Our collection",
            "storefront_footer_phone": "",
            "storefront_footer_location": None,
            "storefront_footer_instagram_url": None,
            "storefront_footer_facebook_url": "",
            "storefront_footer_tiktok_url": None,
            "storefront_footer_whatsapp_url": "",
        },
    )
    assert partial.status_code == 200
    partial_data = partial.json()
    assert partial_data["storefront_announcement"] is None
    assert partial_data["storefront_product_card_background_color"] is None
    assert partial_data["storefront_catalog_title"] == "Our collection"
    assert partial_data["storefront_hero_title"] == "Fresh arrivals"
    assert partial_data["storefront_button_shape"] == "pill"
    assert partial_data["storefront_product_card_radius"] == 14
    for field in (
        "storefront_footer_phone", "storefront_footer_location",
        "storefront_footer_instagram_url", "storefront_footer_facebook_url",
        "storefront_footer_tiktok_url", "storefront_footer_whatsapp_url",
    ):
        assert partial_data[field] is None

    tenants = client.get("/tenants")
    assert tenants.status_code == 200
    tenant_read = next(item for item in tenants.json() if item["id"] == tenant_id)
    resolved = client.get("/tenants/resolve/default")
    assert resolved.status_code == 200
    storefront_read = resolved.json()

    fields = (
        "storefront_announcement",
        "storefront_hero_title",
        "storefront_hero_background_template",
        "storefront_hero_background_image_url",
        "storefront_hero_overlay_color",
        "storefront_hero_overlay_opacity",
        "storefront_button_shape",
        "storefront_catalog_background_color",
        "storefront_product_card_radius",
        "storefront_catalog_columns",
        "storefront_catalog_title",
        "theme_primary_color",
        "storefront_currency",
        "storefront_locale",
        "storefront_footer_phone",
        "storefront_footer_location",
        "storefront_footer_instagram_url",
        "storefront_footer_facebook_url",
        "storefront_footer_tiktok_url",
        "storefront_footer_whatsapp_url",
    )
    for field in fields:
        assert tenant_read[field] == partial_data[field]
        assert storefront_read[field] == partial_data[field]


def test_storefront_hero_background_defaults_updates_and_image_clear(
    client: TestClient,
) -> None:
    tenant_id = str(DEFAULT_TENANT_ID)
    default_read = client.get("/tenants/resolve/default")
    assert default_read.status_code == 200
    assert default_read.json()["storefront_hero_background_template"] == "bloom"
    assert default_read.json()["storefront_hero_background_image_url"] is None
    assert default_read.json()["storefront_hero_overlay_color"] == "#fffaf8"
    assert default_read.json()["storefront_hero_overlay_opacity"] == 24

    updated = client.patch(
        f"/tenants/{tenant_id}/storefront",
        json={
            "storefront_hero_background_template": "coastal",
            "storefront_hero_background_image_url": "https://cdn.example.com/hero.jpg",
            "storefront_hero_overlay_color": "#fffaf8",
            "storefront_hero_overlay_opacity": 72,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["storefront_hero_background_template"] == "coastal"
    assert updated.json()["storefront_hero_background_image_url"] == "https://cdn.example.com/hero.jpg"
    assert updated.json()["storefront_hero_overlay_opacity"] == 72

    public_read = client.get("/tenants/resolve/default")
    assert public_read.status_code == 200
    for field in (
        "storefront_hero_background_template",
        "storefront_hero_background_image_url",
        "storefront_hero_overlay_color",
        "storefront_hero_overlay_opacity",
    ):
        assert public_read.json()[field] == updated.json()[field]

    cleared = client.patch(
        f"/tenants/{tenant_id}/storefront",
        json={"storefront_hero_background_image_url": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["storefront_hero_background_image_url"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"storefront_hero_background_template": "forest"},
        {"storefront_hero_overlay_color": "#fff"},
        {"storefront_hero_overlay_opacity": -1},
        {"storefront_hero_overlay_opacity": 91},
        {"storefront_hero_background_image_url": "javascript:alert(1)"},
        {"storefront_hero_background_image_url": "x" * 2049},
    ],
)
def test_invalid_storefront_hero_background_settings_are_rejected(
    client: TestClient, payload: dict[str, object]
) -> None:
    response = client.patch(
        f"/tenants/{DEFAULT_TENANT_ID}/storefront",
        json=payload,
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"storefront_catalog_background_color": "#abc"},
        {"storefront_button_shape": "oval"},
        {"storefront_product_card_radius": 29},
        {"storefront_product_card_radius": -1},
        {"storefront_catalog_columns": 6},
        {"storefront_hero_title": "x" * 61},
        {"storefront_footer_phone": "x" * 33},
        {"storefront_footer_location": "x" * 161},
        {"storefront_footer_instagram_url": "javascript:alert(1)"},
        {"storefront_footer_facebook_url": "//facebook.com/shop"},
        {"storefront_footer_tiktok_url": "x" * 301},
        {"storefront_footer_whatsapp_url": "https://"},
        {"theme_primary_color": None},
    ],
)
def test_invalid_storefront_settings_are_rejected(
    client: TestClient, payload: dict[str, object]
) -> None:
    response = client.patch(
        f"/tenants/{DEFAULT_TENANT_ID}/storefront",
        json=payload,
    )
    assert response.status_code == 422


def test_storefront_updates_are_tenant_scoped_and_superadmins_can_select_tenant(
    client: TestClient,
) -> None:
    tenant_a = client.post(
        "/tenants", json={"name": "Store A", "slug": "store-a"}
    ).json()["id"]
    tenant_b = client.post(
        "/tenants", json={"name": "Store B", "slug": "store-b"}
    ).json()["id"]

    from unittest.mock import patch

    with patch("users.services.send_activation_email_task.delay") as activation:
        created_user = client.post(
            "/users",
            headers={"Authorization": ""},
            json={
                "first_name": "Store",
                "last_name": "Owner",
                "email": "store-owner@example.com",
                "password": "strongpassword",
            },
        )
    assert created_user.status_code == 201
    user_id = created_user.json()["data"]["id"]
    activation_token = activation.call_args.args[1]
    assert client.post("/users/activate", json={"token": activation_token}).status_code == 200

    membership = client.post(
        f"/tenants/{tenant_a}/members",
        json={"user_id": user_id, "role": "owner"},
    )
    assert membership.status_code == 201
    login = client.post(
        "/users/login",
        json={
            "email": "store-owner@example.com",
            "password": "strongpassword",
            "tenant_id": tenant_a,
        },
    )
    assert login.status_code == 200
    owner_headers = {
        "Authorization": f"Bearer {login.json()['data']['access_token']}",
        "X-Tenant-ID": tenant_a,
    }

    own_update = client.patch(
        f"/tenants/{tenant_a}/storefront",
        headers=owner_headers,
        json={
            "storefront_hero_title": "My store",
            "storefront_footer_instagram_url": "https://instagram.com/store-a",
        },
    )
    assert own_update.status_code == 200
    assert own_update.json()["storefront_footer_instagram_url"] == "https://instagram.com/store-a"
    cross_tenant_update = client.patch(
        f"/tenants/{tenant_b}/storefront",
        headers=owner_headers,
        json={
            "storefront_hero_title": "Unauthorized",
            "storefront_hero_background_template": "sunrise",
            "storefront_footer_instagram_url": "https://instagram.com/unauthorized",
        },
    )
    assert cross_tenant_update.status_code == 403
    assert client.get("/tenants/resolve/store-b").json()["storefront_hero_title"] is None
    assert client.get("/tenants/resolve/store-b").json()["storefront_footer_instagram_url"] is None
    assert (
        client.get("/tenants/resolve/store-b").json()["storefront_hero_background_template"]
        == "bloom"
    )

    # The fixture superadmin token is scoped to the default tenant. Explicitly
    # selecting another tenant must still permit a platform-level update.
    superadmin_update = client.patch(
        f"/tenants/{tenant_b}/storefront",
        headers={"X-Tenant-ID": tenant_b},
        json={"storefront_hero_title": "System-managed update"},
    )
    assert superadmin_update.status_code == 200
    assert superadmin_update.json()["storefront_hero_title"] == "System-managed update"
