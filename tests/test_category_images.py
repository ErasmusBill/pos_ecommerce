from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from config import settings


def _image_bytes(color: tuple[int, int, int]) -> bytes:
    image = Image.new("RGB", (32, 32), color)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _saved_path(media_root: Path, url: str) -> Path:
    return media_root / url.removeprefix("/media/")


def test_category_image_upload_and_replacement(
    client: TestClient, tmp_path: Path
) -> None:
    with patch.object(settings, "MEDIA_ROOT", tmp_path):
        category_id = client.post(
            "/inventory/categories",
            json={"name": "Image category"},
        ).json()["data"]["id"]

        first_response = client.post(
            f"/inventory/categories/{category_id}/image",
            files={"file": ("category.png", _image_bytes((255, 0, 0)), "image/png")},
        )
        assert first_response.status_code == 200
        first = first_response.json()["data"]
        assert first["image_url"].startswith("/media/categories/")
        assert first["thumbnail"].startswith("/media/categories/")
        assert first["blurhash"]
        first_image_path = _saved_path(tmp_path, first["image_url"])
        first_thumbnail_path = _saved_path(tmp_path, first["thumbnail"])
        assert first_image_path.is_file()
        assert first_thumbnail_path.is_file()

        listed_category = next(
            category
            for category in client.get("/inventory/categories").json()["data"]["items"]
            if category["id"] == category_id
        )
        assert listed_category["image_url"] == first["image_url"]

        second_response = client.post(
            f"/inventory/categories/{category_id}/image",
            files={"file": ("category.png", _image_bytes((0, 0, 255)), "image/png")},
        )
        assert second_response.status_code == 200
        second = second_response.json()["data"]
        assert second["image_url"] != first["image_url"]
        assert not first_image_path.exists()
        assert not first_thumbnail_path.exists()
        assert _saved_path(tmp_path, second["image_url"]).is_file()
        assert _saved_path(tmp_path, second["thumbnail"]).is_file()


def test_category_image_upload_rejects_empty_file(client: TestClient) -> None:
    category_id = client.post(
        "/inventory/categories",
        json={"name": "Empty image category"},
    ).json()["data"]["id"]

    response = client.post(
        f"/inventory/categories/{category_id}/image",
        files={"file": ("empty.png", b"", "image/png")},
    )

    assert response.status_code == 400
