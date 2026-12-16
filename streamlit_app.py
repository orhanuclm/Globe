"""Globe's local Streamlit trip planner."""

import json
import os
from base64 import b64encode
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from html import escape
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from uuid import uuid4

import streamlit as st

from globe.animation import show_animation
from globe.dashboard import show_dashboard
from globe.dates import CLOCK_FORMAT, duration_label, format_date
from globe.prompt_answers import route_fields


API_PORT = int(os.environ.get("GLOBE_API_PORT", "8000"))
STYLE = Path(__file__).parent / "globe" / "planner.css"
MASCOT = "data:image/svg+xml;base64," + b64encode(STYLE.with_name("mascot.svg").read_bytes()).decode("ascii")
GREETINGS = ("What’s the destination?", "Where are we headed?", "Where to next?")

EXAMPLES = {
    "Train to Barcelona": "Find me the cheapest train to Barcelona tomorrow.",
    "Madrid to Valencia": "Find the fastest route from Madrid to Valencia tomorrow.",
    "Seville to Málaga": "Find a route from Seville to Málaga tomorrow arriving by 18:00.",
}


class PlannerError(RuntimeError):
    """The local API could not process a request."""


def api_request(method: str, path: str, data: dict | None = None, timeout: int = 370) -> dict:
    headers = {"Content-Type": "application/json"} if data is not None else {}
    body = json.dumps(data).encode("utf-8") if data is not None else None
    try:
        with closing(HTTPConnection("127.0.0.1", API_PORT, timeout=timeout)) as api:
            api.request(method, path, body, headers)
            with api.getresponse() as response:
                status = response.status
                result = {} if status == 204 else json.load(response)
    except TimeoutError as error:
        raise PlannerError("Globe’s local API timed out. Try sending your message again.") from error
    except (OSError, HTTPException) as error:
        raise PlannerError(
            "Globe’s local API is unavailable. Start it with python -m globe.gui and try again."
        ) from error
    except ValueError as error:
        raise PlannerError("Globe’s local API returned an unreadable reply.") from error

    if not isinstance(result, dict):
        raise PlannerError("Globe’s local API returned an unreadable reply.")
    if status >= 400:
        detail = result.get("detail")
        raise PlannerError(detail if isinstance(detail, str) else "Globe could not read this message.")
    return result


def start_new_trip() -> None:
    previous = st.session_state.conversation_id
    st.session_state.conversation_id = uuid4().hex
    st.session_state.history = []
    st.session_state.failed = None
    st.session_state.trip_input = ""
    st.session_state.greeting = (st.session_state.get("greeting", 0) + 1) % len(GREETINGS)
    try:
        api_request("DELETE", f"/api/conversations/{previous}", timeout=2)
    except PlannerError:
        # A fresh ID keeps this trip independent even if the API was restarted.
        pass


def fill_example(prompt: str) -> None:
    st.session_state.trip_input = prompt


def queue_message() -> None:
    message = st.session_state.trip_input
    if message.strip():
        st.session_state.pending_message = message


def queue_retry(run_id: str) -> None:
    # Render the mascot in the conversation before starting the blocking API call.
    st.session_state.pending_retry = run_id


def show_welcome() -> None:
    greeting = GREETINGS[st.session_state.get("greeting", 0)]
    st.html(f"""
        <div class="welcome">
          <img src="{MASCOT}" alt="Globe, a smiling Earth in sunglasses, waves hello">
          <h2>{greeting}</h2>
          <p>Hi, I’m Globe! Tell me where you’re starting from and when you’d like to travel.</p>
        </div>
    """)


@contextmanager
def thinking() -> Iterator[Callable[[str], None]]:
    """Keep the same animated image on screen as the work changes hands."""
    panel = st.empty()
    with panel.container(gap=None):
        st.html(f"""
            <div class="globe-thinking">
              <img src="{MASCOT}#thinking" alt="">
              <strong>Globe is thinking…</strong>
            </div>
        """)
        status = st.empty()

    def update(message: str) -> None:
        status.html(f'<p class="globe-progress" role="status">{escape(message)}</p>')

    try:
        yield update
    finally:
        panel.empty()


def show_trip(trip: dict, request: dict | None, run_id: str | None) -> None:
    st.html('<div class="trip-card"><h3>Trip request saved</h3></div>')
    st.download_button(
        "Download prompt and answers",
        data=json.dumps(trip, ensure_ascii=False, indent=2) + "\n",
        file_name="prompts_request.json",
        mime="application/json",
        key=f"download-{run_id or trip.get('run_id')}",
        on_click="ignore",
    )
    if request is not None:
        st.download_button(
            "Download structured request",
            data=json.dumps(request, ensure_ascii=False, indent=2) + "\n",
            file_name="request.json",
            mime="application/json",
            key=f"request-{run_id}",
            on_click="ignore",
        )


def itinerary_html(legs: list[dict]) -> str:
    """Keep local clock times visible, even when a trip crosses midnight."""
    first_date = datetime.fromisoformat(legs[0]["departure_local"]).date()

    def clock(value: str) -> str:
        local = datetime.fromisoformat(value)
        day = f" {format_date(local)}" if local.date() != first_date else ""
        return f"<time>{local:{CLOCK_FORMAT}}{day}</time>"

    rows = []
    for index, leg in enumerate(legs):
        if index:
            previous = legs[index - 1]
            wait = (datetime.fromisoformat(leg["departure_utc"]) -
                    datetime.fromisoformat(previous["arrival_utc"])) // timedelta(minutes=1)
            rows.append(f'<li class="connection">{duration_label(wait)} to change in '
                        f'{escape(leg["origin"])}</li>')
        fare = f'€{leg["fare_cents"] / 100:.2f}' if len(legs) > 1 else ""
        rows.append(f"""
            <li class="leg">
              <span class="mode">{escape(leg["mode"].capitalize())}</span>
              <span class="leg-stops">
                <span>{clock(leg["departure_local"])} {escape(leg["departure_stop"])}</span>
                <span><span class="direction">→</span>
                  {clock(leg["arrival_local"])} {escape(leg["arrival_stop"])}</span>
              </span>
              <span class="leg-fare">{fare}</span>
            </li>
        """)
    return '<ol class="itinerary">' + "".join(rows) + '</ol>'


def journey_html(journey: dict, recommendation: str | None = None, *, is_best: bool = False) -> str:
    legs = journey["legs"]
    cities = [legs[0]["origin"], *(s["destination"] for s in legs)]
    path = ' <span class="direction">→</span> '.join(escape(city) for city in cities)
    start = datetime.fromisoformat(legs[0]["departure_local"])
    end = datetime.fromisoformat(legs[-1]["arrival_local"])
    arrival_date = f" {format_date(end)}" if end.date() != start.date() else ""
    price = journey["total_cents"] / 100
    changes = len(legs) - 1
    change_label = "Direct" if not changes else f"{changes} transfer{'s' if changes != 1 else ''}"
    overview = f"""
        <span class="route-heading"><span>{path}</span><strong>€{price:.2f}</strong></span>
        <span class="route-info">
          <span>{format_date(start)}</span>
          <span>{start:{CLOCK_FORMAT}} – {end:{CLOCK_FORMAT}}{arrival_date}</span>
          <span>{duration_label(journey["duration_minutes"])}</span>
          <span>{change_label}</span>
        </span>
    """
    itinerary = itinerary_html(legs)
    if is_best or recommendation:
        explanation = f"<p>{escape(recommendation)}</p>" if recommendation else ""
        return f"""
            <section class="journey best-route" aria-label="Best route">
              {overview}
              {explanation}
              {itinerary}
            </section>
        """
    return f'<section class="journey">{overview}{itinerary}</section>'


def show_answer(answer: dict) -> None:
    best = answer["best_route"]
    with st.container(key=f"winner-{answer['run_id']}", gap=None):
        show_animation(best, answer["run_id"])
        st.html(journey_html(best, answer["reply"], is_best=True))
    alternatives = answer["alternatives"]
    if alternatives:
        names = {"shortest_duration": "Travel time", "lowest_fare": "Fare", "fewest_transfers": "Transfers"}
        priorities = " → ".join(names[key] for key in answer["priority_order"])
        total = answer["total_alternatives"]
        count = f" · {len(alternatives)} of {total}" if len(alternatives) < total else ""
        title = "Other options" if total > 1 else "Other option"
        items = "".join(
            f'<li aria-label="Option {i}"><span class="option-number" aria-hidden="true">{i}</span>'
            f'{journey_html(journey)}</li>'
            for i, journey in enumerate(alternatives, 1)
        )
        st.html(f"""
            <section class="alternatives">
              <header><h3>{title}{count}</h3><span>{priorities}</span></header>
              <ol>{items}</ol>
            </section>
        """)
    if answer["advice"]:
        st.html(f'<p class="route-advice">{escape(answer["advice"])}</p>')


def show_routes(result: dict, ranking: dict | None, answer: dict | None) -> None:
    if ranking and answer is None:
        # Only a search without matches needs the saved message explaining why.
        reply = None if ranking["best_option_id"] else ranking["message"]
        answer = {**route_fields(ranking), "reply": reply, "advice": None}
    if answer and answer["best_route"]:
        show_answer(answer)
    else:
        message = answer["reply"] if answer else result["message"]
        st.html(f'<p class="message-copy">{escape(message)}</p>')
    suggestion = (answer or result)["suggestion"]
    if suggestion:
        st.caption("Alternative only · The requested time would need to change")
        st.html(journey_html(suggestion["journey"]))
    journeys = result["qualifying_journeys"]
    if journeys and answer is None:
        st.caption("Matching journeys · Unranked")
        for journey in journeys:
            st.html(journey_html(journey))
    rejected = result["rejected_journeys"]
    if rejected:
        with st.expander(f"Excluded journeys ({len(rejected)})"):
            for journey in rejected:
                st.html(journey_html(journey))
                for reason in journey["rejection_reasons"]:
                    rule = {"allowed_modes": "Allowed modes", "required_modes": "Required modes",
                            "excluded_modes": "Excluded modes", "via": "Required stops"}[reason["rule"]]
                    actual = ", ".join(reason["actual"]) or "none"
                    st.text(f"{rule} · {', '.join(reason['required'])} · This journey · {actual}")
    with st.expander("Search files"):
        if ranking:
            st.download_button(
                "Download ranked journeys", json.dumps(ranking, ensure_ascii=False, indent=2) + "\n",
                file_name="routes_list.json", mime="application/json", key=f"ranking-{result['run_id']}",
                on_click="ignore",
            )
        st.download_button(
            "Download route results", json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            file_name="matching_routes.json", mime="application/json", key=f"routes-{result['run_id']}",
            on_click="ignore",
        )


def request_answer(turn: dict, update: Callable[[str], None]) -> None:
    """Retry the explanation without repeating the search or the ranking."""
    update("Writing your answer")
    try:
        answer = api_request("GET", f"/api/runs/{turn['run_id']}/answer")
        if any(answer.get(key) != value for key, value in route_fields(turn["ranking"]).items()):
            raise PlannerError("The saved file changed after ranking. Start a new trip.")
        turn["answer"] = answer
        turn.pop("answer_error", None)
    except PlannerError as error:
        turn["answer_error"] = str(error)


def request_ranking(turn: dict, update: Callable[[str], None]) -> None:
    update("Comparing your options")
    try:
        turn["ranking"] = api_request("POST", f"/api/runs/{turn['run_id']}/rank")
        turn.pop("ranking_error", None)
    except PlannerError as error:
        turn["ranking_error"] = str(error)
    else:
        request_answer(turn, update)


def show_turn(turn: dict, *, busy: bool) -> None:
    with st.chat_message(turn["role"]):
        if turn.get("text"):
            st.html(f'<p class="message-copy">{escape(turn["text"])}</p>')
        if turn.get("ranking_error"):
            st.warning("Ranking unavailable. " + turn["ranking_error"])
            st.button("Retry ranking", key=f"retry-{turn['run_id']}", disabled=busy,
                      on_click=queue_retry, args=(turn["run_id"],))
        # Older API responses and open chats stored rejected commentary as an error.
        error = turn.get("answer_error")
        if error and error != "The local Prompt Agent returned an unverifiable route explanation.":
            st.warning(error)
            st.button("Retry answer", key=f"answer-{turn['run_id']}", disabled=busy,
                      on_click=queue_retry, args=(turn["run_id"],))
        if turn.get("routes"):
            show_routes(turn["routes"], turn.get("ranking"), turn.get("answer"))
        if turn.get("search_error"):
            st.error(turn["search_error"])
        if turn.get("trip"):
            with st.expander("Saved trip request", expanded=not turn.get("routes")):
                show_trip(turn["trip"], turn.get("request"), turn.get("run_id"))


def business_integration() -> None:
    with st.container(horizontal=True, vertical_alignment="center"):
        st.html('<h1 class="bi-title">Latest completed search</h1>')
        st.button("Refresh", icon=":material/refresh:", key="refresh-results")
    try:
        run_id = api_request("GET", "/api/runs/latest", timeout=5)["run_id"]
        if not run_id:
            st.info("Plan a trip to see its results here.")
            return
        report = api_request("GET", f"/api/runs/{run_id}/results", timeout=15)
    except PlannerError as error:
        st.error(str(error))
        return

    action = show_dashboard(report, journey_html)
    if action is None:
        return
    service_id, cents, previous = action
    with st.status("Repeating the trip with current fares") as status:
        try:
            if cents != previous:
                api_request("PATCH", f"/api/services/{service_id}/fare",
                            {"fare_cents": cents, "previous_cents": previous})
                st.write("Mock timetable updated. Previous searches keep their original fares.")
            repeat = api_request("POST", f"/api/runs/{run_id}/repeat")
        except PlannerError as error:
            status.update(label="Could not repeat this trip", state="error", expanded=True)
            st.error(str(error))
            return
        turn = {**repeat, "role": "assistant", "text": "Trip repeated with current fares."}
        request_ranking(turn, lambda label: status.update(label=label))
        st.session_state.history.append(turn)
    st.rerun()


def main() -> None:
    st.set_page_config(page_title="Globe · Trip planner", layout="wide")
    st.html(STYLE)
    state = st.session_state
    if "conversation_id" not in state:
        state.conversation_id = uuid4().hex
        state.history = []
        state.failed = None
    if "retry_draft" in state:
        state.trip_input = state.pop("retry_draft")
    message = state.pop("pending_message", None)
    retry_id = state.pop("pending_retry", None)
    retry_job = None
    busy = message is not None or retry_id is not None
    if message and (not state.failed or state.failed["message"] != message):
        state.history.append({"role": "user", "text": message})

    st.html("""
        <header class="masthead">
          <span class="brand"><span class="globe-mark" aria-hidden="true"></span>Globe</span>
          <span class="local-badge"><span aria-hidden="true"></span>On this device</span>
        </header>
    """)

    trip_tab, dashboard_tab = st.tabs(
        ["Trip planner", "Business Integration"], key="view", on_change="rerun", bind="query-params",
    )
    if dashboard_tab.open:
        with dashboard_tab, st.container(key="business"):
            business_integration()
        return

    with trip_tab, st.container(key="workspace", gap=None):
        shortcuts, planner = st.columns([1, 3.4], gap=None)
        with shortcuts, st.container(key="shortcuts"):
            st.button(
                "＋ New trip", type="primary", width="stretch",
                disabled=busy, on_click=start_new_trip,
            )
            st.html('<h2 class="examples-label">Try a trip</h2>')
            with st.container(key="examples"):
                for label, prompt in EXAMPLES.items():
                    st.button(
                        label, width="stretch", disabled=busy,
                        on_click=fill_example, args=(prompt,),
                    )

        with planner, st.container(key="planner"):
            st.html(f"""
                <header class="planner-bar">
                  <h1>Trip planner</h1>
                  <a href="http://127.0.0.1:{API_PORT}/openapi.json" target="_blank" rel="noopener">
                    API schema <span aria-hidden="true">↗</span>
                  </a>
                </header>
            """)
            # A fixed chat box scrolls to the last download button on long replies.
            has_results = any(turn.get("routes") for turn in state.history)
            timeline = st.container(key="timeline", height="content" if has_results else 440, border=False)
            with timeline:
                if not state.history:
                    show_welcome()
                for turn in state.history:
                    if retry_id and turn.get("run_id") == retry_id:
                        # Keep Globe by the retry button, above any saved journeys.
                        retry_job = turn, st.container()
                    show_turn(turn, busy=busy)
                if state.failed and not message:
                    st.error(state.failed["error"])
            st.chat_input(
                "Describe your trip…", key="trip_input", max_chars=4000,
                disabled=busy, on_submit=queue_message,
            )

    if retry_job:
        turn, panel = retry_job
        with panel, thinking() as update:
            if turn.get("ranking_error"):
                request_ranking(turn, update)
            else:
                request_answer(turn, update)
        st.rerun()

    if message:
        with timeline, thinking() as update:
            update("Reading your message")
            try:
                result = api_request(
                    "POST", "/api/chat",
                    {"conversation_id": state.conversation_id, "message": message},
                )
            except PlannerError as error:
                state.failed = {"message": message, "error": str(error)}
                state.retry_draft = message
            else:
                state.failed = None
                turn = {
                    "role": "assistant", "text": result.get("reply"), "trip": result.get("trip"),
                    "run_id": result.get("run_id"), "request": result.get("request"),
                }
                if turn["request"] and turn["run_id"]:
                    update("Checking departures and connections")
                    try:
                        turn["routes"] = api_request("POST", f"/api/runs/{turn['run_id']}/search")
                    except PlannerError as error:
                        turn["search_error"] = str(error)
                    else:
                        request_ranking(turn, update)
                state.history.append(turn)
        st.rerun()


if __name__ == "__main__":
    main()
