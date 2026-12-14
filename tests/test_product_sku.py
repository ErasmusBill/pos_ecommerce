import re

from fastapi.testclient import TestClient


def test_product_sku_is_generated_when_missing_or_blank(client: TestClient) -> None:
    category_id = client.post(
        "/inventory/categories",
        json={"name": "SKU category"},
    ).json()["data"]["id"]
    product_data = {
        "name": "SKU test item",
        "cost_price": "1.00",
        "selling_price": "2.00",
        "category_id": category_id,
    }

    generated = client.post("/inventory/products", json=product_data)
    blank = client.post(
        "/inventory/products",
        json={**product_data, "name": "SKU test item with blank SKU", "sku": "  "},
    )

    assert generated.status_code == 201
    assert blank.status_code == 201
    generated_sku = generated.json()["data"]["sku"]
    blank_sku = blank.json()["data"]["sku"]
    assert re.fullmatch(r"SKU-[A-Z0-9]{12}", generated_sku)
    assert re.fullmatch(r"SKU-[A-Z0-9]{12}", blank_sku)
    assert generated_sku != blank_sku
