"""remkey client: runs on your Mac with the travel keyer plugged in.

    python -m remkey.client --config client.toml

Paddle characters from the travel Nano and anything you type are forwarded to
the station. The PTT button on the Nano (or Ctrl-T) toggles the rig's PTT.

Hotkeys (terminal):
    Ctrl-T  toggle PTT            Esc     abort queued text / tune
    Ctrl-U  tune carrier (needs PTT on; press Esc to stop early)
    Ctrl-F  faster (+1 WPM)       Ctrl-S  slower (-1 WPM)
    Ctrl-G  status / RTT          Ctrl-P  tower PA power, temperatures, ref lock
    Ctrl-K  transverter (Kuhne) status and firmware version
    Ctrl-A  sidetone from the Mac / from the Nano (see mac_sidetone in client.toml)
    Ctrl-V  tower supply voltage/current and measured cable resistance
    Ctrl-Q or Ctrl-C  quit
    Any other printable key is sent as CW; Enter sends a space.
    Type <SK>, <AR>, <BT>, <KN> for prosigns.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
import time

from . import protocol as P
from .config import ClientConfig, load_client
from .serial_link import BACK, LOST, FakeLink, KeyerLink, SerialLink

log = logging.getLogger("remkey.client")

MAC_TONE_FW = (0, 5, 0)   # first travel-keyer firmware that reports key events (Y:1 / Y:0)


def _fw_version(v_line: str) -> tuple[int, ...] | None:
    """'remkey 0.5.0 client' -> (0, 5, 0)."""
    parts = v_line.split()
    if len(parts) < 2:
        return None
    try:
        return tuple(int(x) for x in parts[1].split("."))
    except ValueError:
        return None


def _default_tone_factory(cfg: ClientConfig):
    from .sidetone import MacSidetone

    return MacSidetone(cfg.sidetone_hz, cfg.mac_sidetone_volume, cfg.mac_sidetone_device)


CTRL = {chr(i + 1): chr(ord("A") + i) for i in range(26)}  # '\x14' -> 'T'
ESC = "\x1b"

HOTKEY_HELP = (
    "Ctrl-T PTT | Ctrl-U tune | Esc abort | Ctrl-F/Ctrl-S speed | Ctrl-G status"
    " | Ctrl-P PA | Ctrl-K XV | Ctrl-V supply | Ctrl-A Mac tone | Ctrl-Q quit"
)


class Console:
    """Prints CW inline and events on their own lines."""

    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.col = 0

    def cw(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()
        self.col += len(text)

    def event(self, msg: str) -> None:
        if self.col:
            self.out.write("\n")
            self.col = 0
        self.out.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        self.out.flush()


class ClientApp:
    def __init__(self, cfg: ClientConfig, link: KeyerLink, console: Console | None = None,
                 tone_factory=_default_tone_factory):
        self.cfg = cfg
        self.link = link
        self.console = console or Console()
        self.wpm = cfg.wpm
        self.station_ptt = False
        self.connected = False
        self.rtt_ms: float | None = None
        self.quit = asyncio.Event()
        self.force_quit = asyncio.Event()
        self.releasing = False               # station finishing CW before dropping PTT
        self.ptt_switch_on = False           # latching PTT switch position (B:P / B:R / B:H)
        self.quit_wait_s = 15.0              # longest a quit waits for that
        self.keyer_up = True                 # travel keyer USB present
        self._writer: asyncio.StreamWriter | None = None
        self._typed = ""     # buffer for <PROSIGN> typing
        self.tlm: dict | None = None
        self._tx_peak: tuple | None = None   # (watts or None, mV) peak during this PTT
        self.pwr: dict | None = None
        self._tx_pwr: tuple | None = None    # (lowest V, highest A) during this PTT
        self.tone_factory = tone_factory
        self.mac_tone = None                 # MacSidetone while the Mac is making the sidetone
        self.want_mac_tone = cfg.mac_sidetone
        self.keyer_fw: tuple[int, ...] | None = None
        self._nano_muted = False             # we sent Z:1 + M:0 to this Nano since it booted
        link.set_handler(self.on_keyer_line)
        if hasattr(link, "set_fast_handler"):
            link.set_fast_handler(self._fast_keyer_line)

    # ------------------------------------------------------------ outbound
    def _send(self, msg: dict) -> bool:
        if not self.connected or self._writer is None:
            return False
        try:
            self._writer.write(P.encode(msg))
            return True
        except (ConnectionError, RuntimeError):
            return False

    def send_cw(self, text: str, echo_local: bool = False) -> None:
        text = P.sanitize_cw(text)
        if not text:
            return
        if not self._send({"t": "cw", "text": text}):
            self.console.event(f"NOT SENT (no station link): {text!r}")
            return
        if echo_local:
            self.link.send("T:" + text)
        self.console.cw(text)

    def toggle_ptt(self) -> None:
        # during a release, pressing PTT again keeps the transmitter on
        want = not (self.station_ptt and not self.releasing)
        if not self._send({"t": "ptt", "on": want}):
            self.console.event("PTT ignored: no station link")
            return
        self.console.event(f"PTT -> {'ON' if want else 'off'} (requested)")

    def set_ptt(self, want: bool) -> None:
        """Latching switch: make station PTT follow the switch (no-op if it already does)."""
        if want == (self.station_ptt and not self.releasing):
            return
        if not self._send({"t": "ptt", "on": want}):
            self.console.event("PTT ignored: no station link")
            return
        state = "ON" if want else "off"
        self.console.event(f"PTT switch {state} -> PTT {state} (requested)")

    def set_wpm(self, v: int, tell_keyer: bool = True) -> None:
        self.wpm = max(5, min(50, v))
        if tell_keyer:
            self.link.send(f"W:{self.wpm}")
        self._send({"t": "wpm", "v": self.wpm})
        self.console.event(f"{self.wpm} WPM")

    def abort(self) -> None:
        self.link.send("X")
        self._send({"t": "abort"})
        self.console.event("abort")

    def tune(self) -> None:
        if not self.station_ptt:
            self.console.event("tune needs PTT on (Ctrl-T or the PTT button first)")
            return
        if self._send({"t": "tune", "ms": self.cfg.tune_ms}):
            self.console.event(f"tune {self.cfg.tune_ms / 1000:.1f} s (Esc to stop)")

    def status(self) -> None:
        rtt = f"{self.rtt_ms:.0f} ms" if self.rtt_ms is not None else "n/a"
        link = "connected" if self.connected else "DISCONNECTED"
        keyer = "" if self.keyer_up else " | travel keyer DISCONNECTED"
        self.console.event(
            f"station {link} | PTT {'ON' if self.station_ptt else 'off'} | {self.wpm} WPM | RTT {rtt}"
            + keyer
        )
        if self.tlm:
            self.console.event(self.tlm_line(self.tlm))
        if self.pwr and self.pwr.get("ok"):
            self.console.event(self.pwr_line(self.pwr))

    @staticmethod
    def pwr_line(m: dict) -> str:
        if m.get("at") == "base":
            parts = [f"supply at tower base: {m['v_avg']:.2f} V (min {m['v_min']:.2f})",
                     f"{m['i_avg']:.2f} A (peak {m['i_max']:.2f})"]
            if isinstance(m.get("top_v"), (int, float)):
                parts.append(f"top {m['top_v']:.2f} V, cable drop {m['drop_v']:.2f} V")
            if isinstance(m.get("box_temp_c"), (int, float)):
                parts.append(f"{m.get('box_temp_name') or 'box'} {m['box_temp_c']:.1f} C")
            if m.get("box_loss_pct"):
                parts.append(f"link loss {m['box_loss_pct']}%")
            return " | ".join(parts)
        return (f"tower supply: {m['v_avg']:.2f} V (min {m['v_min']:.2f}) | {m['i_avg']:.2f} A"
                f" (peak {m['i_max']:.2f}) | {m['drop_v']:.2f} V below the {m['base_v']:.2f} V supply")

    def show_pwr_detail(self, m: dict) -> None:
        if m.get("none"):
            self.console.event("no tower supply readings yet")
            return
        if not m.get("ok"):
            where = "tower-base" if m.get("at") == "base" else "tower-top"
            self.console.event(f"{where} supply monitor (INA226) is not answering")
            return
        self.console.event(self.pwr_line(m) + f" ({m.get('age_s')} s old)")
        fit = m.get("fit")
        if not fit and not m.get("fit_possible", True):
            self.console.event("   cable resistance: needs a supply monitor in the tower-top box too"
                               " (remtlm PWR_ENABLE 1)")
            return
        if not fit:
            n = m.get("fit_points", 0)
            self.console.event(f"   cable resistance: not enough data yet ({n} readings; needs 20+"
                               " spanning at least 0.5 A, so transmit for a while)")
            return
        self.console.event(
            f"   cable loop resistance {fit['r_ohm'] * 1000:.0f} mOhm from {fit['n']} readings"
            f" ({fit['i_lo']:.2f}-{fit['i_hi']:.2f} A, fit rms {fit['rms_mv']:.0f} mV)")
        self.console.event(
            f"   {fit['verdict']} ({fit['expected_r'] * 1000:.0f} mOhm for"
            f" 2 x {fit['one_way_ft']:.0f} ft at 20 C)")
        where = "measured" if m.get("at") == "base" else "holding"
        self.console.event(
            f"   supply {where} {m['base_v'] if m.get('at') == 'base' else fit['v_source']:.2f} V"
            f" at the base; cable drop is {fit['r_ohm'] * m['i_avg']:.2f} V now,"
            f" {fit['r_ohm'] * m['i_max']:.2f} V at {m['i_max']:.2f} A")

    @staticmethod
    def _power(w, mv) -> str:
        return f"{w:.1f} W" if isinstance(w, (int, float)) else f"{mv} mV"

    def tlm_line(self, m: dict) -> str:
        names = m.get("temp_names") or ["probe 1", "probe 2"]
        parts = [
            f"PA peak {self._power(m.get('pa_pk_w'), m.get('pa_pk_mv'))}"
            f" avg {self._power(m.get('pa_avg_w'), m.get('pa_avg_mv'))}",
            f"XV {self._power(m.get('xv_pk_w'), m.get('xv_pk_mv'))}",
        ]
        for name, temp in zip(names[:2], (m.get("temp_c"), m.get("temp2_c")), strict=False):
            if isinstance(temp, (int, float)):
                parts.append(f"{name} {temp:.1f} C")
        lock = m.get("lock")
        if lock is not None:
            parts.append("ref locked" if lock else "ref UNLOCKED")
        parts.append(f"link loss {m.get('loss_pct', 0)}%")
        if m.get("stale"):
            parts.append(f"STALE ({m.get('age_s')} s old)")
        return "tower: " + " | ".join(parts)

    def show_tlm(self) -> None:
        if not self._send({"t": "tlmq"}):
            if self.tlm:
                self.console.event(self.tlm_line(self.tlm) + " (cached)")
            else:
                self.console.event("no tower telemetry yet")

    # ------------------------------------------------------------ Mac sidetone
    def _start_mac_tone(self) -> bool:
        if self.mac_tone is not None:
            return True
        try:
            tone = self.tone_factory(self.cfg)
            tone.start()
        except ImportError:
            self.console.event("Mac sidetone needs the audio packages:"
                               " .venv/bin/pip install -e '.[sidetone]'")
            return False
        except Exception as exc:  # noqa: BLE001  (PortAudio errors, bad device name)
            self.console.event(f"Mac sidetone: can't open the audio output ({exc})")
            return False
        self.mac_tone = tone
        lat = getattr(tone, "latency_ms", None)
        name = getattr(tone, "device_name", "")
        extra = f", {name}" if name else ""
        extra += f", audio latency {lat:.0f} ms" if isinstance(lat, (int, float)) else ""
        self.console.event(f"sidetone from the Mac ({self.cfg.sidetone_hz} Hz{extra})")
        if "airpods" in name.lower() or "bluetooth" in name.lower():
            self.console.event("   (Bluetooth: the tone runs about 150-250 ms behind the paddle)")
        return True

    def _fast_keyer_line(self, line: str) -> bool:
        """Serial reader thread: key events go straight to the tone, skipping the event loop."""
        if line == "Y:1" or line == "Y:0":
            tone = self.mac_tone
            if tone is not None:
                tone.key(line == "Y:1")
            return True
        return False

    def _stop_mac_tone(self) -> None:
        if self.mac_tone is not None:
            self.mac_tone.stop()
            self.mac_tone = None

    def _apply_sidetone(self) -> None:
        """Tell the travel keyer where the sidetone comes from (after its V: reply)."""
        fw_ok = self.keyer_fw is not None and self.keyer_fw >= MAC_TONE_FW
        if self.want_mac_tone and self.keyer_fw is None:
            return                           # no version known (--dry-run): leave the Nano alone
        if self.want_mac_tone and not fw_ok:
            have = ".".join(map(str, self.keyer_fw)) if self.keyer_fw else "unknown"
            self.console.event(f"!! Mac sidetone needs travel keyer firmware 0.5.0 or later"
                               f" (it has {have}); reflash it. Sidetone stays on the Nano.")
            self._stop_mac_tone()
            return
        if self.want_mac_tone and self._start_mac_tone():
            self.link.send("Z:1")
            self.link.send("M:0")            # one tone, not two
            self._nano_muted = True
            return
        self.want_mac_tone = False
        self._stop_mac_tone()
        if self._nano_muted:                 # a freshly booted Nano is already Z:0 M:1
            self.link.send("Z:0")
            self.link.send("M:1")
            self._nano_muted = False

    def toggle_mac_tone(self) -> None:
        self.want_mac_tone = not self.want_mac_tone
        if not self.want_mac_tone:
            self.console.event("sidetone from the Nano")
        self._apply_sidetone()

    # ------------------------------------------------------------ keyer events
    def _init_keyer(self) -> None:
        self.link.send(f"W:{self.wpm}")
        self.link.send(f"F:{self.cfg.sidetone_hz}")
        self.link.send("V")

    def _keyer_lost(self) -> None:
        """Travel keyer unplugged: the PTT button is gone, so release PTT gracefully."""
        self.keyer_up = False
        self.keyer_fw = None
        self._nano_muted = False             # it reboots to its defaults when it comes back
        if self.mac_tone is not None:
            self.mac_tone.key(False)         # don't leave a tone stuck on
        self.ptt_switch_on = False           # unknown now; the keyer reports B:H when it's back
        if self.station_ptt and not self.releasing:
            self._send({"t": "ptt", "on": False})
            self.console.event("!! travel keyer disconnected - releasing PTT"
                               " (queued CW is still sent; Ctrl-T to transmit again)")
        else:
            self.console.event("!! travel keyer disconnected - waiting for it to come back")

    def _keyer_back(self) -> None:
        self.keyer_up = True
        self._init_keyer()
        self.link.send(f"L:{1 if self.station_ptt else 0}")
        self.console.event("travel keyer reconnected")

    def on_keyer_line(self, line: str) -> None:
        if line == LOST:
            self._keyer_lost()
        elif line == BACK:
            self._keyer_back()
        elif line.startswith("K:"):
            ch = line[2:]
            if self.connected:
                # paddle chars are already heard on the local sidetone: no echo
                self.send_cw(ch if ch else " ")
            else:
                self.console.event(f"paddle {ch!r} dropped: no station link")
        elif line == "B:P":
            if self.cfg.ptt_switch == "latching":
                self.ptt_switch_on = True
                self.set_ptt(True)
            else:
                self.toggle_ptt()
        elif line == "B:R":
            if self.cfg.ptt_switch == "latching":
                self.ptt_switch_on = False
                self.set_ptt(False)
        elif line == "B:H":
            if self.cfg.ptt_switch == "latching":
                self.ptt_switch_on = True
                self.console.event("PTT switch is ON at startup - PTT stays off."
                                   " Turn the switch off, then on, to transmit.")
        elif line.startswith("W:"):
            try:
                self.set_wpm(int(line[2:]), tell_keyer=False)
            except ValueError:
                pass
        elif line == "Y:1" or line == "Y:0":
            if self.mac_tone is not None:
                self.mac_tone.key(line == "Y:1")
        elif line.startswith("V:"):
            self.console.event(f"travel keyer: {line[2:]}")
            self.keyer_fw = _fw_version(line[2:])
            self._apply_sidetone()
        elif line.startswith("E:"):
            self.console.event(f"travel keyer error: {line}")

    # ------------------------------------------------------------ keyboard
    def on_key(self, ch: str) -> None:
        if ch == ESC:
            self._typed = ""
            self.abort()
            return
        if ch in CTRL and ch not in ("\r", "\n", "\t", "\x7f", "\x08"):
            key = CTRL[ch]
            if key == "T":
                self.toggle_ptt()
            elif key == "U":
                self.tune()
            elif key == "F":
                self.set_wpm(self.wpm + 1)
            elif key == "S":
                self.set_wpm(self.wpm - 1)
            elif key == "G":
                self.status()
            elif key == "P":
                self.show_tlm()
            elif key == "A":
                self.toggle_mac_tone()
            elif key == "K":
                if not self._send({"t": "xvq"}):
                    self.console.event("transverter status needs the station link")
            elif key == "V":
                if not self._send({"t": "pwrq"}):
                    if self.pwr:
                        self.console.event(self.pwr_line(self.pwr) + " (cached)")
                    else:
                        self.console.event("tower supply needs the station link")
            elif key in ("Q", "C"):
                if self.quit.is_set():
                    self.force_quit.set()        # second Ctrl-Q: don't wait for the release
                self.quit.set()
            return
        if ch in ("\r", "\n"):
            ch = " "
        if ch in ("\x7f", "\x08"):
            return  # can't unsend
        # hold <...> sequences until closed so prosigns go out as one unit
        if self._typed or ch == "<":
            self._typed += ch
            if ch == ">" or len(self._typed) > 5:
                text, self._typed = self._typed, ""
                self.send_cw(text, echo_local=self.cfg.echo_typed)
            return
        self.send_cw(ch, echo_local=self.cfg.echo_typed)

    # ------------------------------------------------------------ network
    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        hello = P.decode(await asyncio.wait_for(reader.readline(), timeout=10))
        if hello.get("t") == "err":
            raise ConnectionError(hello.get("msg"))
        if hello.get("t") != "hello":
            raise ConnectionError("unexpected greeting")
        writer.write(P.encode({"t": "auth", "mac": P.compute_mac(self.cfg.secret, hello["nonce"])}))
        await writer.drain()
        ok = P.decode(await asyncio.wait_for(reader.readline(), timeout=10))
        if ok.get("t") != "ok":
            raise ConnectionError(ok.get("msg", "auth rejected"))

        self._writer = writer
        self.connected = True
        self.console.event(f"connected to station {self.cfg.station_host}:{self.cfg.station_port}")
        self._send({"t": "wpm", "v": self.wpm})
        hb = asyncio.create_task(self._heartbeat())
        try:
            while True:                       # ended by cancel (quit) or disconnect
                line = await reader.readline()
                if not line:
                    raise ConnectionError("station closed the connection")
                self._on_station(P.decode(line))
        finally:
            hb.cancel()

    async def _heartbeat(self) -> None:
        while True:
            self._send({"t": "hb", "ts": time.monotonic()})
            if self._writer:
                try:
                    await self._writer.drain()
                except (ConnectionError, RuntimeError):
                    return
            await asyncio.sleep(self.cfg.heartbeat_s)

    def _on_station(self, msg: dict) -> None:
        t = msg.get("t")
        if t == "state":
            was = self.station_ptt
            was_rel = self.releasing
            self.station_ptt = bool(msg.get("ptt"))
            self.releasing = bool(msg.get("releasing")) and self.station_ptt
            self.link.send(f"L:{1 if self.station_ptt else 0}")
            if self.releasing and not was_rel:
                hang = msg.get("hang_ms", 2000) / 1000
                self.console.event(f"STATION PTT releasing: finishing queued CW, then {hang:g} s"
                                   " (PTT again to stay on, Esc to stop now)")
            if was != self.station_ptt:
                self.console.event(f"STATION PTT {'ON' if self.station_ptt else 'off'}")
                if not self.station_ptt and self.ptt_switch_on:
                    self._switch_still_on()
                if self.station_ptt:
                    self._tx_peak = None
                    self._tx_pwr = None
                else:
                    self._report_tx()
        elif t == "hb":
            ts = msg.get("ts")
            if isinstance(ts, (int, float)):
                self.rtt_ms = (time.monotonic() - ts) * 1000
        elif t == "drained":
            pass
        elif t == "tlm":
            self.tlm = msg
            if self.station_ptt:
                w, mv = msg.get("pa_pk_w"), msg.get("pa_pk_mv", 0)
                if self._tx_peak is None or mv > self._tx_peak[1]:
                    self._tx_peak = (w, mv)
            if "age_s" in msg:          # reply to Ctrl-P
                self.console.event(self.tlm_line(msg))
                if self.pwr and self.pwr.get("ok"):
                    self.console.event(self.pwr_line(self.pwr))
        elif t == "pwr":
            if msg.get("query"):
                self.show_pwr_detail(msg)
            if msg.get("none"):
                return
            self.pwr = msg
            if self.station_ptt and msg.get("ok"):
                v, i = msg["v_min"], msg["i_max"]
                if self._tx_pwr is None:
                    self._tx_pwr = (v, i)
                else:
                    self._tx_pwr = (min(v, self._tx_pwr[0]), max(i, self._tx_pwr[1]))
        elif t == "xvstat":
            if msg.get("query"):
                if msg.get("version"):
                    self.console.event("transverter firmware: " + msg["version"].replace("\n", " / "))
                if msg.get("text"):
                    self.console.event(f"transverter status ({msg.get('age_s')} s old):")
                    for ln in msg["text"].splitlines():
                        self.console.event("   " + ln)
                else:
                    self.console.event("no transverter status received yet")
        elif t == "alert":
            mark = "!!" if msg.get("level") == "warn" else "--"
            self.console.event(f"{mark} {msg.get('msg')}")
        elif t == "wdog":
            self.console.event(f"SAFETY STOP: {msg.get('why')}")
        elif t in ("log", "err"):
            self.console.event(f"station: {msg.get('msg')}")

    def _report_tx(self) -> None:
        parts = []
        if self._tx_peak is not None:
            w, mv = self._tx_peak
            parts.append(f"PA peak {self._power(w, mv)}")
        if self._tx_pwr is not None:
            v, i = self._tx_pwr
            parts.append(f"supply min {v:.2f} V, peak {i:.2f} A")
        if parts:
            self.console.event("last TX: " + " | ".join(parts))
        self._tx_peak = None
        self._tx_pwr = None

    async def _release_before_quit(self, writer: asyncio.StreamWriter, sess: asyncio.Task) -> None:
        """Quitting with PTT on: let the station finish sending and drop PTT itself."""
        if not self.releasing:
            self._send({"t": "ptt", "on": False})
        self.console.event("waiting for the station to finish sending and release PTT"
                           " (Ctrl-Q again to quit now)")
        try:
            await writer.drain()
        except (ConnectionError, RuntimeError):
            return
        loop = asyncio.get_running_loop()
        end = loop.time() + self.quit_wait_s
        while (self.station_ptt and not self.force_quit.is_set() and not sess.done()
               and loop.time() < end):
            await asyncio.sleep(0.05)

    def _switch_still_on(self) -> None:
        if self.cfg.ptt_switch == "latching":
            self.console.event("!! PTT switch is still ON but station PTT is off."
                               " Turn the switch off, then on, to transmit again.")

    def _on_disconnect(self) -> None:
        self.connected = False
        self._writer = None
        if self.station_ptt:
            self.console.event("link lost - station drops PTT on its own")
            if self.ptt_switch_on:
                self._switch_still_on()
        self.station_ptt = False
        self.releasing = False
        self.link.send("L:0")

    async def run(self) -> None:
        self._init_keyer()
        while not self.quit.is_set():
            writer = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.cfg.station_host, self.cfg.station_port, limit=P.MAX_LINE),
                    timeout=10,
                )
                sess = asyncio.create_task(self._session(reader, writer))
                quit_wait = asyncio.create_task(self.quit.wait())
                done, _ = await asyncio.wait({sess, quit_wait}, return_when=asyncio.FIRST_COMPLETED)
                quit_wait.cancel()
                if sess in done:
                    sess.result()   # re-raise the disconnect reason
                else:
                    if self.station_ptt and self.connected:
                        await self._release_before_quit(writer, sess)
                    sess.cancel()
            except (TimeoutError, OSError, ConnectionError, ValueError) as exc:
                self.console.event(f"station link: {str(exc) or type(exc).__name__}")
            finally:
                if writer is not None:
                    writer.close()
                self._on_disconnect()
            if not self.quit.is_set():
                try:
                    await asyncio.wait_for(self.quit.wait(), timeout=self.cfg.reconnect_s)
                except TimeoutError:
                    pass


# ---------------------------------------------------------------- terminal
class RawTerminal:
    """Single-key input without echo; keeps output post-processing so print() works."""

    def __init__(self) -> None:
        import termios

        self.termios = termios
        self.fd = sys.stdin.fileno()
        self.saved = termios.tcgetattr(self.fd)

    def __enter__(self):
        t = self.termios
        attrs = t.tcgetattr(self.fd)
        attrs[0] &= ~(t.IXON | t.ICRNL)                   # iflag: let Ctrl-S/Q through, keep CR
        attrs[3] &= ~(t.ICANON | t.ECHO | t.ISIG | t.IEXTEN)  # lflag
        attrs[6][t.VMIN] = 1
        attrs[6][t.VTIME] = 0
        t.tcsetattr(self.fd, t.TCSANOW, attrs)
        return self

    def __exit__(self, *exc):
        self.termios.tcsetattr(self.fd, self.termios.TCSADRAIN, self.saved)


def _keyboard_thread(loop: asyncio.AbstractEventLoop, app: ClientApp) -> None:
    import os

    fd = sys.stdin.fileno()
    while not app.quit.is_set():
        try:
            data = os.read(fd, 32)
        except OSError:
            break
        if not data:
            break
        for ch in data.decode("utf-8", errors="ignore"):
            loop.call_soon_threadsafe(app.on_key, ch)


async def _amain(cfg: ClientConfig, dry_run: bool, keyboard: bool) -> None:
    loop = asyncio.get_running_loop()
    link: KeyerLink = FakeLink() if dry_run else SerialLink(cfg.keyer_port, cfg.keyer_baud, loop)
    app = ClientApp(cfg, link)
    app.console.event("remkey client - " + HOTKEY_HELP)
    if keyboard:
        threading.Thread(target=_keyboard_thread, args=(loop, app), daemon=True).start()
    try:
        await app.run()
    finally:
        app._stop_mac_tone()
        link.send("L:0")
        link.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="remkey client")
    ap.add_argument("--config", default="client.toml")
    ap.add_argument("--dry-run", action="store_true", help="no travel Nano attached (keyboard CW only)")
    ap.add_argument("--no-keyboard", action="store_true", help="paddle only; don't capture the terminal")
    args = ap.parse_args(argv)
    cfg = load_client(args.config)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    keyboard = not args.no_keyboard and sys.stdin.isatty()
    if keyboard:
        try:
            term = RawTerminal()
        except Exception:  # noqa: BLE001  (Windows has no termios)
            keyboard = False
    if keyboard:
        with term:
            asyncio.run(_amain(cfg, args.dry_run, True))
    else:
        try:
            asyncio.run(_amain(cfg, args.dry_run, False))
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
