"""Tower telemetry: parse remtlm packets, apply calibration, track link health.

Packets (see firmware/remtlm/tlm_proto.h):
    $RT,<seq>,<pa_pk_mv>,<pa_avg_mv>,<xv_pk_mv>,<lock>,<t1_c10>,<t2_c10>,<uptime_s>,<call>*HH
    $RP,<seq>,<v_avg>,<v_min>,<v_max>,<i_avg>,<i_min>,<i_max>,<ok>,<call>*HH   top-box supply (mV, mA)
    $RS,<seq>,<v_avg>,<v_min>,<v_max>,<i_avg>,<i_min>,<i_max>,<ok>,<t_c10>,<uptime_s>,<call>*HH
                                                       tower-base supply box (own seq)
    $RK,<id>,<cmd>,<part>,<total>,<text>,<call>*HH     transverter serial reply, in parts
    $RA,<seq>,<x>,<y>,<z>,<t_raw>,<ok>,<moving>,<call>*HH   dish elevation, raw ADXL355 (0.7.0+)
                                                            or ADXL345 (ok=2, 0.9.0+)
    $RB,<seq>,<p_raw>,<t_raw>,<h_raw>,<chip>,<ok>,<call>*HH box environment, raw BME280 (0.7.0+)
    $RC,<chip>,<33 bytes hex>,<call>*HH                    BME280 calibration constants (0.7.0+)
    $RE / $RF: the same two from a BME280 in the supply box (0.8.0+)
"""

from __future__ import annotations

import bisect
import csv
import math
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

TEMP_NONE = -32768
LOCK_DISABLED = 2
PTT_DISABLED = 2


@dataclass
class Packet:
    seq: int
    pa_pk_mv: int
    pa_avg_mv: int
    xv_pk_mv: int
    lock: bool | None          # None = lock monitoring disabled on the tower
    temp_c: float | None       # probe 1
    temp2_c: float | None      # probe 2
    uptime_s: int
    call: str
    ptt: bool | None = None    # MKU key line (CON1 pin 8) keyed during the interval; None = not monitored
    ptt_v: float | None = None  # its voltage at the end of the interval


SRC_TOP = "top"      # $RP: INA226 in the tower-top box (optional), seq shared with $RT
SRC_BASE = "base"    # $RS: INA226 in the supply box at the tower base, its own seq


@dataclass
class PowerPacket:
    seq: int
    v_avg: float       # volts where the INA226 is (see src)
    v_min: float
    v_max: float
    i_avg: float       # amps through the shunt
    i_min: float
    i_max: float
    ok: bool           # False: INA226 not answering, values are 0
    call: str
    src: str = SRC_TOP
    temp_c: float | None = None    # $RS only: supply-box temperature
    uptime_s: int | None = None    # $RS only: PSU Nano uptime

    def scaled(self, v_scale: float, i_scale: float) -> PowerPacket:
        return PowerPacket(self.seq, self.v_avg * v_scale, self.v_min * v_scale, self.v_max * v_scale,
                           self.i_avg * i_scale, self.i_min * i_scale, self.i_max * i_scale,
                           self.ok, self.call, self.src, self.temp_c, self.uptime_s)



def rf_suspect(v_min: float | None, v_max: float | None, i_min: float | None,
               i_floor: float, v_spread: float) -> str | None:
    """Why a supply reading can't be real, or None if it can.

    Strong RF near the supply box (an HF antenna above it, at high power) gets
    rectified in the INA226's inputs. The chip then measures an offset that isn't
    there, often a negative current, and the packet carries it with a perfectly good
    checksum. Current can't flow backwards into the supply, and the supply's own
    output doesn't swing by volts within one 0.5-2 s interval. i_floor: amps, below
    zero (0 = off). v_spread: volts (0 = off).
    """
    if i_floor and i_min is not None and i_min < i_floor:
        return f"current {i_min:.2f} A"
    if v_spread and v_min is not None and v_max is not None and v_max - v_min > v_spread:
        return f"voltage swing {v_min:.2f}-{v_max:.2f} V"
    return None

@dataclass
class ReplyPart:
    capture: int
    cmd: str
    part: int
    total: int
    text: str
    call: str


@dataclass
class TiltPacket:
    """$RA: averaged raw ADXL355 counts (256000 = 1 g nominal) and its temperature."""

    seq: int
    x: int
    y: int
    z: int
    t_raw: int
    ok: bool           # False: sensor not found (values 0)
    moving: bool       # live mode: sent every 200 ms while the dish moves
    call: str
    chip: str = "ADXL355"   # or "ADXL345" (ok=2 on the air, 0.9.0+; t_raw 0, no temperature)


# Which box a box-air packet came from, and its packet letters (data, calibration).
BOX_TOWER = "tower"
BOX_PSU = "psu"
ENV_LETTERS = {BOX_TOWER: ("B", "C"), BOX_PSU: ("E", "F")}
BOX_NAMES = {BOX_TOWER: "tower box", BOX_PSU: "supply box"}


@dataclass
class EnvPacket:
    """$RB (tower box) or $RE (supply box): raw BME280 (or BMP280) ADC values."""

    seq: int
    p_raw: int
    t_raw: int
    h_raw: int
    chip: int          # 96 = BME280, 88 = BMP280 (no humidity), 0 = not found
    ok: bool
    call: str
    box: str = BOX_TOWER


@dataclass
class EnvCalPacket:
    """$RC (tower box) or $RF (supply box): the BME280's 33 calibration bytes."""

    chip: int
    cal: bytes
    call: str
    box: str = BOX_TOWER


def xor_checksum(body: str) -> int:
    x = 0
    for ch in body.encode("ascii", errors="replace"):
        x ^= ch
    return x


def _checked_body(line: str) -> str | None:
    line = line.strip()
    if len(line) < 8 or not line.startswith("$") or line[-3] != "*":
        return None
    body, given = line[1:-3], line[-2:]
    try:
        return body if xor_checksum(body) == int(given, 16) else None
    except ValueError:
        return None


def _temp(c10: str) -> float | None:
    v = int(c10)
    return None if v == TEMP_NONE else v / 10.0


def parse_any(line: str):
    """Return a Packet, PowerPacket ($RP or $RS), ReplyPart, TiltPacket, EnvPacket,
    EnvCalPacket, or None for anything else / bad checksum."""
    body = _checked_body(line)
    if body is None:
        return None
    try:
        if body.startswith("RT,"):
            f = body.split(",")
            if len(f) not in (10, 12):           # 12: tower 0.6.0+ adds ptt, ptt_mv
                return None
            ptt = ptt_v = None
            if len(f) == 12 and int(f[9]) != PTT_DISABLED:
                ptt, ptt_v = f[9] == "1", int(f[10]) / 1000.0
            return Packet(
                seq=int(f[1]), pa_pk_mv=int(f[2]), pa_avg_mv=int(f[3]), xv_pk_mv=int(f[4]),
                lock=None if int(f[5]) == LOCK_DISABLED else f[5] == "1",
                temp_c=_temp(f[6]), temp2_c=_temp(f[7]), uptime_s=int(f[8]), call=f[-1],
                ptt=ptt, ptt_v=ptt_v,
            )
        if body.startswith("RP,"):
            f = body.split(",")
            if len(f) != 10:
                return None
            mv = [int(x) / 1000.0 for x in f[2:8]]
            return PowerPacket(seq=int(f[1]), v_avg=mv[0], v_min=mv[1], v_max=mv[2],
                               i_avg=mv[3], i_min=mv[4], i_max=mv[5], ok=f[8] == "1", call=f[9])
        if body.startswith("RS,"):
            f = body.split(",")
            if len(f) != 12:
                return None
            mv = [int(x) / 1000.0 for x in f[2:8]]
            return PowerPacket(seq=int(f[1]), v_avg=mv[0], v_min=mv[1], v_max=mv[2],
                               i_avg=mv[3], i_min=mv[4], i_max=mv[5], ok=f[8] == "1", call=f[11],
                               src=SRC_BASE, temp_c=_temp(f[9]), uptime_s=int(f[10]))
        if body.startswith("RK,"):
            head = body.split(",", 5)            # RK,id,cmd,part,total,rest
            if len(head) != 6:
                return None
            text, _, call = head[5].rpartition(",")
            return ReplyPart(capture=int(head[1]), cmd=head[2], part=int(head[3]),
                             total=int(head[4]), text=text, call=call)
        if body.startswith("RA,"):
            f = body.split(",")
            if len(f) != 9:
                return None
            return TiltPacket(seq=int(f[1]), x=int(f[2]), y=int(f[3]), z=int(f[4]), t_raw=int(f[5]),
                              ok=f[6] in ("1", "2"), moving=f[7] == "1", call=f[8],
                              chip="ADXL345" if f[6] == "2" else "ADXL355")
        if body.startswith(("RB,", "RE,")):
            f = body.split(",")
            if len(f) != 8:
                return None
            return EnvPacket(seq=int(f[1]), p_raw=int(f[2]), t_raw=int(f[3]), h_raw=int(f[4]),
                             chip=int(f[5]), ok=f[6] == "1", call=f[7],
                             box=BOX_TOWER if body[1] == "B" else BOX_PSU)
        if body.startswith(("RC,", "RF,")):
            f = body.split(",")
            if len(f) != 4 or len(f[2]) != 66:
                return None
            return EnvCalPacket(chip=int(f[1]), cal=bytes.fromhex(f[2]), call=f[3],
                                box=BOX_TOWER if body[1] == "C" else BOX_PSU)
    except ValueError:
        return None
    return None


def parse_packet(line: str) -> Packet | None:
    """Return a readings Packet, or None."""
    p = parse_any(line)
    return p if isinstance(p, Packet) else None


def _seal(body: str) -> str:
    return f"${body}*{xor_checksum(body):02X}"


def format_packet(p: Packet) -> str:
    """Inverse of parse_packet (used by tests and the bench simulator)."""
    t1 = TEMP_NONE if p.temp_c is None else int(round(p.temp_c * 10))
    t2 = TEMP_NONE if p.temp2_c is None else int(round(p.temp2_c * 10))
    lock = LOCK_DISABLED if p.lock is None else int(p.lock)
    ptt = PTT_DISABLED if p.ptt is None else int(p.ptt)
    ptt_mv = 0 if p.ptt_v is None else round(p.ptt_v * 1000)
    return _seal(f"RT,{p.seq},{p.pa_pk_mv},{p.pa_avg_mv},{p.xv_pk_mv},{lock},"
                 f"{t1},{t2},{p.uptime_s},{ptt},{ptt_mv},{p.call}")


def format_power(p: PowerPacket) -> str:
    """Inverse of parse_any for $RP (used by tests)."""
    v = [round(x * 1000) for x in (p.v_avg, p.v_min, p.v_max, p.i_avg, p.i_min, p.i_max)]
    return _seal(f"RP,{p.seq},{v[0]},{v[1]},{v[2]},{v[3]},{v[4]},{v[5]},{int(p.ok)},{p.call}")


def format_supply(p: PowerPacket) -> str:
    """Inverse of parse_any for $RS (used by tests and the bench simulator)."""
    v = [round(x * 1000) for x in (p.v_avg, p.v_min, p.v_max, p.i_avg, p.i_min, p.i_max)]
    t = TEMP_NONE if p.temp_c is None else int(round(p.temp_c * 10))
    return _seal(f"RS,{p.seq},{v[0]},{v[1]},{v[2]},{v[3]},{v[4]},{v[5]},{int(p.ok)},{t},"
                 f"{p.uptime_s or 0},{p.call}")


def format_tilt(p: TiltPacket) -> str:
    """Inverse of parse_any for $RA (tests and the bench simulator)."""
    ok = 0 if not p.ok else 2 if p.chip == "ADXL345" else 1
    return _seal(f"RA,{p.seq},{p.x},{p.y},{p.z},{p.t_raw},{ok},{int(p.moving)},{p.call}")


def format_env(p: EnvPacket) -> str:
    """Inverse of parse_any for $RB / $RE."""
    return _seal(f"R{ENV_LETTERS[p.box][0]},{p.seq},{p.p_raw},{p.t_raw},{p.h_raw},{p.chip},"
                 f"{int(p.ok)},{p.call}")


def format_env_cal(p: EnvCalPacket) -> str:
    """Inverse of parse_any for $RC / $RF."""
    return _seal(f"R{ENV_LETTERS[p.box][1]},{p.chip},{p.cal.hex().upper()},{p.call}")


def format_reply(capture: int, cmd: str, text: str, call: str = "K2UA", chunk: int = 48) -> list[str]:
    """Split a sanitized reply into $RK lines, as the tower does."""
    parts = [text[i:i + chunk] for i in range(0, len(text), chunk)] or [""]
    return [_seal(f"RK,{capture},{cmd},{i + 1},{len(parts)},{t},{call}") for i, t in enumerate(parts)]


class ReplyAssembler:
    """Collects $RK parts into whole transverter replies.

    Returns the full text (line breaks restored) when the last part of a capture
    arrives. If any part was lost, the reply is still returned with "[...]" where
    the missing text was, rather than silently dropping it.
    """

    def __init__(self) -> None:
        self._capture: int | None = None
        self._parts: dict[int, str] = {}
        self._total = 0
        self._cmd = ""

    def add(self, rp: ReplyPart) -> tuple[str, str] | None:
        if rp.capture != self._capture:
            self._capture, self._parts, self._total, self._cmd = rp.capture, {}, rp.total, rp.cmd
        self._parts[rp.part] = rp.text
        if rp.part != rp.total:
            return None
        text = "".join(self._parts.get(i, "[...]") for i in range(1, self._total + 1))
        self._capture = None
        return self._cmd, text.replace("|", "\n")


class Calibration:
    """Piecewise-linear mV -> watts from measured points [[mv, watts], ...].

    Detector outputs are not linear in power, so measure several points with a
    power meter (see the README) and list them. Below the first point the result
    is the first point's watts; above the last it extrapolates the last segment.
    An empty table means "no calibration": watts is None.
    """

    def __init__(self, points: Sequence[Sequence[float]]):
        pts = sorted((float(mv), float(w)) for mv, w in points)
        self.mv = [p[0] for p in pts]
        self.w = [p[1] for p in pts]

    def __bool__(self) -> bool:
        return len(self.mv) >= 2

    def watts(self, mv: float) -> float | None:
        if not self:
            return None
        if mv <= self.mv[0]:
            return self.w[0]
        i = bisect.bisect_right(self.mv, mv)
        i = min(i, len(self.mv) - 1)
        x0, x1, y0, y1 = self.mv[i - 1], self.mv[i], self.w[i - 1], self.w[i]
        if x1 == x0:
            return y1
        return max(0.0, y0 + (mv - x0) * (y1 - y0) / (x1 - x0))


# Annealed copper, ohms per foot of one conductor at 20 C (standard AWG table, solid).
# Stranded wire runs about 2% higher. Copper rises 0.393% per degree C.
AWG_OHM_PER_FT = {8: 0.0006282, 10: 0.0009989, 12: 0.001588, 14: 0.002525}
COPPER_TEMPCO = 0.00393


def loop_resistance(awg: int, one_way_ft: float, temp_c: float = 20.0) -> float:
    """Expected resistance of the + and - conductors together (2 x one_way_ft)."""
    return AWG_OHM_PER_FT[awg] * 2 * one_way_ft * (1 + COPPER_TEMPCO * (temp_c - 20.0))


def gauge_match(r_ohm: float, one_way_ft: float, temp_c: float = 20.0) -> tuple[int, float, str]:
    """Closest AWG for a measured loop resistance, with a plain-language verdict."""
    best = min(AWG_OHM_PER_FT, key=lambda g: abs(loop_resistance(g, one_way_ft, temp_c) - r_ohm))
    exp = loop_resistance(best, one_way_ft, temp_c)
    ratio = r_ohm / exp if exp else 0
    if ratio > 1.25 and best == max(AWG_OHM_PER_FT):
        verdict = "higher than #14 copper would give: check connectors, crimps, fuse holder"
    elif ratio > 1.15:
        verdict = f"{(ratio - 1) * 100:.0f}% above #{best}: connectors, fuse and shunt add some"
    else:
        verdict = f"consistent with #{best}"
    return best, exp, verdict


class CableFit:
    """Least-squares fit of tower voltage against current: V = Vsource - R * I.

    Uses the per-interval averages, which obey the same straight line as the
    instantaneous values. The slope is the total series resistance between the
    supply's regulation point and the shunt (both cable conductors, connectors,
    fuse); the intercept is the voltage the supply is actually holding.
    """

    def __init__(self, maxlen: int = 900, min_points: int = 20, min_span_a: float = 0.5):
        self.pts: deque[tuple[float, float]] = deque(maxlen=maxlen)
        self.min_points = min_points
        self.min_span_a = min_span_a

    def add(self, i_a: float, v_v: float) -> None:
        self.pts.append((i_a, v_v))

    def result(self) -> dict | None:
        n = len(self.pts)
        if n < self.min_points:
            return None
        xs = [p[0] for p in self.pts]
        ys = [p[1] for p in self.pts]
        lo, hi = min(xs), max(xs)
        if hi - lo < self.min_span_a:
            return None
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
        slope = sxy / sxx
        icpt = my - slope * mx
        rms = math.sqrt(sum((y - (icpt + slope * x)) ** 2 for x, y in zip(xs, ys, strict=True)) / n)
        return {"r_ohm": -slope, "v_source": icpt, "n": n, "i_lo": lo, "i_hi": hi, "rms_mv": rms * 1000}


@dataclass
class LinkStats:
    """Counts packets and gaps in the sequence number."""

    received: int = 0
    lost: int = 0
    resets: int = 0
    last_seq: int | None = None
    last_uptime: int | None = None
    last_rx: float | None = None
    recent: list = field(default_factory=list)   # (time, lost_before_this) for loss %

    def update(self, p: Packet | PowerPacket, now: float | None = None) -> None:
        """p needs .seq and .uptime_s: a tower $RT, or a supply-box $RS."""
        now = time.monotonic() if now is None else now
        gap = 0
        if self.last_uptime is not None and p.uptime_s < self.last_uptime:
            self.resets += 1                       # sender rebooted: seq restarted
        elif self.last_seq is not None:
            gap = (p.seq - self.last_seq - 1) % 65536
            if gap > 1000:                         # nonsense jump: treat as resync
                gap = 0
        self.lost += gap
        self.received += 1
        self.last_seq, self.last_uptime, self.last_rx = p.seq, p.uptime_s, now
        self.recent.append((now, gap))
        cutoff = now - 300
        while self.recent and self.recent[0][0] < cutoff:
            self.recent.pop(0)

    def loss_pct_5min(self) -> float:
        got = len(self.recent)
        lost = sum(g for _, g in self.recent)
        return 100.0 * lost / (got + lost) if got + lost else 0.0

    def age_s(self, now: float | None = None) -> float | None:
        if self.last_rx is None:
            return None
        return (time.monotonic() if now is None else now) - self.last_rx


def parse_signal(line: str) -> tuple[str, int] | None:
    """Signal reports from the base Nano: "R:tower,-87" / "R:psu,-92" (RSSI of the
    packet just received) and "N:-112" (the channel's noise floor). Returns
    ("tower" | "psu" | "noise", dBm), or None for anything else."""
    try:
        if line.startswith("R:"):
            src, dbm = line[2:].split(",", 1)
            src = src.strip()
            if src in ("tower", "psu"):
                return src, int(dbm)
        elif line.startswith("N:"):
            return "noise", int(line[2:])
    except ValueError:
        pass
    return None


class SignalStats:
    """Latest RSSI per box and the noise floor, with 5-minute average and worst case."""

    WINDOW_S = 300

    def __init__(self) -> None:
        self._data: dict[str, deque] = {}
        self._last: dict[str, tuple[float, int]] = {}

    def add(self, key: str, dbm: int, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        d = self._data.setdefault(key, deque())
        d.append((now, dbm))
        while d and d[0][0] < now - self.WINDOW_S:
            d.popleft()
        self._last[key] = (now, dbm)

    def snapshot(self, now: float | None = None) -> dict[str, dict | None]:
        """{"tower": ..., "psu": ..., "noise": ...}; each {dbm, avg, min, max, n, age_s} or None.
        For RSSI the worst case is the minimum; for noise it's the maximum."""
        now = time.monotonic() if now is None else now
        out: dict[str, dict | None] = {}
        for key in ("tower", "psu", "noise"):
            last = self._last.get(key)
            d = [v for t, v in self._data.get(key, ()) if t >= now - self.WINDOW_S]
            if last is None:
                out[key] = None
                continue
            out[key] = {
                "dbm": last[1],
                "avg": round(sum(d) / len(d), 1) if d else None,
                "min": min(d) if d else None,
                "max": max(d) if d else None,
                "n": len(d),
                "age_s": round(now - last[0], 1),
            }
        return out


class CsvLog:
    """Appends one row per reporting interval. Opens the file per write so it's safe to read live.

    One row per tower $RT. While the tower is silent, one row per supply-box $RS
    instead, with the tower columns empty. The v_* / i_* columns hold the supply
    reading for the interval: from the base box when it is reporting
    (supply_at = "base"), else from a top-box INA226 (supply_at = "top").
    top_v_avg is the top-box voltage when both are reporting.

    If an existing file has a different header (an older remkey version), it is
    renamed to <name>.<timestamp>.csv and a fresh file is started.
    """

    HEADER = ["time", "seq", "pa_pk_mv", "pa_avg_mv", "pa_pk_w", "pa_avg_w",
              "xv_pk_mv", "ref_lock", "temp1_c", "temp2_c", "uptime_s",
              "supply_at", "box_temp_c", "top_v_avg",
              "v_avg", "v_min", "v_max", "i_avg", "i_min", "i_max", "key_line", "key_line_v",
              "elev_deg", "elev_raw_deg", "tilt_temp_c", "box_air_c", "box_rh", "box_hpa",
              "psu_air_c", "psu_rh", "psu_hpa"]

    def __init__(self, path: str):
        self.path = Path(path)
        if self.path.exists():
            with self.path.open(newline="", encoding="utf-8") as f:
                first = next(csv.reader(f), None)
            if first != self.HEADER:
                self.path.rename(self.path.with_suffix(f".{time.strftime('%Y%m%d-%H%M%S')}.csv"))
        if not self.path.exists():
            with self.path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(self.HEADER)

    def write(self, p: Packet | None, pa_pk_w: float | None, pa_avg_w: float | None,
              pwr: PowerPacket | None = None, top: PowerPacket | None = None,
              dish: dict | None = None) -> None:
        """p None = supply-only row (tower silent). top = top-box reading when pwr is the base box's.
        dish = latest elevation / box air readings, both boxes (keys as in CsvLog.HEADER), if any."""
        def f3(x):
            return f"{x:.3f}"

        ok = pwr is not None and pwr.ok
        power = ([f3(pwr.v_avg), f3(pwr.v_min), f3(pwr.v_max), f3(pwr.i_avg), f3(pwr.i_min),
                  f3(pwr.i_max)] if ok else [""] * 6)
        supply = [pwr.src if ok else "",
                  "" if pwr is None or pwr.temp_c is None else pwr.temp_c,
                  f3(top.v_avg) if top is not None and top.ok else ""]
        if p is None:
            tower = [pwr.seq if pwr is not None else ""] + [""] * 9
        else:
            tower = [p.seq, p.pa_pk_mv, p.pa_avg_mv,
                     "" if pa_pk_w is None else f"{pa_pk_w:.2f}",
                     "" if pa_avg_w is None else f"{pa_avg_w:.2f}",
                     p.xv_pk_mv, "" if p.lock is None else int(p.lock),
                     "" if p.temp_c is None else p.temp_c,
                     "" if p.temp2_c is None else p.temp2_c, p.uptime_s]
        with self.path.open("a", newline="", encoding="utf-8") as f:
            key = (["", ""] if p is None or p.ptt is None
                   else [int(p.ptt), "" if p.ptt_v is None else f"{p.ptt_v:.2f}"])
            d = dish or {}
            extra = [d.get(k) for k in ("elev_deg", "elev_raw_deg", "tilt_temp_c", "box_air_c", "box_rh",
                                        "box_hpa", "psu_air_c", "psu_rh", "psu_hpa")]
            extra = ["" if v is None else (f"{v:.4f}" if k < 2 else f"{v:.2f}") for k, v in enumerate(extra)]
            row = [time.strftime("%Y-%m-%d %H:%M:%S"), *tower, *supply, *power, *key, *extra]
            csv.writer(f).writerow(row)
