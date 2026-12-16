# Globe project guidance

Use C:\Users\Orions\OneDrive\Documents\code\globe for Globe project changes.

Globe is a Multi-Agent Systems course project. A traveler describes a trip in plain English. Globe searches timetable data, builds journeys that can actually be taken, and recommends the best eligible option it finds. A fictional timetable is sufficient for the first version.

This is the owner's first multi-agent project. Explain each step in plain English. Whenever building an agent, walk through one concrete example of what it receives, what it decides, and what it passes to the next step.

## Local model inference

Run every model on the same computer as Globe. Use an in-process runtime or a service on the loopback interface. Keep prompts and model outputs on the computer and fail locally if a model is unavailable. Runtime installation and model downloads are setup steps. Once the model files are present, inference must work offline.

Keep model tags in the root `models.toml` file. When an agent uses a model, give it its own key under `[models]` and read it with `globe.config.get_model`. Live model tests use the same configuration as the agents.

## Search workflow

1. **Greeting Module** handles messages that contain only a greeting, such as “Hello” or “How are you?” Forward a greeting combined with a trip request to the Prompt Agent.
2. **Prompt Agent** checks whether the message concerns travel routing. For an unrelated question, respond briefly, for example “Globe helps you find travel routes. Where would you like to go?” Check whether the traveler has supplied an origin, a destination and a travel date. Recognize common city aliases and small typos when checking for missing details. Save the original prompt in `prompts_request.json` and update it with each answer in the traveler's own words. Read the saved answers before choosing the next question. For “Hi, find me a train to Barcelona tomorrow,” ask “Where are you leaving from?” When the traveler replies “Ciudad Real,” pass the original prompt and the saved origin answer to the Request Agent.
3. **Request Agent** will read `prompts_request.json` and save a structured `request.json` for the other agents. Capture the origin, destination, travel date, relevant departure or arrival times, hard restrictions and ranking preferences. In “Find the cheapest train that arrives by 18:00,” train travel and arrival by 18:00 are required. Lowest price determines the order among qualifying journeys. When implementing the Request Agent, treat a single stated clock time as the departure time unless wording such as “arriving at” or “reaching there at” identifies it as an arrival time.
4. **Route Agent** uses Python to answer “Which journeys meet every hard requirement?” Read `request.json` and use FastAPI to check the pre-made routes table first. Save the candidate paths for the endpoints and day in `selected_routes.json` before filtering by mode or preference. For Ciudad Real to Barcelona, consider both the direct path and Ciudad Real → Madrid → Barcelona when the data supports them. Retrieve dated services through FastAPI. Check named stops, departure and arrival conditions and minimum transfer times, including travel between stations or airports. For each feasible journey, enforce allowed, excluded and required modes and any required intermediate cities in order. Save qualifying journeys and rejected journeys with their reasons separately in `matching_routes.json`. Pass only qualifying journeys to ranking.
5. **Ranking Agent** uses a local LLM to answer “Which qualifying journey is best?” Read the traveler's ordered preferences from `request.json` and rank only the qualifying options from `matching_routes.json`. Use `globe.config.get_model("ranking_agent")` for the local model. Preserve the Route Agent's eligibility decisions, IDs, fares and times. Check that each qualifying option appears exactly once and the order respects the stated preferences. For a cheapest-route request, the lowest total fare wins. Save the ranked list to `routes_list.json`. If nothing qualifies, return an empty list with the recorded reasons.
6. **Prompt Agent** reads the ranked result and presents it in natural language. Show the top route first in a separate, highlighted field, followed by the remaining options. If no route qualifies, explain why using the search data and let the traveler choose which condition to change.

## Search records and data access

- Give every search a `run_id` and keep its five files together. `prompts_request.json` contains the original prompt and clarification answers. `request.json` contains the structured request that agents pass between each other. The remaining files are `selected_routes.json`, `matching_routes.json` and `routes_list.json`.
- Give each route option a stable ID. A change in price or rank must still let the dashboard and recommendation identify the same option. Future chat should be able to refer to it by that ID.
- Preserve every feasible journey for the dashboard, including rejected options with their legs, fares, times and all reasons for rejection. Keep rejected options unranked. Count each option once per run even if it breaks several rules. Record failed connections separately so a missed transfer never counts as a complete journey.
- Use FastAPI for trip requests from the GUI and for agents' access to the route database. The same example search through the API and GUI should show matching routes, times and prices.
- The database covers cities, routes, connections between cities, and a pre-made table containing both direct and multi-city paths. The timetable supplies the dated services and fares needed to turn a path into a journey.

## Course demonstrations

- **FastAPI.** Run an example directly against the API, then show the corresponding result in the GUI.
- **Business Intelligence.** Provide a dashboard tab with live charts drawn from the actual search. Show what Globe found, including counts of direct journeys and journeys containing a train, the distribution of ranked prices, and a comparison of total fares and journey times for the direct and via-Madrid options. Make clear which set of routes each chart counts. Changing a mock fare so that the other option becomes cheapest should update the chart and highlighted recommendation together for a cheapest-route search.
- **Chat with Your Data.** The planned capability covers questions about the timetable or displayed routes, including “How much do I save by changing in Madrid?” using the actual search fares and “Show me only trains” while retaining the cities and date. The Prompt Agent should eventually recognize these follow-ups. The workflow and agent responsibilities for this feature are undecided. Leave its design and implementation pending until the owner decides how it should work.
