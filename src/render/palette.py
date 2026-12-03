"""Dominant color palette extraction from provider photos with contrast enforcement."""

from __future__ import annotations

import colorsys
from dataclasses import dataclass
from typing import Dict, List, Tuple

from PIL import Image


@dataclass(frozen=True)
class Palette:
    bg: str
    accent: str
    light: str
    used_fallback: bool = False

    def as_dict(self) -> Dict[str, str]:
        return {"bg": self.bg, "accent": self.accent, "light": self.light}


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(round(c)))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _rel_luminance(rgb: Tuple[int, int, int]) -> float:
    def _lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
    l1, l2 = _rel_luminance(c1), _rel_luminance(c2)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _rgb_to_hls(rgb: Tuple[int, int, int]) -> Tuple[float, float, float]:
    return colorsys.rgb_to_hls(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)


def _hls_to_rgb(h: float, l: float, s: float) -> Tuple[int, int, int]:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def _is_skin_tone(rgb: Tuple[int, int, int]) -> bool:
    h, l, s = _rgb_to_hls(rgb)
    # Warm hue (red-orange-tan) and plausible skin lightness & saturation
    return (h <= 0.13 or h >= 0.96) and 0.18 <= l <= 0.80 and 0.14 <= s <= 0.75


def extract_palette(
    img: Image.Image,
    fixed_colors: Dict[str, str],
    color_mode: str = "fromPhoto",
) -> Palette:
    """Extract (bg, accent, light) from photo or fall back to fixedColors."""
    if color_mode == "fixed":
        return Palette(
            bg=fixed_colors["bg"],
            accent=fixed_colors["accent"],
            light=fixed_colors["light"],
            used_fallback=True,
        )

    small = img.convert("RGB").resize((120, 120), Image.Resampling.LANCZOS)
    quant = small.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    raw_palette = quant.getpalette() or []
    counts = quant.getcolors() or []
    total_px = sum(c for c, _ in counts) or 1

    clusters: List[Tuple[float, Tuple[int, int, int], Tuple[float, float, float]]] = []
    for count, idx in counts:
        rgb = (raw_palette[idx * 3], raw_palette[idx * 3 + 1], raw_palette[idx * 3 + 2])
        hls = _rgb_to_hls(rgb)
        clusters.append((count / total_px, rgb, hls))

    # Fallback: nearly all white/grey (very low saturation across every cluster)
    max_sat = max((hls[2] for _, _, hls in clusters), default=0.0)
    if max_sat < 0.12:
        return Palette(
            bg=fixed_colors["bg"],
            accent=fixed_colors["accent"],
            light=fixed_colors["light"],
            used_fallback=True,
        )

    large_clusters = [c for c in clusters if c[0] >= 0.05] or clusters

    # bg: darkest large cluster, darkened to ~25% lightness (clamped for rich dark canvas)
    darkest = min(large_clusters, key=lambda c: c[2][1])
    bg_h, bg_l, bg_s = darkest[2]
    bg_rgb = _hls_to_rgb(bg_h, min(0.24, max(0.14, bg_l * 0.55 if bg_l > 0.25 else bg_l)), min(0.45, max(0.12, bg_s * 0.85)))

    # accent: skin-tone cluster preferred, else highest-chroma cluster; lift to >= 3.0 contrast vs bg
    skin_clusters = [c for c in clusters if _is_skin_tone(c[1])]
    if skin_clusters:
        chosen_accent = max(skin_clusters, key=lambda c: c[0])
    else:
        chosen_accent = max(clusters, key=lambda c: c[2][2] * (0.5 + c[0]))

    ac_h, ac_l, ac_s = chosen_accent[2]
    ac_l = max(0.55, min(0.76, ac_l + 0.12))
    ac_s = max(0.32, min(0.78, ac_s))
    accent_rgb = _hls_to_rgb(ac_h, ac_l, ac_s)
    while contrast_ratio(accent_rgb, bg_rgb) < 3.05 and ac_l < 0.94:
        ac_l += 0.04
        accent_rgb = _hls_to_rgb(ac_h, ac_l, ac_s)

    # light: lightest large cluster, clamped to clean off-white
    lightest = max(large_clusters, key=lambda c: c[2][1])
    lt_h, _, lt_s = lightest[2]
    light_rgb = _hls_to_rgb(lt_h, 0.94, min(0.14, lt_s * 0.4))

    return Palette(
        bg=rgb_to_hex(bg_rgb),
        accent=rgb_to_hex(accent_rgb),
        light=rgb_to_hex(light_rgb),
        used_fallback=False,
    )
