"""SerialLink reports a lost port, re-opens it, and reports it back."""

import asyncio

from remkey.serial_link import BACK, LOST, SerialLink


class FakePort:
    def __init__(self, ports, name):
        self.ports, self.name = ports, name
        self.rx = []
        self.tx = b""
        self.dead = False

    def reset_input_buffer(self):
        pass

    def read(self, n):
        if self.dead:
            raise OSError("device disconnected")
        return self.rx.pop(0) if self.rx else b""

    def write(self, data):
        if self.dead:
            raise OSError("device disconnected")
        self.tx += data

    def close(self):
        self.dead = True


async def test_lost_and_back():
    plugged = {"yes": True}
    opened = []

    def opener(port, baud, timeout):
        if not plugged["yes"]:
            raise OSError("no such port")
        p = FakePort(None, port)
        opened.append(p)
        return p

    lines = []
    link = SerialLink("COM9", loop=asyncio.get_running_loop(), opener=opener,
                      retry_s=0.05, boot_s=0)
    link.set_handler(lines.append)
    opened[0].rx.append(b"V:remkey 0.4.1 station\n")

    async def until(cond):
        for _ in range(200):
            if cond():
                return
            await asyncio.sleep(0.01)
        raise AssertionError(lines)

    await until(lambda: "V:remkey 0.4.1 station" in lines)
    plugged["yes"] = False
    opened[0].dead = True
    await until(lambda: LOST in lines)
    link.send("H")                        # dropped quietly while unplugged
    assert not link.up
    await asyncio.sleep(0.15)
    assert len(opened) == 1               # retries failed
    plugged["yes"] = True
    await until(lambda: BACK in lines)
    assert lines.count(LOST) == 1 and link.up
    link.send("P:0")
    assert opened[-1].tx == b"P:0\n"
    link.close()


async def test_keep_boot_passes_the_startup_report():
    """The telemetry port keeps what the Nano prints right after the reset (its V: and C: lines)."""
    flushed = []

    class Port(FakePort):
        def reset_input_buffer(self):
            flushed.append(True)
            self.rx.clear()

    port = Port(None, "COM14")
    port.rx.append(b"V:remtlm 0.4.0 base\nC:ok ch=77 freq_khz=927125\n")
    lines = []
    link = SerialLink("COM14", loop=asyncio.get_running_loop(), opener=lambda *a, **k: port,
                      boot_s=0, keep_boot=True)
    link.set_handler(lines.append)
    for _ in range(200):
        if "C:ok ch=77 freq_khz=927125" in lines:
            break
        await asyncio.sleep(0.01)
    link.close()
    assert lines[:2] == ["V:remtlm 0.4.0 base", "C:ok ch=77 freq_khz=927125"] and not flushed


class PyserialLikePort(FakePort):
    """read(n) behaves like pyserial: it waits until n bytes are there or the timeout passes."""

    def __init__(self, timeout):
        super().__init__(None, "cu.usbserial")
        self.buf = b""
        self.timeout = timeout

    @property
    def in_waiting(self):
        return len(self.buf)

    def read(self, n):
        import time

        end = time.monotonic() + self.timeout
        while len(self.buf) < n and time.monotonic() < end:
            time.sleep(0.001)
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


async def test_short_lines_are_delivered_at_once_not_batched():
    """Y:1 / Y:0 must arrive when sent: a 0.5 s read timeout must not hold them back."""
    import time

    port = PyserialLikePort(timeout=0.5)
    fast, lines = [], []
    link = SerialLink("cu.usbserial", loop=asyncio.get_running_loop(), opener=lambda *a, **k: port,
                      boot_s=0)
    link.set_handler(lines.append)
    link.set_fast_handler(lambda ln: ln.startswith("Y:") and (fast.append((ln, time.monotonic())) or True))
    await asyncio.sleep(0.05)
    t0 = time.monotonic()
    port.buf += b"Y:1\r\n"
    await asyncio.sleep(0.06)
    port.buf += b"Y:0\r\nK:E\r\n"
    for _ in range(100):
        if "K:E" in lines:
            break
        await asyncio.sleep(0.01)
    link.close()
    assert [ln for ln, _ in fast] == ["Y:1", "Y:0"]
    assert lines == ["K:E"]                       # key events don't also go through the loop
    assert fast[0][1] - t0 < 0.03
    gap = fast[1][1] - fast[0][1]
    assert 0.04 < gap < 0.09, gap                 # the element length survives
