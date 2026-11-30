"""Long-term record of the box air readings: one row per box per minute, one CSV per day.

The station keeps these on disk next to the telemetry CSV (env-archive/ by default)
and, when the cloud copy is on, uploads them to S3 under data/archive/env/, with an
index page. Nothing is ever deleted: the files are small (about 200 KB per day for
both boxes) and meant to be kept, for questions like "how humid did the supply box
get last winter?" asked months from now.

    env-2026-11-30.csv     the UTC day 2026-11-30
      time_utc        2026-11-30T12:34Z   start of the minute
      time_local      2026-11-30 07:34    the station's local time
      box             tower | psu         tower-top box or supply box at the tower base
      n               readings averaged (about 6: one every 10 s)
      air_c           air temperature, C
      rh_pct          relative humidity, % (empty on a BMP280)
      dew_c           dew point, C (empty on a BMP280)
      pressure_hpa    pressure at the box, hPa
      sea_level_hpa   reduced to sea level (empty unless the box's altitude is set)
"""

from __future__ import annotations

import csv
import html
import json
import logging
import time
from pathlib import Path

from .sensors import sea_level_hpa

log = logging.getLogger("remkey.envarchive")

HEADER = ["time_utc", "time_local", "box", "n", "air_c", "rh_pct", "dew_c", "pressure_hpa",
          "sea_level_hpa"]
BOX_LABELS = {"tower": "tower-top box", "psu": "supply box at the tower base"}
UPLOADED = "uploaded.json"


class EnvArchive:
    def __init__(self, folder: str | Path, altitudes: dict[str, float] | None = None):
        self.dir = Path(folder)
        self.altitudes = altitudes or {}
        self._acc: dict[str, list] = {}        # box -> [minute, n, sum air, rh, n rh, hpa, dew, n dew]
        self._uploaded: dict[str, float] | None = None

    # ------------------------------------------------------------ recording
    def add(self, now: float, box: str, air: float, rh: float | None, hpa: float | None,
            dew: float | None) -> None:
        minute = int(now // 60)
        self.flush(now)
        a = self._acc.get(box)
        if a is None or a[0] != minute:
            a = self._acc[box] = [minute, 0, 0.0, 0.0, 0, 0.0, 0.0, 0]
        a[1] += 1
        a[2] += air
        if rh is not None:
            a[3] += rh
            a[4] += 1
        a[5] += hpa or 0.0
        if dew is not None:
            a[6] += dew
            a[7] += 1

    def flush(self, now: float) -> None:
        """Write every minute that has ended."""
        minute = int(now // 60)
        done = [b for b, a in self._acc.items() if a[0] < minute]
        for box in sorted(done):
            self._write(box, self._acc.pop(box))

    def _write(self, box: str, a: list) -> None:
        minute, n, air, rh, n_rh, hpa, dew, n_dew = a
        t = minute * 60
        p = hpa / n if n else None
        temp = air / n
        alt = float(self.altitudes.get(box) or 0.0)
        row = [time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(t)),
               time.strftime("%Y-%m-%d %H:%M", time.localtime(t)), box, n, f"{temp:.2f}",
               f"{rh / n_rh:.1f}" if n_rh else "", f"{dew / n_dew:.2f}" if n_dew else "",
               f"{p:.2f}" if p else "",
               f"{sea_level_hpa(p, temp, alt):.2f}" if p and alt > 0 else ""]
        path = self.dir / f"env-{time.strftime('%Y-%m-%d', time.gmtime(t))}.csv"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            new = not path.exists()
            with path.open("a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(HEADER)
                w.writerow(row)
        except OSError as exc:
            log.warning("environment archive: %s", exc)

    # ------------------------------------------------------------ uploading
    def days(self) -> list[Path]:
        return sorted(self.dir.glob("env-????-??-??.csv")) if self.dir.exists() else []

    def _load_uploaded(self) -> dict[str, float]:
        if self._uploaded is None:
            try:
                self._uploaded = json.loads((self.dir / UPLOADED).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._uploaded = {}
        return self._uploaded

    def pending(self, limit: int = 8) -> list[Path]:
        """Day files that have grown since they were last uploaded, oldest first (a
        backlog drains a few files per round). The files only ever get rows appended,
        so the size says whether one changed; a file's modification time can stay the
        same across two quick writes on some file systems."""
        up = self._load_uploaded()
        out = [p for p in self.days() if up.get(p.name) != p.stat().st_size]
        return out[:limit]

    def mark_uploaded(self, path: Path, size: int) -> None:
        """size: the file's size when it was read for the upload."""
        up = self._load_uploaded()
        up[path.name] = size
        try:
            (self.dir / UPLOADED).write_text(json.dumps(up, indent=0, sort_keys=True), encoding="utf-8")
        except OSError as exc:
            log.warning("environment archive: %s", exc)

    def index_html(self) -> str:
        """A plain page listing the day files, with the column meanings: easy for a person,
        or Claude's web fetch, to start from."""
        items = []
        for p in reversed(self.days()):
            try:
                rows = max(0, sum(1 for _ in p.open(encoding="utf-8")) - 1)
            except OSError:
                rows = 0
            items.append(f'<li><a href="{html.escape(p.name)}">{html.escape(p.name)}</a> '
                         f"({rows} rows)</li>")
        cols = "".join(f"<li><code>{c}</code></li>" for c in HEADER)
        boxes = "".join(f"<li><code>{k}</code>: {v}</li>" for k, v in BOX_LABELS.items())
        doc = (__doc__ or "").split("\n\n", 2)[-1]
        return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<title>Box air archive</title></head><body>"
                "<h1>Box air archive: tower-top box and supply box</h1>"
                "<p>One row per box per minute (averages of the BME280 readings, one every 10 s), "
                "one CSV file per UTC day. Uploaded by the station every 5 minutes; files are never "
                "deleted.</p>"
                f"<h2>Boxes</h2><ul>{boxes}</ul><h2>Columns</h2><ul>{cols}</ul>"
                f"<pre>{html.escape(doc)}</pre>"
                f"<h2>Days (newest first)</h2><ul>{''.join(items) or '<li>none yet</li>'}</ul>"
                "</body></html>")
