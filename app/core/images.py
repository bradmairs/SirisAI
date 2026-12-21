"""Photos, made a sensible size before they're kept in Siris (4.64).

In December thirteen phone photos of receipts added 40 MB to a repository of text notes. A picture over 400 KB is
brought down to 2400 pixels on its longest side, which still reads clearly (drawings and handwriting included), and
loses its hidden details (where it was taken). What can't be opened, or wouldn't get smaller, is kept as it came.
"""
from __future__ import annotations

import io
import logging

logger = logging.getLogger(__name__)

MAX_SIDE = 2400
LEAVE_UNDER = 400 * 1024
QUALITY = 82


def shrink(data: bytes) -> bytes:
    """The same picture in the same format, smaller; `data` itself for anything else."""
    if len(data) < LEAVE_UNDER:
        return data
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as img:
            # An iPhone's .jpeg is often an MPO: the photo with a second picture (depth, HDR) behind it. The photo is first.
            kind = "JPEG" if img.format == "MPO" else img.format
            if kind not in ("JPEG", "PNG", "WEBP") or (img.format != "MPO" and getattr(img, "is_animated", False)):
                return data
            small = ImageOps.exif_transpose(img)   # a phone's sideways photo stays the right way up
            small.thumbnail((MAX_SIDE, MAX_SIDE))
            if kind == "JPEG" and small.mode not in ("RGB", "L"):
                small = small.convert("RGB")
            for hidden in ("exif", "xmp", "XML:com.adobe.xmp", "comment"):
                small.info.pop(hidden, None)
            out = io.BytesIO()
            small.save(out, kind, **({"optimize": True} if kind == "PNG" else {"quality": QUALITY}))
    except Exception:  # noqa: BLE001 - a picture we can't read is still kept
        logger.info("Couldn't make a picture smaller; keeping it as it came", exc_info=True)
        return data
    return out.getvalue() if out.tell() < len(data) else data
