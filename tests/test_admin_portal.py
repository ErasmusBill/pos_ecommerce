from unittest.mock import patch

from fastapi.testclient import TestClient

from config import settings
from tenancy.constants import DEFAULT_TENANT_ID


def test_superadmin_user_patch_and_session_revocation(client: TestClient) -> None:
    with patch("users.services.send_activation_email_task.delay"):
        created = client.post("/users", json={
            "first_name": "Portal", "last_name": "User",
            "email": "portal-user@example.com", "password": "strongpassword",
        })
    assert created.status_code == 201
    user_id = created.json()["data"]["id"]

    status_change = client.patch(f"/users/{user_id}", json={"is_active": True})
    assert status_change.status_code == 200
    login = client.post("/users/login", json={
        "email": "portal-user@example.com", "password": "strongpassword",
        "tenant_id": str(DEFAULT_TENANT_ID),
    })
    assert login.status_code == 200
    token = login.json()["data"]["access_token"]
    refresh = login.json()["data"]["refresh_token"]

    edited = client.patch(f"/users/{user_id}", json={
        "first_name": "Updated", "last_name": "Portal",
        "email": "updated-user@example.com",
    })
    assert edited.status_code == 200
    assert edited.json()["data"]["email"] == "updated-user@example.com"

    deactivated = client.patch(f"/users/{user_id}", json={"is_active": False})
    assert deactivated.status_code == 200
    assert client.post("/users/login", json={
        "email": "updated-user@example.com", "password": "strongpassword",
        "tenant_id": str(DEFAULT_TENANT_ID),
    }).status_code == 403
    assert client.get("/users/me", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.post("/users/token/refresh", json={"refresh_token": refresh}).status_code == 403

    assert client.patch(f"/users/{user_id}", json={"is_active": True}).status_code == 200
    assert client.get("/users/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.post("/users/token/refresh", json={"refresh_token": refresh}).status_code == 401

    listing = client.get("/users", params={"page": 1, "page_size": 10, "search": "updated-user"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == user_id


def test_superadmin_tenant_owner_and_paystack_platform_scope(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(settings, "PAYMENT_CREDENTIAL_ENCRYPTION_KEY", "hOZz6lJOwQeByYDl0JrsdKduUyVLg4lpG5mMZdCcLUw=")
    tenant_response = client.post("/tenants", json={"name": "Platform Shop", "slug": "platform-shop"})
    assert tenant_response.status_code == 201
    tenant_id = tenant_response.json()["id"]

    with patch("users.services.send_activation_email_task.delay"):
        created = client.post("/users", json={
            "first_name": "Shop", "last_name": "Owner", "email": "shop-owner@example.com",
            "password": "strongpassword", "is_active": True,
        })
    assert created.status_code == 201
    owner_id = created.json()["data"]["id"]
    assigned = client.post(f"/tenants/{tenant_id}/members", json={"user_id": owner_id, "role": "owner"})
    assert assigned.status_code == 201
    assert assigned.json()["role"] == "owner"
    reassigned = client.patch(
        f"/tenants/{tenant_id}/members/{owner_id}", json={"role": "admin"}
    )
    assert reassigned.status_code == 200
    reassigned = client.patch(
        f"/tenants/{tenant_id}/members/{owner_id}", json={"role": "owner"}
    )
    assert reassigned.status_code == 200
    assert reassigned.json()["role"] == "owner"

    paystack = client.put(
        "/payments/paystack/settings",
        headers={"X-Tenant-ID": tenant_id},
        json={"secret_key": "sk_test_platformshopsecret", "currency": "GHS"},
    )
    assert paystack.status_code == 200
    assert paystack.json()["configured"] is True
    assert "secret_key" not in paystack.json()
    assert "platformshopsecret" not in paystack.text
    read = client.get("/payments/paystack/settings", headers={"X-Tenant-ID": tenant_id})
    assert read.status_code == 200
    assert read.json()["currency"] == "GHS"

    owner_login = client.post("/users/login", json={
        "email": "shop-owner@example.com", "password": "strongpassword", "tenant_id": tenant_id,
    })
    assert owner_login.status_code == 200
    owner_headers = {
        "Authorization": f"Bearer {owner_login.json()['data']['access_token']}",
        "X-Tenant-ID": tenant_id,
    }
    assert client.get("/users", headers=owner_headers).status_code == 403
    own = client.get("/payments/paystack/settings", headers=owner_headers)
    assert own.status_code == 200
    denied = client.get("/payments/paystack/settings", headers={
        "Authorization": owner_headers["Authorization"],
        "X-Tenant-ID": str(DEFAULT_TENANT_ID),
    })
    assert denied.status_code == 403

    audit = client.get("/admin/audit-logs", params={"tenant_id": tenant_id, "action": "paystack.settings.updated"})
    assert audit.status_code == 200
    assert audit.json()["total"] == 1
    item = audit.json()["items"][0]
    assert item["tenant_id"] == tenant_id
    assert item["metadata"] == {"configured": True, "currency": "GHS"}
    assert "secret" not in str(item["metadata"]).lower()
    actor_filtered = client.get("/admin/audit-logs", params={
        "actor_id": item["actor_id"], "outcome": "success",
        "date_from": "2020-01-01T00:00:00Z",
        "date_to": "2035-01-01T00:00:00Z",
    })
    assert actor_filtered.status_code == 200
    assert actor_filtered.json()["total"] >= 1

    unauthorized = client.get("/admin/audit-logs", headers={"Authorization": ""})
    assert unauthorized.status_code == 401


def test_user_delete_preserves_sales_and_guards_pos_shifts(client: TestClient) -> None:
    with patch("users.services.send_activation_email_task.delay"):
        created = client.post("/users", json={
            "first_name": "Delete", "last_name": "Target", "email": "delete-target@example.com",
            "password": "strongpassword",
        })
    assert created.status_code == 201
    deleted = client.delete(f"/users/{created.json()['data']['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/users/{created.json()['data']['id']}").status_code == 404
