"""A PDF's first pages as images, rendered in a separate process. PDFium is not
thread-safe, and a damaged or very large PDF can crash it; this way neither
can take the server down."""

import base64
import io
import multiprocessing
import resource
import threading
from pathlib import Path

# A PDF's first pages go to the model as images, long edge in pixels: at about
# 1,600 image tokens a page, map legends stay readable.
PDF_PAGE_IMAGES = 8
PDF_PAGE_PX = 1290
# The render process's memory; a PDF that needs more fails instead.
PDF_RENDER_MAX_BYTES = 512 << 20
# A render that takes longer is stopped.
PDF_RENDER_TIMEOUT_S = 30
# Renders past this many wait their turn, so their memory stays bounded.
_RENDERS = threading.BoundedSemaphore(2)


def _cap_memory():
    resource.setrlimit(resource.RLIMIT_AS, (PDF_RENDER_MAX_BYTES, PDF_RENDER_MAX_BYTES))


def _render(target: Path) -> tuple[list[str], int]:
    import pypdfium2
    from PIL import ImageOps

    with pypdfium2.PdfDocument(target) as pdf:
        urls = []
        for i in range(min(len(pdf), PDF_PAGE_IMAGES)):
            page = pdf[i]
            image = page.render(scale=PDF_PAGE_PX / max(page.get_size())).to_pil()
            image = image.convert("RGB")
            # Blank margins cost image tokens and show nothing.
            image = image.crop(ImageOps.invert(image.convert("L")).getbbox())
            buf = io.BytesIO()
            image.save(buf, "JPEG", quality=85)
            encoded = base64.b64encode(buf.getvalue()).decode("ascii")
            urls.append(f"data:image/jpeg;base64,{encoded}")
        return urls, len(pdf)


def pdf_page_images(target: Path) -> tuple[list[str], int]:
    """A PDF's first pages as JPEG data URLs, so the model sees its figures,
    and its page count."""
    # Leaving the pool kills its process, also when the render is stuck.
    with _RENDERS, multiprocessing.get_context("spawn").Pool(1, _cap_memory) as pool:
        return pool.apply_async(_render, (target,)).get(PDF_RENDER_TIMEOUT_S)
