import hashlib
import hmac
import json
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from cryptography.fernet import Fernet
import httpx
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

    tenant_paystack_secret = "sk_test_tenant_account_secret"
    encryption_key = Fernet.generate_key().decode("ascii")
    paystack_response = httpx.Response(
        200,
        json={
            "status": True,
            "data": {
                "reference": "will-be-replaced",
                "authorization_url": "https://checkout.paystack.test/example",
                "access_code": "test-access-code",
            },
        },
    )

    async def initialize_paystack(
        _client: httpx.AsyncClient, _url: str, **kwargs: Any
    ) -> httpx.Response:
        body = kwargs["json"]
        assert body["amount"] == 9000
        assert body["currency"] == "GHS"
        assert body["email"] == "ada@example.com"
        assert body["callback_url"] == "https://shop.example/paystack/return"
        response_body = paystack_response.json()
        response_body["data"]["reference"] = body["reference"]
        return httpx.Response(
            200,
            json=response_body,
            request=httpx.Request("POST", _url),
        )

    # 2. Initiate Paystack payment (idempotent)
    with (
        patch.object(settings, "PAYMENT_CREDENTIAL_ENCRYPTION_KEY", encryption_key),
        patch(
            "payments.services.httpx.AsyncClient.post",
            autospec=True,
            side_effect=initialize_paystack,
        ),
    ):
        configured = client.put(
            "/payments/paystack/settings",
            json={
                "secret_key": tenant_paystack_secret,
                "currency": "GHS",
                "callback_url": "https://shop.example/paystack/return",
            },
        )
        assert configured.status_code == 200
        assert configured.json()["configured"] is True
        assert configured.json()["callback_url"] == "https://shop.example/paystack/return"
        assert tenant_paystack_secret not in configured.text

        init1 = client.post(
            "/payments/initiate",
            json={
                "sale_id": sale_id,
                "provider": "paystack",
                "idempotency_key": "idem-1",
            },
        )
        assert init1.status_code == 201
        ref = init1.json()["data"]["reference"]
        assert init1.json()["data"]["authorization_url"]
        assert init1.json()["data"]["access_code"] == "test-access-code"
        init2 = client.post(
            "/payments/initiate",
            json={
                "sale_id": sale_id,
                "provider": "paystack",
                "idempotency_key": "idem-1",
            },
        )
        assert init2.status_code == 200 and init2.json()["data"]["reference"] == ref

        # 3. Signed Paystack webhook marks payment SUCCESS and sale COMPLETED
        payload = json.dumps(
            {
                "event": "charge.success",
                "data": {
                    "reference": ref,
                    "amount": 9000,
                    "currency": "GHS",
                },
            }
        ).encode()
        sig = hmac.new(
            tenant_paystack_secret.encode("utf-8"),
            payload,
            hashlib.sha512,
        ).hexdigest()
        mismatched_payload = json.dumps(
            {
                "event": "charge.success",
                "data": {
                    "reference": ref,
                    "amount": 8999,
                    "currency": "GHS",
                },
            }
        ).encode()
        mismatched_signature = hmac.new(
            tenant_paystack_secret.encode("utf-8"),
            mismatched_payload,
            hashlib.sha512,
        ).hexdigest()
        mismatch_response = client.post(
            "/payments/webhooks/paystack",
            content=mismatched_payload,
            headers={"X-Paystack-Signature": mismatched_signature},
        )
        assert mismatch_response.status_code == 400
        assert client.get(f"/payments/reference/{ref}").json()["data"]["status"] == "pending"
        # Bad signature -> 401
        assert (
            client.post(
                "/payments/webhooks/paystack",
                content=payload,
                headers={"X-Paystack-Signature": "bad"},
            ).status_code
            == 401
        )

        async def verify_paystack(
            _client: httpx.AsyncClient, url: str, **kwargs: Any
        ) -> httpx.Response:
            assert url.endswith(f"/transaction/verify/{ref}")
            assert kwargs["headers"]["Authorization"] == (
                f"Bearer {tenant_paystack_secret}"
            )
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "reference": ref,
                        "status": "success",
                        "amount": 8999,
                        "currency": "GHS",
                    },
                },
                request=httpx.Request("GET", url),
            )

        with patch(
            "payments.services.httpx.AsyncClient.get",
            autospec=True,
            side_effect=verify_paystack,
        ):
            mismatch = client.post("/payments/verify", json={"reference": ref})
        assert mismatch.status_code == 502
        assert client.get(f"/payments/reference/{ref}").json()["data"]["status"] == "pending"

        async def verify_successful_paystack(
            _client: httpx.AsyncClient, url: str, **kwargs: Any
        ) -> httpx.Response:
            assert url.endswith(f"/transaction/verify/{ref}")
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "reference": ref,
                        "status": "success",
                        "amount": 9000,
                        "currency": "GHS",
                    },
                },
                request=httpx.Request("GET", url),
            )

        with patch(
            "payments.services.httpx.AsyncClient.get",
            autospec=True,
            side_effect=verify_successful_paystack,
        ):
            verified = client.post("/payments/verify", json={"reference": ref})
        assert verified.status_code == 200
        assert verified.json()["data"]["status"] == "success"

        # Valid signature -> 200
        wh = client.post(
            "/payments/webhooks/paystack",
            content=payload,
            headers={
                "X-Paystack-Signature": sig,
                "X-Tenant-ID": "",
                "Authorization": "",
            },
        )
        assert wh.status_code == 200
        assert wh.json()["data"]["status"] == "success"
        # Duplicate webhook -> idempotent 200
        wh_dup = client.post(
            "/payments/webhooks/paystack",
            content=payload,
            headers={
                "X-Paystack-Signature": sig,
                "X-Tenant-ID": "",
                "Authorization": "",
            },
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


def test_paystack_webhook_uses_payment_tenant_credentials(client: TestClient) -> None:
    from common.utils import create_access_token

    admin_id = client.get("/users/me").json()["data"]["id"]
    tenant_response = client.post(
        "/tenants",
        json={"name": "Second Paystack Shop", "slug": "second-paystack-shop"},
    )
    assert tenant_response.status_code == 201
    tenant_id = tenant_response.json()["id"]
    tenant_token, _ = create_access_token(
        admin_id,
        {"tenant_id": tenant_id},
    )
    tenant_headers = {
        "Authorization": f"Bearer {tenant_token}",
        "X-Tenant-ID": tenant_id,
    }

    default_secret = "sk_test_default_shop_secret"
    tenant_secret = "sk_test_second_shop_secret"
    encryption_key = Fernet.generate_key().decode("ascii")

    async def initialize_paystack(
        _client: httpx.AsyncClient, url: str, **kwargs: Any
    ) -> httpx.Response:
        body = kwargs["json"]
        assert body["amount"] == 1234
        assert body["currency"] == "USD"
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "reference": body["reference"],
                    "authorization_url": "https://checkout.paystack.test/tenant",
                    "access_code": "tenant-access-code",
                },
            },
            request=httpx.Request("POST", url),
        )

    with (
        patch.object(settings, "PAYMENT_CREDENTIAL_ENCRYPTION_KEY", encryption_key),
        patch(
            "payments.services.httpx.AsyncClient.post",
            autospec=True,
            side_effect=initialize_paystack,
        ),
    ):
        default_config = client.put(
            "/payments/paystack/settings",
            json={"secret_key": default_secret, "currency": "GHS"},
        )
        assert default_config.status_code == 200

        client.headers.update(tenant_headers)
        tenant_config = client.put(
            "/payments/paystack/settings",
            json={"secret_key": tenant_secret, "currency": "USD"},
        )
        assert tenant_config.status_code == 200
        assert tenant_config.json()["currency"] == "USD"
        assert default_secret not in tenant_config.text
        assert tenant_secret not in tenant_config.text

        category = client.post(
            "/inventory/categories",
            json={"name": "Tenant-exclusive category"},
        )
        assert category.status_code == 201
        product = client.post(
            "/inventory/products",
            json={
                "name": "Tenant-exclusive item",
                "quantity": 2,
                "cost_price": "5.00",
                "selling_price": "12.34",
                "category_id": category.json()["data"]["id"],
            },
        )
        assert product.status_code == 201
        sale = client.post(
            "/sales",
            json={
                "channel": "ecommerce",
                "customer_id": admin_id,
                "payment_method": "card",
                "items": [
                    {"product_id": product.json()["data"]["id"], "quantity": 1}
                ],
            },
        )
        assert sale.status_code == 201
        payment = client.post(
            "/payments/initiate",
            json={
                "sale_id": sale.json()["data"]["id"],
                "provider": "paystack",
                "customer_email": "test-admin@example.com",
            },
        )
        assert payment.status_code == 201
        reference = payment.json()["data"]["reference"]

        payload = json.dumps(
            {
                "event": "charge.success",
                "data": {"reference": reference, "amount": 1234, "currency": "USD"},
            }
        ).encode()
        default_signature = hmac.new(
            default_secret.encode("utf-8"), payload, hashlib.sha512
        ).hexdigest()
        tenant_signature = hmac.new(
            tenant_secret.encode("utf-8"), payload, hashlib.sha512
        ).hexdigest()

        wrong_tenant_signature = client.post(
            "/payments/webhooks/paystack",
            content=payload,
            headers={
                "X-Paystack-Signature": default_signature,
                "X-Tenant-ID": "",
                "Authorization": "",
            },
        )
        assert wrong_tenant_signature.status_code == 401

        tenant_signature_response = client.post(
            "/payments/webhooks/paystack",
            content=payload,
            headers={
                "X-Paystack-Signature": tenant_signature,
                "X-Tenant-ID": "",
                "Authorization": "",
            },
        )
        assert tenant_signature_response.status_code == 200
        assert tenant_signature_response.json()["data"]["status"] == "success"
