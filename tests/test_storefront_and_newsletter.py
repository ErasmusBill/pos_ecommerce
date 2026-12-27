import io
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from common.images import delete_saved_image
from tenancy.constants import DEFAULT_TENANT_ID


def _make_png_bytes(width: int = 64, height: int = 64, color: tuple[int, int, int] = (20, 120, 200)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_user_and_login(
    client: TestClient,
    *,
    email: str,
    password: str = "Secret123!",
    first_name: str = "Test",
    last_name: str = "User",
    tenant_id: str | None = None,
    role: str = "customer",
) -> tuple[str, str]:
    target_tenant = tenant_id or str(DEFAULT_TENANT_ID)
    with patch("users.services.send_activation_email_task.delay") as activation:
        reg = client.post(
            "/users",
            json={
                "email": email,
                "password": password,
                "first_name": first_name,
                "last_name": last_name,
            },
            headers={"Authorization": "", "X-Tenant-ID": target_tenant},
        )
    assert reg.status_code in (200, 201), reg.text
    user_id = reg.json()["data"]["id"]
    activation_token = activation.call_args.args[1]
    act = client.post(
        "/users/activate",
        json={"token": activation_token},
        headers={"Authorization": "", "X-Tenant-ID": target_tenant},
    )
    assert act.status_code == 200, act.text

    membership = client.post(
        f"/tenants/{target_tenant}/members",
        json={"user_id": user_id, "role": role},
        headers={"X-Tenant-ID": target_tenant},
    )
    assert membership.status_code == 201, membership.text

    login = client.post(
        "/users/login",
        json={"email": email, "password": password, "tenant_id": target_tenant},
        headers={"Authorization": "", "X-Tenant-ID": target_tenant},
    )
    assert login.status_code == 200, login.text
    token = login.json()["data"]["access_token"]
    return user_id, token


def test_storefront_layout_persistence_and_public_resolve(client: TestClient) -> None:
    slug = f"layout-shop-{uuid4().hex[:8]}"
    created = client.post(
        "/tenants",
        json={"name": "Layout Shop", "slug": slug},
    )
    assert created.status_code == 201, created.text
    tenant_id = created.json()["id"]
    assert created.json()["storefront_layout"] == "editorial"

    # Invalid layout rejected
    bad = client.patch(
        f"/tenants/{tenant_id}/storefront",
        json={"storefront_layout": "invalid_layout"},
        headers={"X-Tenant-ID": tenant_id},
    )
    assert bad.status_code == 422

    # Switch to marketplace
    updated = client.patch(
        f"/tenants/{tenant_id}/storefront",
        json={"storefront_layout": "marketplace"},
        headers={"X-Tenant-ID": tenant_id},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["storefront_layout"] == "marketplace"

    # Verify GET /tenants includes storefront_layout
    listed = client.get("/tenants")
    assert listed.status_code == 200
    matching = [t for t in listed.json() if t["id"] == tenant_id]
    assert len(matching) == 1
    assert matching[0]["storefront_layout"] == "marketplace"

    # Verify public GET /tenants/resolve/{slug} includes storefront_layout without auth
    resolved = client.get(
        f"/tenants/resolve/{slug}",
        headers={"Authorization": "", "X-Tenant-ID": ""},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["storefront_layout"] == "marketplace"


def test_storefront_logo_and_hero_image_uploads(client: TestClient) -> None:
    slug = f"media-shop-{uuid4().hex[:8]}"
    created = client.post(
        "/tenants",
        json={"name": "Media Shop", "slug": slug},
    )
    assert created.status_code == 201, created.text
    tenant_id = created.json()["id"]

    other_slug = f"other-shop-{uuid4().hex[:8]}"
    other_created = client.post(
        "/tenants",
        json={"name": "Other Shop", "slug": other_slug},
    )
    assert other_created.status_code == 201
    other_tenant_id = other_created.json()["id"]

    # Create staff user and customer user on tenant_id
    staff_email = f"staff-{uuid4().hex[:8]}@example.com"
    _, staff_token = _create_user_and_login(
        client, email=staff_email, tenant_id=tenant_id, role="staff"
    )

    cust_email = f"cust-{uuid4().hex[:8]}@example.com"
    _, cust_token = _create_user_and_login(
        client, email=cust_email, tenant_id=tenant_id, role="customer"
    )
    assert staff_token != cust_token

    png_bytes = _make_png_bytes(120, 120)
    saved_urls: list[str] = []

    try:
        # Guest -> 401
        guest_res = client.post(
            f"/tenants/{tenant_id}/storefront/logo",
            files={"file": ("logo.png", png_bytes, "image/png")},
            headers={"Authorization": "", "X-Tenant-ID": tenant_id},
        )
        assert guest_res.status_code == 401

        # Customer -> 403
        cust_res = client.post(
            f"/tenants/{tenant_id}/storefront/logo",
            files={"file": ("logo.png", png_bytes, "image/png")},
            headers={"Authorization": f"Bearer {cust_token}", "X-Tenant-ID": tenant_id},
        )
        assert cust_res.status_code == 403

        # Wrong tenant -> 403
        wrong_tenant_res = client.post(
            f"/tenants/{other_tenant_id}/storefront/logo",
            files={"file": ("logo.png", png_bytes, "image/png")},
            headers={"Authorization": f"Bearer {staff_token}", "X-Tenant-ID": tenant_id},
        )
        assert wrong_tenant_res.status_code == 403

        # Bad MIME -> 400
        bad_mime = client.post(
            f"/tenants/{tenant_id}/storefront/logo",
            files={"file": ("note.txt", b"hello", "text/plain")},
            headers={"Authorization": f"Bearer {staff_token}", "X-Tenant-ID": tenant_id},
        )
        assert bad_mime.status_code == 400

        # Empty file -> 400
        empty_file = client.post(
            f"/tenants/{tenant_id}/storefront/logo",
            files={"file": ("empty.png", b"", "image/png")},
            headers={"Authorization": f"Bearer {staff_token}", "X-Tenant-ID": tenant_id},
        )
        assert empty_file.status_code == 400

        # Oversized logo (> 5 MB) -> 413
        oversized_logo = client.post(
            f"/tenants/{tenant_id}/storefront/logo",
            files={"file": ("big.png", b"x" * (5 * 1024 * 1024 + 1), "image/png")},
            headers={"Authorization": f"Bearer {staff_token}", "X-Tenant-ID": tenant_id},
        )
        assert oversized_logo.status_code == 413

        # Oversized hero (> 10 MB) -> 413
        oversized_hero = client.post(
            f"/tenants/{tenant_id}/storefront/hero-image",
            files={"file": ("big.png", b"x" * (10 * 1024 * 1024 + 1), "image/png")},
            headers={"Authorization": f"Bearer {staff_token}", "X-Tenant-ID": tenant_id},
        )
        assert oversized_hero.status_code == 413

        # Valid logo upload by staff -> 200
        logo_res = client.post(
            f"/tenants/{tenant_id}/storefront/logo",
            files={"file": ("logo.png", png_bytes, "image/png")},
            headers={"Authorization": f"Bearer {staff_token}", "X-Tenant-ID": tenant_id},
        )
        assert logo_res.status_code == 200, logo_res.text
        logo_url = logo_res.json()["storefront_logo_url"]
        assert logo_url and logo_url.startswith("/media/storefront/")
        saved_urls.append(logo_url)

        # Valid hero upload by superadmin -> 200
        hero_res = client.post(
            f"/tenants/{tenant_id}/storefront/hero-image",
            files={"file": ("hero.png", png_bytes, "image/png")},
            headers={"X-Tenant-ID": tenant_id},
        )
        assert hero_res.status_code == 200, hero_res.text
        hero_url = hero_res.json()["storefront_hero_background_image_url"]
        assert hero_url and hero_url.startswith("/media/storefront/")
        saved_urls.append(hero_url)

        # Static /media retrieval -> 200
        assert client.get(logo_url).status_code == 200
        assert client.get(hero_url).status_code == 200

        # Public resolve includes both URLs
        resolved = client.get(
            f"/tenants/resolve/{slug}",
            headers={"Authorization": "", "X-Tenant-ID": ""},
        )
        assert resolved.status_code == 200
        assert resolved.json()["storefront_logo_url"] == logo_url
        assert resolved.json()["storefront_hero_background_image_url"] == hero_url
    finally:
        for url in saved_urls:
            delete_saved_image(url)


def test_newsletter_subscribe_and_list_subscribers(client: TestClient) -> None:
    tenant_a = client.post(
        "/tenants",
        json={"name": "News Shop A", "slug": f"news-a-{uuid4().hex[:8]}"},
    ).json()["id"]
    tenant_b = client.post(
        "/tenants",
        json={"name": "News Shop B", "slug": f"news-b-{uuid4().hex[:8]}"},
    ).json()["id"]

    # Invalid email -> 422
    bad_email = client.post(
        "/newsletter/subscribe",
        json={"email": "not-an-email"},
        headers={"Authorization": "", "X-Tenant-ID": tenant_a},
    )
    assert bad_email.status_code == 422

    # Public unauthenticated subscribe -> 200
    sub1 = client.post(
        "/newsletter/subscribe",
        json={"email": "Alice@Example.com"},
        headers={"Authorization": "", "X-Tenant-ID": tenant_a},
    )
    assert sub1.status_code == 200, sub1.text
    assert sub1.json()["message"] == "Subscribed"
    assert sub1.json()["data"]["email"] == "alice@example.com"
    assert sub1.json()["data"]["tenant_id"] == tenant_a

    # Idempotent upsert for same email in same tenant
    sub1_again = client.post(
        "/newsletter/subscribe",
        json={"email": "alice@example.com"},
        headers={"Authorization": "", "X-Tenant-ID": tenant_a},
    )
    assert sub1_again.status_code == 200

    # Another subscriber in tenant A and one in tenant B
    assert (
        client.post(
            "/newsletter/subscribe",
            json={"email": "bob@example.com"},
            headers={"Authorization": "", "X-Tenant-ID": tenant_a},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/newsletter/subscribe",
            json={"email": "carol@example.com"},
            headers={"Authorization": "", "X-Tenant-ID": tenant_b},
        ).status_code
        == 200
    )

    # Guest cannot list subscribers -> 401
    guest_list = client.get(
        "/newsletter/subscribers",
        headers={"Authorization": "", "X-Tenant-ID": tenant_a},
    )
    assert guest_list.status_code == 401

    # Customer cannot list subscribers -> 403
    _, cust_token = _create_user_and_login(
        client, email=f"ncust-{uuid4().hex[:8]}@example.com", tenant_id=tenant_a
    )
    cust_list = client.get(
        "/newsletter/subscribers",
        headers={"Authorization": f"Bearer {cust_token}", "X-Tenant-ID": tenant_a},
    )
    assert cust_list.status_code == 403

    # Admin/superadmin lists tenant A subscribers (pagination & search)
    list_a = client.get(
        "/newsletter/subscribers?page=1&page_size=10",
        headers={"X-Tenant-ID": tenant_a},
    )
    assert list_a.status_code == 200, list_a.text
    data_a = list_a.json()["data"]
    assert data_a["total"] == 2
    assert {item["email"] for item in data_a["items"]} == {
        "alice@example.com",
        "bob@example.com",
    }

    search_a = client.get(
        "/newsletter/subscribers?search=bob",
        headers={"X-Tenant-ID": tenant_a},
    )
    assert search_a.status_code == 200
    assert search_a.json()["data"]["total"] == 1
    assert search_a.json()["data"]["items"][0]["email"] == "bob@example.com"

    # Tenant B isolation
    list_b = client.get(
        "/newsletter/subscribers",
        headers={"X-Tenant-ID": tenant_b},
    )
    assert list_b.status_code == 200
    assert list_b.json()["data"]["total"] == 1
    assert list_b.json()["data"]["items"][0]["email"] == "carol@example.com"
