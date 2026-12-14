from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient


def test_sales_dashboard_calculates_revenue_and_gross_profit(
    client: TestClient,
) -> None:
    with patch("users.services.send_activation_email_task.delay"):
        user_id = client.post(
            "/users",
            json={
                "first_name": "Test",
                "last_name": "Customer",
                "email": "dashboard.customer@example.com",
                "password": "strongpassword",
            },
        ).json()["data"]["id"]

    category_id = client.post(
        "/inventory/categories",
        json={"name": "Dashboard category"},
    ).json()["data"]["id"]
    product_id = client.post(
        "/inventory/products",
        json={
            "sku": "DASHBOARD-ITEM",
            "name": "Dashboard item",
            "quantity": 10,
            "cost_price": "60.00",
            "selling_price": "100.00",
            "category_id": category_id,
        },
    ).json()["data"]["id"]

    completed_sale = client.post(
        "/sales",
        json={
            "channel": "pos",
            "payment_method": "cash",
            "amount_paid": "194.00",
            "discount_amount": "5.00",
            "tax_amount": "9.00",
            "items": [
                {
                    "product_id": product_id,
                    "quantity": 2,
                    "discount_amount": "10.00",
                }
            ],
        },
    )
    assert completed_sale.status_code == 201

    pending_sale = client.post(
        "/sales",
        json={
            "channel": "ecommerce",
            "customer_id": user_id,
            "payment_method": "card",
            "items": [{"product_id": product_id, "quantity": 1}],
        },
    )
    assert pending_sale.status_code == 201
    assert pending_sale.json()["data"]["status"] == "pending"

    today = datetime.now(timezone.utc).date().isoformat()
    response = client.get(
        "/sales/dashboard",
        params={"start_date": today, "end_date": today},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["order_count"] == 1
    assert Decimal(data["gross_revenue"]) == Decimal("200.00")
    assert Decimal(data["total_discounts"]) == Decimal("15.00")
    assert Decimal(data["net_revenue"]) == Decimal("185.00")
    assert Decimal(data["tax_collected"]) == Decimal("9.00")
    assert Decimal(data["cost_of_goods_sold"]) == Decimal("120.00")
    assert Decimal(data["gross_profit"]) == Decimal("65.00")
    assert Decimal(data["gross_margin_percent"]) == Decimal("35.14")
    assert Decimal(data["average_order_value"]) == Decimal("185.00")
    assert data["by_channel"]["pos"]["order_count"] == 1
    assert data["by_channel"]["ecommerce"]["order_count"] == 0
    assert len(data["daily"]) == 1
    assert data["daily"][0]["date"] == today


def test_sales_dashboard_rejects_reversed_date_range(client: TestClient) -> None:
    response = client.get(
        "/sales/dashboard",
        params={"start_date": "2026-02-01", "end_date": "2026-01-01"},
    )

    assert response.status_code == 422
