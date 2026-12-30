"""Time and threshold semantics shared by the dashboard, worker and evaluation."""
import csv
import math
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from labels import TNAME_MAPPING

ROOT = Path(__file__).resolve().parent
GAP = 30
WINDOW = 300


@dataclass(frozen=True)
class Rule:
    low: float
    high: float
    unit: str

    def classify(self, value: float) -> str:
        if value < self.low:
            return "low"
        if value > self.high:
            return "high"
        return "within"


def load_rules():
    rules = {}
    with (ROOT / "thresholds.csv").open(encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            if "N/A" in (row["min_value"], row["max_value"]):
                continue
            rule = Rule(float(row["min_value"]), float(row["max_value"]), row["unit"])
            name = row["tname"]
            if name in rules and rules[name] != rule:
                # Ambiguous units cannot be resolved from the display label alone.
                rules[name] = None
            else:
                rules[name] = rule
    return {signal: rules[name] for signal, name in TNAME_MAPPING.items() if rules.get(name)}


RULES = load_rules()
SHORT = {
    "Solar8000/HR": "Heart rate",
    "Solar8000/PLETH_SPO2": "SpO₂",
    "Solar8000/ART_MBP": "Mean arterial pressure",
    "Solar8000/ETCO2": "End-tidal CO₂",
}


def label(signal):
    return SHORT.get(signal, TNAME_MAPPING.get(signal, signal))


def clock(seconds):
    sign = "−" if seconds < 0 else ""
    hours, remainder = divmod(abs(round(seconds * 1000)), 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, ms = divmod(remainder, 1000)
    return f"{sign}{hours:02}:{minutes:02}:{secs:02}" + (f".{ms:03}" if ms else "")


def classify(signal, value):
    if not math.isfinite(value):
        raise ValueError("Non-finite measurement")
    rule = RULES.get(signal)
    return rule.classify(value) if rule else "unscored"


def score(frame):
    scored = frame.copy()
    scored["state"] = [classify(s, v) for s, v in zip(frame.signal, frame.value)]
    return scored


@dataclass(frozen=True)
class Episode:
    signal: str
    side: str
    start: float
    last: float
    extreme: float
    count: int


def episodes(frame):
    """Coalesce adjacent readings on the same side. A normal sample or gap splits a run."""
    result = []
    for signal, data in frame.groupby("signal", sort=False):
        data = data.sort_values("time")
        boundary = data.state.ne(data.state.shift()) | data.time.diff().gt(GAP)
        outside = data.state.isin(["low", "high"])
        for _, group in data[outside].groupby(boundary.cumsum()[outside]):
            side = group.state.iloc[0]
            extreme = group.value.max() if side == "high" else group.value.min()
            result.append(Episode(signal, side, float(group.time.iloc[0]),
                                  float(group.time.iloc[-1]), float(extreme), len(group)))
    return sorted(result, key=lambda item: item.start, reverse=True)
