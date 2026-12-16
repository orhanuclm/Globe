**Business Intelligence**

DONE    -Plan the dashboard architecture and charts (business-intelligence-plan.md)
DONE    -Add read-only FastAPI results for the latest completed search and for a specific run
DONE    -Build the Business Intelligence tab with journey outcomes, a transport pie chart and leg counts
DONE    -Add ranked fares, direct versus connecting journeys and price versus duration
DONE    -Show rejection reasons and a selectable journey details table
DONE    -Verify the fare change demo with a temporary timetable

**Prompt Agent: Answer**

DONE    -Implement Best Route Animation
DONE    -Fix the Model commentary unavailable Error

**Ranking Agent**
DONE    -Create Weight-based Architecture
DONE    -Adjust the Weights to Get the Optimal Ranking for Best Route
DONE    -Fix the Weights Parameters


**Route Agent**

DONE    -Create Route Agent Mock Database with SQL
DONE    -Connect FastAPI to the route database
DONE    -Test FastAPI with the mock timetable
DONE    -Create Route Agent Logic
DONE    -Fix the Date mismatch Error
DONE        Use a consistent format across the agents, GUI, saved calendar dates and FastAPI
DONE    -Test The Workflow with Implemented Route Agent

**Request Agent**

DONE    -Fix Analysing Priority Attribute Error
DONE    -Fix Mismatching City Names Errors
DONE    -Fix the Local Ollama returned an invalid trip request Error

DONE    -Examine request-json.md File
DONE        Decide for file format attributes


**Prompt Agent**

DONE    -Test Prompt Agent Model lfm3:latest
DONE    -Test Ollama workflow with Gemma4:e4b


**Greeting Module**

-For GREETING Category Make Replies in file greeting.py functional

-Add Ollama Checker, Starter

DONE    -Restore the tests

DONE    -Commit tests for d3:4b
DONE    -Test d3:2b models accuracy for advanced speed 

DONE    -Update Ollama
DONE    -Download d3:4b
DONE     -Ask Codex if the code is for local models
DONE      If not make it remember all models are local

**GUI**

DONE    -Add GUI to the working directory
DONE    -Create venv and install Requirements
DONE    -Test GUI workflow with prompt_agent.py changes
