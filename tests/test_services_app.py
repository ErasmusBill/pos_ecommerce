from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from tenancy.constants import DEFAULT_TENANT_ID


def test_service_crud_pagination_and_cache_invalidation(client: TestClient) -> None:
    # 1. Create service
    r1 = client.post(
        "/services",
        json={
            "name": "Haircut & Styling",
            "description": "Full wash, cut, and blow-dry",
            "price": "45.00",
            "duration_minutes": 45,
        },
    )
    assert r1.status_code == 201, r1.text
    s1 = r1.json()["data"]
    s1_id = s1["id"]
    assert s1["name"] == "Haircut & Styling"
    assert Decimal(s1["price"]) == Decimal("45.00")
    assert s1["duration_minutes"] == 45
    assert s1["is_active"] is True

    # 2. Duplicate name in same tenant -> 409
    dup = client.post(
        "/services",
        json={"name": "Haircut & Styling", "price": "50.00"},
    )
    assert dup.status_code == 409

    # 3. Validation errors (blank name, negative price, empty patch)
    assert client.post("/services", json={"name": "   ", "price": "10.00"}).status_code == 422
    assert client.post("/services", json={"name": "Bad Price", "price": "-5.00"}).status_code == 422
    assert client.patch(f"/services/{s1_id}", json={}).status_code == 422

    # 4. Create second service without duration_minutes (optional) for filter/pagination tests
    r2 = client.post(
        "/services",
        json={
            "name": "Express Manicure",
            "description": "Quick nail trim and polish",
            "price": "20.00",
            "is_active": False,
        },
    )
    assert r2.status_code == 201
    assert r2.json()["data"]["duration_minutes"] is None

    # 5. Selectors: get by id (populates cache), list + filters (populates list cache)
    fetched1 = client.get(f"/services/{s1_id}")
    assert fetched1.status_code == 200
    assert fetched1.json()["data"]["name"] == "Haircut & Styling"

    listed = client.get("/services?search=Haircut&is_active=true&min_price=40&max_price=50")
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 1

    # 6. Update service -> invalidates single-item and list caches
    upd = client.patch(f"/services/{s1_id}", json={"price": "55.00", "name": "Deluxe Haircut"})
    assert upd.status_code == 200
    assert Decimal(upd.json()["data"]["price"]) == Decimal("55.00")

    fetched_after = client.get(f"/services/{s1_id}")
    assert fetched_after.status_code == 200
    assert fetched_after.json()["data"]["name"] == "Deluxe Haircut"
    assert Decimal(fetched_after.json()["data"]["price"]) == Decimal("55.00")

    listed_old = client.get("/services?search=Haircut&is_active=true&min_price=40&max_price=50")
    assert listed_old.json()["data"]["total"] == 0
    listed_new = client.get("/services?search=Deluxe&min_price=50&max_price=60")
    assert listed_new.json()["data"]["total"] == 1

    # 7. Delete service -> invalidates caches and returns 404 on subsequent get
    deleted = client.delete(f"/services/{s1_id}")
    assert deleted.status_code == 200
    assert client.get(f"/services/{s1_id}").status_code == 404
    assert client.get("/services?search=Deluxe").json()["data"]["total"] == 0


def test_service_tenant_isolation_and_permissions(client: TestClient) -> None:
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}

    # Create service in default tenant
    default_srv = client.post(
        "/services",
        headers=admin_headers,
        json={"name": "Default Service", "price": "30.00"},
    )
    assert default_srv.status_code == 201
    default_srv_id = default_srv.json()["data"]["id"]

    # Create second tenant and a staff member
    with patch("users.services.send_activation_email_task.delay") as mock_act:
        u = client.post(
            "/users",
            json={
                "first_name": "Staff",
                "last_name": "Member",
                "email": "staff-svc@example.com",
                "password": "strongpassword",
            },
        )
        assert u.status_code == 201
        staff_id = u.json()["data"]["id"]
        _, act_token = mock_act.call_args[0]
    assert client.post("/users/activate", json={"token": act_token}).status_code == 200

    tenant2 = client.post("/tenants", headers=admin_headers, json={"name": "Spa Two", "slug": "spa-two"})
    assert tenant2.status_code == 201
    tenant2_id = tenant2.json()["id"]

    assert client.post(
        f"/tenants/{tenant2_id}/members",
        headers=admin_headers,
        json={"user_id": staff_id, "role": "staff"},
    ).status_code == 201

    login = client.post(
        "/users/login",
        json={"email": "staff-svc@example.com", "password": "strongpassword"},
    )
    assert login.status_code == 200
    staff_headers = {
        "Authorization": f"Bearer {login.json()['data']['access_token']}",
        "X-Tenant-ID": tenant2_id,
    }

    # Tenant isolation: staff in Spa Two cannot see Default Service
    assert client.get("/services", headers=staff_headers).json()["data"]["total"] == 0
    assert client.get(f"/services/{default_srv_id}", headers=staff_headers).status_code == 404

    # Staff cannot create/update/delete services (403)
    assert client.post(
        "/services",
        headers=staff_headers,
        json={"name": "Unauthorized Service", "price": "15.00"},
    ).status_code == 403

    # Guest storefront read works with X-Tenant-ID
    guest_list = client.get(
        "/services",
        headers={"Authorization": "", "X-Tenant-ID": str(DEFAULT_TENANT_ID)},
    )
    assert guest_list.status_code == 200
    assert guest_list.json()["data"]["total"] == 1


def test_service_category_pos_sale_revenue_and_z_report(client: TestClient) -> None:
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}

    # 1. Create category and link a service + a product to it
    cat_id = client.post(
        "/inventory/categories",
        headers=admin_headers,
        json={"name": "Salon Services"},
    ).json()["data"]["id"]

    svc = client.post(
        "/services",
        headers=admin_headers,
        json={
            "name": "Braiding",
            "description": "Full styling",
            "price": "120.00",
            "category_id": cat_id,
        },
    )
    assert svc.status_code == 201, svc.text
    svc_data = svc.json()["data"]
    assert svc_data["category_id"] == cat_id
    assert svc_data["category"]["name"] == "Salon Services"
    svc_id = svc_data["id"]

    # Filter services by category_id
    by_cat = client.get(f"/services?category_id={cat_id}", headers=admin_headers)
    assert by_cat.status_code == 200 and by_cat.json()["data"]["total"] == 1

    # Cannot delete category while service references it -> 409
    assert client.delete(f"/inventory/categories/{cat_id}", headers=admin_headers).status_code == 409

    # 2. Open POS shift and sell the service via POST /sales
    me_id = client.get("/users/me", headers=admin_headers).json()["data"]["id"]
    shift_id = client.post(
        "/sales/shifts/open",
        headers=admin_headers,
        json={"cashier_id": me_id, "opening_float": "50.00"},
    ).json()["data"]["id"]

    pos_sale = client.post(
        "/sales",
        headers=admin_headers,
        json={
            "channel": "pos",
            "cashier_id": me_id,
            "payment_method": "cash",
            "amount_paid": "150.00",
            "items": [{"service_id": svc_id, "quantity": 1}],
        },
    )
    assert pos_sale.status_code == 201, pos_sale.text
    sdata = pos_sale.json()["data"]
    assert Decimal(sdata["total_amount"]) == Decimal("120.00")
    assert Decimal(sdata["change_given"]) == Decimal("30.00")
    assert sdata["items"][0]["item_type"] == "service"
    assert sdata["items"][0]["service_id"] == svc_id
    assert sdata["items"][0]["product_id"] is None

    # 3. Revenue appears on /sales/dashboard and POS Z-report
    dash = client.get("/sales/dashboard", headers=admin_headers)
    assert dash.status_code == 200
    assert Decimal(dash.json()["data"]["net_revenue"]) == Decimal("120.00")
    assert Decimal(dash.json()["data"]["gross_profit"]) == Decimal("120.00")

    zrep = client.get(f"/sales/shifts/{shift_id}/z-report", headers=admin_headers)
    assert zrep.status_code == 200
    assert zrep.json()["data"]["total_sales_count"] == 1
    assert Decimal(zrep.json()["data"]["expected_cash"]) == Decimal("170.00")

    # 4. Refunding a service sale works cleanly
    ref = client.patch(
        f"/sales/{sdata['id']}/status",
        headers=admin_headers,
        json={"status": "refunded"},
    )
    assert ref.status_code == 200 and ref.json()["data"]["status"] == "refunded"

    # 5. Deleting a service that has sales detaches sale_items.service_id and preserves the sale
    del_svc = client.delete(f"/services/{svc_id}", headers=admin_headers)
    assert del_svc.status_code == 200, del_svc.text
    assert client.get(f"/services/{svc_id}", headers=admin_headers).status_code == 404

    sale_after = client.get(f"/sales/{sdata['id']}", headers=admin_headers)
    assert sale_after.status_code == 200
    assert sale_after.json()["data"]["items"][0]["item_type"] == "service"
    assert sale_after.json()["data"]["items"][0]["service_id"] is None
    assert sale_after.json()["data"]["items"][0]["product_name"] == "Braiding"

    # 6. Deleting the refunded service sale removes it cleanly
    del_sale = client.delete(f"/sales/{sdata['id']}", headers=admin_headers)
    assert del_sale.status_code == 200, del_sale.text
    assert client.get(f"/sales/{sdata['id']}", headers=admin_headers).status_code == 404
    assert client.delete(f"/sales/{sdata['id']}", headers=admin_headers).status_code == 404


def test_delete_completed_product_sale_restores_stock(client: TestClient) -> None:
    admin_headers = {"Authorization": f"Bearer {app.state.test_tenant_token}"}
    cat_id = client.post(
        "/inventory/categories",
        headers=admin_headers,
        json={"name": "Delete Sale Cat"},
    ).json()["data"]["id"]
    prod = client.post(
        "/inventory/products",
        headers=admin_headers,
        json={
            "name": "Test Shampoo",
            "sku": "DEL-SHAMP-01",
            "selling_price": "25.00",
            "cost_price": "10.00",
            "quantity": 10,
            "category_id": cat_id,
        },
    ).json()["data"]

    sale = client.post(
        "/sales",
        headers=admin_headers,
        json={
            "channel": "pos",
            "payment_method": "cash",
            "amount_paid": "50.00",
            "items": [{"product_id": prod["id"], "quantity": 2}],
        },
    )
    assert sale.status_code == 201, sale.text
    sale_id = sale.json()["data"]["id"]

    # Stock dropped from 10 to 8
    after_sale = client.get(f"/inventory/products/{prod['id']}", headers=admin_headers)
    assert after_sale.json()["data"]["quantity"] == 8

    # Delete completed sale -> stock restored back to 10
    deleted = client.delete(f"/sales/{sale_id}", headers=admin_headers)
    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/sales/{sale_id}", headers=admin_headers).status_code == 404

    after_del = client.get(f"/inventory/products/{prod['id']}", headers=admin_headers)
    assert after_del.json()["data"]["quantity"] == 10
