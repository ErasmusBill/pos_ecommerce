from unittest.mock import patch

from fastapi.testclient import TestClient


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
