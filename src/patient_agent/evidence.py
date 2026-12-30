"""Build the bounded evidence that the assistant is allowed to see."""
from functools import lru_cache
import re

from langchain.tools import tool
from rank_bm25 import BM25Okapi

from monitor import GAP, ROOT, RULES, WINDOW, clock, label


def tokens(text):
    return re.findall(r"\w+", text.casefold())


@lru_cache(maxsize=1)
def reference_index():
    source = (ROOT.parents[1] / "knowledge" / "signals.md").read_text(encoding="utf-8")
    sections = [part.strip().split("\n", 1) for part in source.split("\n## ")[1:]]
    return sections, BM25Okapi([tokens(title + " " + body) for title, body in sections])


@tool
def retrieve_reference(question: str, signal: str) -> list[str]:
    """Find relevant passages in the local monitor glossary and replay policy."""
    sections, index = reference_index()
    scores = index.get_scores(tokens(signal + " " + question))
    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    return [f"{sections[i][0]} — {sections[i][1]}" for i in ranked if scores[i] > 0][:2]


@tool
def lookup_rule(signal: str) -> str:
    """Look up the exact display limits for a device track."""
    rule = RULES[signal]
    return f"{label(signal)} outside {rule.low:g}–{rule.high:g} {rule.unit} triggers an alert."


def fact(text, source, points=()):
    return {"text": text, "source": source, "points": list(points)}


def point(row):
    return {"signal": row.signal, "time": float(row.time), "value": float(row.value)}


def trends(frame, signal, cutoff):
    data = frame[frame.signal == signal]
    name = label(signal)
    if data.empty:
        return [fact(f"No {name} samples in this window.", signal)]
    first, last = data.iloc[0], data.iloc[-1]
    unit = RULES[signal].unit
    description = f"{name} was {first.value:g} {unit} at {clock(first.time)}"
    if len(data) > 1:
        description += f" and {last.value:g} {unit} at {clock(last.time)}"
    result = [fact(description + ".", signal, [point(first), point(last)])]
    if len(data) == 1:
        result.append(fact(f"Only one {name} sample. A trend cannot be determined.", signal))
    gaps = [max(0, first.time - max(0, cutoff - WINDOW)), cutoff - last.time,
            data.time.diff().max() if len(data) > 1 else 0]
    if max(gaps) > GAP:
        result.append(fact(f"{name} has a recording gap of {max(gaps):.1f} seconds.", signal))
    return result


def investigate(frame, event, question, signals):
    cutoff = event.start
    window = frame[frame.time.between(max(0, cutoff - WINDOW), cutoff)].sort_values("time")
    trigger = window[(window.signal == event.signal) & (window.time == cutoff)].iloc[0]
    rule = RULES[event.signal]
    facts = [
        fact(f"{label(event.signal)} was {trigger.value:g} {rule.unit} at {clock(cutoff)} "
             f"({event.side}).", event.signal, [point(trigger)]),
        fact(lookup_rule.invoke({"signal": event.signal}), "thresholds.csv"),
    ]
    for signal in sorted(signals, key=lambda name: name != event.signal):
        facts.extend(trends(window, signal, cutoff))
    passages = retrieve_reference.invoke({"question": question, "signal": event.signal})
    facts.extend(fact(passage, "signals.md") for passage in passages)
    return facts


def handoff_evidence(frame, events, cutoff):
    """Summarize only the part of a shift that has already played."""
    past = frame[frame.time <= cutoff]
    facts = [fact(f"{len(events)} alert episodes through {clock(cutoff)}.", "Episode log")]
    for signal, data in past.groupby("signal", sort=False):
        last = data.iloc[-1]
        text = f"Latest {label(signal)} was {last.value:g} {RULES[signal].unit} at {clock(last.time)}."
        if cutoff - last.time > GAP:
            text += " The last sample is stale."
        facts.append(fact(text, signal, [point(last)]))
    for event in events[:8]:
        extreme = past[(past.signal == event.signal) & past.time.between(event.start, event.last)
                       & (past.value == event.extreme)].iloc[0]
        facts.append(fact(f"{label(event.signal)} {event.side} from {clock(event.start)} to "
                          f"{clock(event.last)}, extreme {event.extreme:g} {RULES[event.signal].unit} "
                          f"at {clock(extreme.time)}.", event.signal, [point(extreme)]))
    return facts
