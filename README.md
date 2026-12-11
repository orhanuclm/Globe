# Globe

All Globe models run on the same computer as the application. Model downloads are a setup step. Globe processes messages offline once the required models are available.

## Greeting Module

Globe gives the full message to `d3:2b`, Ollama's package of the 2B Decision 3.0 model from vLLM Semantic Router. It asks one multiple-choice question through Ollama's System One API. The Python client uses only `127.0.0.1:11434`. [Ollama model card](https://ollama.com/library/d3:2b)

| Message | Intent | What Globe does |
| --- | --- | --- |
| `Hello` | `greeting` | Picks a predefined reply such as “Hello! Where would you like to go?” |
| `Hi, find me a train to Barcelona tomorrow` | `routing_req` | Returns the full message in `prompt_for_agent` for the Prompt Agent. |
| `Hi, can you solve this equation?` | `non_routing_req` | Returns the full message in `prompt_for_agent` so the Prompt Agent can respond to the unrelated request. |

### Run the module

Use Python 3.11 or newer and start Ollama 0.40.9 or newer on the same computer. If `ollama list` does not show `d3:2b`, download it once during setup.

```powershell
ollama pull d3:2b
```

With Ollama running, open a terminal in the Globe project directory and run the module.

```powershell
python -m globe.greeting "Hi, find me a train to Barcelona tomorrow"
```

Python callers can import `handle_prompt` from `globe.greeting`. If local Ollama or the model is unavailable, the module reports an error.

### Test the module

With local Ollama running and `d3:2b` installed, run the 120 model tests from the project directory.

```powershell
python -m unittest -v tests.test_greeting
```

The suite sends 40 prompts per intent to the real model. It checks each label and verifies that Globe returns a predefined reply for greetings or passes the original message to the Prompt Agent. Each prompt is reported individually, and inference can take several minutes.
