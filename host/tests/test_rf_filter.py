"""Supply-box readings corrupted by RF pickup (host 0.14.2): dropped, counted, never alerted on."""

import pytest

from remkey.config import StationConfig
from remkey.dashboard import History
from remkey.station import RF_NEG_RUN, TelemetryHub
from remkey.telemetry import CsvLog, PowerPacket, format_supply, rf_suspect


def box(seq=1, v=14.0, vmin=None, vmax=None, i=1.0, imin=None, imax=None, ok=True, temp=20.0, up=100):
    return format_supply(PowerPacket(seq, v, v if vmin is None else vmin, v if vmax is None else vmax,
                                     i, i if imin is None else imin, i if imax is None else imax,
                                     ok, "K2XYZ", "base", temp, up))


def make_hub(tmp_path, **kw):
    cfg = StationConfig(secret="x" * 32, tlm_csv=str(tmp_path / "tlm.csv"), tlm_stale_s=60,
                        v_min_alert=13.0, i_max_alert=7.0, **kw)
    sent = []
    hub = TelemetryHub(cfg, sent.append)
    return hub, sent


def alerts(sent):
    return [m["msg"] for m in sent if m.get("t") == "alert"]


def test_rf_suspect_rules():
    assert rf_suspect(14.0, 14.1, 0.5, -0.1, 1.0) is None
    assert rf_suspect(14.0, 14.1, -0.003, -0.1, 1.0) is None        # the INA226's own zero offset
    assert "current -0.40 A" == rf_suspect(14.0, 14.1, -0.4, -0.1, 1.0)
    assert "voltage swing" in rf_suspect(12.5, 14.1, 0.5, -0.1, 1.0)
    assert rf_suspect(12.5, 14.1, -0.4, 0.0, 0.0) is None           # both checks off
    assert rf_suspect(None, None, None, -0.1, 1.0) is None


def test_negative_current_is_dropped_not_shown(tmp_path):
    hub, sent = make_hub(tmp_path)
    hub.on_line(box(seq=1, v=14.02, i=0.46))
    hub.on_line(box(seq=2, v=14.02, i=-0.35, imin=-1.2, imax=0.5, temp=21.0, up=102))
    # the client and dashboard keep the last good V and I, with the new temperature
    m = hub.power_message()
    assert m["i_avg"] == pytest.approx(0.46) and m["box_temp_c"] == 21.0
    assert hub.box_shown.uptime_s == 102 and hub.box.i_avg == pytest.approx(-0.35)
    assert hub.rf_count == 1
    # no min/max, no chart point, no alert from it
    assert hub.extremes.lo["i"] == pytest.approx(0.46)
    assert hub.history.supply[-1][4] is None and hub.history.supply[-1][6] == 21.0
    assert not any("current" in a for a in alerts(sent))
    # the CSV still has what the INA226 said (the tower is silent: the box logs its own row)
    row = (tmp_path / "tlm.csv").read_text().splitlines()[-1].split(",")
    assert row[-17:-11] == ["14.020", "14.020", "14.020", "-0.350", "-1.200", "0.500"]


def test_wild_voltage_swing_is_dropped(tmp_path):
    hub, sent = make_hub(tmp_path)
    hub.on_line(box(seq=1, v=14.0, i=1.0))
    hub.on_line(box(seq=2, v=14.0, vmin=11.9, vmax=14.6, i=1.0))
    assert hub.rf_count == 1
    assert not any("LOW" in a or "HIGH" in a for a in alerts(sent))
    assert hub.extremes.lo["v"] == pytest.approx(14.0)


def test_steady_negative_current_alerts_once_then_clears(tmp_path):
    hub, sent = make_hub(tmp_path)
    for k in range(RF_NEG_RUN - 1):
        hub.on_line(box(seq=k + 1, i=-0.5))
    assert not any("negative" in a for a in alerts(sent))
    hub.on_line(box(seq=RF_NEG_RUN, i=-0.5))
    hub.on_line(box(seq=RF_NEG_RUN + 1, i=-0.5))
    neg = [a for a in alerts(sent) if "negative" in a]
    assert len(neg) == 1 and "shunt sense leads are reversed" in neg[0]
    hub.on_line(box(seq=RF_NEG_RUN + 2, i=0.5))
    assert "reading normally again" in alerts(sent)[-1]


def test_one_wild_peak_does_not_alert(tmp_path):
    hub, sent = make_hub(tmp_path)
    hub.on_line(box(seq=1, i=1.0))
    hub.on_line(box(seq=2, i=1.0, imax=9.0))           # one RF spike in the peak
    hub.on_line(box(seq=3, i=1.0))
    assert not any("current HIGH" in a for a in alerts(sent))
    hub.on_line(box(seq=4, i=5.0, imax=7.5))
    hub.on_line(box(seq=5, i=5.0, imax=7.5))           # a real overload stays over
    assert any("current HIGH: 7.50 A" in a for a in alerts(sent))


def test_filter_off(tmp_path):
    hub, sent = make_hub(tmp_path, rf_i_floor=0.0, rf_v_spread=0.0)
    hub.on_line(box(seq=1, i=-0.5))
    assert hub.rf_count == 0 and hub.power_message()["i_avg"] == pytest.approx(-0.5)


def test_history_seed_skips_rf_rows(tmp_path):
    path = tmp_path / "tlm.csv"
    log = CsvLog(str(path))
    from remkey.telemetry import parse_any
    log.write(None, None, None, parse_any(box(seq=1, i=1.0)), None)
    log.write(None, None, None, parse_any(box(seq=2, i=-0.6)), None)
    h = History(1)
    h.supply_suspect = lambda vmin, vmax, imin: rf_suspect(vmin, vmax, imin, -0.1, 1.0)
    assert h.seed_from_csv(str(path)) == 2
    assert [r[4] for r in h.supply] == [1.0, None]


def test_powerstats_leaves_out_rf_rows():
    from remkey.powerstats import summarize
    rows = [{"v_avg": "14.0", "v_min": "14.0", "v_max": "14.0", "i_avg": a, "i_min": a, "i_max": a,
             "pa_pk_mv": "0", "supply_at": "base"} for a in ("1.0", "-0.5", "1.1")]
    g = summarize(rows, 150.0)
    assert g["rf"] == 1 and [d["i_avg"] for d in g["rx"]] == [1.0, 1.1]


def test_first_reading_bad_shows_nothing(tmp_path):
    hub, sent = make_hub(tmp_path)
    hub.on_line(box(seq=1, i=-0.5))
    assert hub.box_shown is None and hub.power_message()["ok"] is False
    hub.on_line(box(seq=2, i=0.8))
    assert hub.power_message()["i_avg"] == pytest.approx(0.8)


def test_ina226_outage_ends_a_negative_run(tmp_path):
    hub, sent = make_hub(tmp_path)
    for k in range(RF_NEG_RUN - 1):
        hub.on_line(box(seq=k + 1, i=-0.5))
    hub.on_line(box(seq=RF_NEG_RUN, ok=False))
    hub.on_line(box(seq=RF_NEG_RUN + 1, i=-0.5))
    assert hub.rf_run == 1 and not any("negative" in a for a in alerts(sent))
