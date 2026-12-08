from unittest.mock import patch

from fastapi.testclient import TestClient


def test_notification_lifecycle_and_email_task(client: TestClient) -> None:
    with patch("users.services.send_activation_email_task.delay"):
        user_id = client.post(
            "/users",
            json={
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.com",
                "password": "strongpassword",
            },
        ).json()["data"]["id"]

    # 1. Create in-app + email notification -> queues Celery task
    with patch("notification.services.send_notification_email_task.delay") as mock_email:
        n1 = client.post(
            "/notifications",
            json={
                "user_id": user_id,
                "title": "Order Confirmed",
                "message": "Your order ORD-123 has been confirmed.",
                "notification_type": "order_confirmation",
                "channel": "both",
                "send_email_to": "ada@example.com",
            },
        )
        assert n1.status_code == 201
        n1_id = n1.json()["data"]["id"]
        mock_email.assert_called_once_with(
            "ada@example.com",
            "Order Confirmed",
            "Your order ORD-123 has been confirmed.",
        )

    # 2. Create second in-app notification
    n2 = client.post(
        "/notifications",
        json={
            "user_id": user_id,
            "title": "Package Shipped",
            "message": "Your package is on the way.",
            "notification_type": "delivery_update",
            "channel": "in_app",
        },
    )
    assert n2.status_code == 201

    # 3. Unread count & paginated list
    assert client.get(f"/notifications/unread-count?user_id={user_id}").json()["data"]["unread_count"] == 2
    assert client.get(f"/notifications?user_id={user_id}&unread_only=true").json()["data"]["total"] == 2

    # 4. Mark one read -> unread count drops to 1
    assert client.patch(f"/notifications/{n1_id}/read?user_id={user_id}").status_code == 200
    assert client.get(f"/notifications/unread-count?user_id={user_id}").json()["data"]["unread_count"] == 1

    # 5. Mark all read -> unread count drops to 0
    assert client.post(f"/notifications/read-all?user_id={user_id}").status_code == 200
    assert client.get(f"/notifications/unread-count?user_id={user_id}").json()["data"]["unread_count"] == 0

    # 6. Delete notification
    assert client.delete(f"/notifications/{n1_id}?user_id={user_id}").status_code == 200
    assert client.get(f"/notifications?user_id={user_id}").json()["data"]["total"] == 1
