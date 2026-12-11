"""Globe's local Streamlit trip planner."""

import json
import os
from contextlib import closing
from html import escape
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from uuid import uuid4

import streamlit as st


API_PORT = int(os.environ.get("GLOBE_API_PORT", "8000"))
STYLE = Path(__file__).parent / "globe" / "planner.css"

EXAMPLES = {
    "Train to Barcelona": "Find me the cheapest train to Barcelona tomorrow.",
    "Madrid to Valencia": "Find the fastest route from Madrid to Valencia tomorrow.",
    "Seville to Málaga": "Find a route from Seville to Málaga tomorrow arriving by 18:00.",
}
DETAIL_FIELDS = {
    "travel_date": "Travel date",
    "departure_time": "Departure",
    "arrival_time": "Arrival",
    "priorities": "Priority",
    "allowed_modes": "Allowed modes",
    "required_modes": "Required modes",
    "excluded_modes": "Excluded modes",
    "other_restrictions": "Other restrictions",
}


class PlannerError(RuntimeError):
    """The local API could not process a request."""


def api_request(method: str, path: str, data: dict | None = None, timeout: int = 250) -> dict:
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
    try:
        api_request("DELETE", f"/api/conversations/{previous}", timeout=2)
    except PlannerError:
        # A fresh ID keeps this trip independent even if the API was restarted.
        pass


def fill_example(prompt: str) -> None:
    st.session_state.trip_input = prompt


def queue_message() -> None:
    if message := st.session_state.trip_input.strip():
        st.session_state.pending_message = message


def show_trip(trip: dict) -> None:
    details = []
    for field, label in DETAIL_FIELDS.items():
        value = trip.get(field)
        if value:
            text = ", ".join(value) if isinstance(value, list) else value
            details.append(f"<div><dt>{label}</dt><dd>{escape(text)}</dd></div>")
    st.html(f"""
        <div class="trip-card">
          <h3>Trip request saved</h3>
          <p class="endpoints">{escape(trip['origin'])} <span>→</span> {escape(trip['destination'])}</p>
          <dl>{''.join(details)}</dl>
        </div>
    """)
    st.download_button(
        "Download JSON",
        data=json.dumps(trip, ensure_ascii=False, indent=2) + "\n",
        file_name="prompts_request.json",
        mime="application/json",
        key=f"download-{trip['run_id']}",
        on_click="ignore",
    )


def show_turn(turn: dict) -> None:
    with st.chat_message(turn["role"]):
        if turn.get("text"):
            st.html(f'<p class="message-copy">{escape(turn["text"])}</p>')
        if turn.get("trip"):
            show_trip(turn["trip"])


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
    if message and (not state.failed or state.failed["message"] != message):
        state.history.append({"role": "user", "text": message})

    st.html("""
        <header class="masthead">
          <span class="brand"><span class="globe-mark" aria-hidden="true"></span>Globe</span>
          <span class="local-badge"><span aria-hidden="true"></span>On this device</span>
        </header>
    """)

    with st.container(key="workspace", gap=None):
        shortcuts, planner = st.columns([1, 3.4], gap=None)
        with shortcuts, st.container(key="shortcuts"):
            st.button(
                "＋ New trip", type="primary", width="stretch",
                disabled=message is not None, on_click=start_new_trip,
            )
            st.html('<h2 class="examples-label">Try a trip</h2>')
            with st.container(key="examples"):
                for label, prompt in EXAMPLES.items():
                    st.button(
                        label, width="stretch", disabled=message is not None,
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
            timeline = st.container(key="timeline", height=440, border=False)
            with timeline:
                if not state.history:
                    st.html("""
                        <div class="welcome">
                          <div class="compass" aria-hidden="true">
                            <span class="compass-dial"><span class="compass-needle"></span></span>
                          </div>
                          <h2>Where to?</h2>
                          <p>Tell Globe where you’d like to go, when you’re traveling, and what matters to you.</p>
                        </div>
                    """)
                for turn in state.history:
                    show_turn(turn)
                if state.failed and not message:
                    st.error(state.failed["error"])
            st.chat_input(
                "Describe your trip…", key="trip_input", max_chars=4000,
                disabled=message is not None, on_submit=queue_message,
            )

    if message:
        with timeline, st.spinner("Reading your request…"):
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
                state.history.append({
                    "role": "assistant", "text": result.get("reply"), "trip": result.get("trip"),
                })
        st.rerun()


if __name__ == "__main__":
    main()
