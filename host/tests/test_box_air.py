"""Box air in both boxes (supply box BME280, firmware 0.8.0): packets, hub, archive, cloud."""

import csv
import json
import shutil
import subprocess
import sys
import time

import pytest
from test_cloud import Clock, FakeS3
from test_sensors import REPO, SECRET, cal_bytes, tower_line

from remkey.cloud import CloudUploader
from remkey.config import StationConfig, load_station
from remkey.dashboard import build_state
from remkey.envarchive import HEADER, EnvArchive
from remkey.sensors import Bme280Cal
from remkey.serial_link import FakeLink
from remkey.station import StationService, TelemetryHub
from remkey.telemetry import (
    BOX_PSU,
    BOX_TOWER,
    EnvCalPacket,
    EnvPacket,
    format_env,
    format_env_cal,
    parse_any,
)


def psu_env(seq=1, h=27000, ok=True):
    return format_env(EnvPacket(seq, 415148, 519888, h if ok else 0, 96 if ok else 0, ok, "K2UA",
                                box=BOX_PSU))


def psu_cal():
    return format_env_cal(EnvCalPacket(96, cal_bytes(), "K2UA", box=BOX_PSU))


def test_supply_box_packets_round_trip():
    e = EnvPacket(7, 415148, 519888, 27000, 96, True, "K2UA", box=BOX_PSU)
    line = format_env(e)
    assert line.startswith("$RE,7,") and parse_any(line) == e
    c = EnvCalPacket(96, cal_bytes(), "K2UA", box=BOX_PSU)
    line = format_env_cal(c)
    assert line.startswith("$RF,96,") and parse_any(line) == c
    # the tower's are unchanged
    assert format_env(EnvPacket(7, 1, 2, 3, 96, True, "K2UA")).startswith("$RB,7,")
    assert parse_any(format_env(EnvPacket(7, 1, 2, 3, 96, True, "K2UA"))).box == BOX_TOWER


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_firmware_supply_box_packets(tmp_path):
    exe = tmp_path / ("tlm_proto_test.exe" if sys.platform == "win32" else "tlm_proto_test")
    subprocess.run(["g++", "-std=c++17", "-I", str(REPO / "firmware/remtlm"),
                    str(REPO / "tests/firmware_sim/tlm_proto_test.cpp"), "-o", str(exe)], check=True)
    out = subprocess.run([str(exe)], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout
    pk = [parse_any(ln) for ln in out.stdout.splitlines() if ln.startswith(("$RE", "$RF"))]
    re_, rf = [p for p in pk if isinstance(p, EnvPacket)], [p for p in pk if isinstance(p, EnvCalPacket)]
    assert len(re_) == 1 and len(rf) == 1
    assert re_[0].box == BOX_PSU and rf[0].box == BOX_PSU and rf[0].cal == cal_bytes()
    t, hpa, _ = Bme280Cal.from_bytes(96, rf[0].cal).compensate(re_[0].p_raw, re_[0].t_raw, re_[0].h_raw)
    assert t == pytest.approx(25.08, abs=0.005) and hpa == pytest.approx(1006.5327, abs=0.001)


def hub(tmp_path, **kw):
    cfg = StationConfig(secret=SECRET, log_file="", tlm_csv=str(tmp_path / "tlm.csv"), **kw)
    return TelemetryHub(cfg, lambda m: None)


def test_hub_keeps_the_boxes_apart(tmp_path):
    h = hub(tmp_path, env_rh_warn=85.0, env_dew_margin_c=3.0, env_altitude_m=330.0, env_psu_altitude_m=300.0)
    # supply box only: its own calibration, its own reading
    h.on_line(psu_env(1))
    assert h.env[BOX_PSU]["waiting"] and BOX_TOWER not in h.env
    h.on_line(psu_cal())
    h.on_line(psu_env(2))
    e = h.env[BOX_PSU]
    assert e["temp_c"] == pytest.approx(25.08, abs=0.01) and e["hpa"] == pytest.approx(1006.53, abs=0.01)
    assert e["sea_hpa"] > e["hpa"]
    # the tower box has no calibration yet: its reading waits, the supply box's is untouched
    h.on_line(format_env(EnvPacket(3, 415148, 519888, 27000, 96, True, "K2UA")))
    assert h.env[BOX_TOWER]["waiting"] and not h.env[BOX_PSU]["waiting"]
    # supply box humidity: alerts name the supply box, and the tower box's flags stay clear
    cal = Bme280Cal.from_bytes(96, cal_bytes())
    wet = next(r for r in range(27000, 65535, 250) if cal.compensate(415148, 519888, r)[2] >= 98.0)
    h.on_line(psu_env(4, h=wet))
    msgs = [a["msg"] for a in h.alerts]
    assert any(m.startswith("supply box humidity HIGH") for m in msgs)
    assert any(m.startswith("supply box near CONDENSATION") for m in msgs)
    assert not any(m.startswith("tower box") for m in msgs)
    assert h.pwr_flags.get("env_rh_psu") and not h.pwr_flags.get("env_rh")
    h.on_line(psu_env(5))
    assert any(m["msg"].startswith("supply box humidity back to") for m in h.alerts)
    # sensor gone
    h.on_line(psu_env(6, ok=False))
    assert any(a["msg"] == "supply box air sensor (BME280) not answering" for a in h.alerts)
    assert h.env[BOX_PSU] == {"ok": False, "time": pytest.approx(time.time(), abs=5)}
    h.on_line(psu_env(7))
    assert any(a["msg"] == "supply box air sensor answering again" for a in h.alerts)
    # CSV: the supply box's columns
    h.on_line(tower_line())
    rows = list(csv.DictReader((tmp_path / "tlm.csv").open()))
    assert float(rows[-1]["psu_air_c"]) == pytest.approx(25.08, abs=0.01) and rows[-1]["psu_hpa"] == "1006.53"
    assert rows[-1]["box_air_c"] == ""                         # tower box still waiting
    assert len(h.history.env_psu) == 4 and len(h.history.env) == 0
    x = h.extremes.as_dict()
    assert "psu_air" in x and "psu_rh" in x and "psu_hpa" in x and "box_air" not in x


def test_pressure_trend_over_three_hours(tmp_path):
    h = hub(tmp_path)
    h.on_line(psu_cal())
    assert h.pressure_trend(BOX_PSU) is None                  # no reading yet
    h.on_line(psu_env(1))
    assert h.pressure_trend(BOX_PSU) is None                  # nothing from 3 h ago
    now = h.env[BOX_PSU]["time"]
    h.history.env_psu.appendleft((now - 3 * 3600 - 300, 20.0, 50.0, 1010.0, 9.3))
    assert h.pressure_trend(BOX_PSU) == pytest.approx(1006.53 - 1010.0, abs=0.01)
    h.history.env_psu.popleft()
    h.history.env_psu.appendleft((now - 3 * 3600 - 1200, 20.0, 50.0, 1010.0, 9.3))   # 20 min off: too far
    assert h.pressure_trend(BOX_PSU) is None


def test_history_seeds_both_boxes_from_the_csv(tmp_path):
    h = hub(tmp_path)
    h.on_line(psu_cal())
    h.on_line(psu_env(1))
    h.on_line(format_env_cal(EnvCalPacket(96, cal_bytes(), "K2UA")))
    h.on_line(format_env(EnvPacket(1, 415148, 519888, 27000, 96, True, "K2UA")))
    h.on_line(tower_line())
    h2 = hub(tmp_path, dash_port=8080)
    assert len(h2.history.env) == 1 and len(h2.history.env_psu) == 1
    t, air, rh, hpa, dew = h2.history.env_psu[0]
    assert air == pytest.approx(25.08, abs=0.01) and hpa == pytest.approx(1006.53, abs=0.01)
    assert dew is not None and dew < air
    q = h2.history.query(60, 60)
    assert q["env_psu"]["hpa"] == [pytest.approx(1006.53, abs=0.01)] and "dew" in q["env"]


def test_archive_one_row_per_box_per_minute(tmp_path):
    a = EnvArchive(tmp_path / "arch", {"psu": 300.0})
    t0 = 1_798_000_000.0 - (1_798_000_000.0 % 60)             # start of a minute
    for i in range(6):
        a.add(t0 + 10 * i, "psu", 10.0 + i, 50.0, 1000.0, 0.0)
        a.add(t0 + 10 * i + 1, "tower", 5.0, None, 990.0, None)
    assert a.days() == []                                     # the minute isn't over yet
    a.add(t0 + 61, "psu", 30.0, 60.0, 1001.0, 1.0)            # next minute: the first one is written
    day = time.strftime("%Y-%m-%d", time.gmtime(t0))
    path = tmp_path / "arch" / f"env-{day}.csv"
    rows = list(csv.reader(path.open()))
    assert rows[0] == HEADER and len(rows) == 3
    by_box = {r[2]: r for r in rows[1:]}
    assert by_box["psu"][3] == "6" and by_box["psu"][4] == "12.50" and by_box["psu"][5] == "50.0"
    assert by_box["psu"][7] == "1000.00" and float(by_box["psu"][8]) > 1000.0
    assert by_box["tower"][5:7] == ["", ""] and by_box["tower"][8] == ""   # BMP280, no altitude
    assert by_box["psu"][0] == time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(t0))
    # upload bookkeeping survives a restart
    assert a.pending() == [path]
    a.mark_uploaded(path, path.stat().st_mtime)
    assert a.pending() == []
    b = EnvArchive(tmp_path / "arch")
    assert b.pending() == []
    b.flush(t0 + 200)                                         # the open minute gets written... by its owner
    a.flush(t0 + 200)
    assert b.pending() == [path]
    page = a.index_html()
    assert f'href="env-{day}.csv"' in page and "(3 rows)" in page and "rh_pct" in page


def test_hub_writes_the_archive_next_to_the_csv(tmp_path):
    h = hub(tmp_path)
    assert h.archive is not None and h.archive.dir == tmp_path / "env-archive"
    h.on_line(psu_cal())
    h.on_line(psu_env(1))
    h.archive.flush(time.time() + 120)
    files = h.archive.days()
    assert len(files) == 1 and ",psu,1,25.08," in files[0].read_text()
    h2 = hub(tmp_path, env_archive_dir=str(tmp_path / "elsewhere"))
    assert h2.archive.dir == tmp_path / "elsewhere"


async def test_cloud_uploads_the_archive(tmp_path):
    cfg = StationConfig(secret=SECRET, listen_host="127.0.0.1", listen_port=0, log_file="",
                        tlm_csv=str(tmp_path / "tlm.csv"), cloud_bucket="remkey-tlm-test")
    svc = StationService(cfg, FakeLink(), FakeLink())
    s3, clock = FakeS3(), Clock(time.time())
    up = CloudUploader(svc, client_factory=lambda: s3, clock=clock)
    svc.tlm.on_line(psu_cal())
    svc.tlm.on_line(psu_env(1))
    clock.t += 120                                            # that minute is over
    await up.tick()
    keys = [p["Key"] for p in s3.puts]
    day_keys = [k for k in keys if k.startswith("data/archive/env/env-")]
    assert len(day_keys) == 1 and keys[-1] == "data/archive/env/index.html"
    put = {p["Key"]: p for p in s3.puts}
    assert put[day_keys[0]]["ContentType"] == "text/plain; charset=utf-8"
    assert put[day_keys[0]]["CacheControl"] == "max-age=300"
    assert ",psu,1,25.08," in put[day_keys[0]]["Body"].decode()
    assert put["data/archive/env/index.html"]["ContentType"] == "text/html; charset=utf-8"
    st = json.loads(put["data/state.json"]["Body"])
    assert st["envs"]["psu"]["temp_c"] == pytest.approx(25.08, abs=0.01) and st["envs"]["tower"] is None
    summary = put["data/summary.html"]["Body"].decode()
    assert "Supply box air" in summary and "archive/env/index.html" in summary
    # nothing new: no archive upload for 5 minutes, then only if a file changed
    s3.puts.clear()
    clock.t += 300
    await up.tick()
    assert not any(p["Key"].startswith("data/archive/") for p in s3.puts)
    svc.tlm.on_line(psu_env(2))
    clock.t += 300
    svc.tlm.archive.flush(time.time() + 120)
    s3.puts.clear()
    await up.tick()
    assert any(p["Key"].startswith("data/archive/env/env-") for p in s3.puts)


def test_dashboard_state_has_both_boxes(tmp_path):
    cfg = StationConfig(secret=SECRET, listen_host="127.0.0.1", listen_port=0, log_file="",
                        tlm_csv=str(tmp_path / "tlm.csv"), env_psu_altitude_m=300.0)
    svc = StationService(cfg, FakeLink(), FakeLink())
    svc.tlm.on_line(psu_cal())
    svc.tlm.on_line(psu_env(1))
    st = build_state(svc)
    assert st["envs"]["tower"] is None and st["env"] is None
    p = st["envs"]["psu"]
    assert p["temp_c"] == pytest.approx(25.08, abs=0.01) and p["age_s"] < 5 and p["trend_3h"] is None
    assert "time" not in p and p["sea_hpa"] > p["hpa"]
    assert st["limits"]["env_psu_altitude_m"] == 300.0


def test_station_toml_supply_box_settings(tmp_path):
    p = tmp_path / "station.toml"
    p.write_text(f'secret = "{SECRET}"\nenv_psu_altitude_m = 312.0\nenv_archive_dir = "D:/remkey-air"\n')
    cfg = load_station(p)
    assert cfg.env_psu_altitude_m == 312.0 and cfg.env_archive_dir == "D:/remkey-air"
