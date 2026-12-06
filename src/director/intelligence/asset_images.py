"""Trusted storage boundary and bounded image normalization.

No HTTP client, arbitrary URL retrieval or user-provided filesystem paths.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from typing import Protocol

from director.core.errors import PlanInvalid
from director.llm.base import ImageInput

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_EDGE = 1024


@dataclass(frozen=True)
class ResolvedImage:
    """Return only from the trusted storage adapter after tenant authorization."""

    tenant_id: str
    asset_id: str
    canonical_url: str = field(repr=False)
    data: bytes = field(repr=False)


class AssetResolver(Protocol):
    async def resolve_image(self, tenant_id: str, asset_id: str, *, max_bytes: int) -> ResolvedImage:
        """Resolve an authorized object by tenant + asset ID; enforce read limit before buffering.

        Raise a sanitized DomainError on missing/unauthorized assets. Never fetch a URL supplied
        by the request. Verify storage ownership and canonical generation URL in the adapter.
        """
        ...


def normalize_image(asset_id: str, data: bytes) -> ImageInput:
    if not data or len(data) > MAX_BYTES:
        raise PlanInvalid("Image exceeds the inspection byte limit or is empty.")
    # Optional dependency; enabled only in deployments that install the vision extra.
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as source:
            if source.width * source.height > MAX_PIXELS or getattr(source, "n_frames", 1) != 1:
                raise PlanInvalid("Image exceeds pixel limits or is animated.")
            source.load()
            oriented = ImageOps.exif_transpose(source)
            oriented.thumbnail((MAX_EDGE, MAX_EDGE))
            # Preserve alpha without copying metadata. Re-encode a fresh raster.
            mode = "RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB"
            clean = Image.new(mode, oriented.size)
            clean.paste(oriented.convert(mode))
            output = BytesIO()
            clean.save(output, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise PlanInvalid("Unsupported or invalid image for inspection.") from exc
    normalized = output.getvalue()
    if len(normalized) > MAX_BYTES:
        raise PlanInvalid("Normalized image exceeds the inspection byte limit.")
    return ImageInput(asset_id, "image/png", normalized)
