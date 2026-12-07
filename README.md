# Globe

## Greeting Module

Globe sends the traveler's full message to the 4B Decision 3.0 checkpoint `vllm-sr/d3-mini` and asks it to choose one intent. The Python client uses the standard library and runs on Python 3.11 or newer. [D3 Mini model card](https://huggingface.co/vllm-sr/d3-mini)

| Message | Intent | What Globe does |
| --- | --- | --- |
| `Hello` | `greeting` | Picks a predefined reply such as “Hello! Where would you like to go?” |
| `Hi, find me a train to Barcelona tomorrow` | `routing_req` | Returns the full message in `prompt_for_agent` for the Prompt Agent to pick up. |
| `Hi, can you solve this equation?` | `non_routing_req` | Returns the full message in `prompt_for_agent` so the Prompt Agent can respond to the unrelated request. |

### Run the module

Set up vLLM Semantic Router with Decision 3.0 Engine support on the machine serving the model and start D3 Mini. [Semantic Router setup](https://huggingface.co/vllm-sr/d3-mini#run-with-vllm-semantic-router)

```bash
vllm-sr serve --engine vllm-sr/d3-mini
```

From the Globe project directory, send a message to the module.

```powershell
python -m globe.greeting "Hi, find me a train to Barcelona tomorrow"
```

The client uses `http://127.0.0.1:8899/v1/systemone` by default. If the model runs on another host or port, pass the full URL with `--endpoint`. Python callers can import `handle_prompt` from `globe.greeting` and pass `endpoint=` the same way.
