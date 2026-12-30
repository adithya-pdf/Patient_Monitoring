"""Evaluate alert explanations against the original, unscored VitalDB rows."""
import argparse
import json
import os
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from assistant_flow import build_graph, grounded
from cases import load_case
from evidence import investigate
from monitor import WINDOW, clock, episodes, score

QUESTION = "What changed in the five minutes before this alert? Include the trigger and its rule."


def evaluate(readings, limit, gemini):
    frame = score(readings)
    signals = list(frame.signal.unique())
    events = list(reversed(episodes(frame)))
    if len(events) < limit:
        raise ValueError(f"Only {len(events)} episodes found. Lower --count.")
    graph = build_graph()
    findings = []
    for event in events[:limit]:
        cutoff = event.start
        facts = investigate(frame, event, QUESTION, signals)
        answer = graph.invoke({"facts": facts, "question": QUESTION, "cutoff": cutoff, "handoff": False})
        points = [p for f in facts for p in f["points"]]
        raw = readings[readings.time.between(max(0, cutoff - WINDOW), cutoff)]
        expected = set(raw[["signal", "time", "value"]].itertuples(index=False, name=None))
        refs = {i for c in answer["claims"] for i in c["citations"]}
        findings.append({
            "at": clock(cutoff), "signal": event.signal, "mode": answer["mode"],
            "points_match": bool(points) and all(
                (p["signal"], p["time"], p["value"]) in expected for p in points),
            "cutoff_invariant": facts == investigate(frame[frame.time <= cutoff], event, QUESTION, signals),
            "numbers_cited": grounded(answer["claims"], facts, cutoff),
            "trigger_and_rule_cited": {1, 2}.issubset(refs),
            "requested_mode": "local rules" not in answer["mode"].lower() if gemini
                              else answer["mode"] == "Local rules",
        })
    checks = [key for key in findings[0] if isinstance(findings[0][key], bool)]
    return {"readings": len(frame), "episodes": len(events), "evaluated": limit,
            "passed": {key: sum(row[key] for row in findings) for key in checks},
            "details": findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=int, default=1)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--csv", type=Path, help="Optional cached time,signal,value CSV")
    parser.add_argument("--gemini", action="store_true", help="Send each evidence snapshot to Gemini")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    if args.gemini:
        load_dotenv()
        if not os.getenv("GEMINI_API_KEY"):
            parser.error("Set GEMINI_API_KEY to evaluate Gemini")
    else:
        os.environ.pop("GEMINI_API_KEY", None)
    readings = pd.read_csv(args.csv).sort_values("time") if args.csv else load_case(args.case).readings
    result = evaluate(readings, args.count, args.gemini)
    print(json.dumps(result, indent=2))
    if any(n != args.count for n in result["passed"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
