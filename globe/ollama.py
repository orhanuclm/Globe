"""Send inference requests only to Globe's local Ollama server."""

import json
from contextlib import closing
from http.client import HTTPConnection, HTTPException


class OllamaError(RuntimeError):
    """Local Ollama could not complete an inference request."""


def post_json(endpoint: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    try:
        # A direct loopback connection ignores proxy settings and never follows redirects.
        with closing(HTTPConnection("127.0.0.1", 11434, timeout=120)) as ollama:
            ollama.request("POST", endpoint, body, {"Content-Type": "application/json"})
            with ollama.getresponse() as response:
                if response.status == 404:
                    model = payload["model"]
                    raise OllamaError(
                        f"Local Ollama could not find {model} or {endpoint}. "
                        f"Check your Ollama version and run 'ollama pull {model}' during setup."
                    )
                if response.status != 200:
                    raise OllamaError(f"Local Ollama returned HTTP {response.status}.")
                result = json.load(response)
    except TimeoutError as error:
        raise OllamaError("Local Ollama timed out.") from error
    except (OSError, HTTPException) as error:
        raise OllamaError("Could not connect to local Ollama at 127.0.0.1:11434.") from error
    except ValueError as error:
        raise OllamaError("Local Ollama returned invalid JSON.") from error

    if not isinstance(result, dict):
        raise OllamaError("Local Ollama returned an unexpected response.")
    return result
