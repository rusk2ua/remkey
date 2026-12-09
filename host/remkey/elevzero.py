"""Dish elevation re-zero on the 0 degree stop, kept across restarts.

An ADXL345 drifts a few degrees between summer and winter (about 0.8 mg/C on X and
Y, typical), and it has no temperature sensor to correct for that. The dish frame
has a fixed stop at a known elevation, so the station corrects it there instead:
with the dish resting on the stop, the dashboard's Re-zero button takes the average
of the last 30 s of still readings and stores the offset that makes them read the
stop's elevation. The offset is added to every reading after that.

The offset belongs to one sensor and one calibration: it applies only while the
sensor type (ADXL345 or ADXL355) and the station.toml elevation settings are the
ones it was taken with. Every re-zero also goes into a history (with the box air
temperature), the data for a temperature fit later on.

The file is small JSON, written atomically (temporary file, then rename).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("remkey.elevzero")

HISTORY_MAX = 500


def cal_key(axis: str, points, tc: float, t_ref: float) -> str:
    """The station.toml elevation settings an offset was taken with."""
    pts = ",".join(f"{float(r):g}:{float(t):g}" for r, t in points)
    return f"{axis}|{pts}|{float(tc):g}|{float(t_ref):g}"


class ElevZero:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self.shift_deg = 0.0
        self.sensor: str | None = None
        self.cal: str | None = None
        self.time: float | None = None
        self.history: list[dict] = []
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.shift_deg = float(d["shift_deg"])
            self.sensor = str(d["sensor"])
            self.cal = str(d["cal"])
            self.time = float(d["time"])
            self.history = list(d.get("history") or [])[-HISTORY_MAX:]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("elevation zero file %s unreadable (%s): starting without one", self.path, exc)
            self.shift_deg, self.sensor, self.cal, self.time = 0.0, None, None, None

    def applies(self, sensor: str, cal: str) -> bool:
        return self.time is not None and self.sensor == sensor and self.cal == cal

    def shift_for(self, sensor: str, cal: str) -> float:
        return self.shift_deg if self.applies(sensor, cal) else 0.0

    def set(self, shift_deg: float, sensor: str, cal: str, entry: dict) -> None:
        self.shift_deg = float(shift_deg)
        self.sensor = sensor
        self.cal = cal
        self.time = time.time()
        self.history = (self.history + [entry])[-HISTORY_MAX:]
        if self.path is None:
            return
        data = {"shift_deg": self.shift_deg, "sensor": sensor, "cal": cal, "time": self.time,
                "history": self.history}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("couldn't save the elevation zero to %s: %s", self.path, exc)
