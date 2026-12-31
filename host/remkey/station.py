"""remkey station service: runs on the shack PC next to N1MM+.

    python -m remkey.station --config station.toml

Accepts one authenticated client at a time and drives the station Nano:
text -> "T:", PTT -> "P:", speed -> "W:". If the client goes quiet or
disconnects, PTT is dropped and queued text is flushed. Independently, the
Nano's own watchdog drops PTT if this service stops talking to it.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import math
import sys
import time
from collections import deque
from pathlib import Path

from . import protocol as P
from .config import StationConfig, load_station
from .dashboard import Dashboard, Extremes, History
from .elevzero import ElevZero, cal_key
from .envarchive import EnvArchive
from .sensors import Bme280Cal, Elevation, adxl_temp_c, dew_point_c, sea_level_hpa
from .serial_link import BACK, LOST, FakeLink, KeyerLink, NoKeyer, SerialLink
from .telemetry import (
    BOX_NAMES,
    BOX_PSU,
    BOX_TOWER,
    SRC_BASE,
    CableFit,
    Calibration,
    CsvLog,
    EnvCalPacket,
    EnvPacket,
    LinkStats,
    Packet,
    PowerPacket,
    ReplyAssembler,
    ReplyPart,
    SignalStats,
    TiltPacket,
    gauge_match,
    parse_any,
    parse_signal,
    rf_suspect,
)

log = logging.getLogger("remkey.station")

RF_NEG_RUN = 15      # supply readings in a row with negative current (~30 s idle) before an alert


class Session:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.peer = writer.get_extra_info("peername")

    async def send(self, msg: dict) -> None:
        try:
            self.writer.write(P.encode(msg))
            await self.writer.drain()
        except (ConnectionError, RuntimeError):
            pass

    def send_nowait(self, msg: dict) -> None:
        try:
            self.writer.write(P.encode(msg))
        except (ConnectionError, RuntimeError):
            pass


class TelemetryHub:
    """Turns remtlm packets from the base Nano into calibrated readings and alerts.

    Two senders share the LoRa channel: the tower-top box ($RT, $RK and, if it has
    its own INA226, $RP; with its sensors, $RA dish elevation and $RB/$RC box
    air) and the supply box at the tower base ($RS; with its BME280, $RE/$RF box
    air). Each has its own link statistics and stale alert.
    """

    def __init__(self, cfg: StationConfig, notify):
        self.cfg = cfg
        self.notify = notify                 # callable(dict): send to the client if connected
        self.pa_cal = Calibration(cfg.pa_cal)
        self.xv_cal = Calibration(cfg.xv_cal)
        self.stats = LinkStats()
        self.csv = CsvLog(cfg.tlm_csv) if cfg.tlm_csv else None
        self.latest: dict | None = None
        self.replies = ReplyAssembler()
        self.xv_replies: dict[str, dict] = {}     # "s"/"v" -> {"text", "time"}
        self.lock_ok = True
        self.hot = [False, False]
        self.stale = True
        names = list(cfg.temp_names) + ["probe 1", "probe 2"]
        self.temp_names = [str(names[0]), str(names[1])]
        self.pwr: PowerPacket | None = None          # latest top-box $RP, scaled
        self.pwr_time = 0.0
        self.box: PowerPacket | None = None          # latest supply-box $RS, scaled (as received)
        self.box_shown: PowerPacket | None = None    # what the dashboard and client show (RF-filtered)
        self.box_good: PowerPacket | None = None     # latest $RS that passed the RF check
        self.box_time = 0.0
        self.rf_count = 0                            # $RS readings dropped as RF pickup
        self.rf_last = 0.0                           # time of the latest one
        self.rf_run = 0                              # in a row, for the steady-negative alert
        self._rf_logged = 0.0
        self._imax_over = 0                          # readings in a row over i_max_alert
        self.box_stats = LinkStats()
        self.box_stale = True
        self.box_hot = False
        self.fit = CableFit()                        # needs top-box voltage
        # the shack receiver (base Nano) itself: its startup report and port state
        self.base_version: str | None = None         # "remtlm 0.4.0 base"
        self.base_config: str | None = None          # "ok ch=77 freq_khz=927125 ..." or "ERR ..."
        self.base_config_ok: bool | None = None
        self.base_time = 0.0
        self.base_up = True
        self.signal = SignalStats()                  # RSSI per box and noise floor, from the base
        self.key_since: float | None = None          # MKU key line keyed continuously since
        self.silent_since: float | None = None       # MKU transmitting with the PA silent since
        self.pwr_flags: dict[str, bool] = {}
        # dish elevation (ADXL355, tower 0.7.0+) and box air (a BME280 in each box:
        # tower 0.7.0+, supply box 0.8.0+), keyed by box: "tower", "psu"
        self.elev = Elevation(cfg.elev_axis, cfg.elev_cal, cfg.elev_tc_deg_per_c, cfg.elev_t_ref_c)
        self.dish: dict | None = None                # latest elevation reading
        self.dish_moving = False
        self.env_cal: dict[str, Bme280Cal] = {}
        self.env: dict[str, dict] = {}               # latest box air reading per box
        self.archive: EnvArchive | None = None       # one row per box per minute, kept for good
        folder = cfg.env_archive_dir
        if not folder and cfg.tlm_csv:
            folder = str(Path(cfg.tlm_csv).parent / "env-archive")
        if folder:
            alts = {BOX_TOWER: cfg.env_altitude_m, BOX_PSU: cfg.env_psu_altitude_m}
            self.archive = EnvArchive(folder, alts)
        self._dish_hist_t = 0.0
        # re-zero on the dish's fixed stop (dashboard button), kept across restarts
        zpath = cfg.elev_zero_file
        if not zpath and cfg.tlm_csv:
            zpath = str(Path(cfg.tlm_csv).parent / "elev-zero.json")
        self.zero = ElevZero(zpath or None)
        self.zero_key = cal_key(cfg.elev_axis, cfg.elev_cal, cfg.elev_tc_deg_per_c, cfg.elev_t_ref_c)
        self._still: deque[tuple] = deque()          # (time, unzeroed deg, raw deg) while still
        self._smooth: deque[tuple] = deque()         # (time, deg) while still: the shown average
        self.dish_sensor: str | None = None
        # for the web dashboard
        self.alerts: deque[dict] = deque(maxlen=200)
        self.on_alert = None                          # callable(dict), set by the dashboard
        self.on_elev = None                           # callable(dict): every elevation reading, at once
        self.extremes = Extremes()
        self.history = History(cfg.dash_history_h)
        self.history.pa_unit = "W" if self.pa_cal else "mV"
        self.history.supply_suspect = lambda vmin, vmax, imin: rf_suspect(
            vmin, vmax, imin, cfg.rf_i_floor, cfg.rf_v_spread)
        if cfg.dash_port and cfg.tlm_csv:
            try:
                n = self.history.seed_from_csv(cfg.tlm_csv)
                if n:
                    log.info("dashboard: loaded %d rows of history from %s", n, cfg.tlm_csv)
            except (OSError, ValueError) as exc:
                log.warning("dashboard: could not read history from %s: %s", cfg.tlm_csv, exc)

    def on_line(self, line: str) -> None:
        if line == LOST:
            self.base_up = False
            self._alert("warn", f"shack receiver on {self.cfg.tlm_port} disconnected")
            return
        if line == BACK:
            self.base_up = True
            self._alert("info", f"shack receiver on {self.cfg.tlm_port} reconnected")
            return
        p = parse_any(line)
        if isinstance(p, ReplyPart):
            self._on_reply(p)
            return
        if isinstance(p, PowerPacket):
            self._on_power(p)
            return
        if isinstance(p, TiltPacket):
            self._on_tilt(p)
            return
        if isinstance(p, EnvPacket):
            self._on_env(p)
            return
        if isinstance(p, EnvCalPacket):
            self._on_env_cal(p)
            return
        if not isinstance(p, Packet):
            sig = parse_signal(line)
            if sig is not None:
                self.signal.add(*sig)
                return
            if line.startswith(("V:", "C:")):
                log.info("telemetry base: %s", line)
                self.base_time = time.time()
                if line.startswith("V:"):
                    self.base_version = line[2:].strip()
                else:
                    was_bad = self.base_config is not None and not self.base_config_ok
                    self.base_config = line[2:].strip()
                    self.base_config_ok = self.base_config.startswith(("ok", "written"))
                    if not self.base_config_ok:
                        self._alert("warn", f"shack receiver: E220 {self.base_config}"
                                            " (it keeps receiving; retrying every 30 s)")
                    elif was_bad:
                        self._alert("info", "shack receiver: E220 configuration read on a retry")
            elif line.startswith("E:"):
                log.warning("telemetry base: %s", line)
            return
        self.stats.update(p)
        pa_pk_w = self.pa_cal.watts(p.pa_pk_mv)
        pa_avg_w = self.pa_cal.watts(p.pa_avg_mv)
        top = self.pwr if (self.pwr is not None and self.pwr.seq == p.seq) else None
        box = self.box if (self.box is not None and not self.box_stale) else None
        self._csv(p, pa_pk_w, pa_avg_w, box or top, top if box else None, self._dish_csv())
        self.latest = {
            "t": "tlm",
            "seq": p.seq,
            "pa_pk_mv": p.pa_pk_mv,
            "pa_avg_mv": p.pa_avg_mv,
            "pa_pk_w": pa_pk_w,
            "pa_avg_w": pa_avg_w,
            "xv_pk_mv": p.xv_pk_mv,
            "xv_pk_w": self.xv_cal.watts(p.xv_pk_mv),
            "lock": p.lock,
            "temp_c": p.temp_c,
            "temp2_c": p.temp2_c,
            "temp_names": self.temp_names,
            "uptime_s": p.uptime_s,
            "loss_pct": round(self.stats.loss_pct_5min(), 1),
            "ptt": p.ptt,
            "ptt_v": p.ptt_v,
        }
        now = time.time()
        pa_pk = pa_pk_w if pa_pk_w is not None else p.pa_pk_mv
        pa_avg = pa_avg_w if pa_avg_w is not None else p.pa_avg_mv
        self.history.add_tower(now, pa_pk, pa_avg, p.xv_pk_mv, p.lock, p.temp_c, p.temp2_c)
        self.extremes.add("pa_pk", pa_pk)
        self.extremes.add("t1", p.temp_c)
        self.extremes.add("t2", p.temp2_c)
        if self.stale:
            self.stale = False
            self._alert("ok", "tower telemetry link up")
        if p.lock is not None and p.lock != self.lock_ok:
            self.lock_ok = p.lock
            self._alert("ok" if p.lock else "warn",
                        "10 MHz reference locked" if p.lock else "10 MHz reference UNLOCKED")
        self._key_line_alerts(p, now)
        for i, (t, warn) in enumerate(((p.temp_c, self.cfg.temp_warn_c),
                                       (p.temp2_c, self.cfg.temp2_warn_c))):
            if t is None:
                continue
            name = self.temp_names[i]
            if not self.hot[i] and t >= warn:
                self.hot[i] = True
                self._alert("warn", f"{name} HOT: {t:.1f} C")
            elif self.hot[i] and t < warn - 3:
                self.hot[i] = False
                self._alert("ok", f"{name} back to {t:.1f} C")
        self.notify(self.latest)

    # ------------------------------------------------------------ key line to the sequencer
    def _context(self) -> str:
        """Supply current and PA heatsink, for alert messages."""
        bits = []
        box = self.box_shown
        if box is None or self.box_stale or not box.ok:
            box = None
        if box is not None:
            bits.append(f"supply {box.i_avg:.2f} A")
        elif self.pwr is not None and self.pwr.ok:
            bits.append(f"top supply {self.pwr.i_avg:.2f} A")
        if self.latest and self.latest.get("temp_c") is not None:
            bits.append(f"{self.temp_names[0]} {self.latest['temp_c']:.1f} C")
        return f" ({', '.join(bits)})" if bits else ""

    def _key_line_alerts(self, p: Packet, now: float) -> None:
        cfg = self.cfg
        # Key line held keyed: the sequencer and PA stay keyed (a stuck MKU PTT out,
        # or a short on the line). The heatsink and the supply current climb too.
        if p.ptt:
            self.key_since = self.key_since or now
        else:
            self.key_since = None
        held = now - self.key_since if self.key_since is not None else 0.0
        if cfg.ptt_stuck_s:
            self._flag("ptt_stuck", held >= cfg.ptt_stuck_s,
                       f"MKU key line to the sequencer held KEYED for {held:.0f} s: "
                       f"PA keyed continuously?{self._context()}",
                       "MKU key line to the sequencer released")
        # Transverter transmitting but no PA output: was the sequencer being keyed?
        tx = p.xv_pk_mv >= cfg.mon_tx_mv
        silent = tx and p.pa_pk_mv < cfg.pa_tx_mv
        if silent:
            self.silent_since = self.silent_since or now
        else:
            self.silent_since = None
        if cfg.pa_silent_s:
            on = self.silent_since is not None and now - self.silent_since >= cfg.pa_silent_s
            if p.ptt is None:
                why = "key line not monitored"
            elif p.ptt:
                why = "key line to the sequencer IS asserted: check the sequencer and PA"
            else:
                why = ("key line NOT asserted: the MKU isn't keying the sequencer "
                       "(MKU PTT out or pin 8 wiring)")
            self._flag("pa_silent", on,
                       f"MKU transmitting (MON {p.xv_pk_mv} mV) but NO PA output; {why}{self._context()}",
                       "PA output back" if tx else "MKU no longer transmitting")

    # ------------------------------------------------------------ supply monitor
    def _csv(self, p, pa_pk_w, pa_avg_w, pwr, top, dish=None) -> None:
        if not self.csv:
            return
        try:
            self.csv.write(p, pa_pk_w, pa_avg_w, pwr, top, dish)
        except OSError as exc:
            log.warning("telemetry CSV: %s", exc)

    # ------------------------------------------------------------ dish elevation, box environment
    def _on_tilt(self, p: TiltPacket) -> None:
        now = time.time()
        name = self.dish_sensor or "ADXL355/ADXL345"
        self._flag("dead:tilt", not p.ok, f"dish elevation sensor ({name}) not answering",
                   "dish elevation sensor answering again")
        if not p.ok:
            self.dish = {"ok": False, "time": now, "sensor": self.dish_sensor}
            self._still.clear()
            return
        if p.chip != self.dish_sensor:
            if p.chip == "ADXL345" and not self.zero.applies(p.chip, self.zero_key):
                self._alert("info", f"dish elevation: {p.chip} found, not zeroed yet. Rest the dish "
                                    f"on its {self.cfg.elev_stop_deg:g}\u00b0 stop and press Zero "
                                    "on the dashboard")
            elif self.dish_sensor is not None:
                self._alert("info", f"dish elevation sensor is now an {p.chip} "
                                    f"(was {self.dish_sensor})")
            self.dish_sensor = p.chip
        raw = self.elev.raw(p.x, p.y, p.z)
        temp = adxl_temp_c(p.t_raw) if p.chip == "ADXL355" else None    # the ADXL345 has none
        deg0 = self.elev.degrees(raw, temp)
        deg = deg0 + self.zero.shift_for(p.chip, self.zero_key)
        deg_now = deg
        if p.moving:
            self._still.clear()
            self._smooth.clear()
        else:
            self._still.append((now, deg0, raw))
            while self._still and now - self._still[0][0] > 60.0:
                self._still.popleft()
            # while still, show the mean of the last elev_smooth_s seconds: steadier
            # than one reading (the Zero still works from the raw readings above). A step
            # bigger than noise (a move the tower didn't flag, or lost live packets)
            # starts the average over, so the dial never lags a real change.
            if self.cfg.elev_smooth_s > 0:
                mean = sum(v for _, v in self._smooth) / len(self._smooth) if self._smooth else deg
                if abs(deg - mean) > self.SMOOTH_STEP_DEG:
                    self._smooth.clear()
                self._smooth.append((now, deg))
                while self._smooth and now - self._smooth[0][0] > self.cfg.elev_smooth_s:
                    self._smooth.popleft()
                deg = sum(v for _, v in self._smooth) / len(self._smooth)
        self.dish = {"ok": True, "deg": deg, "deg_now": deg_now, "raw_deg": raw, "temp_c": temp,
                     "moving": p.moving,
                     "g": math.sqrt(p.x * p.x + p.y * p.y + p.z * p.z) / 256000.0, "time": now,
                     "sensor": p.chip, "deg_unzeroed": deg0}
        if p.moving != self.dish_moving:
            self.dish_moving = p.moving
            log.info("dish %s at %.1f deg", "moving" if p.moving else "still", deg)
        self.extremes.add("elev", deg)
        if not p.moving or now - self._dish_hist_t >= 1.0:   # live readings: 1 per second in the charts
            self._dish_hist_t = now
            self.history.add_dish(now, deg)
        if self.on_elev:
            self.on_elev(self.elev_message())

    SMOOTH_STEP_DEG = 0.2      # a still reading this far from the average starts it over
    REZERO_WINDOW_S = 30.0
    REZERO_MIN_READINGS = 3
    REZERO_MAX_SPREAD_DEG = 0.5
    REZERO_FIRST_MAX_DEG = 20.0

    def rezero(self, peer: str = "") -> dict:
        """The dish is resting on its stop: make the last 30 s of still readings read the
        stop's elevation from now on. Raises ValueError (a message for the operator) if the
        readings don't look like a dish sitting on the stop."""
        now = time.time()
        d = self.dish
        stop = self.cfg.elev_stop_deg
        if not d or not d.get("ok") or now - d["time"] > self.REZERO_WINDOW_S:
            raise ValueError("No recent elevation reading from the tower.")
        if d.get("moving"):
            raise ValueError("The dish is moving. Wait until it has been still on the stop for 30 s.")
        pts = [(e, r) for t, e, r in self._still if now - t <= self.REZERO_WINDOW_S]
        if len(pts) < self.REZERO_MIN_READINGS:
            raise ValueError(f"Not enough still readings yet ({len(pts)} in the last 30 s, need "
                             f"{self.REZERO_MIN_READINGS}). Wait a little and try again.")
        degs = [e for e, _ in pts]
        spread = max(degs) - min(degs)
        if spread > self.REZERO_MAX_SPREAD_DEG:
            raise ValueError(f"The readings are unsteady ({spread:.2f}\u00b0 spread over 30 s; wind?). "
                             "Try again when it's calmer.")
        mean0 = sum(degs) / len(degs)
        sensor = d["sensor"]
        valid = self.zero.applies(sensor, self.zero_key)
        old = self.zero.shift_deg if valid else 0.0
        now_reads = mean0 + old
        limit = self.cfg.elev_rezero_max_deg if valid else self.REZERO_FIRST_MAX_DEG
        if abs(now_reads - stop) > limit:
            raise ValueError(f"The dish reads {now_reads:.1f}\u00b0, more than {limit:g}\u00b0 from the "
                             f"stop ({stop:g}\u00b0). Is it really resting on the stop? (The limit is "
                             f"elev_rezero_max_deg in station.toml.)")
        shift = stop - mean0
        change = shift - old
        env = self.env.get(BOX_TOWER) or {}
        box_air = env.get("temp_c") if env.get("ok") and not env.get("waiting") else None
        entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "shift_deg": round(shift, 4),
                 "change_deg": round(change, 4) if valid else None,
                 "raw_deg": round(sum(r for _, r in pts) / len(pts), 4),
                 "readings": len(pts), "spread_deg": round(spread, 4), "sensor": sensor,
                 "sensor_temp_c": None if d.get("temp_c") is None else round(d["temp_c"], 2),
                 "box_air_c": None if box_air is None else round(box_air, 2), "from": peer}
        moved_by = shift - self.zero.shift_for(sensor, self.zero_key)
        self.zero.set(shift, sensor, self.zero_key, entry)
        self._smooth = deque((t, v + moved_by) for t, v in self._smooth)   # same readings, new zero
        d["deg_now"] = d["deg_unzeroed"] + shift
        d["deg"] = (sum(v for _, v in self._smooth) / len(self._smooth)) if self._smooth else d["deg_now"]
        self._alert("info", f"dish zeroed on the {stop:g}\u00b0 stop: offset {shift:+.1f}\u00b0 "
                            + (f"({change:+.1f}\u00b0 change)" if valid else "(first zero)")
                            + (f" from {peer}" if peer else ""))
        if self.on_elev:
            self.on_elev(self.elev_message())
        return {"shift_deg": shift, "change_deg": change, "readings": len(pts)}

    def zero_state(self) -> dict:
        z = self.zero
        s = self.dish_sensor
        return {"valid": bool(s) and z.applies(s, self.zero_key), "shift_deg": z.shift_deg,
                "time": z.time, "sensor": z.sensor, "stop_deg": self.cfg.elev_stop_deg,
                "last_change_deg": (z.history[-1].get("change_deg") if z.history else None)}

    def elev_message(self) -> dict | None:
        """The latest elevation, for the dashboard's live dial. One sensor on the frame that
        carries both dishes (10 and 24 GHz), driven by one actuator: one reading."""
        d = self.dish
        if d is None or not d.get("ok"):
            return None
        return {"deg": d["deg"], "raw_deg": d["raw_deg"], "moving": d["moving"], "ts": d["time"]}

    def _on_env_cal(self, p: EnvCalPacket) -> None:
        try:
            cal = Bme280Cal.from_bytes(p.chip, p.cal)
        except ValueError:
            return
        if self.env_cal.get(p.box) != cal:
            log.info("telemetry: %s air sensor calibration received (%s)", BOX_NAMES[p.box],
                     "BME280" if p.chip == 96 else "BMP280, no humidity")
        self.env_cal[p.box] = cal

    def _on_env(self, p: EnvPacket) -> None:
        cfg = self.cfg
        now = time.time()
        box = p.box
        name = BOX_NAMES[box]
        sfx = "" if box == BOX_TOWER else "_" + box        # flag keys: env_rh, env_rh_psu, ...
        self._flag("dead:env" + sfx, not p.ok, f"{name} air sensor (BME280) not answering",
                   f"{name} air sensor answering again")
        if not p.ok:
            self.env[box] = {"ok": False, "time": now}
            return
        cal = self.env_cal.get(box)
        if cal is None or cal.chip != p.chip:
            # each box resends its calibration every 5 minutes
            self.env[box] = {"ok": True, "waiting": True, "chip": p.chip, "time": now}
            return
        temp, hpa, rh = cal.compensate(p.p_raw, p.t_raw, p.h_raw)
        dew = dew_point_c(temp, rh) if rh is not None else None
        margin = temp - dew if dew is not None else None
        alt = cfg.env_altitude_m if box == BOX_TOWER else cfg.env_psu_altitude_m
        self.env[box] = {"ok": True, "waiting": False, "chip": p.chip, "temp_c": temp, "hpa": hpa,
                         "sea_hpa": sea_level_hpa(hpa, temp, alt) if hpa is not None and alt > 0 else None,
                         "rh": rh, "dew_c": dew, "margin_c": margin, "time": now}
        self.history.add_env(now, box, temp, rh, hpa, dew)
        key = "box" if box == BOX_TOWER else box                # extremes: box_air, psu_air, ...
        self.extremes.add(f"{key}_air", temp)
        self.extremes.add(f"{key}_rh", rh)
        self.extremes.add(f"{key}_hpa", hpa)
        if self.archive is not None:
            self.archive.add(now, box, temp, rh, hpa, dew)
        if rh is not None and cfg.env_rh_warn:
            on = self.pwr_flags.get("env_rh" + sfx, False)
            self._flag("env_rh" + sfx, rh >= (cfg.env_rh_warn - 5 if on else cfg.env_rh_warn),
                       f"{name} humidity HIGH: {rh:.0f}% RH at {temp:.1f} C",
                       f"{name} humidity back to {rh:.0f}% RH")
        if margin is not None and cfg.env_dew_margin_c:
            on = self.pwr_flags.get("env_dew" + sfx, False)
            self._flag("env_dew" + sfx, margin <= (cfg.env_dew_margin_c + 1 if on else cfg.env_dew_margin_c),
                       f"{name} near CONDENSATION: air {temp:.1f} C, dew point {dew:.1f} C",
                       f"{name} clear of its dew point again ({margin:.1f} C margin)")

    def pressure_trend(self, box: str, hours: float = 3.0) -> float | None:
        """Pressure change over the last `hours` (hPa), from the chart history: None until
        there's a reading from about that long ago (within 15 minutes)."""
        e = self.env.get(box)
        if not e or e.get("hpa") is None:
            return None
        then = self.history.env_at(box, e["time"] - hours * 3600.0, tolerance_s=900.0)
        return None if then is None else e["hpa"] - then

    def _dish_csv(self) -> dict:
        """Latest elevation and box air readings for the CSV row, if they're recent."""
        now = time.time()
        out: dict = {}
        d = self.dish
        if d and d.get("ok") and now - d["time"] <= 3 * self.cfg.tlm_stale_s:
            out.update(elev_deg=d.get("deg_now", d["deg"]), elev_raw_deg=d["raw_deg"],
                       tilt_temp_c=d["temp_c"])
        for box, key in ((BOX_TOWER, "box"), (BOX_PSU, "psu")):
            e = self.env.get(box)
            if e and e.get("ok") and not e.get("waiting") and now - e["time"] <= 30.0 + self.cfg.tlm_stale_s:
                out.update({f"{key}_air_c": e["temp_c"], f"{key}_rh": e["rh"], f"{key}_hpa": e["hpa"]})
        return out

    def _on_power(self, raw: PowerPacket) -> None:
        cfg = self.cfg
        p = raw.scaled(cfg.v_scale, cfg.i_scale)
        if p.src == SRC_BASE:
            self._on_box(p)
            return
        self.pwr = p
        self.pwr_time = time.time()
        self._flag("dead:top", not p.ok, "tower-top supply monitor (INA226) not answering",
                   "tower-top supply monitor answering again")
        if not p.ok:
            return
        self.history.add_top(self.pwr_time, p)
        self.extremes.add("top_v", p.v_min, p.v_max)
        self.fit.add(p.i_avg, p.v_avg)
        self._voltage_alerts(p, "tower-top supply", "top")
        if self.box is None or self.box_stale:       # the base box measures current when it's there
            self._current_alerts(p)
        self.notify(self.power_message())

    def _on_box(self, p: PowerPacket) -> None:
        cfg = self.cfg
        self.box_stats.update(p)
        self.box = p                                 # the CSV keeps what the INA226 said
        self.box_time = time.time()
        why = rf_suspect(p.v_min, p.v_max, p.i_min, cfg.rf_i_floor, cfg.rf_v_spread) if p.ok else None
        self._rf_check(p, why)
        suspect = why is not None
        if suspect:
            # show the last good V and I with this packet's own temperature and uptime;
            # with no good reading yet, show nothing rather than the bad one
            self.box_shown = None if self.box_good is None else dataclasses.replace(
                self.box_good, seq=p.seq, temp_c=p.temp_c, uptime_s=p.uptime_s)
            self.history.add_supply(self.box_time, dataclasses.replace(p, ok=False))   # a gap
        else:
            self.box_shown = p
            if p.ok:
                self.box_good = p
            self.history.add_supply(self.box_time, p)
        self.extremes.add("box_temp", p.temp_c)
        if p.ok and not suspect:
            self.extremes.add("v", p.v_min, p.v_max)
            self.extremes.add("i", p.i_min, p.i_max)
        if self.box_stale:
            self.box_stale = False
            self._alert("ok", "tower-base supply box link up")
        t = p.temp_c
        if t is not None and cfg.box_temp_warn_c:
            if not self.box_hot and t >= cfg.box_temp_warn_c:
                self.box_hot = True
                self._alert("warn", f"{cfg.box_temp_name} HOT: {t:.1f} C")
            elif self.box_hot and t < cfg.box_temp_warn_c - 3:
                self.box_hot = False
                self._alert("ok", f"{cfg.box_temp_name} back to {t:.1f} C")
        self._flag("dead:base", not p.ok, "tower-base supply monitor (INA226) not answering",
                   "tower-base supply monitor answering again")
        if self.stale:                               # no tower rows to ride on: log on our own
            self._csv(None, None, None, p, None, self._dish_csv())
        if not p.ok or suspect:
            if suspect:
                self.notify(self.power_message())
            return
        self._voltage_alerts(p, "supply at tower base", "base")
        self._current_alerts(p)
        self.notify(self.power_message())

    def _rf_check(self, p: PowerPacket, why: str | None) -> None:
        """Count and log supply readings dropped as RF pickup. A long run of negative
        current is either steady RF or a shunt wired backwards, so that gets an alert."""
        if why is None:
            self.rf_run = 0                          # a good reading or an INA226 outage ends a run
            if p.ok:
                self._flag("rf:neg", False, "", "tower-base supply current reading normally again")
            return
        now = self.box_time
        self.rf_count += 1
        self.rf_last = now
        if why.startswith("current"):
            self.rf_run += 1
        if now - self._rf_logged >= 60.0:
            self._rf_logged = now
            log.info("telemetry: supply reading dropped as RF pickup (%s; V %.2f-%.2f, "
                     "I %.2f/%.2f/%.2f A); %d dropped since start",
                     why, p.v_min, p.v_max, p.i_min, p.i_avg, p.i_max, self.rf_count)
        if self.rf_run >= RF_NEG_RUN:
            self._flag("rf:neg", True,
                       f"tower-base supply current negative for {self.rf_run} readings in a row "
                       f"({p.i_avg:.2f} A): steady RF pickup while transmitting, or the shunt sense "
                       "leads are reversed (IN+ goes to the supply side)", "")

    def _voltage_alerts(self, p: PowerPacket, where: str, key: str) -> None:
        cfg = self.cfg
        if cfg.v_min_alert:
            low = self.pwr_flags.get(f"low:{key}", False)
            self._flag(f"low:{key}", p.v_min < (cfg.v_min_alert + 0.2 if low else cfg.v_min_alert),
                       f"{where} LOW: {p.v_min:.2f} V (at up to {p.i_max:.2f} A)",
                       f"{where} back to {p.v_min:.2f} V")
        if cfg.v_max_alert:
            high = self.pwr_flags.get(f"high:{key}", False)
            self._flag(f"high:{key}", p.v_max > (cfg.v_max_alert - 0.2 if high else cfg.v_max_alert),
                       f"{where} HIGH: {p.v_max:.2f} V", f"{where} back to {p.v_max:.2f} V")

    def _current_alerts(self, p: PowerPacket) -> None:
        cfg = self.cfg
        if cfg.i_max_alert:
            on = self.pwr_flags.get("imax", False)
            over = p.i_max > (cfg.i_max_alert * 0.95 if on else cfg.i_max_alert)
            self._imax_over = self._imax_over + 1 if over else 0
            if not on:          # one wild peak isn't an overload: wait for a few in a row
                over = self._imax_over >= max(1, cfg.i_max_alert_packets)
            self._flag("imax", over,
                       f"tower current HIGH: {p.i_max:.2f} A peak (limit {cfg.i_max_alert:.2f} A)",
                       f"tower current back to {p.i_max:.2f} A peak")
        if cfg.i_min_alert:
            on = self.pwr_flags.get("imin", False)
            self._flag("imin", p.i_avg < (cfg.i_min_alert * 1.05 if on else cfg.i_min_alert),
                       f"tower current LOW: {p.i_avg:.2f} A (expected at least {cfg.i_min_alert:.2f} A)",
                       f"tower current back to {p.i_avg:.2f} A")

    def _flag(self, key: str, active: bool, warn_msg: str, ok_msg: str) -> None:
        was = self.pwr_flags.get(key, False)
        if active and not was:
            self.pwr_flags[key] = True
            self._alert("warn", warn_msg)
        elif not active and was:
            self.pwr_flags[key] = False
            self._alert("ok", ok_msg)

    def power_message(self, detail: bool = False) -> dict:
        """Supply summary for the client.

        Uses the base box when it is reporting, else the top-box INA226. With both,
        drop_v is measured (base minus top); with only the top box it is against
        base_supply_v from the config; with only the base box it is unknown (None).
        """
        now = time.time()
        box = self.box_shown if (self.box_shown is not None and not self.box_stale) else None
        top = self.pwr if (self.pwr is not None and now - self.pwr_time <= self.cfg.tlm_stale_s) else None
        p = box or top or self.box_shown or self.pwr
        if p is None:
            return {"t": "pwr", "ok": False, "none": True}
        at = p.src
        msg = {"t": "pwr", "ok": p.ok, "at": at, "v_avg": p.v_avg, "v_min": p.v_min, "v_max": p.v_max,
               "i_avg": p.i_avg, "i_min": p.i_min, "i_max": p.i_max,
               "age_s": round(now - (self.box_time if p is self.box_shown else self.pwr_time))}
        if at == SRC_BASE:
            ok_top = top is not None and top.ok
            msg.update({"base_v": p.v_avg, "top_v": top.v_avg if ok_top else None,
                        "drop_v": p.v_avg - top.v_avg if ok_top else None,
                        "box_temp_c": p.temp_c, "box_temp_name": self.cfg.box_temp_name,
                        "box_loss_pct": round(self.box_stats.loss_pct_5min(), 1),
                        "box_stale": self.box_stale})
        else:
            msg.update({"base_v": self.cfg.base_supply_v, "top_v": p.v_avg,
                        "drop_v": self.cfg.base_supply_v - p.v_avg})
        if detail:
            msg["query"] = True
            fit = self.fit.result()
            if fit:
                awg, exp, verdict = gauge_match(fit["r_ohm"], self.cfg.cable_one_way_ft)
                fit.update({"awg": awg, "expected_r": exp, "verdict": verdict,
                            "one_way_ft": self.cfg.cable_one_way_ft})
            msg["fit"] = fit
            msg["fit_points"] = len(self.fit.pts)
            msg["fit_possible"] = self.pwr is not None    # needs a top-box INA226
        return msg

    def _on_reply(self, rp: ReplyPart) -> None:
        done = self.replies.add(rp)
        if done is None:
            return
        cmd, text = done
        self.xv_replies[cmd] = {"text": text, "time": time.time()}
        log.info("transverter '%s' reply: %s", cmd, text.replace("\n", " | "))
        self.notify(self.xv_message(cmd))

    def xv_message(self, cmd: str) -> dict:
        r = self.xv_replies.get(cmd)
        if r is None:
            return {"t": "xvstat", "cmd": cmd, "text": None, "age_s": None}
        return {"t": "xvstat", "cmd": cmd, "text": r["text"], "age_s": round(time.time() - r["time"])}

    def check_stale(self) -> None:
        age = self.stats.age_s()
        if not self.stale and (age is None or age > self.cfg.tlm_stale_s):
            self.stale = True
            self._alert("warn", f"tower telemetry lost (no packet for {self.cfg.tlm_stale_s:.0f} s)")
        age = self.box_stats.age_s()
        if not self.box_stale and (age is None or age > self.cfg.tlm_stale_s):
            self.box_stale = True
            self._alert("warn", f"tower-base supply box lost (no packet for {self.cfg.tlm_stale_s:.0f} s)")

    def snapshot(self) -> dict | None:
        if self.latest is None:
            return None
        snap = dict(self.latest)
        snap["age_s"] = round(self.stats.age_s() or 0.0, 1)
        snap["stale"] = self.stale
        return snap

    def _alert(self, level: str, msg: str) -> None:
        (log.warning if level == "warn" else log.info)("telemetry: %s", msg)
        self.notify({"t": "alert", "level": level, "msg": msg})
        a = {"ts": time.time(), "level": level, "msg": msg}
        self.alerts.append(a)
        if self.on_alert:
            self.on_alert(a)

    def mark(self, text: str, peer: str = "") -> None:
        """A note from the dashboard ("starting TX test"): goes to the log, the alert list and the client."""
        log.info("dashboard marker from %s: %s", peer or "?", text)
        self._alert("info", f"MARK: {text}")


class StationService:
    def __init__(self, cfg: StationConfig, link: KeyerLink, tlm_link: KeyerLink | None = None):
        self.cfg = cfg
        self.link = link
        self.tlm_link = tlm_link
        self.tlm = TelemetryHub(cfg, self._notify) if tlm_link is not None else None
        self.session: Session | None = None
        self.ptt = False
        self.releasing = False          # PTT off requested; station finishing CW + hang
        self.wpm = 18
        self.server: asyncio.base_events.Server | None = None
        self._hb_task: asyncio.Task | None = None
        self.dashboard: Dashboard | None = None
        self.cloud = None
        link.set_handler(self._on_keyer_line)
        if tlm_link is not None:
            tlm_link.set_handler(self.tlm.on_line)

    # ------------------------------------------------------------ lifecycle
    def _init_keyer(self) -> None:
        self.link.send("G:1")          # make sure the Nano watchdog is armed
        self.link.send(f"J:{max(0, min(10000, int(self.cfg.ptt_hang_ms)))}")
        self.link.send("O")            # PTT off and nothing queued, right now
        self.link.send("V")

    async def start(self) -> None:
        if self.cfg.system:
            log.info("system: %s", self.cfg.system)
        if self.cfg.keyer_port:
            self._init_keyer()
            self.server = await asyncio.start_server(
                self._handle_client, self.cfg.listen_host, self.cfg.listen_port, limit=P.MAX_LINE
            )
            addrs = ", ".join(str(s.getsockname()) for s in self.server.sockets)
            log.info("listening on %s", addrs)
        else:
            # nothing to key: don't take clients, who would think they were on the air
            log.info("telemetry only: no keyer_port, so no remote keying")
        self._hb_task = asyncio.create_task(self._keyer_heartbeat())
        if self.cfg.dash_port:
            dash = Dashboard(self, self.cfg.dash_host, self.cfg.dash_port, self.cfg.dash_allow,
                             self.cfg.dash_hostnames)
            try:
                await dash.start()
            except OSError as exc:     # port in use etc.: keying must still come up
                log.error("dashboard not started on port %s: %s", self.cfg.dash_port, exc)
            else:
                self.dashboard = dash
                if self.tlm:
                    self.tlm.on_alert = dash.push_alert
                    self.tlm.on_elev = dash.push_elev
        if self.cfg.cloud_bucket:
            from .cloud import CloudUploader
            self.cloud = CloudUploader(self)
            self.cloud.start()

    @property
    def port(self) -> int:
        assert self.server is not None
        return self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self._safe_off("service stopping")
        if self._hb_task:
            self._hb_task.cancel()
        if self.dashboard:
            await self.dashboard.stop()
        if self.cloud:
            await self.cloud.stop()
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _keyer_heartbeat(self) -> None:
        while True:
            self.link.send("H")
            if self.tlm:
                self.tlm.check_stale()
            await asyncio.sleep(1.0)

    def _notify(self, msg: dict) -> None:
        if self.session:
            self.session.send_nowait(msg)

    # ------------------------------------------------------------ safety
    def _safe_off(self, why: str) -> None:
        """Safety stop: abort CW and drop PTT immediately (no release hang)."""
        if self.ptt:
            log.warning("PTT off: %s", why)
        self.link.send("O")
        self.ptt = False
        self.releasing = False

    # ------------------------------------------------------------ keyer events
    def _on_keyer_line(self, line: str) -> None:
        s = self.session
        if line == "D":
            if s:
                s.send_nowait({"t": "drained"})
        elif line in ("P:0", "P:1"):
            # the Nano reports every actual change of its PTT output
            on = line == "P:1"
            if on:
                # Don't touch `releasing`: this report can arrive after a release was
                # already requested (PTT on then off in quick succession).
                self.ptt = True
            else:
                if self.ptt or self.releasing:
                    log.info("PTT off (released after queued CW and hang)" if self.releasing
                             else "PTT off")
                self.ptt = False
                self.releasing = False
            if s:
                s.send_nowait(self._state())
        elif line == LOST:
            # USB unplugged: the Nano is unpowered, so both optos are already open
            log.warning("station keyer USB disconnected: PTT and KEY are off")
            self.ptt = False
            self.releasing = False
            if s:
                s.send_nowait({"t": "log", "msg": "keyer USB disconnected - PTT is off"})
                s.send_nowait(self._state())
        elif line == BACK:
            log.warning("station keyer reconnected")
            self._init_keyer()
            self.link.send(f"W:{min(50, self.wpm + self.cfg.wpm_offset)}")
            if s:
                s.send_nowait({"t": "log", "msg": "keyer reconnected"})
        elif line.startswith("!:"):
            log.warning("keyer watchdog: %s", line)
            self.ptt = False
            self.releasing = False
            if s:
                s.send_nowait({"t": "wdog", "why": "station keyer watchdog"})
                s.send_nowait(self._state())
        elif line.startswith("K:"):
            # someone is using a paddle plugged into the station Nano
            log.info("station paddle: %r", line[2:])
        elif line.startswith("V:"):
            log.info("keyer: %s", line[2:])
        elif line.startswith("E:"):
            log.warning("keyer error: %s", line)
            if s:
                s.send_nowait({"t": "log", "msg": f"keyer {line}"})
        else:
            log.debug("keyer: %s", line)

    def _state(self) -> dict:
        return {"t": "state", "ptt": self.ptt, "releasing": self.releasing, "wpm": self.wpm,
                "hang_ms": self.cfg.ptt_hang_ms}

    # ------------------------------------------------------------ clients
    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        sess = Session(reader, writer)
        if self.session is not None:
            log.warning("rejecting %s: another client is connected", sess.peer)
            await sess.send({"t": "err", "msg": "busy: another client is connected"})
            writer.close()
            return

        nonce = P.make_nonce()
        await sess.send({"t": "hello", "v": P.PROTOCOL_VERSION, "nonce": nonce})
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=10.0)
            msg = P.decode(line)
        except Exception:  # noqa: BLE001  (timeout, bad JSON, oversize)
            log.warning("handshake failed from %s", sess.peer)
            writer.close()
            return
        if msg.get("t") != "auth" or not P.verify_mac(self.cfg.secret, nonce, msg.get("mac")):
            log.warning("bad auth from %s", sess.peer)
            await sess.send({"t": "err", "msg": "auth failed"})
            writer.close()
            return
        if self.session is not None:          # raced with another client during handshake
            await sess.send({"t": "err", "msg": "busy: another client is connected"})
            writer.close()
            return

        self.session = sess
        log.info("client connected: %s", sess.peer)
        await sess.send({"t": "ok"})
        await sess.send(self._state())
        if self.tlm:
            snap = self.tlm.snapshot()
            if snap:
                await sess.send(snap)
        why = "client disconnected"
        try:
            while True:
                try:
                    line = await asyncio.wait_for(reader.readline(), timeout=self.cfg.heartbeat_timeout_s)
                except TimeoutError:
                    why = "heartbeat lost"
                    await sess.send({"t": "wdog", "why": "station lost heartbeat"})
                    break
                if not line:
                    break
                try:
                    msg = P.decode(line)
                except ValueError:
                    await sess.send({"t": "err", "msg": "bad message"})
                    continue
                await self._dispatch(sess, msg)
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
            why = "connection error"
        finally:
            self._safe_off(why)
            self.session = None
            log.info("client gone (%s): %s", why, sess.peer)
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    async def _dispatch(self, sess: Session, msg: dict) -> None:
        t = msg.get("t")
        if t == "hb":
            await sess.send({"t": "hb", "ts": msg.get("ts")})
        elif t == "cw":
            text = P.sanitize_cw(str(msg.get("text", "")), self.cfg.max_text_chars)
            for chunk in P.chunk_for_keyer(text):
                self.link.send("T:" + chunk)
        elif t == "ptt":
            if msg.get("on"):
                self.link.send("P:1")      # also cancels a release in progress
                self.ptt = True
                self.releasing = False
                log.info("PTT ON")
            elif self.ptt and not self.releasing:
                # graceful: the Nano keys out whatever is queued, holds PTT for the
                # hang time (restarted by any CW that arrives), then reports P:0
                self.link.send("P:0")
                self.releasing = True
                log.info("PTT release requested: finishing queued CW, then %d ms hang",
                         self.cfg.ptt_hang_ms)
            await sess.send(self._state())
        elif t == "wpm":
            try:
                v = max(5, min(50, int(msg.get("v"))))
            except (TypeError, ValueError):
                return
            self.wpm = v
            self.link.send(f"W:{min(50, v + self.cfg.wpm_offset)}")
            await sess.send(self._state())
        elif t == "tune":
            try:
                ms = max(0, min(self.cfg.max_tune_ms, int(msg.get("ms"))))
            except (TypeError, ValueError):
                return
            if not self.ptt or self.releasing:
                await sess.send({"t": "log", "msg": "tune ignored: PTT is off"})
                return
            self.link.send(f"U:{ms}")
        elif t == "abort":
            if self.releasing:
                # Esc during a release: stop now rather than wait out the hang
                self._safe_off("abort during PTT release")
                await sess.send(self._state())
            else:
                self.link.send("X")
        elif t == "tlmq":
            snap = self.tlm.snapshot() if self.tlm else None
            await sess.send(snap or {"t": "log", "msg": "no tower telemetry"})
        elif t == "pwrq":
            if not self.tlm:
                await sess.send({"t": "log", "msg": "no tower telemetry"})
            else:
                await sess.send(self.tlm.power_message(detail=True))
        elif t == "xvq":
            if not self.tlm:
                await sess.send({"t": "log", "msg": "no tower telemetry"})
            else:
                msg = self.tlm.xv_message("s")
                msg["version"] = (self.tlm.xv_replies.get("v") or {}).get("text")
                msg["query"] = True
                await sess.send(msg)
        else:
            await sess.send({"t": "err", "msg": f"unknown type {t!r}"})


async def _amain(cfg: StationConfig, dry_run: bool) -> None:
    loop = asyncio.get_running_loop()
    link: KeyerLink
    if not cfg.keyer_port:
        link = NoKeyer()
    elif dry_run:
        link = FakeLink()
    else:
        link = SerialLink(cfg.keyer_port, cfg.keyer_baud, loop)
    tlm_link: KeyerLink | None = None
    if cfg.tlm_port and not dry_run:
        tlm_link = SerialLink(cfg.tlm_port, cfg.tlm_baud, loop, keep_boot=True)
    svc = StationService(cfg, link, tlm_link)
    await svc.start()
    try:
        await asyncio.Event().wait()
    finally:
        await svc.stop()
        link.close()
        if tlm_link:
            tlm_link.close()


def _disable_quickedit() -> None:
    """Windows: turn off QuickEdit for this console window.

    With QuickEdit on, a stray click in the window starts a text selection, and
    Windows then blocks the process on its next console write: the service stops
    answering clients and stops sending keyer heartbeats until the selection is
    cleared. Harmless no-op when stdin isn't a console (or not Windows).
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-10)                     # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if not k32.GetConsoleMode(h, ctypes.byref(mode)):
            return
        ENABLE_QUICK_EDIT_MODE, ENABLE_EXTENDED_FLAGS = 0x0040, 0x0080
        k32.SetConsoleMode(h, (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS)
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="remkey station service")
    ap.add_argument("--config", default="station.toml")
    ap.add_argument("--dry-run", action="store_true", help="no Nano; log keyer commands only")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    _disable_quickedit()

    cfg = load_station(args.config)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if cfg.log_file:
        handlers.append(logging.FileHandler(cfg.log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        handlers=handlers,
    )
    try:
        asyncio.run(_amain(cfg, args.dry_run))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
