# Globe

All Globe models run on the same computer as the application. Model downloads are a setup step. Globe processes messages offline once the required models are available.

## Model configuration

Edit [models.toml](models.toml) and set each entry under `[models]` to an installed local Ollama tag. `greeting` selects the classifier, `prompt_agent` selects the model that checks for missing trip details, and `request_agent` selects the model that extracts the structured trip. The terminal, FastAPI planner, and live model tests read the same file. Use `ollama list` to see the tags on your computer.

## Greeting Module

Globe gives the full message to the model configured in `greeting`, which defaults to `d3:2b`. The Greeting Module needs a model that supports Ollama's System One API. The Python client uses only `127.0.0.1:11434`. [Ollama model card](https://ollama.com/library/d3:2b)

| Message | Intent | What Globe does |
| --- | --- | --- |
| `Hello` | `greeting` | Picks a predefined reply such as “Hello! Where would you like to go?” |
| `Hi, find me a train to Barcelona tomorrow` | `routing_req` | Returns the full message in `prompt_for_agent` for the Prompt Agent. |
| `Hi, can you solve this equation?` | `non_routing_req` | Returns the full message in `prompt_for_agent` so the Prompt Agent can respond to the unrelated request. |

### Run the module

Use Python 3.11 or newer and start Ollama 0.40.9 or newer on the same computer. Download the configured model once during setup if it is missing. For the default model, run the following command.

```powershell
ollama pull d3:2b
```

With Ollama running, open a terminal in the Globe project directory and run the module.

```powershell
python -m globe.greeting "Hi, find me a train to Barcelona tomorrow"
```

Python callers can import `handle_prompt` from `globe.greeting`. If local Ollama or the model is unavailable, the module reports an error.

### Test the module

With local Ollama running and the configured greeting model installed, run the 120 model tests from the project directory.

```powershell
python -m unittest -v tests.test_greeting
```

The suite sends 40 prompts per intent to the real model. It checks each label and verifies that Globe returns a predefined reply for greetings or passes the original message to the Prompt Agent. Each prompt is reported individually, and inference can take several minutes.

## Prompt Agent

The Prompt Agent uses the Greeting Module's decision. A greeting gets the Greeting Module's reply. An unrelated request gets a fixed reply inviting the traveler to ask about routes. For a routing request, the model configured in `prompt_agent` checks whether the origin, destination, or travel date is missing. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

Check `ollama list` for both configured models. Download any missing models during setup. For example, install `gemma4:e4b` with the following command.

```powershell
ollama pull gemma4:e4b
```

Start the conversation from the project directory.

```powershell
python -m globe.prompt_agent
```

1. Enter “Hi, find me the cheapest train to Barcelona tomorrow arriving by 18:00.” Globe saves the original text to `runs/<run_id>/prompts_request.json`.
2. The origin is missing, so Globe asks “Where are you leaving from?” Reply “Ciudad Real” in the same conversation. Globe reads the saved file and records `"origin": "Ciudad Real"` under `answers`.
3. Once all required details have been supplied, the terminal hands the saved file to the Request Agent, which writes `request.json` in the same folder.

Python callers can keep a `PromptAgent` instance per conversation and call `handle_prompt` for each message. The run ID and prompt file path are available during clarification. Wait for `ready_for_request_agent` before handing off the file, or set `build_request=True` on the agent to generate `structured_request_path` automatically. Use `--runs-dir` to choose another folder in the terminal.

Run the handoff tests with `python -m unittest -v tests.test_prompt_agent`. These tests use model responses supplied by the test so they can run without Ollama.

To compare Prompt Agent models, set `prompt_agent` in [models.toml](models.toml) to the installed tag you want to test, then run the same suite for each model with Ollama running.

```powershell
python -m unittest -v tests.test_prompt_agent_models
```

## Request Agent

In the Barcelona example above, the Request Agent reads the original prompt and the “Ciudad Real” clarification. It takes the origin from the answer, resolves “tomorrow” using the date of the original message, and records arrival by 18:00. It records train travel as a requirement and lowest fare as the ranking preference. The Router Agent receives the resulting [`request.json` format](docs/request-json.md).

To process an existing file directly, pass its path from the project directory.

```powershell
python -m globe.request_agent "runs/<run_id>/prompts_request.json"
```

Add `--reference-date YYYY-MM-DD` to supply the message date for an older file without saved dates. Python callers can use `globe.request_agent.create_request`, which returns the path of the new file.

The [20 saved examples](tests/fixtures/request_agent) each pair a `prompts_request.json` with the expected `request.json`. The suite processes a temporary copy through the Request Agent using the model configured in `models.toml`. Undated messages use 12 December 2026 so relative dates have a fixed starting point.

```powershell
python -m unittest -v tests.test_request_agent_models
```

## Streamlit trip planner

From the project directory, install the dependencies once with a standard Python 3.11 or newer environment. With local Ollama running, start FastAPI in the first terminal.

```powershell
python -m pip install -r requirements.txt
python -m globe.gui
```

Start the planner in a second terminal from the same directory and Python environment.

```powershell
python -m streamlit run streamlit_app.py
```

Open [Globe on this computer](http://127.0.0.1:8501/). Choose an example or type a trip in your own words. Try “Find me the cheapest train to Barcelona tomorrow,” then reply “Ciudad Real” when Globe asks where you’re leaving from. After clarification, the planner lets you download `prompts_request.json` and the structured `request.json`.

Streamlit sends the conversation to FastAPI on this computer. FastAPI uses the same local Prompt Agent as the terminal. The planner currently collects and saves trip requests. Journey results depend on the Router and Ranking Agents.

To try the same conversation directly through FastAPI, reuse one conversation ID for both messages. The final response includes the contents of `request.json` in `request`.

```powershell
$tripId = [guid]::NewGuid().ToString()
$tripUrl = 'http://127.0.0.1:8000/api/chat'
foreach ($tripMessage in @('Find me the cheapest train to Barcelona tomorrow', 'Ciudad Real')) {
    $tripBody = @{ conversation_id = $tripId; message = $tripMessage } | ConvertTo-Json
    Invoke-RestMethod -Uri $tripUrl -Method Post -ContentType 'application/json' -Body $tripBody
}
```
