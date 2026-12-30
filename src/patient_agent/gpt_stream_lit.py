"""Streamlit entry point for both local and containerized replays."""
import math
import os
import time
from uuid import uuid4

import streamlit as st
from dotenv import load_dotenv
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from monitor import ROOT, RULES, SHORT, clock, episodes, label

load_dotenv(ROOT.parents[1] / ".env")

from assistant_flow import build_graph, review_graph
from case_tracking import BROKER, DATABASE, ingest
from cases import case_index, catalog, demo, load_case
from charts import metrics, plot
from evidence import handoff_evidence, investigate

st.set_page_config(page_title="Patient replay", layout="wide", page_icon=":material/monitor_heart:")
st.html(ROOT / "dashboard.css")
state = st.session_state
PROMPT = "What changed in the five minutes before this alert?"


def pause():
    state.playing = False
    state.pop("next_tick", None)


def clear_focus():
    state.pop("focus", None)


def focus_point(signal, when):
    pause()
    state.track = signal
    state.focus = when


def open_case(case):
    case.readings = ingest(case.readings)
    if "case" in state and "review" in st.query_params:
        del st.query_params["review"]
    state.case = case
    state.signals = list(case.readings.signal.unique())
    state.signals.sort(key=lambda name: list(SHORT).index(name) if name in SHORT else len(SHORT))
    state.end = math.ceil(case.readings.time.max())
    state.elapsed = min(state.end, math.ceil(case.readings.time.min()) + 600)
    state.track = state.signals[0]
    for field in ["event", "report", "question", "focus"]:
        state.pop(field, None)
    pause()


@st.dialog("Choose a recording")
def choose():
    pause()
    source = st.radio("Source", ["Synthetic demo", "VitalDB"], horizontal=True)
    if source == "VitalDB":
        case_id = st.number_input("Case ID", min_value=1, value=1, step=1)
        index = catalog()
        available = sorted(index.loc[index.caseid == case_id, "tname"].unique())
        if not available:
            st.warning("This case has no supported numeric tracks.")
            return
        if case_id in case_index().index:
            info = case_index().loc[case_id]
            st.caption(f"{info.department} · Age {info.age:g} · {info.sex}")
        default = [s for s in SHORT if s in available] or available[:4]
        tracks = st.multiselect("Numeric tracks", available, default,
                                format_func=lambda name: f"{label(name)} · {name}", max_selections=8,
                                key=f"tracks-{case_id}")
        if not tracks:
            return
    if st.button("Load recording", type="primary", width="stretch"):
        with st.spinner("Preparing replay…"):
            try:
                open_case(demo() if source == "Synthetic demo" else load_case(case_id, tracks))
            except ValueError as error:
                st.error(str(error))
                return
            except Exception as error:
                st.error(f"Could not prepare the recording ({type(error).__name__}). Check service logs.")
                return
        st.rerun()


def toggle():
    clear_focus()
    if state.elapsed >= state.end:
        state.elapsed = 0
    state.playing = not state.playing


def controls():
    with st.container(border=True, key="controls"):
        play, timeline, speed = st.columns([1.15, 6, 1], vertical_alignment="center")
        play.button("Pause" if state.playing else "Play", on_click=toggle,
                    icon=":material/pause:" if state.playing else ":material/play_arrow:",
                    type="primary", width="stretch")
        timeline.slider("Replay time", 0, state.end, key="elapsed", format="%d s",
                        label_visibility="collapsed", on_change=clear_focus)
        speed.selectbox("Replay speed", [1, 5, 15, 60], index=2, key="speed",
                        format_func=lambda n: f"{n}×", label_visibility="collapsed")


def show_sources(report):
    with st.expander("Evidence and references"):
        seen = set()
        for i, item in enumerate(report["facts"], 1):
            st.caption(f"[{i}]  {item['source']}")
            st.write(item["text"])
            for point in item["points"]:
                key = (point["signal"], point["time"])
                if key not in seen:
                    seen.add(key)
                    st.button(f"View {label(key[0])} at {clock(key[1])}", key=f"point-{key}",
                              icon=":material/show_chart:", on_click=focus_point, args=key)


def alert_panel(visible, events):
    with st.container(border=True, key="alerts"):
        st.markdown("### Alert investigation")
        if not events:
            st.caption("No threshold crossings yet.")
            return None
        options = {(e.signal, e.start): e for e in events}

        def describe(key):
            e = options[key]
            return f"{label(e.signal)} · {e.side} · {clock(e.start)}"

        keys = list(options)
        initial = next((i for i, key in enumerate(keys) if key[0] == state.track), 0)
        selected = st.selectbox("Alert episode", keys, index=initial, format_func=describe, key="event",
                                label_visibility="collapsed", on_change=clear_focus)
        event = options[selected]
        unit = RULES[event.signal].unit
        kind = "Peak" if event.side == "high" else "Low"
        st.html(f'<div class="note"><b>{kind} {event.extreme:g} {unit}</b> &nbsp; · &nbsp; '
                f'{event.count} readings &nbsp; · &nbsp; {event.last-event.start:g} s span</div>')
        has_model = bool(os.getenv("GEMINI_API_KEY"))
        question = PROMPT
        if has_model:
            question = st.text_area("Ask about the onset", PROMPT, key="question", height=86)
        else:
            st.write(PROMPT)
        if st.button("Investigate alert", icon=":material/manage_search:", width="stretch",
                     type="primary", disabled=not question.strip()):
            pause()
            facts = investigate(visible, event, question, state.signals)
            result = build_graph().invoke({"question": question, "cutoff": event.start,
                                           "facts": facts, "handoff": False})
            state.report = (selected, result)
            focus_point(event.signal, event.start)
            st.rerun()
        if state.get("report") and state.report[0] == selected:
            report = state.report[1]
            st.caption(f"{report['mode']} · evidence through {clock(report['cutoff'])}")
            if report["question"] != question:
                st.write(report["question"])
            st.text(report["draft"])
            show_sources(report)
        else:
            st.caption("Gemini · cited answers" if has_model else "Local rules · no model connected")
        return event


def handoff(visible, events):
    st.markdown("### Shift handoff")
    if "memory" not in state:
        state.memory = InMemorySaver()
    thread = st.query_params.get("review", "")
    if not thread:
        st.caption("Freeze the current replay and review the latest readings and up to eight recent episodes.")
        if st.button("Draft handoff", type="primary", disabled=visible.empty):
            pause()
            thread = uuid4().hex
            with review_graph(state.memory) as graph:
                graph.invoke({"title": state.case.title, "cutoff": state.elapsed, "handoff": True,
                              "question": "Summarize this shift for review.",
                              "facts": handoff_evidence(visible, events, state.elapsed)},
                             {"configurable": {"thread_id": thread}})
            st.query_params["review"] = thread
            st.rerun()
        return
    config = {"configurable": {"thread_id": thread}}
    with review_graph(state.memory) as graph:
        snapshot = graph.get_state(config)
        saved = snapshot.values
        if saved:
            st.write(f"**{saved['title']}** · through {clock(saved['cutoff'])} · {saved['mode']}")
            if DATABASE:
                st.caption("Reopen this URL to resume the saved review.")
            else:
                st.caption("Local review is stored in this browser session.")
            if "decision" in saved:
                decision = saved["decision"]
                st.write(f"**{decision['status']}**")
                st.text(decision["text"])
                if decision["status"] == "Approved":
                    text = f"{saved['title']} · {clock(saved['cutoff'])}\n\n{decision['text']}"
                    text += "\n\nSources\n" + "\n".join(
                        f"[{i}] {item['text']} ({item['source']})"
                        for i, item in enumerate(saved["facts"], 1)
                    )
                    st.download_button("Download handoff", text, file_name="handoff.txt")
            else:
                with st.form(f"review-{thread}"):
                    edited = st.text_area("Review and edit the draft", saved["draft"], height=230)
                    with st.container(horizontal=True):
                        approve = st.form_submit_button("Approve", type="primary")
                        reject = st.form_submit_button("Reject")
                if approve or reject:
                    if edited.strip():
                        decision = {"status": "Approved" if approve else "Rejected", "text": edited}
                        graph.invoke(Command(resume=decision), config)
                        st.rerun()
                    st.warning("Enter a summary before saving.")
            with st.expander("Source snapshot"):
                for i, f in enumerate(saved["facts"], 1):
                    st.text(f"[{i}] {f['text']}")
        else:
            st.info("No saved draft in this session.")
    if st.button("Close review"):
        del st.query_params["review"]
        st.rerun()


if "case" not in state:
    try:
        open_case(demo())
    except Exception as error:
        st.error(f"Replay service unavailable ({type(error).__name__}). Check Kafka, Pathway and Postgres.")
        if st.button("Retry"):
            st.rerun()
        st.stop()

if "next_tick" in state:
    state.elapsed = state.pop("next_tick")
    if state.elapsed >= state.end:
        pause()

title, switch = st.columns([4.5, 1], vertical_alignment="center")
source = "Synthetic simulation" if state.case.title.startswith("Demo") else "Recorded simulation"
title.html(f'<div class="headline">Patient replay</div><div class="subline">'
           f'{state.case.title} &nbsp; / &nbsp; {source} &nbsp; / &nbsp; '
           f'{clock(state.elapsed)} of {clock(state.end)}</div>')
if switch.button("Change case", icon=":material/folder_open:", width="stretch"):
    choose()
if state.case.missing:
    st.warning("Unavailable tracks: " + ", ".join(state.case.missing))
controls()
visible = state.case.readings[state.case.readings.time <= state.elapsed]
events = episodes(visible)
metrics(visible, state.signals, state.elapsed)

replay, handoffs, records = st.tabs(["Overview", "Shift handoff", "Event log"])
with replay:
    left, right = st.columns([1.7, 1], gap="medium")
    with right:
        event = alert_panel(visible, events)
    with left, st.container(border=True, key="chart"):
        heading, selector = st.columns([1, 1], vertical_alignment="center")
        heading.markdown("### Signal history")
        signal = selector.selectbox("Track", state.signals, format_func=label, key="track",
                                    label_visibility="collapsed", on_change=clear_focus)
        focused = state.get("focus")
        if focused is not None and focused > state.elapsed:
            clear_focus()
            focused = None
        marker = event.start if event and event.signal == signal else None
        plot(visible, signal, state.elapsed, marker, focused)
        rule = RULES[signal]
        st.html(f'<div class="meta"><span>Range &nbsp; {rule.low:g}–{rule.high:g} {rule.unit}</span>'
                f'<span> &nbsp; · &nbsp; </span><span style="color:#ab580a">● &nbsp; Out of range</span>'
                f'<span> &nbsp; · &nbsp; {len(events)} episodes across all tracks</span></div>')
        if focused is not None:
            st.button("Return to latest readings", on_click=clear_focus)

with handoffs, st.container(border=True, key="handoff"):
    try:
        handoff(visible, events)
    except Exception as error:
        st.error(f"Could not open or save this review ({type(error).__name__}). Check the checkpoint store.")

with records:
    st.markdown("### Alert episodes")
    if events:
        st.dataframe([{"Signal": label(e.signal), "Direction": e.side, "First": clock(e.start),
                       "Last": clock(e.last), "Extreme": e.extreme, "Unit": RULES[e.signal].unit,
                       "Readings": e.count} for e in events], hide_index=True, width="stretch")
    else:
        st.caption("No episodes yet.")
    st.markdown("### Lab results")
    labs = state.case.labs[state.case.labs.dt <= state.elapsed].copy()
    labs["dt"] = labs.dt.map(clock)
    st.dataframe(labs.rename(columns={"dt": "Elapsed", "name": "Test", "result": "Result"}),
                 hide_index=True, width="stretch")

if state.playing:
    time.sleep(1)
    state.next_tick = min(state.end, state.elapsed + state.speed)
    st.rerun()
