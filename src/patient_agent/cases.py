"""Read the original case index and fetch numeric VitalDB tracks on demand."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO

import numpy as np
import pandas as pd
import requests

from labels import LAB_RESULTS_MAP
from monitor import ROOT, SHORT, RULES


@dataclass
class Case:
    title: str
    readings: pd.DataFrame
    labs: pd.DataFrame
    missing: tuple[str, ...] = ()


def demo():
    """Seeded fixture with two overlapping excursions and a recording gap."""
    rng = np.random.default_rng(42)
    t = np.arange(0, 1201, 5)
    pulse = np.exp(-((t - 520) / 54) ** 2)
    signals = [
        77 + 4 * np.sin(t / 29) + 39 * pulse + 30 * np.exp(-((t - 915) / 35) ** 2),
        98 - 7 * np.exp(-((t - 560) / 49) ** 2) + 0.5 * np.cos(t / 26),
        83 + 5 * np.cos(t / 32) - 21 * pulse,
        40 + 2 * np.sin(t / 18) + 8 * np.exp(-((t - 740) / 48) ** 2),
    ]
    rows = []
    for index, (name, values) in enumerate(zip(SHORT, signals)):
        noise = rng.normal(0, [1.8, 0.25, 1.3, 0.65][index], len(t))
        for when, value in zip(t, values + noise):
            if index == 2 and 320 < when < 390:
                continue
            rows.append((float(when), name, round(float(value), 1)))
    frame = pd.DataFrame(rows, columns=["time", "signal", "value"])
    labs = pd.DataFrame([(90, "Hemoglobin", 13.4), (810, "Hemoglobin", 13.1)],
                        columns=["dt", "name", "result"])
    return Case("Demo 01", frame.sort_values("time").reset_index(drop=True), labs)


@lru_cache(maxsize=1)
def catalog():
    tracks = pd.read_excel(ROOT / "track_list.xlsx", engine="calamine")
    # Waveform tracks use a different representation for timestamps.
    numeric = tracks.tname.isin(RULES) & ~tracks.tname.str.startswith("SNUADC/")
    numeric &= ~tracks.tname.isin(["Primus/AWP", "Primus/CO2", "CardioQ/ABP"])
    return tracks[numeric].drop_duplicates(["caseid", "tname"])


@lru_cache(maxsize=1)
def case_index():
    return pd.read_excel(ROOT / "cases.xlsx", engine="calamine",
                         usecols=["caseid", "department", "age", "sex"]).set_index("caseid")


@lru_cache(maxsize=1)
def lab_catalog():
    labs = pd.read_excel(ROOT / "vitaldb_labs.xlsx", engine="calamine")
    labs["name"] = labs.name.replace(LAB_RESULTS_MAP)
    return labs.dropna(subset=["dt", "result"]).sort_values("dt")


def fetch_track(track):
    response = requests.get(f"https://api.vitaldb.net/{track.tid}", timeout=(5, 25))
    response.raise_for_status()
    data = pd.read_csv(BytesIO(response.content))
    if data.shape[1] != 2 or data.columns[1] != track.tname:
        raise ValueError("Unexpected VitalDB track format")
    data.columns = ["time", "value"]
    data = data.apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    data = data[data.time >= 0].drop_duplicates("time", keep="last")
    if data.empty:
        raise ValueError("Empty track")
    data["signal"] = track.tname
    return data[["time", "signal", "value"]]


def load_case(case_id, signals=tuple(SHORT)):
    tracks = catalog()
    selected = tracks[(tracks.caseid == case_id) & tracks.tname.isin(signals)]
    frames, missing = [], set(signals).difference(selected.tname)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {row.tname: pool.submit(fetch_track, row) for row in selected.itertuples()}
        for signal, job in jobs.items():
            try:
                frames.append(job.result())
            except (requests.RequestException, ValueError):
                missing.add(signal)
    if not frames:
        raise ValueError("No numeric readings available. Check the connection or choose other tracks.")
    data = pd.concat(frames).sort_values("time").reset_index(drop=True)
    labs = lab_catalog()
    return Case(f"VitalDB {case_id}", data, labs.loc[labs.caseid == case_id, ["dt", "name", "result"]],
                tuple(sorted(missing)))
