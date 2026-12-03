"""
utils/text_safety.py

Shared helper for drawing arbitrary Discord display names onto PIL
images without hitting "tofu" boxes for characters the loaded font
doesn't have a glyph for — most commonly:

  - "Fancy font" Unicode people use for their Discord name (Mathematical
    Bold / Fraktur / Script / Fullwidth letters, etc.) — these collapse
    back to plain, renderable Latin letters via NFKC normalization, e.g.
    "𝔯𝔞𝔫𝔡𝔬𝔪" -> "random", "𝕽ð𝕶𝖎h" -> "RðKih".
  - Emoji or rare symbols the font simply doesn't contain — these are
    dropped (not replaced with a visible box) once normalization can't
    fix them, so text still lays out cleanly.

Usage in any cog that draws a member's name with PIL:

    from utils.text_safety import safe_text

    draw.text((x, y), safe_text(member.display_name, font), font=font, fill=...)

`safe_text` needs the *same* ImageFont object you're about to draw
with, so it checks against that exact font's real glyph coverage
(via fontTools) instead of guessing.
"""

from __future__ import annotations

import unicodedata
from typing import Optional

try:
    from fontTools.ttLib import TTFont as _TTFont
except ImportError:  # fontTools not installed — safe_text still works,
    _TTFont = None    # just with a cruder printable-character fallback.

_cmap_cache: dict[str, dict] = {}


def _font_path(font) -> Optional[str]:
    try:
        return font.path
    except AttributeError:
        return None


def _get_cmap(path: str) -> dict:
    cmap = _cmap_cache.get(path)
    if cmap is None:
        try:
            cmap = _TTFont(path).getBestCmap()
        except Exception:
            cmap = {}
        _cmap_cache[path] = cmap
    return cmap


def safe_text(text: str, font, fallback: str = "?") -> str:
    """
    Make `text` safe to draw with `font` (a PIL ImageFont.FreeTypeFont).

    1. NFKC-normalize so stylized/"fancy" Unicode letters collapse back
       to plain Latin letters where a compatibility mapping exists.
    2. Strip any character the font still has no glyph for, so it
       renders as a clean gap instead of a tofu box.
    3. If nothing is left, return `fallback` instead of an empty string
       (keeps layout code that assumes non-empty text from breaking).
    """
    if not text:
        return fallback

    text = unicodedata.normalize("NFKC", text)

    path = _font_path(font)
    if not (_TTFont and path):
        cleaned = "".join(c for c in text if c.isprintable())
        return cleaned.strip() or fallback

    cmap = _get_cmap(path)
    if not cmap:
        cleaned = "".join(c for c in text if c.isprintable())
        return cleaned.strip() or fallback

    cleaned = "".join(c for c in text if ord(c) in cmap or c.isspace())
    return cleaned.strip() or fallback