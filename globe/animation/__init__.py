"""Play the verified winner's legs in order, entirely on the traveler's device."""

from base64 import b64encode
from functools import cache
from pathlib import Path

import streamlit as st


HERE = Path(__file__).parent
MODES = {"bus", "train", "flight", "ferry"}


@cache
def _image(name: str) -> str:
    content = (HERE / f"{name}.png").read_bytes()
    return "data:image/png;base64," + b64encode(content).decode("ascii")


def scene_data(legs: list[dict]) -> dict:
    """Keep repeated modes as separate legs, but send each picture just once."""
    modes = [leg["mode"] for leg in legs]
    assets = sorted(MODES.intersection(modes) | {"cloud"})
    return {
        "modes": modes,
        "cities": [legs[0]["origin"], *(leg["destination"] for leg in legs)],
        "images": {name: _image(name) for name in assets},
    }


_animation = st.components.v2.component(
    "globe_route",
    html=(HERE / "route.html").read_text(encoding="utf-8"),
    css=(HERE / "route.css").read_text(encoding="utf-8"),
    js=(HERE / "route.js").read_text(encoding="utf-8"),
)


def show_animation(journey: dict, run_id: str) -> None:
    _animation(key=f"route-{run_id}-{journey['option_id']}", data=scene_data(journey["legs"]))
