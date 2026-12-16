"""Globe's local animated SVGs, including their reduced-motion poses."""

from base64 import b64encode
from functools import cache
from pathlib import Path
from typing import Literal


@cache
def image(pose: Literal["mark", "welcome", "thinking"]) -> str:
    """Embed the requested pose as an image so its animation runs during API calls."""
    artwork = Path(__file__).with_name(f"Globe-{pose}.svg")
    return "data:image/svg+xml;base64," + b64encode(artwork.read_bytes()).decode("ascii")
