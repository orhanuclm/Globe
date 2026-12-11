"""Read the local model tags shared by Globe and its tests."""

import tomllib
from pathlib import Path

from .ollama import OllamaError


MODEL_CONFIG_PATH = Path(__file__).resolve().parent.parent / "models.toml"


def get_model(agent: str) -> str:
    try:
        with MODEL_CONFIG_PATH.open("rb") as config_file:
            config = tomllib.load(config_file)
    except (OSError, ValueError) as error:
        raise OllamaError(f"Could not read {MODEL_CONFIG_PATH}. {error}") from error

    models = config.get("models")
    tag = models.get(agent) if isinstance(models, dict) else None
    if not isinstance(tag, str) or not tag.strip():
        raise OllamaError(
            f"Set {agent} to an installed local model tag under [models] in {MODEL_CONFIG_PATH}."
        )
    return tag.strip()
