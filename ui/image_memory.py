"""Decode artwork near its display size without changing its aspect."""
import math

import flet as ft


_COVER_WIDTHS = (1280, 1600, 1920, 2560, 3200)


def cover_cache_width(source_size, viewport, pixel_ratio=None):
    """Choose a stable decode width for BoxFit.COVER in physical pixels."""
    if source_size is None or any(
        side is None or not math.isfinite(side) or side <= 0 for side in viewport
    ):
        return None
    if pixel_ratio is None or not math.isfinite(pixel_ratio) or pixel_ratio <= 0:
        pixel_ratio = 1
    source_width, source_height = source_size
    width, height = viewport
    required = max(width, height * source_width / source_height) * pixel_ratio
    bucket = next((size for size in _COVER_WIDTHS if size >= required), source_width)
    return bucket if bucket < source_width else None


def preview_image(src, *, width, height, **options):
    options.setdefault("cache_width", max(1, math.ceil(width * 2)))
    return ft.Image(src=src, width=width, height=height, **options)
