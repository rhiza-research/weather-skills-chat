"""The picture shown for a scheduled task, made from an image a run reports."""

import io

from PIL import Image, ImageOps

TASK_IMAGE_MAX_SIDE = 640
TASK_IMAGE_MIME = "image/webp"


def shrink_image(image: Image.Image, size: tuple[int, int], format: str, **options) -> bytes:
    """image's first frame, upright and no larger than size, encoded as format."""
    image.seek(0)
    image = ImageOps.exif_transpose(image)
    image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    image.thumbnail(size)
    out = io.BytesIO()
    image.save(out, format=format, **options)
    return out.getvalue()


def task_image_thumbnail(data: bytes) -> bytes:
    """A WebP no larger than TASK_IMAGE_MAX_SIDE on either side. Raises on
    bytes Pillow cannot read."""
    with Image.open(io.BytesIO(data)) as image:
        return shrink_image(image, (TASK_IMAGE_MAX_SIDE,) * 2, "WEBP", quality=85)
