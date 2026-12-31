"""More than one system: names, no shared cloud data, and a telemetry-only station."""

import json
from pathlib import Path

import pytest

from remkey.config import StationConfig, load_station
from remkey.dashboard import build_state
from remkey.serial_link import FakeLink, NoKeyer
from remkey.station import StationService
from remkey.telemetry import Packet, format_packet

SECRET = "test-secret-0123456789"
HOST = Path(__file__).parent.parent


def service(system, link=None, **kw):
    cfg = StationConfig(secret=SECRET, listen_host="127.0.0.1", listen_port=0, log_file="", tlm_csv="",
                        system=system, **kw)
    return StationService(cfg, link or FakeLink(), FakeLink())


def test_named_system_cannot_reach_the_original_systems_cloud_data(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text(f'secret = "{SECRET}"\nsystem = "k2ua-demo"\ncloud_bucket = "remkey-tlm-1"\n')
    with pytest.raises(ValueError, match="overwrite"):
        load_station(f)
    f.write_text(f'secret = "{SECRET}"\ncloud_bucket = "remkey-tlm-1"\n')
    assert load_station(f).cloud_bucket == "remkey-tlm-1"      # the original is unchanged


def test_name_is_in_the_state():
    assert build_state(service("k2ua-demo"))["system"] == "k2ua-demo"
    assert build_state(service(""))["system"] == ""


@pytest.mark.parametrize("name", ["../data", "a/b", "Demo", "-x", "a" * 33, "a b", "demo\n"])
def test_bad_names_refused(tmp_path, name):
    f = tmp_path / "s.toml"
    f.write_text(f"secret = {json.dumps(SECRET)}\nsystem = {json.dumps(name)}\n")
    with pytest.raises(ValueError, match="system must be"):
        load_station(f)


def test_nothing_to_run_refused(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text(f'secret = "{SECRET}"\nkeyer_port = ""\n')
    with pytest.raises(ValueError, match="nothing to run"):
        load_station(f)


async def test_telemetry_only_takes_no_clients_but_shows_readings():
    svc = service("k2ua-demo", NoKeyer(), keyer_port="")
    await svc.start()
    try:
        assert svc.server is None
        svc.tlm.on_line(format_packet(Packet(1, 0, 0, 0, None, 21.5, None, 5, "K2UA")))
        st = build_state(svc)
        assert st["tower"]["temp_c"] == 21.5 and st["station"] is None
    finally:
        await svc.stop()


def test_demo_example_loads():
    cfg = load_station(HOST / "demo.example.toml")
    assert cfg.system == "k2ua-demo" and not cfg.keyer_port and not cfg.cloud_bucket
    assert cfg.dash_host == "127.0.0.1"
