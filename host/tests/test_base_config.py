"""The base Nano's E220 configuration lines (C:...)."""

from test_sensors import hub


def test_config_error_then_recovered(tmp_path):
    h, _ = hub(tmp_path)
    h.on_line("C:ERR read config: Save mode returned not recognized!")
    assert h.base_config_ok is False
    assert any(a["level"] == "warn" and "keeps receiving" in a["msg"] for a in h.alerts)
    h.on_line("C:ok ch=77 freq_khz=927125")
    assert h.base_config_ok is True
    assert any("configuration read on a retry" in a["msg"] for a in h.alerts)


def test_first_write_is_not_an_error(tmp_path):
    h, _ = hub(tmp_path)
    h.on_line("C:written")
    h.on_line("C:ok ch=77 freq_khz=927125")
    assert h.base_config_ok is True
    assert not any("E220" in a["msg"] for a in h.alerts)
