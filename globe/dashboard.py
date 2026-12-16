"""Display the Business Integration report supplied by FastAPI."""

from collections.abc import Callable
from datetime import datetime
from html import escape
from pathlib import Path

import streamlit as st

from .dates import CLOCK_FORMAT, duration_label, format_date


STYLE = Path(__file__).with_name("dashboard.css")
MODES = {"train": "Train", "bus": "Bus", "flight": "Plane", "ferry": "Ferry"}
RULES = {"allowed_modes": "Allowed modes", "required_modes": "Required modes",
         "excluded_modes": "Excluded modes", "via": "Required stops"}
CHECKS = {"insufficient_transfer": "Too little time to change", "missing_transfer_rule": "Missing change time",
          "missing_services": "Missing onward service", "time_mismatch": "Outside requested times",
          "origin_stop": "Wrong departure stop", "destination_stop": "Wrong arrival stop",
          "no_pre_made_path": "No saved path", "no_departures": "No departures"}
PRIORITIES = {"lowest_fare": "Cheapest", "shortest_duration": "Fastest", "fewest_transfers": "Fewest transfers"}


def _fare(cents: int) -> str:
    return f"€{cents / 100:,.2f}"


def _local(timestamp: str) -> str:
    local = datetime.fromisoformat(timestamp)
    return f"{format_date(local)} {local:{CLOCK_FORMAT}}"


def _path(via: list[str]) -> str:
    return "Via " + " → ".join(via) if via else "Direct"


def _requirements(request: dict) -> str:
    parts = [request["travel_date"]]
    for field in ("origin", "destination"):
        if stop := request[field].get("stop"):
            parts.append(f"{field.capitalize()} stop · {stop}")
    for event in request["time_constraints"]:
        relation = event["relation"].replace("_", " ")
        parts.append(f'{event["event"].capitalize()} {relation} {event["time"]}')
    for rule, values in request["restrictions"].items():
        if values:
            parts.append(f'{RULES[rule]} · {", ".join(MODES.get(v, v) for v in values)}')
    if request["preferences"]:
        parts.append(" → ".join(PRIORITIES[p] for p in request["preferences"]))
    return "  /  ".join(parts)


def _heading(report: dict) -> str:
    trip = report["request"]
    winner = next((j for j in report["options"] if j["option_id"] == report["best_option_id"]), None)
    if winner:
        via = [leg["destination"] for leg in winner["legs"][:-1]]
        lowest = min(row["total_cents"] for row in report["comparison"])
        fare_note = f"<small>Lowest qualifying fare · {_fare(lowest)}</small>" if lowest < winner["total_cents"] else ""
        pick = f"""
            <div class="bi-pick">
              <span>Recommended · {escape(_path(via))}</span>
              <strong>{_fare(winner['total_cents'])} · {duration_label(winner['duration_minutes'])}</strong>
              {fare_note}
            </div>"""
    elif not report["journeys"]["qualified"]:
        pick = f'<div class="bi-pick">{escape(report["message"])}</div>'
    else:
        pick = '<div class="bi-pick">Unranked · Refresh after ranking finishes.</div>'
    return f"""
        <div class="bi-head">
          <div>
            <h2>{escape(report['origin'])} → {escape(report['destination'])}</h2>
            <div>{escape(_requirements(trip))}</div>
            <small>Run {escape(report['run_id'][:8])} · Completed {_local(report['completed_at'])} UTC</small>
          </div>
          {pick}
        </div>"""


def _bar(good: int, bad: int, total: int) -> str:
    return f"""
        <div class="bi-track" role="img" aria-label="{good} qualified, {bad} excluded">
          <span style="width:{good / total:.4%}"></span>
          <span class="bi-bad" style="width:{bad / total:.4%}"></span>
        </div>"""


def _outcome(report: dict) -> str:
    counts = report["journeys"]
    total, good, bad = counts["total"], counts["qualified"], counts["excluded"]
    split = ""
    if total:
        split = f"""
          {_bar(good, bad, total)}
          <div class="bi-line">
            <span><i></i>Qualified <b>{good} ({good / total:.1%})</b></span>
            <span><i class="bi-bad"></i>Excluded by restrictions <b>{bad} ({bad / total:.1%})</b></span>
          </div>"""
    return f"""
        <section class="bi-card bi-outcome">
          <div class="bi-line">
            <h3>{total} {'journey' if total == 1 else 'journeys'} found</h3>
            <small>Candidate paths · {report['candidate_route_count']}
              &nbsp; Departures retrieved · {report['services_retrieved']}</small>
          </div>
          {split}
        </section>"""


def _modes(report: dict) -> str:
    """The pie is a partition of legs. The final column counts overlapping journeys."""
    total = sum(report["legs_by_mode"].values())
    slices, rows = [], []
    start = 0
    for mode, name in MODES.items():
        count = report["legs_by_mode"][mode]
        journeys = sum(report["by_mode"][mode].values())
        color = f"var(--bi-{mode})"
        if count:
            slices.append(f"{color} {start/total:.5%} {(start+count)/total:.5%}")
        start += count
        rows.append(f"""<tr><td><i style="background:{color}"></i>{name}</td>
            <td>{count}</td><td>{count/total:.1%}</td><td>{journeys}</td></tr>""")
    return f"""
        <section class="bi-card">
          <h3>Transport modes</h3>
          <small>Share of all {total} legs · A journey can use several modes</small>
          <div class="bi-modes">
            <div class="bi-pie" role="img" aria-label="Transport mode shares by leg, listed in the table"
                 style="background:conic-gradient({', '.join(slices)})"></div>
            <table aria-label="Legs and journeys by transport mode">
              <thead><tr><th>Mode</th><th>Legs</th><th>Share</th><th>Journeys</th></tr></thead>
              <tbody>{''.join(rows)}</tbody>
            </table>
          </div>
        </section>"""


def _legs(report: dict) -> str:
    total = report["journeys"]["total"]
    rows = []
    for item in report["by_leg_count"]:
        n = item["legs"]
        count = item["qualified"] + item["excluded"]
        rows.append(f"""
            <div class="bi-row">
              <span>{'1 · Direct' if n == 1 else f'{n} legs'}</span>
              {_bar(item['qualified'], item['excluded'], total)}
              <b>{count}</b><small>{count / total:.1%}</small>
            </div>""")
    return f"""
        <section class="bi-card">
          <h3>Legs per journey</h3>
          <small>All complete journeys · Each extra leg adds one change</small>
          <div class="bi-rows">{''.join(rows)}</div>
        </section>"""


def _reasons(report: dict) -> str:
    excluded = report["journeys"]["excluded"]
    rows = []
    for rule, count in report["rejection_counts"].items():
        rows.append(f"""<div class="bi-row bi-reason">
            <span>{RULES[rule]}</span>{_bar(0, count, excluded)}<b>{count}</b></div>""")
    checks = "".join(f'<span>{escape(CHECKS.get(key, key))} <b>{n}</b></span>'
                     for key, n in report["diagnostic_counts"].items())
    return f"""
        <section class="bi-card">
          <h3>Rejection reasons</h3>
          <small>Excluded journeys per rule · One journey can fail several rules</small>
          <div class="bi-rows">{''.join(rows) or 'No journeys excluded by restrictions.'}</div>
        </section>
        <section class="bi-card">
          <h3>Search checks</h3>
          <small>These checks are separate from complete journeys.</small>
          <div class="bi-checks">{checks or 'No failed checks.'}</div>
        </section>"""


def _comparison(report: dict) -> str:
    paths = report["comparison"]
    rows = []
    for path in paths:
        rows.append(f"""<tr><td>{escape(_path(path['via']))}</td>
            <td>{_fare(path['total_cents'])}</td><td>{duration_label(path['duration_minutes'])}</td>
            <td>{len(path['via'])}</td></tr>""")
    if paths[0]["via"]:
        note = "No direct journey qualified."
    elif len(paths) == 1:
        note = "No connecting journey qualified."
    else:
        direct, other = paths[:2]
        cents = other["total_cents"] - direct["total_cents"]
        minutes = other["duration_minutes"] - direct["duration_minutes"]
        cost = f"{_fare(abs(cents))} {'more' if cents > 0 else 'less'}" if cents else "same fare"
        time = f"{duration_label(abs(minutes))} {'longer' if minutes > 0 else 'faster'}" if minutes else "same time"
        note = f"{_path(other['via'])} compared with direct · {cost} · {time}"
    return f"""
        <section class="bi-card">
          <h3>Direct versus connecting journeys</h3>
          <small>Cheapest qualifying option on each path · Includes waiting time</small>
          <table aria-label="Cheapest qualifying option on each path">
            <thead><tr><th>Path</th><th>Fare</th><th>Time</th><th>Changes</th></tr></thead>
            <tbody>{''.join(rows)}</tbody>
          </table>
          <div class="bi-note">{escape(note)}</div>
        </section>"""


def _distribution(report: dict) -> str:
    bands = report["fare_distribution"]
    peak = max((b["count"] for b in bands), default=0)
    rows = []
    for band in bands:
        label = f'€{band["lower_cents"] // 100} – &lt;€{band["upper_cents"] // 100}'
        rows.append(f"""<div class="bi-row bi-band"><span>{label}</span>
            <div class="bi-track"><span style="width:{band['count']/peak:.4%}"></span></div>
            <b>{band['count']}</b></div>""")
    return f"""
        <section class="bi-card">
          <h3>Price distribution</h3>
          <small>Ranked journeys · Nonempty €10 fare bands</small>
          <div class="bi-rows">{''.join(rows) or 'Available after ranking.'}</div>
        </section>"""


def _scatter(report: dict) -> None:
    points = []
    for option in report["options"]:
        if option["rank"] is None:
            continue
        recommended = option["option_id"] == report["best_option_id"]
        points.append({
            "Rank": option["rank"], "Path": _path([s["destination"] for s in option["legs"][:-1]]),
            "Duration": duration_label(option["duration_minutes"]), "Hours": option["duration_minutes"] / 60,
            "Fare": option["total_cents"] / 100, "Status": "Recommended" if recommended else "Alternative",
        })
    if not points:
        return
    # Draw the winner last so another journey with the same time and fare cannot cover it.
    points.sort(key=lambda point: point["Status"] == "Recommended")
    with st.container(key="bi-scatter"):
        st.html('<h3>Price versus duration</h3><small>Ranked journeys · Point to a journey for details</small>')
        st.vega_lite_chart(
            points, width="stretch", theme=None,
            spec={
                "height": 220, "background": "transparent",
                "mark": {"type": "point", "filled": True, "size": 115, "opacity": 0.9},
                "encoding": {
                    "x": {"field": "Hours", "type": "quantitative", "title": "Travel time (hours)"},
                    "y": {"field": "Fare", "type": "quantitative", "title": "Total fare (€)",
                          "scale": {"zero": False}},
                    "color": {"field": "Status", "type": "nominal", "title": None,
                              "scale": {"domain": ["Recommended", "Alternative"], "range": ["#e63946", "#457b9d"]},
                              "legend": {"orient": "top"}},
                    "shape": {"field": "Status", "type": "nominal", "title": None,
                              "scale": {"domain": ["Recommended", "Alternative"], "range": ["diamond", "circle"]}},
                    "tooltip": [{"field": name, "type": "nominal"} for name in ("Rank", "Path", "Duration")]
                               + [{"field": "Fare", "title": "Fare (€)", "type": "quantitative", "format": ".2f"}],
                },
                "config": {"view": {"stroke": None}, "axis": {"gridColor": "#dfeae7", "labelColor": "#1d3557",
                                                               "titleColor": "#1d3557"}},
            },
        )


@st.fragment
def _details(report: dict, journey_html: Callable) -> None:
    st.html('<h3>Journey details</h3><small>All complete journeys · Select a row for stops and transfers</small>')
    rows = []
    for option in report["options"]:
        legs = option["legs"]
        status = "Qualified" if option["qualified"] else "Excluded"
        if option["option_id"] == report["best_option_id"]:
            status = "Recommended"
        reasons = [f'{RULES[r["rule"]]} · {", ".join(r["required"])}' for r in option.get("rejection_reasons", [])]
        rows.append({
            "Rank": option["rank"], "Status": status,
            "Path": _path([s["destination"] for s in legs[:-1]]),
            "Modes": " → ".join(MODES[s["mode"]] for s in legs),
            "Fare": option["total_cents"] / 100, "Duration": duration_label(option["duration_minutes"]),
            "Departure": _local(legs[0]["departure_local"]), "Arrival": _local(legs[-1]["arrival_local"]),
            "Changes": len(legs) - 1, "Rejection reasons": " / ".join(reasons), "Option ID": option["option_id"],
        })
    selected = st.dataframe(
        rows, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
        column_config={"Fare": st.column_config.NumberColumn(format="€%.2f")},
        key=f"details-{report['run_id']}-{report['ranking_available']}",
    )
    if selected.selection.rows:
        index = selected.selection.rows[0]
        option = report["options"][index]
        st.html(journey_html(option))
        for reason in option.get("rejection_reasons", []):
            st.text(f'{RULES[reason["rule"]]} · {", ".join(reason["required"])} · '
                    f'This journey · {", ".join(reason["actual"]) or "none"}')


def _fare_editor(report: dict) -> tuple[str, int, int] | None:
    services = {leg["service_id"]: leg for j in sorted(report["options"], key=lambda j: len(j["legs"]))
                if j["qualified"] for leg in j["legs"]}
    if not services:
        return None

    def label(key: str) -> str:
        leg = services[key]
        return (f'{leg["origin"]} → {leg["destination"]} · {MODES[leg["mode"]]} · '
                f'{_local(leg["departure_local"])} · {_fare(leg["fare_cents"])}')

    with st.expander("Change a mock fare and repeat the trip"):
        st.caption("Saving a change updates this departure for future searches. Previous results keep their fares.")
        run = report["run_id"]
        key = st.selectbox("Departure", list(services), format_func=label, key=f"service-{run}")
        previous = services[key]["fare_cents"]
        with st.form(f"edit-{run}-{key}", border=False):
            value = st.number_input("New fare (€)", min_value=0.0, value=previous / 100, step=1.0, format="%.2f")
            if st.form_submit_button("Update fare and repeat trip", key=f"repeat-{run}"):
                return key, round(value * 100), previous
    return None


def show_dashboard(report: dict, journey_html: Callable) -> tuple[str, int, int] | None:
    st.html(STYLE)
    cards = []
    if report["options"]:
        cards.extend([_modes(report), _legs(report)])
    if report["comparison"]:
        cards.extend([_distribution(report), _comparison(report)])
    cards.append(_reasons(report))
    st.html(f'{_heading(report)}{_outcome(report)}<div class="bi-grid">{"".join(cards)}</div>')
    if report["options"]:
        _scatter(report)
        _details(report, journey_html)
        return _fare_editor(report)
    return None
