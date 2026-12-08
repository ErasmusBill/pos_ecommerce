import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient

from config import settings


def test_ecommerce_checkout_paystack_webhook_and_pos_shift(client: TestClient) -> None:
    # Create user (cashier & customer)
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

    # Create category, product, and promo code
    cat_id = client.post("/inventory/categories", json={"name": "Electronics"}).json()["data"]["id"]
    prod_id = client.post(
        "/inventory/products",
        json={
            "sku": "EL-01",
            "name": "Headphones",
            "quantity": 10,
            "cost_price": "20.00",
            "selling_price": "50.00",
            "category_id": cat_id,
        },
    ).json()["data"]["id"]

    client.post(
        "/discount",
        json={
            "name": "Welcome 10%",
            "code": "WELCOME10",
            "discount_type": "percentage",
            "value": "10.00",
            "scope": "order",
        },
    )

    # 1. E-commerce cart checkout with promo code + delivery -> PENDING sale
    assert (
        client.post(
            f"/cart/items?user_id={user_id}",
            json={"product_id": prod_id, "quantity": 2},
        ).status_code
        == 200
    )
    co = client.post(
        f"/cart/checkout?user_id={user_id}",
        json={
            "payment_method": "card",
            "discount_code": "WELCOME10",
            "delivery": {
                "recipient_name": "Ada Lovelace",
                "recipient_phone": "+233200000000",
                "address_line": "10 Downing St",
                "city": "Accra",
                "country": "Ghana",
            },
        },
    )
    assert co.status_code == 201
    sale_id = co.json()["data"]["id"]
    assert co.json()["data"]["status"] == "pending"
    assert Decimal(co.json()["data"]["total_amount"]) == Decimal("90.00")

    # 2. Initiate Paystack payment (idempotent)
    init1 = client.post(
        "/payments/initiate",
        json={"sale_id": sale_id, "provider": "paystack", "idempotency_key": "idem-1"},
    )
    assert init1.status_code == 201
    ref = init1.json()["data"]["reference"]
    init2 = client.post(
        "/payments/initiate",
        json={"sale_id": sale_id, "provider": "paystack", "idempotency_key": "idem-1"},
    )
    assert init2.status_code == 200 and init2.json()["data"]["reference"] == ref

    # 3. Signed Paystack webhook marks payment SUCCESS and sale COMPLETED
    payload = json.dumps({"event": "charge.success", "data": {"reference": ref}}).encode()
    with patch.object(settings, "PAYSTACK_SECRET_KEY", "test_paystack_secret"):
        sig = hmac.new(b"test_paystack_secret", payload, hashlib.sha512).hexdigest()
        # Bad signature -> 401
        assert (
            client.post(
                "/payments/webhooks/paystack",
                content=payload,
                headers={"X-Paystack-Signature": "bad"},
            ).status_code
            == 401
        )
        # Valid signature -> 200
        wh = client.post(
            "/payments/webhooks/paystack",
            content=payload,
            headers={"X-Paystack-Signature": sig},
        )
        assert wh.status_code == 200
        assert wh.json()["data"]["status"] == "success"
        # Duplicate webhook -> idempotent 200
        wh_dup = client.post(
            "/payments/webhooks/paystack",
            content=payload,
            headers={"X-Paystack-Signature": sig},
        )
        assert wh_dup.status_code == 200

    assert client.get(f"/sales/{sale_id}").json()["data"]["status"] == "completed"

    # 4. POS Shift open -> POS cash sale -> Z-report -> close shift
    sh = client.post(
        "/sales/shifts/open",
        json={"cashier_id": user_id, "opening_float": "100.00"},
    )
    assert sh.status_code == 201
    shift_id = sh.json()["data"]["id"]

    pos_sale = client.post(
        "/sales",
        json={
            "channel": "pos",
            "cashier_id": user_id,
            "payment_method": "cash",
            "amount_paid": "50.00",
            "items": [{"product_id": prod_id, "quantity": 1}],
        },
    )
    assert pos_sale.status_code == 201

    z_rep = client.get(f"/sales/shifts/{shift_id}/z-report")
    assert z_rep.status_code == 200
    assert z_rep.json()["data"]["total_sales_count"] == 1
    assert Decimal(z_rep.json()["data"]["expected_cash"]) == Decimal("150.00")

    closed = client.post(
        f"/sales/shifts/{shift_id}/close",
        json={"closing_cash_counted": "148.00"},
    )
    assert closed.status_code == 200
    assert Decimal(closed.json()["data"]["variance"]) == Decimal("-2.00")
