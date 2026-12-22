from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from main import app


def _create_user_and_token(client: TestClient, email: str, first_name: str = "Shop", last_name: str = "User") -> tuple[str, str]:
    with patch("users.services.send_activation_email_task.delay") as mock_act:
        r = client.post(
            "/users",
            json={
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "password": "strongpassword",
            },
        )
        assert r.status_code == 201, r.text
        user_id = r.json()["data"]["id"]
        _, act_token = mock_act.call_args[0]
    assert client.post("/users/activate", json={"token": act_token}).status_code == 200
    login = client.post("/users/login", json={"email": email, "password": "strongpassword"})
    assert login.status_code == 200, login.text
    return user_id, login.json()["data"]["access_token"]


def test_shop_request_submission_validation_and_authorization(client: TestClient) -> None:
    user_id, user_token = _create_user_and_token(client, "requester@example.com", "Ada", "Lovelace")
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    # Unauthenticated request rejected
    assert client.post(
        "/tenants/requests",
        headers={"Authorization": ""},
        json={"shop_name": "Sunday Market", "requested_slug": "sunday-market"},
    ).status_code in (401, 403)

    # Validation errors
    assert client.post(
        "/tenants/requests",
        headers=user_headers,
        json={"shop_name": "   ", "requested_slug": "sunday-market"},
    ).status_code == 422
    assert client.post(
        "/tenants/requests",
        headers=user_headers,
        json={"shop_name": "Sunday Market", "requested_slug": "Invalid Slug!"},
    ).status_code == 422
    assert client.post(
        "/tenants/requests",
        headers=user_headers,
        json={"shop_name": "Sunday Market", "requested_slug": "sunday-market", "message": "x" * 1001},
    ).status_code == 422

    # Valid submission derives user_id from session (ignores spoofed user_id)
    sub = client.post(
        "/tenants/requests",
        headers=user_headers,
        json={
            "shop_name": "Sunday Market",
            "requested_slug": "sunday-market",
            "message": "Selling fresh groceries",
            "user_id": str(uuid4()),
        },
    )
    assert sub.status_code == 201, sub.text
    body = sub.json()
    assert body["user_id"] == user_id
    assert body["user_name"] == "Ada Lovelace"
    assert body["user_email"] == "requester@example.com"
    assert body["shop_name"] == "Sunday Market"
    assert body["requested_slug"] == "sunday-market"
    assert body["status"] == "pending"
    req_id = body["id"]

    # Duplicate pending slug for same user -> 409
    dup = client.post(
        "/tenants/requests",
        headers=user_headers,
        json={"shop_name": "Sunday Market 2", "requested_slug": "sunday-market"},
    )
    assert dup.status_code == 409

    # Non-superadmin user cannot access any /admin/* route
    assert client.get("/admin/tenant-requests", headers=user_headers).status_code == 403
    assert client.post(
        "/admin/tenants",
        headers=user_headers,
        json={"name": "Rogue Shop", "slug": "rogue-shop", "owner_user_id": user_id},
    ).status_code == 403
    assert client.post(
        f"/admin/tenant-requests/{req_id}/approve",
        headers=user_headers,
        json={"tenant_name": "Sunday Market", "tenant_slug": "sunday-market", "owner_user_id": user_id},
    ).status_code == 403
    assert client.post(
        f"/admin/tenant-requests/{req_id}/reject",
        headers=user_headers,
        json={"admin_note": "Nope"},
    ).status_code == 403
    assert client.put(
        f"/admin/tenants/{uuid4()}/owner",
        headers=user_headers,
        json={"user_id": user_id},
    ).status_code == 403

    # Superadmin can list & filter paginated requests
    listing = client.get("/admin/tenant-requests?status=pending&page=1&page_size=100", headers=admin_headers)
    assert listing.status_code == 200
    ldata = listing.json()
    assert ldata["total"] == 1
    assert ldata["page"] == 1
    assert ldata["page_size"] == 100
    assert ldata["items"][0]["id"] == req_id


def test_admin_create_tenant_and_rollback(client: TestClient) -> None:
    owner_id, _ = _create_user_and_token(client, "owner@example.com", "Owner", "One")
    inactive_id, _ = _create_user_and_token(client, "inactive@example.com", "In", "Active")
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}
    assert client.patch(f"/users/{inactive_id}/status", headers=admin_headers, json={"is_active": False}).status_code == 200

    # Unknown or inactive owner fails without creating partial tenant
    assert client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Ghost Shop", "slug": "ghost-shop", "owner_user_id": str(uuid4())},
    ).status_code == 404
    assert client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Inactive Shop", "slug": "inactive-shop", "owner_user_id": inactive_id},
    ).status_code == 400
    assert client.get("/tenants/resolve/inactive-shop").status_code == 404

    # Valid atomic creation
    created = client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Direct Shop", "slug": "direct-shop", "owner_user_id": owner_id},
    )
    assert created.status_code == 201, created.text
    tenant_id = created.json()["id"]

    # Owner membership created and active
    members = client.get(f"/tenants/{tenant_id}/members", headers=admin_headers).json()
    assert len(members) == 1
    assert members[0]["user_id"] == owner_id
    assert members[0]["role"] == "owner"
    assert members[0]["is_active"] is True

    # Duplicate slug -> 409
    assert client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Direct Shop 2", "slug": "direct-shop", "owner_user_id": owner_id},
    ).status_code == 409


def test_approve_reject_and_owner_transfer_lifecycle(client: TestClient) -> None:
    user1_id, user1_token = _create_user_and_token(client, "u1@example.com", "First", "Owner")
    user2_id, _ = _create_user_and_token(client, "u2@example.com", "Second", "Owner")
    inactive_id, _ = _create_user_and_token(client, "u3@example.com", "Disabled", "User")

    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}
    user1_headers = {"Authorization": f"Bearer {user1_token}"}
    assert client.patch(f"/users/{inactive_id}/status", headers=admin_headers, json={"is_active": False}).status_code == 200

    # Submit two requests
    req1 = client.post(
        "/tenants/requests",
        headers=user1_headers,
        json={"shop_name": "Sunday Market", "requested_slug": "sunday-market"},
    ).json()
    req2 = client.post(
        "/tenants/requests",
        headers=user1_headers,
        json={"shop_name": "Monday Market", "requested_slug": "monday-market"},
    ).json()

    # Approving with inactive owner fails (400) and leaves request pending with no tenant
    bad_approve = client.post(
        f"/admin/tenant-requests/{req1['id']}/approve",
        headers=admin_headers,
        json={"tenant_name": "Sunday Market", "tenant_slug": "sunday-market", "owner_user_id": inactive_id},
    )
    assert bad_approve.status_code == 400
    assert client.get("/tenants/resolve/sunday-market").status_code == 404

    # Approve req1 atomically
    approved = client.post(
        f"/admin/tenant-requests/{req1['id']}/approve",
        headers=admin_headers,
        json={"tenant_name": "Sunday Market", "tenant_slug": "sunday-market", "owner_user_id": user1_id},
    )
    assert approved.status_code == 200, approved.text
    app_data = approved.json()
    assert app_data["request"]["status"] == "approved"
    tenant_id = app_data["tenant"]["id"]
    assert app_data["request"]["tenant_id"] == tenant_id

    # Repeated approve or reject on already approved request -> 409
    assert client.post(
        f"/admin/tenant-requests/{req1['id']}/approve",
        headers=admin_headers,
        json={"tenant_name": "Sunday Market", "tenant_slug": "sunday-market-2", "owner_user_id": user1_id},
    ).status_code == 409
    assert client.post(
        f"/admin/tenant-requests/{req1['id']}/reject",
        headers=admin_headers,
        json={"admin_note": "Too late"},
    ).status_code == 409

    # Reject req2 with admin_note, then repeated reject/approve -> 409
    rejected = client.post(
        f"/admin/tenant-requests/{req2['id']}/reject",
        headers=admin_headers,
        json={"admin_note": "Duplicate shop concept"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["admin_note"] == "Duplicate shop concept"
    assert client.post(
        f"/admin/tenant-requests/{req2['id']}/reject",
        headers=admin_headers,
    ).status_code == 409
    assert client.post(
        f"/admin/tenant-requests/{req2['id']}/approve",
        headers=admin_headers,
        json={"tenant_name": "Monday Market", "tenant_slug": "monday-market", "owner_user_id": user1_id},
    ).status_code == 409

    # Owner transfer: reject unknown (404) and inactive (400)
    assert client.put(
        f"/admin/tenants/{tenant_id}/owner",
        headers=admin_headers,
        json={"user_id": str(uuid4())},
    ).status_code == 404
    assert client.put(
        f"/admin/tenants/{tenant_id}/owner",
        headers=admin_headers,
        json={"user_id": inactive_id},
    ).status_code == 400

    # Valid owner transfer promotes user2 to owner and demotes user1 to admin
    transfer = client.put(
        f"/admin/tenants/{tenant_id}/owner",
        headers=admin_headers,
        json={"user_id": user2_id},
    )
    assert transfer.status_code == 200, transfer.text
    assert transfer.json()["owner"]["user_id"] == user2_id
    assert transfer.json()["owner"]["role"] == "owner"

    members = {
        m["user_id"]: m["role"]
        for m in client.get(f"/tenants/{tenant_id}/members", headers=admin_headers).json()
    }
    assert members[user2_id] == "owner"
    assert members[user1_id] == "admin"
