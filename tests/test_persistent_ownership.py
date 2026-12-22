from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from main import app


def _create_verified_user(client: TestClient, email: str, first_name: str, last_name: str) -> str:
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
    return user_id


def test_persistent_ownership_login_refresh_and_shop_access(client: TestClient) -> None:
    owner1_id = _create_verified_user(client, "owner1@example.com", "Owner", "One")
    owner2_id = _create_verified_user(client, "owner2@example.com", "Owner", "Two")
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}

    # Create Shop A with owner1 via POST /admin/tenants
    shop_a = client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Shop Alpha", "slug": "shop-alpha", "owner_user_id": owner1_id},
    )
    assert shop_a.status_code == 201, shop_a.text
    shop_a_id = shop_a.json()["id"]

    # Owner1 logs in with no tenant_id -> auto-selects Shop A with tenant_role="owner"
    login1 = client.post(
        "/users/login",
        json={"email": "owner1@example.com", "password": "strongpassword"},
    )
    assert login1.status_code == 200, login1.text
    ldata = login1.json()["data"]
    assert ldata["tenant_id"] == shop_a_id
    assert ldata["tenant_role"] == "owner"
    assert len(ldata["tenant_memberships"]) == 1
    assert ldata["tenant_memberships"][0]["role"] == "owner"
    assert ldata["user"]["tenant_memberships"][0]["slug"] == "shop-alpha"

    owner1_headers = {
        "Authorization": f"Bearer {ldata['access_token']}",
        "X-Tenant-ID": shop_a_id,
    }

    # GET /tenants for signed-in owner returns only their active memberships with membership_role="owner"
    my_tenants = client.get("/tenants", headers=owner1_headers)
    assert my_tenants.status_code == 200
    assert len(my_tenants.json()) == 1
    assert my_tenants.json()[0]["id"] == shop_a_id
    assert my_tenants.json()[0]["membership_role"] == "owner"

    # GET /users/me and GET /users/me/tenants expose persisted memberships
    me = client.get("/users/me", headers=owner1_headers)
    assert me.status_code == 200
    assert me.json()["data"]["tenant_memberships"][0]["role"] == "owner"

    me_tenants = client.get("/users/me/tenants", headers=owner1_headers)
    assert me_tenants.status_code == 200
    assert me_tenants.json()["data"][0]["tenant_id"] == shop_a_id
    assert me_tenants.json()["data"][0]["role"] == "owner"

    # Owner1 can access Shop A admin/storefront routes immediately after login
    cat = client.post("/inventory/categories", headers=owner1_headers, json={"name": "Owner Cat"})
    assert cat.status_code == 201
    sf = client.patch(
        f"/tenants/{shop_a_id}/storefront",
        headers=owner1_headers,
        json={"storefront_hero_title": "Welcome to Alpha"},
    )
    assert sf.status_code == 200

    # Refresh token preserves tenant_id, tenant_role="owner", and tenant_memberships
    ref = client.post("/users/token/refresh", json={"refresh_token": ldata["refresh_token"]})
    assert ref.status_code == 200
    rdata = ref.json()["data"]
    assert rdata["tenant_id"] == shop_a_id
    assert rdata["tenant_role"] == "owner"
    assert rdata["tenant_memberships"][0]["role"] == "owner"

    # Transfer ownership to owner2 via PUT /admin/tenants/{id}/owner
    transfer = client.put(
        f"/admin/tenants/{shop_a_id}/owner",
        headers=admin_headers,
        json={"user_id": owner2_id},
    )
    assert transfer.status_code == 200
    assert transfer.json()["owner"]["tenant_id"] == shop_a_id
    assert transfer.json()["owner"]["user_id"] == owner2_id
    assert transfer.json()["owner"]["role"] == "owner"
    assert transfer.json()["owner"]["is_active"] is True

    # Audit log recorded the transfer
    audits = client.get(
        f"/admin/audit-logs?tenant_id={shop_a_id}&action=tenant.owner.assigned",
        headers=admin_headers,
    )
    assert audits.status_code == 200
    assert audits.json()["total"] >= 2

    # Owner1 is now demoted to "admin" on Shop A
    owner1_tenants_after = client.get("/tenants", headers=owner1_headers).json()
    assert owner1_tenants_after[0]["membership_role"] == "admin"

    # Create Shop B and assign owner2 as owner too -> multi-shop login returns memberships with role
    shop_b = client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Shop Beta", "slug": "shop-beta", "owner_user_id": owner2_id},
    )
    assert shop_b.status_code == 201
    shop_b_id = shop_b.json()["id"]

    multi_login = client.post(
        "/users/login",
        json={"email": "owner2@example.com", "password": "strongpassword"},
    )
    assert multi_login.status_code == 409
    tenants_choice = multi_login.json()["detail"]["tenants"]
    assert len(tenants_choice) == 2
    assert all(item["role"] == "owner" for item in tenants_choice)

    # Selecting Shop B explicitly logs in as owner of Shop B
    chosen_login = client.post(
        "/users/login",
        json={
            "email": "owner2@example.com",
            "password": "strongpassword",
            "tenant_id": shop_b_id,
        },
    )
    assert chosen_login.status_code == 200
    assert chosen_login.json()["data"]["tenant_id"] == shop_b_id
    assert chosen_login.json()["data"]["tenant_role"] == "owner"
    assert len(chosen_login.json()["data"]["tenant_memberships"]) == 2


def test_owner_assignment_guards_and_unauthorized(client: TestClient) -> None:
    user_id = _create_verified_user(client, "regular@example.com", "Reg", "Ular")
    inactive_id = _create_verified_user(client, "disabled@example.com", "Dis", "Abled")
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}
    assert client.patch(f"/users/{inactive_id}/status", headers=admin_headers, json={"is_active": False}).status_code == 200

    shop = client.post(
        "/admin/tenants",
        headers=admin_headers,
        json={"name": "Guard Shop", "slug": "guard-shop", "owner_user_id": user_id},
    )
    assert shop.status_code == 201
    shop_id = shop.json()["id"]

    # Regular owner cannot call PUT /admin/tenants/{id}/owner -> 403
    user_login = client.post(
        "/users/login",
        json={"email": "regular@example.com", "password": "strongpassword"},
    )
    user_headers = {"Authorization": f"Bearer {user_login.json()['data']['access_token']}"}
    assert client.put(
        f"/admin/tenants/{shop_id}/owner",
        headers=user_headers,
        json={"user_id": user_id},
    ).status_code == 403

    # Unknown tenant -> 404; unknown user -> 404; inactive user -> 400
    assert client.put(
        f"/admin/tenants/{uuid4()}/owner",
        headers=admin_headers,
        json={"user_id": user_id},
    ).status_code == 404
    assert client.put(
        f"/admin/tenants/{shop_id}/owner",
        headers=admin_headers,
        json={"user_id": str(uuid4())},
    ).status_code == 404
    assert client.put(
        f"/admin/tenants/{shop_id}/owner",
        headers=admin_headers,
        json={"user_id": inactive_id},
    ).status_code == 400
