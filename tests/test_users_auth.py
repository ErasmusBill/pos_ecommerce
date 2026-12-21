from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from common.utils import create_access_token
from users.schema import UserRead


def test_user_activation_jwt_and_rbac_flow(client: TestClient) -> None:
    with patch("users.services.send_activation_email_task.delay") as mock_act:
        r = client.post(
            "/users",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.com",
                "password": "strongpassword",
            },
        )
        assert r.status_code == 201
        user_id = r.json()["data"]["id"]
        _, act_token = mock_act.call_args[0]

    # Unverified user cannot log in
    assert (
        client.post(
            "/users/login",
            json={"email": "ada@example.com", "password": "strongpassword"},
        ).status_code
        == 403
    )

    # Activate and log in
    assert client.post("/users/activate", json={"token": act_token}).status_code == 200
    login = client.post(
        "/users/login",
        json={"email": "ada@example.com", "password": "strongpassword"},
    )
    assert login.status_code == 200
    access1 = login.json()["data"]["access_token"]
    refresh1 = login.json()["data"]["refresh_token"]

    # /users/me requires valid Bearer token
    me = client.get("/users/me", headers={"Authorization": f"Bearer {access1}"})
    assert me.status_code == 200
    assert me.json()["data"]["email"] == "ada@example.com"

    # Refresh token rotation
    ref = client.post("/users/token/refresh", json={"refresh_token": refresh1})
    assert ref.status_code == 200
    access2 = ref.json()["data"]["access_token"]
    refresh2 = ref.json()["data"]["refresh_token"]
    assert (
        client.post("/users/token/refresh", json={"refresh_token": refresh1}).status_code
        == 401
    )

    # Logout blocklists access token & revokes refresh token
    out = client.post(
        "/users/logout",
        headers={"Authorization": f"Bearer {access2}"},
        json={"refresh_token": refresh2},
    )
    assert out.status_code == 200
    assert (
        client.get("/users/me", headers={"Authorization": f"Bearer {access2}"}).status_code
        == 401
    )
    assert (
        client.post("/users/token/refresh", json={"refresh_token": refresh2}).status_code
        == 401
    )
    assert user_id


def test_only_superusers_can_set_activation_when_creating_users(client: TestClient) -> None:
    with patch("users.services.send_activation_email_task.delay") as mock_act:
        anonymous = client.post(
            "/users",
            headers={"Authorization": ""},
            json={
                "first_name": "Anonymous",
                "last_name": "Creator",
                "email": "anonymous@example.com",
                "password": "strongpassword",
                "is_active": True,
            },
        )
        assert anonymous.status_code == 403
        mock_act.assert_not_called()

        created = client.post(
            "/users",
            headers={"Authorization": ""},
            json={
                "first_name": "Regular",
                "last_name": "User",
                "email": "regular@example.com",
                "password": "strongpassword",
            },
        )
        assert created.status_code == 201
        _, activation_token = mock_act.call_args.args
        assert client.post(
            "/users/activate", json={"token": activation_token}
        ).status_code == 200
        login = client.post(
            "/users/login",
            json={"email": "regular@example.com", "password": "strongpassword"},
        )
        assert login.status_code == 200
        access_token = login.json()["data"]["access_token"]

        forbidden = client.post(
            "/users",
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "first_name": "Unauthorized",
                "last_name": "Activation",
                "email": "unauthorized@example.com",
                "password": "strongpassword",
                "is_active": True,
            },
        )
        assert forbidden.status_code == 403
        assert mock_act.call_count == 1


def test_superuser_can_create_an_active_verified_user(client: TestClient) -> None:
    now = datetime.now(timezone.utc)
    admin = UserRead(
        id=uuid4(),
        first_name="Admin",
        last_name="User",
        email="admin@example.com",
        is_active=True,
        is_email_verified=True,
        is_superuser=True,
        created_at=now,
        updated_at=now,
    )
    access_token, _ = create_access_token(str(admin.id))

    with (
        patch(
            "users.dependencies.get_user_by_id",
            new_callable=AsyncMock,
            return_value=admin,
        ),
        patch("users.services.send_activation_email_task.delay") as mock_act,
    ):
        response = client.post(
            "/users",
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "first_name": "Enabled",
                "last_name": "User",
                "email": "enabled@example.com",
                "password": "strongpassword",
                "is_active": True,
            },
        )

    assert response.status_code == 201
    assert response.json()["data"]["is_active"] is True
    assert response.json()["data"]["is_email_verified"] is True
    mock_act.assert_not_called()

    login = client.post(
        "/users/login",
        json={"email": "enabled@example.com", "password": "strongpassword"},
    )
    assert login.status_code == 200


def test_login_rate_limiting(client: TestClient) -> None:
    for _ in range(10):
        resp = client.post(
            "/users/login",
            json={"email": "nobody@example.com", "password": "wrongpassword"},
        )
        assert resp.status_code == 401

    limited = client.post(
        "/users/login",
        json={"email": "nobody@example.com", "password": "wrongpassword"},
    )
    assert limited.status_code == 429
    assert limited.headers.get("Retry-After") == "60"

    # Separate client IP via X-Forwarded-For gets its own bucket
    other_ip = client.post(
        "/users/login",
        headers={"X-Forwarded-For": "203.0.113.42, 10.0.0.1"},
        json={"email": "nobody@example.com", "password": "wrongpassword"},
    )
    assert other_ip.status_code == 401
