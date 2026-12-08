from dataclasses import dataclass
from io import BytesIO

import blurhash
from fastapi import HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError

from config import settings


@dataclass(frozen=True, slots=True)
class ProcessedImage:
    """Result of compressing an image, generating its thumbnail, and computing BlurHash."""

    compressed_bytes: bytes
    thumbnail_bytes: bytes
    blurhash: str
    content_type: str
    width: int
    height: int


def _open_image(image_bytes: bytes) -> Image.Image:
    """Open raw image bytes, normalize EXIF orientation, and validate format."""
    try:
        img = Image.open(BytesIO(image_bytes))
        img.load()
        return ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or unsupported image file",
        ) from exc


def _normalize_mode(img: Image.Image, fmt: str) -> Image.Image:
    """Convert image color mode safely for the target output format."""
    fmt_upper = fmt.upper()
    if fmt_upper == "JPEG" and img.mode != "RGB":
        return img.convert("RGB")
    if fmt_upper == "WEBP" and img.mode not in ("RGB", "RGBA"):
        return img.convert("RGBA" if "A" in img.getbands() else "RGB")
    return img


def _encode_image(img: Image.Image, fmt: str, quality: int) -> bytes:
    """Encode a Pillow Image into compressed bytes."""
    buf = BytesIO()
    fmt_upper = fmt.upper()
    normalized = _normalize_mode(img, fmt_upper)
    save_kwargs: dict[str, object] = {"format": fmt_upper, "quality": quality, "optimize": True}
    if fmt_upper == "WEBP":
        save_kwargs["method"] = 4
    normalized.save(buf, **save_kwargs)
    return buf.getvalue()


def compress_image(image_bytes: bytes, max_size: tuple[int, int] = (1200, 1200), quality: int = 82, fmt: str = "WEBP") -> bytes:
    """Resize down to max_size (preserving aspect ratio) and compress the image."""
    img = _open_image(image_bytes)
    img.thumbnail(max_size, Image.Resampling.LANCZOS)
    return _encode_image(img, fmt=fmt, quality=quality)


def generate_thumbnail(image_bytes: bytes, size: tuple[int, int] = (300, 300), quality: int = 75, fmt: str = "WEBP") -> bytes:
    """Generate a compressed thumbnail fitting within size (preserving aspect ratio)."""
    img = _open_image(image_bytes)
    img.thumbnail(size, Image.Resampling.LANCZOS)
    return _encode_image(img, fmt=fmt, quality=quality)


def generate_blurhash(image_bytes: bytes, x_components: int = 4, y_components: int = 3) -> str:
    """Compute a compact BlurHash placeholder string from an image."""
    img = _open_image(image_bytes).convert("RGB")
    # Downscale before encoding so BlurHash stays fast even on large photos.
    img.thumbnail((64, 64), Image.Resampling.BILINEAR)
    return blurhash.encode(img, x_components=x_components, y_components=y_components)


def process_image(image_bytes: bytes, max_size: tuple[int, int] = (1200, 1200), thumb_size: tuple[int, int] = (300, 300), quality: int = 82, thumb_quality: int = 75, fmt: str = "WEBP") -> ProcessedImage:
    """Compress an image, create a thumbnail, and generate a BlurHash in one pass."""
    fmt_upper = fmt.upper()
    base = _open_image(image_bytes)

    compressed_img = base.copy()
    compressed_img.thumbnail(max_size, Image.Resampling.LANCZOS)
    width, height = compressed_img.size
    compressed_bytes = _encode_image(compressed_img, fmt=fmt_upper, quality=quality)

    thumb_img = base.copy()
    thumb_img.thumbnail(thumb_size, Image.Resampling.LANCZOS)
    thumbnail_bytes = _encode_image(thumb_img, fmt=fmt_upper, quality=thumb_quality)

    blurhash_img = thumb_img.convert("RGB")
    blurhash_img.thumbnail((64, 64), Image.Resampling.BILINEAR)
    bh = blurhash.encode(blurhash_img, x_components=4, y_components=3)

    return ProcessedImage(
        compressed_bytes=compressed_bytes,
        thumbnail_bytes=thumbnail_bytes,
        blurhash=bh,
        content_type=f"image/{fmt_upper.lower()}",
        width=width,
        height=height,
    )


import uuid


def save_processed_image(processed: ProcessedImage, subdir: str) -> tuple[str, str]:
    """Persist compressed and thumbnail bytes under media/<subdir>/ and return URL paths."""
    ext = processed.content_type.split("/")[-1]
    file_id = uuid.uuid4().hex
    target_dir = settings.MEDIA_ROOT / subdir
    target_dir.mkdir(parents=True, exist_ok=True)

    main_name = f"{file_id}.{ext}"
    thumb_name = f"{file_id}_thumb.{ext}"
    (target_dir / main_name).write_bytes(processed.compressed_bytes)
    (target_dir / thumb_name).write_bytes(processed.thumbnail_bytes)

    return f"/media/{subdir}/{main_name}", f"/media/{subdir}/{thumb_name}"


def delete_saved_image(url_path: str | None) -> None:
    """Remove a previously saved local /media/... file if it exists."""
    if not url_path or not url_path.startswith("/media/"):
        return
    rel = url_path.removeprefix("/media/")
    file_path = (settings.MEDIA_ROOT / rel).resolve()
    media_root_resolved = settings.MEDIA_ROOT.resolve()
    if file_path.is_relative_to(media_root_resolved) and file_path.is_file():
        file_path.unlink()
