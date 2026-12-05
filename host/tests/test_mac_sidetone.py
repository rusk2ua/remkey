"""Mac sidetone: key events from the travel keyer drive a tone on the Mac."""

import math

import pytest

from remkey.client import ClientApp, Console, _fw_version
from remkey.config import ClientConfig
from remkey.serial_link import FakeLink

SECRET = "x" * 32


class NullOut:
    def __init__(self):
        self.text = ""

    def write(self, s):
        self.text += s

    def flush(self):
        pass


class FakeTone:
    def __init__(self, fail=None):
        self.keys: list[bool] = []
        self.started = self.stopped = False
        self.fail = fail
        self.latency_ms = 8.0
        self.device_name = "MacBook Pro Speakers"

    def start(self):
        if self.fail:
            raise self.fail
        self.started = True

    def key(self, down):
        self.keys.append(down)

    def stop(self):
        self.stopped = True


def make(mac=True, fail=None):
    tones = []

    def factory(cfg):
        tones.append(FakeTone(fail))
        return tones[-1]

    cfg = ClientConfig(secret=SECRET, mac_sidetone=mac)
    link = FakeLink()
    out = NullOut()
    app = ClientApp(cfg, link, Console(out), tone_factory=factory)
    return app, link, out, tones


def test_fw_version_parse():
    assert _fw_version("remkey 0.5.0 client") == (0, 5, 0)
    assert _fw_version("remkey 0.4.1 client") < (0, 5, 0)
    assert _fw_version("garbage") is None
    assert _fw_version("remkey x.y client") is None


def test_mac_tone_follows_key_events():
    app, link, out, tones = make()
    app.on_keyer_line("V:remkey 0.5.0 client")
    assert tones and tones[0].started
    assert link.sent[-2:] == ["Z:1", "M:0"]          # key reports on, Nano tone off
    assert "sidetone from the Mac" in out.text
    for line in ["Y:1", "Y:0", "Y:1", "Y:0"]:
        app.on_keyer_line(line)
    assert tones[0].keys == [True, False, True, False]


def test_fast_path_keys_tone_and_swallows_key_events():
    app, link, out, tones = make()
    app.on_keyer_line("V:remkey 0.5.0 client")
    assert app._fast_keyer_line("Y:1") is True
    assert app._fast_keyer_line("Y:0") is True
    assert app._fast_keyer_line("K:E") is False
    assert tones[0].keys == [True, False]


def test_old_firmware_keeps_nano_tone():
    app, link, out, tones = make()
    app.on_keyer_line("V:remkey 0.4.1 client")
    assert not tones
    assert "Z:1" not in link.sent and "M:0" not in link.sent
    assert "needs travel keyer firmware 0.5.0" in out.text


def test_off_by_default_and_ctrl_a_toggles():
    app, link, out, tones = make(mac=False)
    app.on_keyer_line("V:remkey 0.5.0 client")
    assert not tones and "Z:0" not in link.sent and "M:1" not in link.sent  # Nano defaults
    app.on_key("\x01")                               # Ctrl-A: to the Mac
    assert tones[0].started and link.sent[-2:] == ["Z:1", "M:0"]
    app.on_key("\x01")                               # Ctrl-A: back to the Nano
    assert tones[0].stopped and app.mac_tone is None
    assert link.sent[-2:] == ["Z:0", "M:1"]


def test_missing_audio_packages_falls_back_to_nano():
    app, link, out, tones = make(fail=ImportError("no sounddevice"))
    app.on_keyer_line("V:remkey 0.5.0 client")
    assert "pip install -e '.[sidetone]'" in out.text
    assert app.mac_tone is None and "M:0" not in link.sent


def test_keyer_unplugged_releases_tone():
    from remkey.serial_link import LOST

    app, link, out, tones = make()
    app.on_keyer_line("V:remkey 0.5.0 client")
    app.on_keyer_line("Y:1")
    app.on_keyer_line(LOST)
    assert tones[0].keys[-1] is False


# ---------------------------------------------------------------- tone generator
np = pytest.importorskip("numpy")


def test_tonegen_edges_and_level():
    from remkey.sidetone import ToneGen

    sr = 48000
    g = ToneGen(600, 0.5, sr, rise_ms=5)
    assert not g.render(256).any()                   # silent while key up
    g.key(True)
    on = np.concatenate([g.render(128) for _ in range(20)])
    rise = int(0.005 * sr)
    assert abs(on[:rise // 4]).max() < 0.1           # starts soft, no click
    assert abs(on[rise:]).max() == pytest.approx(0.5, abs=0.01)
    # pitch: zero crossings over the steady part
    steady = on[rise:]
    crossings = np.count_nonzero(np.diff(np.signbit(steady)))
    hz = crossings / 2 / (len(steady) / sr)
    assert hz == pytest.approx(600, rel=0.03)
    g.key(False)
    off = np.concatenate([g.render(128) for _ in range(4)])
    assert abs(off[rise + 1:]).max() == 0.0           # fully quiet after the fall
    assert abs(off[:8]).max() > 0.3                   # but falls smoothly, not cut


def test_tonegen_phase_is_continuous_across_blocks():
    from remkey.sidetone import ToneGen

    sr = 48000
    g = ToneGen(700, 1.0, sr, rise_ms=1)
    g.key(True)
    g.render(480)
    a = g.render(100)
    b = g.render(100)
    step = 2 * math.pi * 700 / sr
    assert abs(b[0] - a[-1]) < step * 1.01            # no jump at the block boundary


def test_tonegen_stuck_key_goes_quiet(monkeypatch):
    from remkey import sidetone

    g = sidetone.ToneGen(600, 0.5, 48000)
    t = [1000.0]
    monkeypatch.setattr(sidetone.time, "monotonic", lambda: t[0])
    g.key(True)
    assert g.render(480).any()
    t[0] += sidetone.STUCK_S + 0.1
    g.render(48000)
    assert not g.render(480).any()


def test_mac_tone_is_the_default_and_dry_run_is_quiet():
    assert ClientConfig(secret=SECRET).mac_sidetone is True
    app, link, out, tones = make()
    app.on_keyer_line("V:remkey fake")               # what --dry-run's fake keyer says
    assert not tones and "needs travel keyer firmware" not in out.text
