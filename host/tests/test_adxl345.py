"""ADXL345 dish sensor (remtlm 0.9.0) and the re-zero on the 0 degree stop."""

import json
import time

import pytest
from test_dashboard import dash, http  # noqa: F401  (fixture)
from test_sensors import hub, tilt_counts

from remkey.telemetry import TiltPacket, format_tilt, parse_any


def ra(seq, deg, chip="ADXL345", moving=False, ok=True, roll=0.0):
    x, y, z = tilt_counts(deg, roll)
    t_raw = 0 if chip == "ADXL345" else 1885
    return format_tilt(TiltPacket(seq, x, y, z, t_raw, ok, moving, "K2UA", chip))


def feed_still(h, deg, n=6, chip="ADXL345", seq0=1):
    for i in range(n):
        h.on_line(ra(seq0 + i, deg, chip))


def test_ok_field_carries_the_chip():
    p = parse_any(ra(1, 2.0, "ADXL345"))
    assert p.ok and p.chip == "ADXL345" and ",0,2,0,K2UA*" in ra(1, 2.0)
    p = parse_any(ra(1, 2.0, "ADXL355"))
    assert p.ok and p.chip == "ADXL355"
    p = parse_any(format_tilt(TiltPacket(1, 0, 0, 0, 0, False, False, "K2UA")))
    assert not p.ok


def test_adxl345_has_no_temperature_and_asks_for_a_zero(tmp_path):
    h, _ = hub(tmp_path, elev_tc_deg_per_c=0.05)            # a fit for the ADXL355 is ignored
    h.on_line(ra(1, 1.7))
    assert h.dish["sensor"] == "ADXL345" and h.dish["temp_c"] is None
    assert h.dish["deg"] == pytest.approx(1.7, abs=0.001)
    assert any("ADXL345 found, not zeroed yet" in a["msg"] for a in h.alerts)
    assert h.zero_state()["valid"] is False


def test_rezero_on_the_stop_and_kept_across_restarts(tmp_path):
    h, _ = hub(tmp_path)
    feed_still(h, 1.25)
    res = h.rezero("100.1.2.3")
    assert res["shift_deg"] == pytest.approx(-1.25, abs=0.001) and res["readings"] == 6
    assert h.dish["deg"] == pytest.approx(0.0, abs=0.001)
    assert any("dish zeroed on the 0° stop" in a["msg"] and "first zero" in a["msg"] for a in h.alerts)
    h.on_line(ra(10, 8.25))                                   # dish raised: 7 deg above the stop
    assert h.dish["deg"] == pytest.approx(7.0, abs=0.001)
    saved = json.loads((tmp_path / "elev-zero.json").read_text())
    assert saved["sensor"] == "ADXL345" and saved["history"][-1]["from"] == "100.1.2.3"
    # a restart: the new hub applies it from the first reading
    h2, _ = hub(tmp_path)
    h2.on_line(ra(1, 1.25))
    assert h2.dish["deg"] == pytest.approx(0.0, abs=0.001)
    assert h2.zero_state()["valid"] and not any("not zeroed" in a["msg"] for a in h2.alerts)
    # the seasons move it 0.6 deg: a second zero, reported as a change
    h2.on_line(ra(2, 1.85, moving=True))
    feed_still(h2, 1.85, seq0=3)
    res = h2.rezero()
    assert res["change_deg"] == pytest.approx(-0.6, abs=0.001)
    assert any("(-0.60° change)" in a["msg"] for a in h2.alerts)
    assert len(json.loads((tmp_path / "elev-zero.json").read_text())["history"]) == 2


def test_rezero_refusals(tmp_path):
    h, _ = hub(tmp_path)
    with pytest.raises(ValueError, match="No recent elevation"):
        h.rezero()
    h.on_line(ra(1, 0.5))
    with pytest.raises(ValueError, match="Not enough still readings"):
        h.rezero()
    h.on_line(ra(2, 0.6, moving=True))
    with pytest.raises(ValueError, match="moving"):
        h.rezero()
    for i, deg in enumerate([0.2, 1.0, 0.2, 1.0]):           # gusty: 0.8 deg of spread
        h.on_line(ra(10 + i, deg))
    with pytest.raises(ValueError, match="unsteady"):
        h.rezero()
    h.on_line(ra(20, 25.0, moving=True))
    feed_still(h, 25.0, seq0=21)                              # first zero: up to 20 deg away
    with pytest.raises(ValueError, match="Is it really resting on the stop"):
        h.rezero()
    h.on_line(ra(30, 4.0, moving=True))
    feed_still(h, 4.0, seq0=31)
    h.rezero()                                                # first zero at 4 deg: accepted
    h.on_line(ra(40, 9.0, moving=True))
    feed_still(h, 9.0, seq0=41)                               # reads 5 deg: more than 3 from the stop
    with pytest.raises(ValueError, match="more than 3° from the stop"):
        h.rezero()
    assert h.zero.shift_deg == pytest.approx(-4.0, abs=0.001)  # unchanged by the refusals


def test_zero_belongs_to_one_sensor_and_calibration(tmp_path):
    h, _ = hub(tmp_path)
    feed_still(h, 1.0)
    h.rezero()
    # an ADXL355 swapped in: the ADXL345's offset doesn't apply
    h.on_line(ra(20, 1.0, chip="ADXL355"))
    assert h.dish["deg"] == pytest.approx(1.0, abs=0.001) and not h.zero_state()["valid"]
    assert any("now an ADXL355 (was ADXL345)" in a["msg"] for a in h.alerts)
    # same sensor, but elev_cal changed in station.toml: re-zero needed
    h2, _ = hub(tmp_path, elev_cal=[[0.5, 0.0]])
    h2.on_line(ra(1, 1.0))
    assert h2.dish["deg"] == pytest.approx(0.5, abs=0.001) and not h2.zero_state()["valid"]


def test_corrupt_zero_file_is_ignored(tmp_path):
    (tmp_path / "elev-zero.json").write_text("{not json")
    h, _ = hub(tmp_path)
    h.on_line(ra(1, 1.0))
    assert h.dish["deg"] == pytest.approx(1.0, abs=0.001)


async def test_dashboard_rezero_button(dash):  # noqa: F811
    svc, tlink, d = dash
    hdr = {"X-Remkey-Dash": "1", "Origin": f"http://127.0.0.1:{d.port}"}
    st, _, body = await http(d.port, "POST", "/api/action", {"action": "elev_rezero"}, hdr)
    assert st == 409 and b"No recent elevation" in body
    for i in range(5):
        tlink.inject(ra(i + 1, 0.8))
    await asyncio_sleep()
    st, _, body = await http(d.port, "POST", "/api/action", {"action": "elev_rezero"}, hdr)
    assert st == 200
    dish = json.loads(body)["state"]["dish"]
    assert dish["deg"] == pytest.approx(0.0, abs=0.001) and dish["sensor"] == "ADXL345"
    assert dish["zero"]["valid"] and dish["zero"]["shift_deg"] == pytest.approx(-0.8, abs=0.001)
    assert dish["zero"]["time"] == pytest.approx(time.time(), abs=5)


async def asyncio_sleep():
    import asyncio

    await asyncio.sleep(0.05)


def test_still_readings_are_smoothed_for_the_dial(tmp_path):
    """host 0.14.3: while still, the shown elevation is the mean of the last elev_smooth_s."""
    h, _ = hub(tmp_path)
    for i, deg in enumerate([2.0, 2.1, 1.9, 2.1, 1.9]):     # noise around 2.0 deg
        h.on_line(ra(i + 1, deg))
    assert h.dish["deg"] == pytest.approx(2.0, abs=0.001)
    assert h.dish["deg_now"] == pytest.approx(1.9, abs=0.001)
    assert h.elev_message()["deg"] == pytest.approx(2.0, abs=0.001)
    h.on_line(ra(6, 5.0, moving=True))                      # moving: each live reading as it comes
    assert h.dish["deg"] == pytest.approx(5.0, abs=0.001)
    h.on_line(ra(7, 6.0))                                   # still again: the average starts over
    h.on_line(ra(8, 6.1))
    assert h.dish["deg"] == pytest.approx(6.05, abs=0.001)


def test_smoothing_follows_a_step_and_can_be_turned_off(tmp_path):
    h, _ = hub(tmp_path)
    feed_still(h, 3.0)
    h.on_line(ra(10, 3.3))                                  # a slow move the tower didn't flag
    assert h.dish["deg"] == pytest.approx(3.3, abs=0.001)
    h2, _ = hub(tmp_path, elev_smooth_s=0)
    h2.on_line(ra(1, 2.0))
    h2.on_line(ra(2, 2.2))
    assert h2.dish["deg"] == pytest.approx(2.2, abs=0.001)


def test_zero_moves_the_smoothed_reading_too(tmp_path):
    h, _ = hub(tmp_path)
    for i, deg in enumerate([1.1, 1.3, 1.2, 1.1, 1.3, 1.2]):
        h.on_line(ra(i + 1, deg))
    h.rezero()
    assert h.dish["deg"] == pytest.approx(0.0, abs=0.001)
    h.on_line(ra(10, 1.2))
    assert h.dish["deg"] == pytest.approx(0.0, abs=0.001)
