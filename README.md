# remkey — remote paddle CW for the IC-7610 (or any rig with a KEY jack)

[![CI](https://github.com/rusk2ua/remkey/actions/workflows/ci.yml/badge.svg)](https://github.com/rusk2ua/remkey/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> **Status:** the software is complete and tested in CI (simulation, end-to-end network tests, and firmware builds for every Nano image), and it now runs end to end on the author's station (Oct 2026): a Mac paddle over Tailscale keys the IC-7610 and its tower-mounted 10 GHz transverter, with graceful PTT release and every safety stop checked. The tower telemetry (remtlm) has not yet run on real hardware. Sections 7 and 9 have the first-power-up checklists. Reports from real stations are very welcome.

Send CW with your own paddle from anywhere, with an instant local sidetone, and have the shack re-key it with perfect timing. Remote PTT (the TRANSMIT button) included.

remkey is built for a station where:

- A Windows PC in the shack already runs N1MM+, rig control and rotator control, and you reach it with AnyDesk.
- The 7610 drives a tower-mounted 10 GHz transverter through its SEND line, so PTT is manual and keying is CW.
- You travel with a Mac and want to use a real paddle.

It is two Arduino Nanos running the same sketch, plus a small Python bridge. Optional extra Nanos (**remtlm**, section 9) bring tower-top PA power, temperatures, reference lock and Kuhne transverter status, plus the tower supply's voltage and current from a box at the tower base, into the radio room over a LoRa link.

**Quick start:** wire and flash the Nanos (sections 1–3), run the station service on the shack PC (section 4), pick a network path (section 5), and run the client on your Mac (section 6). Do the bench test (section 7) before connecting anything to the tower. For a step-by-step checklist from ordering parts to a hardened station, see [docs/build-plan.md](docs/build-plan.md).


## How remkey works

![remkey block diagram: paddle and client Nano at the travel end, characters over the internet, station service and station Nano keying the IC-7610 in the shack](docs/img/remkey-block-diagram.svg)

**In one paragraph:** remkey lets you send CW with your own paddle, from anywhere with an internet connection, through the radio in your shack. A keyer at your end turns your paddle into characters, the characters cross the internet, and a second keyer in the shack sends them to the radio with perfect timing. You hear your own sidetone instantly, and the radio's real sidetone comes back in the receive audio a moment later.

**1. At the travel end, you hear yourself instantly.** The paddle and a PTT switch plug into an Arduino Nano that is an ordinary iambic keyer with its own sidetone, so there is no delay at all in what you hear. As you send, it decodes each character and passes it over USB to the remkey client on the Mac. The client also lets you type CW from the keyboard, has hotkeys for PTT, speed and a tune carrier, and shows tower readings.

**2. Only characters cross the network.** Sending raw key-down and key-up events over the internet doesn't work: network jitter stretches and chops the elements. remkey sends whole characters instead, along with PTT commands and a heartbeat every second, over an authenticated TCP connection (normally inside a Tailscale tunnel). Jitter can delay a character, but it can never distort one.

**3. The shack re-times them perfectly.** The station service on the shack PC checks the client's login and watches the heartbeat. It hands each character to a second Nano, which keys the IC-7610's KEY jack and SEND (PTT) line through optocouplers with exact timing. The SEND line in turn keys the 10 GHz transverter and PA on the tower. The radio runs about one character behind you, which is under a second at normal speeds.

**Feedback.** When the station has actually turned PTT on, the client's PTT LED lights. The receive audio, including the radio's own sidetone, comes back by AnyDesk, so you can confirm what really went out.

**Safety.** If the connection closes, the heartbeat stops for 3 s, or the shack PC or its USB link hangs (the station Nano has its own 3 s watchdog), PTT drops and any queued CW is thrown away at once. Characters sent while the link is down are dropped, not saved, so stale CW never goes out minutes later. N1MM+, rig control and rotator control keep running on the shack PC as before; remkey only adds the keying path.

The same picture as plain text:

```
  TRAVEL END (Mac)                                         SHACK (Windows PC)
 ┌───────────────────────┐                               ┌─────────────────────────────┐
 │ paddle ─┐             │                               │                             │
 │ PTT btn ┼─► CLIENT    │ USB  remkey.client   TCP/JSON │ remkey.station   USB        │
 │ speaker◄┘   Nano      ├────► (Python)  ─────────────────► (Python)  ──────► STATION │
 │  (local sidetone,     │      keyboard CW,  internet   │  auth, heartbeat,  Nano     │
 │   decodes paddle      │      hotkeys       (port-fwd  │  safety-off on     │        │
 │   to characters)      │                   or Tailscale│  link loss         │        │
 └───────────────────────┘                     tunnel)   │       opto ─► KEY jack      │
                                                         │       opto ─► PTT/SEND      │
                                                         │  N1MM+ / SO2R+ untouched    │
                                                         └─────────────────────────────┘
```

## Why it works this way

Sending raw key-down/key-up events across the internet doesn't work: network jitter stretches and chops your dits and dahs. remkey splits the job instead:

1. **At your end,** the client Nano is a normal iambic keyer with its own sidetone. You hear yourself with zero latency. It decodes each character you send and reports it over USB, for example `K:C`.
2. **Characters** cross the network, not element timing.
3. **At the shack,** the station Nano re-sends each character with exact timing on an optocoupler across the 7610's KEY line.

The radio transmits each character roughly one character-time after you send it. That's under a second at 15–20 WPM, which doesn't matter on 10 GHz. You still hear the radio's real sidetone in the remote audio stream (delayed), so you can confirm what actually went out.

Anything the decoder doesn't recognize, such as SK or a fumbled character, is passed through as a raw element pattern like `{...-.-}`. The station sends it element-for-element, so nothing is lost or "corrected."

**Long dash strings (antenna peaking).** Hold the dah paddle and the far end hears zeros: once a 6th dah follows five, the client sends those five as `0` and keeps going, so the station starts sending about one group (~1.3 s at 18 WPM) after you start, rather than after you stop. When you let go, the leftover dashes go out as an ordinary character (T, M, O).

## Contents

```
firmware/remkey/remkey.ino     Nano sketch (both roles)
firmware/remkey/config.h       role, pins, defaults
firmware/platformio.ini        optional PlatformIO/VS Code build
firmware/remtlm/               tower telemetry over LoRa (tower, psu + base roles), section 9
host/remkey/station.py         shack service (Windows)
host/remkey/client.py          travel client (macOS; Linux works too)
host/remkey/protocol.py        network protocol, CW text sanitizer
host/remkey/telemetry.py       remtlm packet parsing, calibration, link statistics
host/remkey/tlmview.py         bench viewer for calibrating the PA power sense
host/remkey/powerstats.py      tower supply statistics from the CSV log; suggested alert limits
host/remkey/e220.py            read or program an E220 LoRa module through a USB serial adapter
host/remkey/dashboard.py       telemetry web dashboard served by the station service (section 9)
host/remkey/web/dashboard.html the dashboard page (self-contained: no internet needed)
host/remkey/cloud.py           uploads telemetry snapshots to S3 for the cloud copy (section 9)
cloud/                         CloudFormation template + Mac deploy script for the cloud copy
host/*.example.toml            config templates
host/tests/                    pytest: protocol, end-to-end over localhost, telemetry
tests/firmware_sim/            g++ simulation of the sketch (timing, decoder, watchdog)
.github/workflows/ci.yml       CI: Python on Linux/Windows/macOS, simulation, firmware builds
docs/build-plan.md             phased build checklist, parts to tower installation
docs/serial-commands.md        sending CW by hand from the Serial Monitor
docs/off-the-shelf-env-sensors.md  idea: bought humidity sensors feeding the box-air alerts
CHANGELOG.md                   per-component versions and changes
CONTRIBUTING.md, SECURITY.md   how to run the checks; security model and reporting
```

---

## 1. Hardware

Circuit boards for all three nodes (KiCad, with JLCPCB-ready Gerbers) are in [`hardware/`](hardware/README.md). A bench prototype of the shack and supply-box nodes on ElectroCookie boards is in [`docs/prototype/`](docs/prototype/README.md).

### Parts

| Qty | Part | Notes |
|---|---|---|
| 2 | Arduino Nano (ATmega328P) | Clones are fine. CH340 USB chips need no driver on current macOS or Windows. |
| 2 | PC817 (or 4N25/4N35) optocoupler | Station only: one for KEY, one for PTT |
| 2 | 470 Ω resistor | Opto LED current, about 8 mA with bare PC817s |
| 2 | 220 Ω resistor | Instead of the 470 Ω, with a ready-made 2-channel opto board (its indicator LED drops extra voltage; see Station Nano) |
| 1 | 3.5 mm stereo jack | Client paddle input |
| 1 | Momentary pushbutton/footswitch, or an SPST toggle switch | Client PTT (set `ptt_switch` in `client.toml`) |
| 1 | Piezo sounder or small speaker + 100 µF cap | Client sidetone; or feed a headphone amp |
| 1 | 220 Ω resistor | Sidetone series resistor |
| 1 | 10 kΩ pot (optional) | Client speed knob. Set `USE_SPEED_POT 1`. |
| — | Cables to the 7610 KEY jack and PTT line | Station |

### Client Nano (travel keyer)

![Client Nano schematic](docs/img/client-nano-schematic.svg)

| Nano pin | Connects to | Notes |
|---|---|---|
| D2 | Paddle jack **tip** (dit) | Internal pull-up; the paddle contact closes to GND |
| D3 | Paddle jack **ring** (dah) | Internal pull-up; the paddle contact closes to GND |
| GND | Paddle jack **sleeve**, and the GND side of everything below | Common ground |
| D4 | PTT switch, other side to GND | SPST toggle: `ptt_switch = "latching"`. Momentary button or footswitch: `ptt_switch = "momentary"` (in `client.toml`) |
| D9 | 220 Ω → piezo (+); piezo (−) to GND | Sidetone. Or 220 Ω → 100 µF → small amp/headphone input, with 10 kΩ to GND for level |
| D12 | 1 kΩ → LED anode; LED cathode to GND | Optional. Lights when the **station** confirms PTT is on |
| A0 | 10 kΩ pot wiper; pot ends to 5V and GND | Optional speed knob. Set `USE_SPEED_POT 1` in `config.h` |
| 5V | Top of the speed pot | Only needed with the pot |
| D13 | On-board LED (no wiring) | Flashes with every element you send |
| USB | Mac | Power and serial |

Swap paddles in `config.h` (`SWAP_PADDLES`) instead of rewiring. For building it on an ElectroCookie board, see [the client board layout](docs/prototype/README.md#remkey-client-travel-keyer-board).

**LEDs (both roles):** the on-board LED (D13) flashes with the CW being sent: paddle elements on the client, re-keyed text on the station. `LED_ACTIVE_LOW` in `config.h` sets its polarity. It's 1 by default, for clones whose LED lights on LOW; set it to 0 for a genuine Nano. PTT state goes to an optional external LED on D12 (D12 ── 1 kΩ ── LED ── GND).

### Station Nano (shack)

```
            ┌──────────── PC817 #1 ─────────────┐
D10 ─ 470Ω ─┤1 anode               collector  4 ├── KEY line (tip) ──► 7610 KEY
GND ────────┤2 cathode             emitter    3 ├── KEY ground (sleeve)
            └───────────────────────────────────┘
            ┌──────────── PC817 #2 ─────────────┐
D11 ─ 470Ω ─┤1 anode               collector  4 ├── PTT/SEND-in line ──► 7610
GND ────────┤2 cathode             emitter    3 ├── chassis ground
            └───────────────────────────────────┘
```

The block diagram above shows bare PC817 chips with 470 Ω drive. The schematic below uses a modified ready-made 2-channel PC817 board instead, driven through 220 Ω (details of the modification follow).

![Station Nano schematic with the modified 2-channel PC817 board](docs/img/station-nano-schematic.svg)

| Nano pin | Through | Board terminal | Board output | Goes to |
|---|---|---|---|---|
| D10 (KEY) | 220 Ω | IN1 | V1 | 7610 KEY jack tip, Y-cabled with the SO2R+ keying output |
| D11 (PTT) | 220 Ω | IN2 | V2 | SO2R Box rear RCA **PTT** jack, center pin |
| GND | — | G (input side) | G (output side) | KEY sleeve and RCA shell (radio-side ground; *not* tied to the Nano GND) |

The optocouplers keep the Nano and PC USB ground galvanically separate from the radio, which matters on a station with a tower.

**Ready-made 2-channel PC817 boards** (sold as "817 Module 2 Channel Isolation") need two changes before they'll work here. Each channel has a 3 kΩ chip resistor (marked `302`) on the input side **and another in series with the output**:

- **Input 302:** in series with your own resistor it starves the LED (about 0.4 mA). Remove it and bridge the pads, then drive the LED from the Nano through 220 Ω: about 3 V across the board's input, LED clearly lit.
- **Output 302:** it forms a divider with the radio-side pull-up, so the "closed" output only gets down to about 1.6 V into a footswitch input with a pull-up of a few kΩ. KEY may still work while PTT doesn't. Remove it and bridge the pads; the closed output then reads about 0.1–0.2 V.
- The yellow jumper on each channel ties the output's emitter side to the board ground. Leave it off to keep the radio side fully isolated from the Nano.

With the 302s gone nothing on the output limits current, which is fine for key and PTT inputs (a few mA through the radio's own pull-up). Don't use the outputs to switch anything powered.

**KEY connection.** Both the SO2R+ and the remkey optocoupler are open-collector closures to ground, so they can safely share one line. Either:

- Y-cable the opto output in parallel with the SO2R+ keying output on the rear KEY jack (simplest; N1MM+ keeps working), or
- use the 7610's other key jack, configured for a straight key / external keyer.

Collector goes to the key line (tip), emitter to ground (sleeve). If keying does nothing, reverse it.

**PTT connection.** The opto has to put the *radio* into transmit, just like your TRANSMIT button. Your DC injector stays on the radio's SEND output and keeps working unchanged. Use an input that forces TX:

- **ACC socket SEND line:** on many Icom rigs this pin is bidirectional (it goes low on TX, and grounding it forces TX). Check the IC-7610 full manual's ACC pinout before wiring.
- **Front MIC connector PTT pin:** always a TX input. Check the manual for the pin number.

Do **not** wire the opto to the SEND output that drives your DC injector. That would key the transverter without the radio being in transmit.

**With a YCCC SO2R Box (plus):** the simplest PTT input is the box's rear RCA **PTT** footswitch jack. It keys the transmit-focus radio's PTT through the box's radio cable, so your SEND-driven sequencing works unchanged. (The DB25 is the box's auxiliary connector and has no PTT or key pins.) This is what the author uses, with the KEY opto in parallel with the box's keying output; N1MM+ and a local paddle through the box keep working.

---

## 2. Radio settings (IC-7610)

- **Break-in: OFF while operating remotely.** Then nothing goes up the IF cable unless PTT is on, which matches how you already operate (TRANSMIT first, then key). It also means stray keying with PTT off produces sidetone only.
- The jack the opto keys must be set for a **straight key / external keyer**, not paddles. The station Nano is the keyer.
- Keep the 7610's USB audio codec streaming to the shack PC so you can hear receive audio (and the radio's sidetone) through AnyDesk. See section 6.

---

## 3. Firmware

Build with the Arduino IDE (board **Arduino Nano**; processor "ATmega328P", or "Old Bootloader" for most clones) or with PlatformIO in VS Code.

**Arduino IDE.** Open `firmware/remkey/remkey.ino`. In `config.h`, set

```c
#define REMKEY_ROLE ROLE_CLIENT     // for the travel Nano
#define REMKEY_ROLE ROLE_STATION    // for the shack Nano
```

and upload each.

**PlatformIO:**

```
cd firmware
pio run -e client  -t upload --upload-port /dev/cu.usbserial-110
pio run -e station -t upload --upload-port COM7
```

**Check it.** Open a serial monitor at 115200 baud with line ending set to newline. You should see `V:remkey 0.5.0 client` (or `station`; the number is the firmware version). Type `?` to get a status line. On the client, send a few characters with the paddle and you'll see `K:` lines. On the station, `T:CQ` keys the opto and `P:1` / `P:0` drive PTT.

Station watchdog: with PTT on or text queued, if the Nano hears nothing from the PC for 3 s it drops PTT, flushes text and prints `!:WDOG`. The service sends a heartbeat every second, so this only fires if the service or PC hangs.

The serial command set is documented at the top of `remkey.ino`. For keying a Nano by hand from the Serial Monitor, see [docs/serial-commands.md](docs/serial-commands.md).

---

## 4. Shack PC: station service (Windows)

1. Install Python 3.11+ from python.org (tick "Add to PATH").
2. Install remkey:
   ```
   cd remkey\host
   .\Install-remkey.bat
   ```
   It installs into the same Python that `Start-remkey.bat` (step 6) runs: `host\.venv` if you've made one, otherwise `py`. Use it for every later update too (`git pull`, then `.\Install-remkey.bat`). Installing with a bare `py -m pip ...` while a `.venv` exists puts packages where the station never looks: the code itself still updates, because the install is editable, but new dependencies (like boto3 for the cloud copy) go missing.
3. Configure:
   ```
   py -m remkey.genkey                  (copy the output)
   copy station.example.toml station.toml
   ```
   Edit `station.toml`: paste the secret and set `keyer_port` to the station Nano's COM port (Device Manager → Ports; *not* the SO2R+ or 7610 port).
4. Test without hardware:
   ```
   py -m remkey.station --config station.toml --dry-run
   ```
5. Run for real:
   ```
   py -m remkey.station --config station.toml
   ```
6. To start it automatically, use `host\Start-remkey.bat`. It runs the service from the `host` folder (using `host\.venv` if you made one, otherwise `py`), titles the window "remkey station", and if the service ever stops it leaves the window open with the exit code. Create a Task Scheduler task:
   - **Name:** remkey station. **Trigger:** At log on (your user).
   - **Action:** Start a program. **Program/script:** the full path to `Start-remkey.bat`. **Start in:** the `host` folder.
   - **Turn off console QuickEdit** for your user, once, in a Command Prompt:
     ```
     reg add HKCU\Console /v QuickEdit /t REG_DWORD /d 0 /f
     ```
     With QuickEdit on, a click in the window while it's opening at logon can put it into "Select" mode, which freezes the service until a key is pressed. remkey also turns QuickEdit off itself, but only once Python has started. The registry setting closes that gap.

   To check it, reboot, and before touching the window, connect a client and key PTT. Log lines should appear without pressing anything.

The service logs to the console and `remkey-station.log`. It accepts one client at a time.

---

## 5. Getting from the road to the shack

The client makes one outbound TCP connection. Pick one option; all work with the same software.

### Recommended: Tailscale

Encrypted, nothing exposed on the router, and it works with a VPN such as NordVPN running on the shack PC. Set `listen_host = "127.0.0.1"`, publish the port to your tailnet with `tailscale serve --bg --tcp 7373 tcp://127.0.0.1:7373`, and point `station_host` at the shack PC's Tailscale address. Full setup, including NordVPN coexistence: [docs/remote-access-tailscale-nordvpn.md](docs/remote-access-tailscale-nordvpn.md).

### Option A: router port-forward (free)

- On the Spectrum router, forward **TCP 7373** to the shack PC's LAN IP. Give the PC a DHCP reservation first.
- Windows Defender Firewall: allow inbound TCP 7373 for `python.exe`. Windows usually prompts on first run.
- In `station.toml`, set `listen_host = "0.0.0.0"`.
- In `client.toml`, set `station_host` to your public IP. Check it from the shack PC over AnyDesk if it ever changes.

**Security model:** a challenge-response HMAC with your secret (a fresh nonce every connection, so it can't be replayed), one client at a time, and a CW text whitelist. Traffic isn't encrypted. CW text isn't secret, and the risky operation is PTT, which needs the secret. Use a long generated secret.

### Option B: AnyDesk TCP tunnel (nothing exposed on the router)

This requires an AnyDesk plan that includes TCP tunneling.

1. In `station.toml`, set `listen_host = "127.0.0.1"`.
2. In AnyDesk on the Mac, open the shack PC's entry and choose **TCP tunnel → forward**: local port 7373 → `127.0.0.1:7373` on the remote side.
3. In `client.toml`, set `station_host = "127.0.0.1"`. The tunnel exists only while the AnyDesk session is open.

---

## 6. Mac: client

1. Install Python 3.11+ (`brew install python`), then:
   ```
   cd remkey/host
   python3 -m pip install -e .
   cp client.example.toml client.toml
   ```
   Paste the same secret, and set `station_host`, `station_port` and `keyer_port` (`ls /dev/cu.usbserial-* /dev/cu.usbmodem*`).
2. Run it in a terminal window:
   ```
   python3 -m remkey.client --config client.toml
   ```
   Without the travel Nano you still get keyboard CW: add `--dry-run`.

### Hotkeys

| Key | Action |
|---|---|
| PTT button on the keyer, or **Ctrl-T** | Toggle station PTT (the D12 PTT LED lights when the station confirms). Turning PTT off is a graceful release (see below). Pressing it again during the release keeps PTT on. |
| PTT toggle switch (`ptt_switch = "latching"`) | ON turns station PTT on, OFF is the graceful release. After a safety stop with the switch still ON, turn it off and on again to transmit; a switch left ON when the client starts doesn't key. Ctrl-T still toggles. |
| **Esc** | Abort queued text and any tune carrier. During a release, also drops PTT immediately. |
| **Ctrl-U** | Tune carrier (`tune_ms`, capped by the station). Needs PTT on. |
| **Ctrl-F / Ctrl-S** | Speed +1 / −1 WPM, both ends |
| **Ctrl-G** | Status: link, PTT, WPM, round-trip time (plus tower telemetry if fitted) |
| **Ctrl-P** | Tower: PA power, transverter power, temperatures, 10 MHz reference lock |
| **Ctrl-K** | Tower: Kuhne MKU 10 G5 status (`s`) and firmware version (`v`) |
| **Ctrl-V** | Tower: supply voltage and current, measured cable resistance and drop |
| **Ctrl-A** | Sidetone from the Mac ↔ from the travel keyer (see *Mac sidetone* below) |
| **Ctrl-Q / Ctrl-C** | Quit. With PTT on, it first lets the station finish sending and release PTT (up to 15 s). Press again to quit at once. |
| Typing | Sent as CW. Enter sends a space. `<SK>`, `<AR>`, `<BT>`, `<KN>` send prosigns. |

### Mac sidetone (the default)

The Mac makes the sidetone, so it plays in the same headphones as the receive audio from AnyDesk and the travel keyer needs no audio wiring. The travel Nano (firmware 0.5.0 or later) reports every key-down and key-up over USB, and the client plays a soft-edged tone at `sidetone_hz` on the Mac's audio output. The Nano's own tone is muted while the Mac's is on, so you never hear two.

1. Install the audio packages once: `.venv/bin/pip install -e '.[sidetone]'` (from `host/`).
2. That's all: `mac_sidetone` is `true` unless you set it to `false` in `client.toml` (then the travel Nano's own tone is used). **Ctrl-A** switches between the two while the client runs. Without the audio packages, or with keyer firmware older than 0.5.0, the client says so and uses the Nano's tone. `mac_sidetone_volume` (0 to 1, default 0.3) sets the level before the Mac's own volume; `mac_sidetone_device` picks an output by name (part of it is enough) instead of the system default.
3. The client prints the output it opened and its audio latency, e.g. `sidetone from the Mac (600 Hz, External Headphones, audio latency 8 ms)`.

**Headphones.** AirPods (or any Bluetooth earbuds) put the tone roughly 150–250 ms behind the paddle. In practice that has been fine for sending at 18 WPM (QSOs with K2DH and VE2ZAZ from a hotel, both on AirPods for receive audio and sidetone). If it ever throws you off at higher speeds, wired earbuds in the Mac's headphone jack cut it to about 10–20 ms.

### A typical 10 GHz QSO

1. In AnyDesk, set the frequency and point the dish with GH Everyware as usual.
2. Press the PTT button. Wait for the PTT LED (station confirmed), then wait for the tower sequencer as you would locally.
3. Send with the paddle. Your local sidetone paces you; the remote audio lets you confirm.
4. Press the PTT button again when you've finished sending. You don't need to wait for the station to catch up: it keys out everything still queued, holds PTT for 2 s more, then drops it. The client shows `STATION PTT releasing` until then, and the PTT LED stays lit.

### PTT release

The station runs about one character behind you, so pressing PTT off right after your last character would otherwise cut it short. Instead, PTT-off is a graceful release:

- The station Nano keys out everything already queued, then holds PTT for `ptt_hang_ms` (2000 ms by default, set in `station.toml`).
- Any CW that arrives during the hold (a character still in flight from the paddle, or you deciding to keep sending) is keyed and restarts the hold. **PTT never drops while CW is still being sent.** There is no upper limit; the hold ends only when nothing has been sent for the hang time.
- Pressing PTT again during the hold keeps PTT on. **Esc** during the hold drops PTT at once.
- The client Nano reports a character you've just finished before the PTT button press, so it reaches the station ahead of the release.
- The safety stops below are never delayed by the hold.

### Audio

The receive audio path is independent of remkey. AnyDesk's own audio transmission carries it one way (radio → shack PC → Mac); this setup is verified on the IC-7610, on Windows 10 and on Windows 11 with AnyDesk 9. Open the classic Sound panel with **Win+R → `mmsys.cpl`** (Windows 11: Settings → System → Sound → More sound settings).

1. **Sound → Recording:** the 7610's input (e.g. *Microphone – 3- USB Audio CODEC*, or the name you gave it) → Properties → **Listen** → tick **Listen to this device**, playback through the default output chosen by name. **Leave it ticked permanently:** it isn't a test feature, it's the only thing that puts the radio's audio where AnyDesk can capture it. It's stored per device, so it doesn't survive a move to a new PC or a new USB port.
2. **Sound → Playback:** the default (green check) is the PC's normal output, e.g. an HDMI monitor. It doesn't need speakers; it just has to show *Ready* / *Default Device*. **Never** make *Speakers – USB Audio CODEC* the default: that's the radio's transmit input.
3. **AnyDesk on the shack PC → Settings → Audio:** **Audio Transmission = "Audio output of this device"**, not the radio's codec. (Pointing it at the codec sends the silent transmit side, so the Mac hears nothing.)
4. **AnyDesk → Settings → Permissions** (AnyDesk 9: **Settings → Access**): "Hear my device's sound" ticked in both the **Unattended Access** and **Default** profiles.
5. **Restart AnyDesk on the shack PC and reconnect** after any audio change; a running session doesn't pick it up.

Quick check: play a YouTube video on the shack PC. If you hear it on the Mac but not the radio, the Listen box (step 1) is unticked or points at a different output. Don't go by the Playback tab's level meter: on AMD HDMI/DP audio (GMKtec G10) it stays flat even when audio is flowing; the Intel NUC's meter moved. Use the Recording tab meter to see the radio reaching the PC, and your ears on the Mac for the rest. If an HDMI monitor sleeps, Windows may drop its audio device, so set the display to never turn off. Before relying on it, confirm the radio's CW sidetone is present in the stream: key the rig locally with BK-IN off and listen.

### Safety layers

Every one of these drops PTT and flushes queued text **immediately**, with no release hold:

| Event | Where |
|---|---|
| TCP connection closes or errors | station service |
| No heartbeat from the client for 3 s (dead hotel Wi-Fi, laptop sleeps) | station service |
| Station service or PC hangs, USB unplugged | station Nano watchdog (3 s) |
| Tune carrier | capped by the service (`max_tune_ms`) and the firmware (30 s hard cap) |

Quitting the client is not on this list: it requests a normal release and waits for it (up to 15 s, or press Ctrl-Q again).

Paddle characters sent while the link is down are **dropped**, not buffered, so stale CW never goes out minutes later.

---

## 7. Bench test before connecting to the tower

1. Station Nano on the PC, opto outputs to a multimeter (continuity) or LEDs, not the radio yet.
2. Run the service, connect the client on the same LAN (`station_host` = the PC's LAN IP), and check:
   - PTT button → PTT opto closes, D12 PTT LED on at both ends.
   - Paddle → KEY opto follows about one character behind; local sidetone is immediate.
   - Kill the client's Wi-Fi with PTT on → PTT opens within 3 s.
   - Stop the service with PTT on → the Nano opens PTT within 3 s (`!:WDOG`).
   - Unplug the station Nano's USB with PTT on → PTT opens at once (the Nano loses power). Plug it back in: the service reconnects and re-arms it by itself.
   - Unplug the client Nano's USB with PTT on → the client releases PTT gracefully (queued CW still goes out, then the hang). Plug it back in: the paddle works again without restarting the client.
3. Connect to the 7610 into a dummy load at the IF with the transverter disabled. Check KEY polarity and PTT.
4. Test from your phone's hotspot over the port-forward or tunnel.

---

## 8. Development

```
cd host && python3 -m pip install -e ".[test]" ruff && ruff check . && python3 -m pytest -q
tests/firmware_sim/run.sh       # needs g++; runs the sketch against a mock Arduino
```

GitHub Actions runs all of this on every push and pull request, plus an `arduino-cli` build of every firmware image (remkey client and station; remtlm tower, tower with its own INA226, base and psu). The resulting `.hex` files are attached to each CI run as artifacts. See CONTRIBUTING.md.

The firmware simulation checks:

- PARIS at 20 WPM takes exactly 46 units with 22 units of key-down.
- Raw patterns and word spacing.
- Iambic A/B squeeze behavior.
- Paddle decode of `CQ TEST K2UA`, and unknown patterns.
- Tune timing and the 30 s cap.
- The watchdog, with and without heartbeats.
- PTT button debounce.
- That the client paddle never drives the KEY output.
- remtlm (mocked E220, OneWire and INA226): the psu node slots its `$RS` ~60 ms after each tower `$RT`, falls back to its own 2 s timer when the tower is silent, ignores corrupt packets, reports a missing INA226 and a reversed shunt; the tower sends `$RP` only with `PWR_ENABLE 1`; the base forwards `$RS` and counts bad packets.

Every firmware image builds with no warnings in the project's own files (`arduino-cli`, board Arduino Nano, `--warnings all`):

| Image | Flash | Static RAM |
|---|---|---|
| remkey client / station | 7.9 KB of 30 KB | 541 B of 2 KB |
| remtlm tower with its own INA226 (`PWR_ENABLE 1`; 0.3.0 figures) | 18.8 KB | 1056 B |
| remtlm psu | 17.5 KB | 832 B |
| remtlm base | 7.8 KB | 458 B |

Library versions used in CI: EByte LoRa E220 library 1.0.8, OneWire 2.3.8, DallasTemperature 4.0.6.

## 9. Tower telemetry (remtlm)

Three more Nanos bring tower readings into the radio room over one LoRa channel. Two of them transmit, from two boxes on the tower, and one receives in the shack.

### How remtlm works

![remtlm block diagram: tower-top box and tower-base supply box each send LoRa packets to the base Nano in the radio room, which feeds the station service, Mac client, dashboard and cloud copy](docs/img/remtlm-block-diagram.svg)

**In one paragraph:** remtlm tells you what's happening on the tower while you operate. Two small boxes on the tower measure the things the radio can't see, such as PA output, reference lock, temperatures, supply voltage and dish elevation, and send them by LoRa radio to a receiver in the shack. The station service that already runs remkey turns the readings into hotkey readouts, alerts, a live web dashboard and an optional cloud copy you can check from anywhere.

**1. The tower-top box reports what the rig can't see.** A Nano in the box on the back of the dish watches the PA's power-sense output, the transverter's own power monitor, its 10 MHz reference lock and its key line to the sequencer, sampling every 5 ms so that even a single CW dit is caught. It also reads two temperature probes, the transverter's serial status (read-only), the dish elevation from an accelerometer (ADXL345 or ADXL355) on the dish frame, and the box's air temperature, humidity and pressure. It sends a short report every 2 seconds, every half second while the PA is transmitting, and an elevation reading 5 times a second while the dish moves.

**2. The supply box reports on its own.** A second Nano, in the supply box at the tower base, measures the voltage and current going up the tower cable and the box temperature. It is separate so it can be built first and keeps reporting even if the top box is down. Both boxes share one radio channel: the supply box listens for each tower report and sends its own in the gap right after it, so the two never collide.

**3. One program shows it everywhere.** In the radio room, a third Nano with its own LoRa radio checks every packet and adds the signal strength, then passes it over USB to the station service. The service applies the calibrations, raises alerts (reference unlock, over-temperature, low or high supply, the transverter keyed but no PA output, a stuck key line, humidity or condensation in the box, a box gone silent), logs everything to a CSV file, and shows it on the Mac client's hotkeys, a live web dashboard and an optional read-only cloud page.

**Why radio, and why it's safe.** The LoRa link means there is no wire between the tower and the house, so it adds no lightning path. Telemetry uses its own USB port, separate from the remkey station Nano, so a telemetry fault can't affect keying. Nothing in remtlm can key the radio or change the transverter's settings: the tower only ever asks the transverter for its status.

### What each box measures

The **tower-top box** (TOWER image) is set up for a **Kuhne MKU 10 G5** transverter and an external PA:

- **PA power sense** (0–5 V), peak and average, sampled every 5 ms so CW dits aren't missed
- **MKU MON** output (CON1 pin 9), the transverter's own power monitor
- **10 MHz reference lock** from the MKU's LD output (CON1 pin 16); any unlock during a reporting interval is reported
- **The key line to the sequencer** (MKU CON1 pin 8, PTT out, active low; tower firmware 0.6.0+): whether it was keyed during each interval, and its voltage. Changes are reported right away. It tells you which side failed when the MKU transmits but the PA doesn't, and it catches a key line stuck low
- **Two DS18B20 probes**: PA heatsink and MKU case
- **The MKU's serial status**: the `v` (firmware) reply once after boot, then the `s` (status) reply every minute, relayed verbatim
- **Dish elevation** (tower firmware 0.7.0+; 0.9.0+ for an ADXL345): one accelerometer on the frame that carries both dishes (10 and 24 GHz, one actuator). The dashboard shows it on an analog-style dial, updated 5 times a second while the dish moves
- **Box air** (0.7.0+): a BME280 in the box for temperature, humidity, pressure and dew point, with a condensation alert

The **supply box at the tower base** (PSU image) is separate, so it can go in before the top box and keeps reporting if the top box is down:

- **Supply voltage and current** going up the tower, from an INA226 and a shunt at the supply output: min, average and peak for every interval
- **One DS18B20** for the box temperature
- **Box air** (supply-box firmware 0.8.0+): a BME280 for temperature, humidity, pressure and dew point, with the same alerts as the tower box
- Its own sequence number and uptime, so the station tracks its link loss and resets separately

The top box can optionally get its own INA226 as well (`PWR_ENABLE 1`). With both, the station shows the **measured cable drop**, works out the **cable's actual resistance**, and checks the voltage the MKU actually sees (see "Supply voltage, current and cable drop" below).

```
 TOWER TOP                                                  RADIO ROOM
┌──────────────────────────────────────────┐            ┌──────────────────────────────┐
│ PA sense ─────────► A0 ┐                  │  927.125   │ E220 ─► BASE Nano ─USB─► PC   │
│ MKU pin 9 MON ────► A1 │                  │    MHz     │  validates packets   station  │
│ MKU pin 16 LD ────► A2 ├─ TOWER ─► E220 ~~~~~~~~~~~~~~►│  from both boxes     service  │
│ MKU pin 8 PTT out ► A3 │                  │            │                              │
│ DS18B20 ×2 ───────► D5 │   Nano     $RT  │    LoRa    │  ─► client: Ctrl-P, Ctrl-K,   │
│ MKU pins 11/12 ◄──► D11/D12 (via shifter)│     ▲      │     Ctrl-V, alerts, TX summary│
│ ADXL345/355, BME280 (+INA226) ─► A4/A5   │     ║      │                              │
└───────────────▲──────────────────────────┘     ║      └──────────────────────────────┘
                ║ tower cable (+/−)              ║
 TOWER BASE     ║                                ║
┌───────────────╨──────────────────────────┐     ║
│ 14 V supply ═► shunt ═► tower cable       │     ║
│ INA226 on the shunt ─► A4/A5 ┐            │     ║
│ DS18B20 (box temp) ──► D5    ├─ PSU ─► E220 ~~~╝  $RS (+ $RE/$RF box air), just after each $RT it hears
│                              │  Nano      │
└──────────────────────────────────────────┘
```

There is no conductor between the tower and the house, so the link adds no lightning path. Everything ends up in the same station service and Mac client as remkey.

**The transverter link is read-only.** The tower only ever sends `s` and `v`, which read status, never the configuration commands (`IR`/`IT`/`RR`/`RT`/`D1`–`D4`). A garbled byte can't retune the IF or change the sequencer.

### Which Nano is which

With remtlm, the station has up to five Nanos. Each is a separate board on its own USB port or in its own box; the remtlm base does **not** replace the remkey station Nano.

| Nano | Where | Firmware | Connects to |
|---|---|---|---|
| remkey station | Shack PC (USB) | remkey, station role | `keyer_port` in `station.toml`, and the 7610 keying lines |
| remtlm base | Shack PC (USB) | remtlm 0.5.0, base | `tlm_port` in `station.toml`, plus its own E220 |
| remtlm psu | Supply box at the tower base | remtlm 0.4.0, psu | Its own E220, INA226, DS18B20 |
| remtlm tower | Tower-top box | remtlm, tower | Its own E220, PA and MKU sense lines, probes |
| remkey client | Travel end (Mac, USB) | remkey, client role | Paddle and PTT switch; the Mac client by USB |

The station service opens both shack ports. The keying path and the telemetry path share no hardware, so a telemetry fault can't affect keying: unplugging the remtlm base only raises a "lost" alert.

### Frequency and legality

- The link runs on **927.125 MHz** (E220-900T22D channel 77, set by `LORA_CHANNEL` in `firmware/remtlm/config.h`). That's the top of the US 902–928 MHz band and about 24 MHz clear of 902–903 weak-signal work.
- Treat the link as part of your **amateur station (Part 97)**. 927 MHz is in the 33 cm band, the packets are plain ASCII with no encryption, every packet carries your callsign, and §97.221(b) allows automatic control of data emissions on 6 m and shorter. It is *not* a Part 15 device in this configuration: a single-channel module at 17 dBm doesn't fit the unlicensed rules.
- Airtime: roughly 60–70 ms per packet at the 9.6 kbps air rate. The top box sends a `$RT` every 2 s while idle and every 0.5 s while the PA shows output (plus a `$RP` before each one if it has its own INA226). With the 0.7.0 sensors it adds a `$RA` (elevation, ~50 ms) before each `$RT`, a `$RB` (box air) every 10 s and a `$RC` (the BME280's calibration constants) every 5 minutes, all just ahead of a `$RT`. A supply box with its own BME280 (0.8.0) adds a `$RE` every 10 s and a `$RF` every 5 minutes, right behind its `$RS` and never more than one of them per slot.
- **Live elevation.** While the dish moves, the tower sends a `$RA` every 200 ms, until it has been still for 3 s. From remtlm 0.9.2 "moving" means a steady change: on some axis the mean of the last two seconds differs from the mean of the two seconds before by more than the threshold, on two 200 ms checks in a row. Sensor noise and wind sway (which go back and forth) average out, while a slow move for peaking a signal (0.1°/s) is still caught, in about 4 s (1°/s in about 1 s); that uses about a quarter of the channel while it lasts, and nothing when the dish is parked. Live packets skip the 450 ms after each `$RT`, which is the supply box's slot, so the supply box keeps reporting while the dish moves. No MKU status poll starts while the dish moves.
- **Two transmitters, one channel.** The base E220 can only listen on one channel, so both boxes use channel 77. To keep them from colliding, the supply box listens too: it sends its `$RS` about 60 ms after the end of each tower `$RT` it hears, in the gap before the tower's next packet, which is at least 0.5 s away. If it hears no tower packet for 3.5 s (top box down, or not built yet), it sends every 2 s on its own timer. It never sends more often than every 0.4 s.
- Transmit power defaults to 17 dBm, which is plenty for 200 ft through block. Raise it with `LORA_TX_POWER` if the link is marginal.

### Parts

| Qty | Part | Notes |
|---|---|---|
| 3 | Ebyte E220-900T22D | All must be the **900** version |
| 3 | 915 MHz antenna (SMA) | A whip is fine; a small yagi at the house end if needed |
| 3 | Arduino Nano | Tower top, supply box, radio room |
| 9+9 | 1 kΩ and 2 kΩ resistors | 5 V → 3.3 V dividers on E220 M0, M1 and RXD, at each Nano |
| 3 | 100 µF electrolytic | Across the E220 VCC/GND pins (TX current peaks) |
| 2 | Mini buck module, fixed 5 V output (5–28 V in) + 0.5 A-hold polyfuse (e.g. RXEF050) | Tower top and supply box: supply → 5 V. Fixed output, nothing to set |
| 1 | AMS1117-3.3 module (or any 3.3 V LDO) | Tower: low-voltage side of the level shifter |
| 1 | 4-channel BSS138 level-shifter module | Tower: Nano ↔ MKU serial (3.3 V) |
| 2 | DS18B20 waterproof probes + one 4.7 kΩ resistor | Tower: both on one bus |
| 2 | 10 kΩ + 22 kΩ resistors, 100 nF caps | Tower: input dividers for A0 and A1 |
| 1 | 100 kΩ resistor | Tower: pull-down on A2 (LD) |
| 1 | 100 kΩ + 47 kΩ + 22 kΩ resistors, 100 nF cap | Tower: key-line network on A3 (MKU CON1 pin 8) |
| — | 2.54 mm female header/jumper wires | Tower: to MKU CON1 |
| 1 | INA226 module (e.g. CJMCU-226) | Supply box: supply monitor. Any I2C address 0x40–0x4F works: the firmware searches for it (0.7.1+) |
| 1 | 20 A / 75 mV panel-meter shunt (3.75 mΩ) | Supply box: in the + feed to the tower cable (see below) |
| 1 | DS18B20 probe + 4.7 kΩ resistor | Supply box: box temperature |
| 1 | Weatherproof box with cable glands | Tower |
| (1+1) | INA226 module + shunt | Optional, tower top (`PWR_ENABLE 1`): measured cable drop |
| 1 | ADXL345 (GY-291) or ADXL355 breakout, wired for I2C | Tower: dish elevation, on its own stiff plate on the dish frame (ADXL345 needs 0.9.0+) |
| 1 | BME280 breakout (a real BME280: a BMP280 has no humidity) | Tower (0.7.0+): box air |
| 1 | BME280 breakout, AMS1117-3.3 module, BSS138 4-channel shifter module, 4-wire lead | Supply box (0.8.0+): box air (on RK-301 Rev B the shifter and regulator plug into the board; on a Rev A, wire them by hand) |
| 2 | 4-wire leads | Tower: to J2/J3 on RK-302 Rev B, or to the sensor board on a Rev A |

### Wiring: E220 to Nano (same on all three Nanos)

The E220's logic is 3.3 V and not every pin is 5 V tolerant, so the three Nano outputs go through dividers.

```
E220 pin   Nano
M0   ◄──── 2k ──┬── 1k ──── D9        (each divider: Nano ─1k─┬─ E220 pin
M1   ◄──── 2k ──┼── 1k ──── D10                               └─2k─ GND)
RXD  ◄──── 2k ──┼── 1k ──── D8
            GND ┘
TXD  ─────────────────────► D7
AUX  ─────────────────────► D6
VCC  ── 5 V ── 100 µF ── GND
GND  ── GND
```

![E220 to Nano schematic](docs/img/remtlm-e220-schematic.svg)

### Wiring: tower Nano to the MKU 10 G5 and PA

```
13.8 V ── 1 A fuse ── buck (5.0 V) ──► Nano 5V pin (not VIN), E220 VCC, DS18B20s, shifter HV
                     5.0 V ── AMS1117-3.3 ──► shifter LV

PA sense      ── 10k ──┬── A0       MKU CON1 pin 9 (MON) ── 10k ──┬── A1
                       ├─ 22k ─ GND                                ├─ 22k ─ GND
                       └─ 100nF ─ GND                              └─ 100nF ─ GND

MKU CON1 pin 16 (LD) ─────────┬── A2        LD is 3.3 V via 330 Ω when locked; the
                              └─ 100k ─ GND  pull-down holds A2 low otherwise

MKU CON1 pin 8 (PTT out) ──┬── to the sequencer, as before (the tower only listens)
                           ├── 100k ── 5V   an open line reads ~2 V, not "keyed"
                           └── 47k ──┬── A3
                                     ├── 22k ─ GND     keyed (low) reads ~0 V; safe to ~15 V
                                     └── 100nF ─ GND

MKU CON1 pin 11 (TXD) ── shifter LV1 ═ HV1 ── D11
MKU CON1 pin 12 (RXD) ── shifter LV2 ═ HV2 ── D12
MKU CON1 pin 15 (GND) ── GND                (common ground with the Nano)

DS18B20 #1 and #2: red 5V, black GND, both yellow ── D5; one 4.7k from D5 to 5V

Optional (PWR_ENABLE 1 in config.h), a second INA226 at the top-box entry:
INA226 module: VCC ── 5V, GND ── GND, SDA ── A4, SCL ── A5   (A0/A1 address pins to GND)

 from tower cable (+)        20 A / 75 mV shunt            to everything in the box
 +13.8 ══════════► [big bolt]══════════════════[big bolt] ══════► MKU, PA, relays, fuse, buck
                   (sense screw)            (sense screw)
                        │                         │
                       IN+                       IN- ── also VBUS on modules that
                                                        have a separate VBUS pin
```

The same wiring as schematics, in two parts: the signals (PA sense, MKU CON1, level shifter and probes), then the power feed with the optional top-box supply monitor. Without it, the 13.8 V feed goes straight to the fuse and the equipment.

![Tower Nano signals: PA sense, MKU CON1, level shifter, DS18B20 probes](docs/img/remtlm-tower-signals-schematic.svg)

![Tower power: shunt and INA226, fuse, buck and 3.3 V regulator](docs/img/remtlm-tower-power-schematic.svg)

**Notes:**

- **Why analog for LD:** a 5 V Nano needs about 3.0 V to read a digital high, and LD gives only 3.3 V through 330 Ω. That's too close, so A2 compares against 1.65 V instead.
- **LD tracks the external 10 MHz reference:** it's high only while the MKU is locked to an *external* 10 MHz reference. If you run without one, set `LOCK_MONITOR 0` so it doesn't alarm (or, from 0.7.1, add `-DLOCK_MONITOR=0` to the arduino-cli build flags).
- **Probes:**
  - Clamp one DS18B20 under a heatsink screw near the PA device and the other on the MKU housing, both with thermal compound.
  - The MKU is rated for +55 °C case and disables transmit above +65 °C. The default alert for probe 2 is 50 °C.
  - Probe order on the bus is fixed by each probe's serial number, not by wiring. Warm one in your hand while watching `tlmview` to see which is which. Then set `temp_names` in `station.toml`, or swap the probes.
- **ADC reference:** the buck's output is fixed at 5 V, but each module is a little off. Measure the actual rail with a DMM and enter it as `VREF_MV`. The ADC uses that rail as its reference.
- **Command terminator:** if the MKU doesn't answer `s`, it may want a line terminator. Set `XV_CMD_SUFFIX "\r"` in `config.h`.

### Wiring: supply box at the tower base (PSU Nano)

The same Nano and E220 block as the other two, plus the INA226 on a shunt in the supply's + output, and one DS18B20:

```
14 V supply (+) ══╦══► [bolt] 20 A / 75 mV shunt [bolt] ══════► tower cable (+)
                  ║         (sense)        (sense)
                  ║            │              │
                  ║           IN+            IN- (and VBUS, if the module has one)
                  ╚═ 1 A fuse ── buck (5.0 V) ──► Nano 5V pin (not VIN), E220 VCC, INA226 VCC, DS18B20

INA226 module: VCC ── 5V, GND ── GND, SDA ── A4, SCL ── A5   (A0/A1 address pins to GND)
DS18B20: red 5V, black GND, yellow ── D5; 4.7k from D5 to 5V
E220: same as "Wiring: E220 to Nano" above
14 V supply (−) ── tower cable (−) ── box ground (buck, Nano, E220, INA226)
```

![Supply box: shunt and INA226 on the supply output, box probe, buck](docs/img/remtlm-psu-box-schematic.svg)

- **Take the box's own 5 V from the supply side of the shunt.** Then the INA226 measures only what goes up the tower, not the box's own 30–120 mA.
- **The voltage reported is the supply's output** (load side of the shunt), not the voltage at the top. The cable drop is only measured once the top box has its own INA226; until then, Ctrl-V shows supply voltage and current only.
- **Antenna:** the supply box is closer to the house than the top box, so a whip on the box is plenty. Keep it a few feet from the tower cable.
- **Don't power the Nano from VIN at 14 V.** Its linear regulator would drop 9 V at up to ~120 mA during E220 transmit peaks, more than 1 W in a sealed box. Use a buck module or a 5 V USB supply.

**Supply monitor notes** (the supply box's INA226, and the optional one at the top):

- **Put the shunt ahead of everything it should measure.** In the supply box that is the feed to the tower cable. At the top it is the enclosure entry, ahead of everything including the tower Nano's own buck converter.
- **Heavy wires go on the big bolts; IN+ and IN- go on the small sense screws.** The sense screws give you a Kelvin connection: they measure the shunt element itself, not the resistance of the bolted joints. IN+ goes on the supply side, IN- on the load side.
- **The whole shunt sits at +13.8 V.** Mount it on its insulating base or on standoffs, clear of the metal enclosure, and cover the terminals.
- **Range:** with 3.75 mΩ the INA226 reads up to 21.8 A in 0.67 mA steps. At 4 A the shunt drops 15 mV and dissipates 60 mW; at 8 A, 30 mV and 0.24 W. Panel shunts run cool well below their rating.
- **`SHUNT_UOHM` is 3750 by default.** A different shunt needs only that value changed: millivolt rating ÷ amp rating, in µΩ (75 mV / 20 A = 3750).
- **CJMCU-226 modules have their own 0.1 Ω shunt (R100) on the board.** Remove it. Left in parallel with the panel shunt it makes readings 3.6% low (or set `SHUNT_UOHM 3614`).
- **The bus voltage is read on the load side of the shunt.** At the top that is the voltage your equipment actually sees; in the supply box, it's what goes into the cable. On modules with a separate VBUS pin, tie it to IN-.
- **Negative current means the shunt is wired backwards.** It is reported as-is, not hidden.
- **Trim to your meters:** compare against a DMM at the INA226 and a clamp meter, then set `v_scale` and `i_scale` in `station.toml`. No reflash needed. (One pair of trims covers both INA226s; with good shunts and modules they need little or no trim.)

### Wiring: base Nano (radio room)

Only the E220 block above (its schematic covers all three), plus USB to the shack PC. It receives both boxes; nothing else is needed for the second sender, except that it must run remtlm 0.4.0 or later, because older base firmware rejects `$RS` packets as bad. Put the module and its antenna where it has the best view of the tower, for example a window. A USB extension cable is fine.

### Optional: check each E220 with a USB serial adapter

This step isn't required, because the Nano firmware programs the module at every boot. But it's a quick way to prove each module works before you wire it in, and it never transmits.

Use any 3.3 V USB serial adapter, such as an FT232 board with its logic jumper set to **3.3 V**:

| Adapter | E220-900T22D | Notes |
|---|---|---|
| GND | GND | |
| 5V (or VCC) | VCC | Configuration draws only a few mA, so the adapter's own supply is fine |
| TXD | RXD | Crossed: the adapter's TX goes to the module's RX |
| RXD | TXD | |
| 3.3V (VCCIO) | M0 **and** M1 | Both HIGH = configuration mode. Connect before powering up. |
| — | AUX | Leave unconnected |

On a Mac the adapter shows up as `/dev/cu.usbserial-XXXX` (`ls /dev/cu.usbserial-*`); no driver is needed. Then run:

```
python -m remkey.e220 --port /dev/cu.usbserial-XXXX
python -m remkey.e220 --port /dev/cu.usbserial-XXXX --write
```

- **The first command** reads and decodes the module's current settings. A new module typically shows channel 18 (868.125 MHz), 2.4 kbps and 22 dBm.
- **The second** stores remtlm's settings and reads them back to verify: channel 77 (927.125 MHz), 9.6 kbps air rate, 17 dBm, transparent mode, no encryption.
- **If there's no reply,** check M0/M1, the TX/RX crossover and the 3.3 V logic jumper.

Afterwards, the Nano finds its module already set and skips the write at boot: no `C:written`, just `C:ok ch=77 freq_khz=927125`.

### Build and check

1. In the Arduino IDE, install **EByte LoRa E220 library** (Renzo Mischianti), **OneWire** and **DallasTemperature**. CI builds with versions 1.0.8, 2.3.8 and 4.0.6. With `arduino-cli`, install the same versions:

   ```
   arduino-cli lib install "EByte LoRa E220 library@1.0.8" "OneWire@2.3.8" "DallasTemperature@4.0.6"
   ```

2. Open `firmware/remtlm/remtlm.ino`, set `REMTLM_ROLE` in `config.h` (`ROLE_TOWER`, `ROLE_BASE` or `ROLE_PSU`), and upload one image to each Nano. Alternatively, run `pio run -e tower` / `-e base` / `-e psu` from `firmware/remtlm`.
   - With `arduino-cli` you can leave `config.h` alone and pass the role on the command line instead. `config.h` only sets `ROLE_TOWER` when no role is given, so this leaves nothing to restore in git afterward. For example, for the supply box on COM15:

     ```
     arduino-cli compile -b arduino:avr:nano:cpu=atmega328 --build-property "compiler.cpp.extra_flags=-DREMTLM_ROLE=ROLE_PSU" firmware/remtlm
     arduino-cli upload -b arduino:avr:nano:cpu=atmega328 -p COM15 firmware/remtlm
     ```

   - If the upload fails with `not in sync`, the Nano has the old bootloader: use `cpu=atmega328old` instead.
   - CH340 Nanos get their COM number from the USB port they're plugged into. FTDI Nanos carry a serial number, so they keep their own COM number in any port.
3. At boot, each Nano prints `V:remtlm 0.4.0 tower|base|psu`, then `C:ok ch=77 freq_khz=927125`. The first boot also prints `C:written`, since it writes the settings to the module once.
   - `C:ERR read config` means the Nano can't talk to the module: check the M0, M1 and AUX wiring and the module's power.
4. The tower also prints `I:temperature probes=2` (and `I:INA226 ok` if it has one). From 0.7.0 it also prints `I:ADXL355 ok` (`I:ADXL345 ok` from 0.9.0) and `I:BME280 ok` (or `not found`; it keeps looking every 5 s, so a sensor plugged in later is picked up). It sends a `$RA` before every `$RT`, a `$RC` at the first report and a `$RB` every 10 s. **The base Nano must run 0.7.0 or later too:** older base firmware rejects these packets and prints `E:bad packet #n` for each one, which the station service logs as a warning (a pair every 30 s while a sensor is missing, more once it's found).
5. The supply box prints `I:temperature probes=1` and `I:INA226 ok`, then `$RS,...` every 2 s. When it starts hearing the tower it prints `I:tower heard, sending in its gaps`, and from then on each `$RS` follows a tower `$RT`. If the tower goes quiet it prints `I:tower not heard, sending on own timer`.
   - From 0.7.1 the line says where it found the chip, e.g. `I:INA226 ok at 0x44`. Modules differ in how they strap the A0/A1 address pins (the CJMCU-226 gives 0x40; some others 0x44), so the firmware tries `INA226_ADDR` first and then searches 0x40–0x4F.
   - `I:INA226 not found` means the I2C wiring is wrong or the chip isn't answering anywhere in that range; the Nano keeps working, reports `ok=0`, and retries every 5 s.
   - To narrow it down, flash `firmware/tools/i2c_check` to the same Nano. It reports the idle state of SDA and SCL, then scans the bus and says whether remtlm would accept what it finds. Both lines should idle HIGH. If one reads LOW with the Nano out of its carrier, measure that pin to GND with power off and compare it with the other one: a healthy A4/A5 reads around 10k or more, while a damaged pin reads a few hundred ohms. A Nano with a damaged pin has to be replaced.
6. The tower and the supply box echo every packet they send on their own USB port, so you can watch them on the bench:
   - `$RT,...` readings, `$RK,...` transverter replies (the first, about 5 s after boot, is the `v` reply)
   - `$RS,...` supply-box readings
7. The base Nano prints only valid packets, from both boxes. `python -m remkey.tlmview --port <port>` shows them decoded, with `BASE supply` lines for the supply box.
8. From remtlm 0.5.0, the base also reports signal strength at the shack. The first boot after the update prints `C:written` again, because it turns on two E220 options: an RSSI byte after every received packet, and the noise-floor register.
   - After each packet: `R:tower,<dBm>` or `R:psu,<dBm>`, the strength of the packet just received.
   - Every 10 s, between packets: `N:<dBm>`, the noise floor on channel 77.
   - Only the base changes. The tower and supply-box firmware and their packets are the same as in 0.4.0, so neither box needs reflashing.

### Shack configuration

In `station.toml`, set `tlm_port` to the base Nano's COM port. Then:

- **Ctrl-P** in the client prints the tower readings. **Ctrl-G** includes them.
- **Ctrl-K** prints the MKU's latest `s` status and its firmware version.
- **Ctrl-V** prints the supply voltage and current at the tower base, the box temperature and the box's link loss. With an INA226 in the top box too, it adds the top voltage, the measured cable drop and the cable resistance. Ctrl-P and Ctrl-G include a one-line supply summary.
- **Alerts** print on their own lines (`!!` = warning, `--` = cleared):
  - 10 MHz reference unlock
  - either probe at or above its limit (`temp_warn_c`, `temp2_warn_c`)
  - no packets for `tlm_stale_s`, separately for the top box (`tower telemetry lost`) and the supply box (`tower-base supply box lost`)
  - supply below `v_min_alert` or above `v_max_alert` (checked at each INA226, labeled `at tower base` or `tower-top`), current above `i_max_alert` or below `i_min_alert`, or an INA226 not answering
  - supply box at or above `box_temp_warn_c`
  - **MKU transmitting but no PA output** (MON at or above `mon_tx_mv`, PA sense below `pa_tx_mv`, for `pa_silent_s`). The alert says whether the key line to the sequencer was asserted: if it was, look at the sequencer and PA; if not, the MKU isn't keying them (its PTT out or the pin 8 wiring). Needs tower firmware 0.6.0
  - **Key line stuck keyed:** asserted continuously for `ptt_stuck_s` (default 120 s; set it longer than your longest transmission). The alert includes the supply current and the PA heatsink temperature, which both climb when the PA stays keyed
  - **Box humidity** at or above `env_rh_warn`, and **near condensation**: box air within `env_dew_margin_c` of its dew point. Each box alerts on its own (`tower box …`, `supply box …`), with the same limits
  - Elevation sensor (ADXL345/ADXL355) or either box air sensor (BME280) not answering
- **TX summary:** when you drop PTT, the client prints `last TX: PA peak … W | supply min … V, peak … A`.
- **Signal strength:** with base firmware 0.5.0 or later, the dashboard's tower and supply-box cards show a "Signal at shack" line: the latest RSSI, the 5-minute average and worst case, and the margin over the noise floor. The margin is shown as a warning below 10 dB. The cloud summary has the same figures.
- **Key line:** the dashboard's tower card shows "Key line (MKU pin 8)": keyed or not, its voltage, and how long it's been keyed. The cloud summary and `tlmview` show it too.
- **CSV log:** every reading is also logged to `remkey-tlm.csv`, which gives you temperature, voltage and current history: one row per top-box packet, or per supply-box packet while the top box is silent. `supply_at` says where the voltage was measured (`base` or `top`). `top_v_avg` holds the top voltage when both boxes measure. `key_line` and `key_line_v` hold the key-line state and voltage. `elev_deg`, `elev_raw_deg` and `tilt_temp_c` hold the dish elevation, its raw angle and the sensor temperature (the temperature fit reads these), `box_air_c`, `box_rh` and `box_hpa` the tower box air, and `psu_air_c`, `psu_rh` and `psu_hpa` the supply box air. The station log records each transverter reply. The box air also goes into a separate long-term archive, one row per minute: see "Box air in both boxes" below.

### A second system (demo or bench)

A second set of boards can run at the same time as the station's, on another computer and network. Three things keep them apart:

- **Its own LoRa channel.** Packets carry the callsign but no system name, so a base logs whatever it hears on its channel. Build **every** board of the second system with `-DLORA_CHANNEL=70`. That's 920.125 MHz: 7 MHz from the station's channel 77, in the 909–927 MHz broadband digital part of the ARRL 33 cm band plan, and between the LoRaWAN uplinks (up to 914.9 MHz) and downlinks (from 923.3 MHz). The base's startup line must then read `C:ok ch=70 freq_khz=920125`.
- **Its own name.** `system = "k2ua-demo"` puts a purple badge with that name next to the page title. The original station has no name and no badge.
- **No cloud copy.** Uploads go to one place in the bucket, which belongs to the original station, so the service refuses to start with both a `system` name and a `cloud_bucket`.

For a demo without a keyer, `keyer_port = ""` runs telemetry only: no keyer, and no remote clients accepted. Copy `host/demo.example.toml` to `demo.toml`, set `tlm_port`, and from the `host` folder run `python -m remkey.station --config demo.toml`. The page is at <http://localhost:8080>, on that computer only, and needs no internet.

A tower board without an MKU 10 G5 also wants `-DLOCK_MONITOR=0`, so it doesn't report the 10 MHz reference as unlocked, and an RK-302 Rev A wants `-DPTT_SENSE=0` as always:

```
arduino-cli compile -b arduino:avr:nano:cpu=atmega328 --build-property "compiler.cpp.extra_flags=-DREMTLM_ROLE=ROLE_TOWER -DLORA_CHANNEL=70 -DPTT_SENSE=0 -DLOCK_MONITOR=0" firmware/remtlm
arduino-cli compile -b arduino:avr:nano:cpu=atmega328 --build-property "compiler.cpp.extra_flags=-DREMTLM_ROLE=ROLE_BASE -DLORA_CHANNEL=70" firmware/remtlm
arduino-cli compile -b arduino:avr:nano:cpu=atmega328 --build-property "compiler.cpp.extra_flags=-DREMTLM_ROLE=ROLE_PSU -DLORA_CHANNEL=70" firmware/remtlm
```

### Web dashboard

The station service can also serve a live telemetry page, for a second computer, tablet or phone in the radio room. It runs on the shack PC itself, so there's no extra hardware, and everything goes over your existing WiFi: no Ethernet cable anywhere near the station.

![Dashboard with demo data: supply box and tower-top cards, history charts and the alert log](docs/img/dashboard.png)

*(Screenshot with simulated data.)*

What it shows:

- **Supply box** (tower base): voltage, current, interval min/max and peak, box temperature, INA226 state, link loss and uptime, plus min/max since you last reset them.
- **Tower top**: PA peak and average power (W once `pa_cal` is set, mV before), MKU MON, 10 MHz reference lock, both probe temperatures, link loss. Until the top box exists this card just says it's waiting.
- **Dish elevation**: a panel-meter dial for the frame's elevation, with the reading to 0.1°. While the dish is still, the dial shows the mean of the last `elev_smooth_s` (10 s) of readings, so it doesn't wander with sensor noise (host 0.14.3+). While the dish moves, each reading reaches the page as it arrives (5 a second) and the needle glides between them; a "moving" badge shows live mode. Below: the raw angle, the sensor temperature and the calibration in use.
- **Box environment**: the tower box and the supply box side by side, with everything their BME280s give: air temperature, relative humidity, dew point and the margin to it, pressure at the box, sea-level pressure (once you set each box's altitude), the 3-hour pressure trend, and min/max since reset.
- **Transverter status**: the MKU's latest `s` reply and its firmware version.
- **History charts** (15 min to 12 h): supply voltage with its min–max band and alert lines, current (average and peak), the probe temperatures, dish elevation, and PA output with reference-unlock periods shaded. Hover or tap a chart for exact values. After a restart the charts reload from `remkey-tlm.csv`. To keep sensor noise from looking like a change, each chart has a minimum vertical span (1 V for the supply voltage, 1 A for the current, 5 °C for temperatures) and the lines are smoothed, more so on the longer ranges; the legend says over how long. The current's average is only lightly smoothed and its peak not at all, so keying still shows.
- **Historical Environmental Data**, at the bottom below its own divider bar: air temperature and dew point, relative humidity, and pressure for both boxes, 1 to 12 h. Smoothed over 10 minutes (20 at 12 h), with minimum spans of 5 °C, 10% RH and 3 hPa. Click the bar to fold the section away; the browser remembers whether it was open.
- **Alerts**: the same alerts the Mac client prints, newest first. **Beep** sounds on new warnings (per browser; click it once to allow sound).
- The header shows each link's state, and whether a remote client is connected and PTT is on.

The buttons are deliberately harmless: **Add marker** writes a note (e.g. "starting TX test") into the station log, the alert list and the Mac client; **Reset min/max** starts new min/max and link-loss counts; **Clear list** empties the dashboard's alert list (the station log keeps everything). **Nothing on the page can key the radio, change PTT or send anything to the tower**, and the remkey keying path doesn't depend on it: if the dashboard can't start (say the port is taken), the station logs an error and keying comes up as usual.

**Turn it on** in `station.toml`, then restart the station service:

```toml
dash_port = 8080
```

The station log shows `dashboard on http://0.0.0.0:8080/`.

**Allow it through Windows Firewall** (once, in an administrator Command Prompt on the shack PC). This opens the port to your home network and Tailscale only:

```
netsh advfirewall firewall add rule name="remkey dashboard" dir=in action=allow protocol=TCP localport=8080 remoteip=LocalSubnet,100.64.0.0/10
```

**Open it:**

- On the home network: `http://<shack-pc-name>:8080`, e.g. `http://shackpc:8080`. If the name doesn't resolve, use the PC's IP address (`ipconfig` on the shack PC, the WiFi adapter's IPv4 address), e.g. `http://192.168.1.50:8080`. Bookmark it, or add it to the iPad home screen.
- Over Tailscale from the road: `http://<shack-pc's Tailscale name>:8080`, or its `100.x.y.z` address. Tailscale encrypts the traffic.

**Who can reach it.** The page answers only addresses in `dash_allow`, which defaults to private home-network ranges and Tailscale; anything else is dropped without a reply. It also only answers to an IP address or a plain machine name (`shackpc`, `shackpc.local`, `*.ts.net`) in the address bar; to use another name, list it in `dash_hostnames`. Those two checks, plus a header that only the page itself sends with its button presses, stop other websites from reaching it through your browser. The page has no password: anyone on your home WiFi can view it and press the three harmless buttons.

**Settings** (in `station.toml`): `dash_port` (0 = off), `dash_host` (`0.0.0.0` = all adapters), `dash_allow` (list of address ranges, e.g. `["192.168.1.0/24", "100.64.0.0/10"]`), `dash_hostnames` (extra names), `dash_history_h` (hours of chart history kept in memory, default 12). Up to 8 pages can be open at once.

### Cloud copy (optional): the dashboard from anywhere

The station service can also push the dashboard's data to an S3 bucket every 15 seconds, so you (and Claude) can check the tower from anywhere without opening anything at home. The shack PC only ever sends: nothing on the internet can reach the station, and the copy is read-only.

```
shack PC ──HTTPS PUT every 15 s──► S3 bucket (private) ◄── CloudFront ◄── browser / Claude
          data/state.json                                  tlm.<your domain>
          data/recent.json   (1 h, every 60 s)
          data/history.json  (12 h, every 5 min)
          data/summary.html  (plain summary for Claude, every 60 s)
          data/archive/env/  (box air, one CSV per day, kept for good, every 5 min)
```

- **People** open `https://tlm.<your domain>/` and log in with a user name and password (a browser password prompt, checked by a CloudFront Function).
- **Claude** (any Claude app, phone included) reads `https://tlm.<your domain>/<secret>/data/summary.html`, a plain page with the current readings and recent alerts, uploaded every minute (Claude's web fetch reads HTML but not JSON from this site). `<secret>` is a long random path that skips the password. `https://tlm.<your domain>/<secret>/` is also the full page without a password: keep that link private.
- **Left out on purpose:** the remote session (client address, PTT). Readings, alerts and the transverter status go up as on the home dashboard. The markers, resets and alert-list clearing stay on the home dashboard.
- **If the internet or AWS is down**, the station logs one warning (and a reminder every 10 minutes) and keeps trying; keying and the home dashboard aren't affected. The page shows how old its data is and turns red if the station stops uploading.
- **Box air archive:** every day's box air file goes up to `data/archive/env/env-YYYY-MM-DD.csv`, with an index page at `data/archive/env/index.html` that lists the days and explains the columns. Nothing expires, so months from now you (or Claude, through the secret path) can ask how humid the supply box got last winter. The CSVs are served as plain text so any browser or web fetch can read them.
- **Cost:** a bit over $1 a month, nearly all of it S3 upload requests (state every 15 s; the summary and recent history every minute; 12-hour history every 5 minutes). CloudFront traffic for a few viewers stays inside its always-free allowance.

**Setting it up** (once, from the Mac, with the AWS CLI signed in to the account that hosts your domain's Route 53 zone):

1. Run `cloud/deploy.sh`. It asks for a user name and password for the page, then creates the bucket, certificate, CloudFront distribution, password function, DNS records and an upload-only IAM user, and uploads the page. The first run takes 5-15 minutes. Use `REMKEY_TLM_HOST` / `REMKEY_TLM_ZONE` for a different host name.
2. It writes the shack PC's upload key to `~/remkey-tlm-upload-key.txt`. On the shack PC, put those three lines in `%USERPROFILE%\.aws\credentials` (create the folder and file if needed), then delete the text file from the Mac. That key can only write `data/` files to that one bucket. The file must be named exactly `credentials`, with no extension: Notepad tends to add `.txt`, so check with `Get-ChildItem $HOME\.aws` and rename it if needed.
3. On the shack PC: run `.\Install-remkey.bat cloud` in the `host` folder (adds boto3 to the Python the station runs), add the `cloud_bucket = "..."` line the script printed to `station.toml`, and restart the station service. The log shows `cloud: uploading to s3://.../data/ every 15 s` and no warning after it. If it says boto3 isn't installed, the message names the Python to install it into.

Run `cloud/deploy.sh` again after pulling a new version, to update the page (host 0.12.0 changes it: the box environment card and the history section). `--new-password`, `--new-secret` and `--new-key` change the password, the secret path and the upload key. The secret path and a hash of the password are kept in `cloud/cloud.env` on the Mac (git-ignored); the password itself is stored nowhere.

**Settings** (in `station.toml`): `cloud_bucket` (empty = off), `cloud_region` (default `us-east-1`), `cloud_profile` (the credentials profile, default `remkey-tlm`), `cloud_interval_s` (default 15, minimum 5).

### Supply voltage, current and cable drop

**What to expect.** Copper loop resistance for your 100 ft run (both conductors, 200 ft total, at 20 °C):

| Cable | Loop resistance | Drop at 4 A | Drop at 6 A | Drop at 8 A | Top voltage at 4 A (14.1 V at base) |
|---|---|---|---|---|---|
| #10 | 0.200 Ω | 0.80 V | 1.20 V | 1.60 V | 13.30 V |
| #12 | 0.318 Ω | 1.27 V | 1.91 V | 2.54 V | 12.83 V |

Connectors, the fuse and crimps add to that, and copper rises 0.39% per °C, about 8% between a winter and a summer day. The MKU 10 G5 is rated for 12–14 V. With #12, transmit current much above 6 A pulls the top of the tower below 12 V, which the alerts will catch.

**With only the supply box,** you get the supply's own voltage and the current going up the tower, which is enough to see the TX/RX current pattern, catch a box losing power (`i_min_alert`), and set current limits. The voltage at the top isn't measured; the table above is the estimate.

**With an INA226 in the top box too** (`PWR_ENABLE 1`), the drop is measured directly (base voltage minus top voltage), and the cable fit below runs on the top voltage.

**How the cable is measured.** You don't need to know the exact supply voltage. Every reporting interval gives an average current and voltage at the enclosure, and they always lie on one straight line: *V = V_supply − R × I*. As your current moves between receive and transmit, the station service fits that line and gets two numbers:

- **R:** the total resistance between the supply and the enclosure, cable plus connectors.
- **V_supply:** the voltage the supply is actually holding at the tower base. Compare it with the 14.1 V you set.

**Ctrl-V** shows both, plus which wire gauge R matches. If R is well above the #10 or #12 figure, look at connectors, crimps and the fuse holder before suspecting the wire. The fit needs at least 20 readings covering at least 0.5 A of current spread, which a few minutes of transmitting provides.

**Finding the normal range.** Leave the alert limits for current at 0 (off) and operate normally for a few days, including some transmitting. Then run:

```
python -m remkey.powerstats remkey-tlm.csv --config station.toml
```

It separates receive and transmit periods using the PA power sense, then prints:

- voltage and current ranges for each
- the cable fit
- suggested `v_min_alert`, `v_max_alert`, `i_max_alert` and `i_min_alert` values to paste into `station.toml`

A useful `i_min_alert` (current well below normal) catches something in the box losing power, for example the PA's fuse.

**RF pickup while you transmit.** Strong RF near the supply box, such as an HF antenna above it at high power, gets rectified in the INA226's shunt inputs. The chip then reads a current that isn't there, often negative, and the packet's checksum can't catch it because the packet carries exactly what the chip measured. The station drops a supply reading with current below `rf_i_floor` (-0.1 A) or a voltage swing within one interval wider than `rf_v_spread` (1.0 V). It leaves out the chart point, the min/max and any alert, and the dashboard holds the last good reading and counts the drops under **RF-rejected readings**. The CSV keeps every reading as received, for diagnosis. Fifteen negative readings in a row raise one alert, because a reversed shunt looks the same. The filter hides the symptom. The fix is a Mix 31 common-mode choke on the tower cable where it leaves the box, twisted sense leads, and an RC filter at the module's IN+/IN- (10 Ω in each lead, 0.1 µF across).

**If the drop turns out to be too large,** the options are heavier cable, raising the supply at the base (keeping the top under 14 V at receive current), or a supply with remote-sense terminals wired to the enclosure.

### Dish elevation and box environment

From tower firmware 0.7.0 and host 0.11.0, the tower-top box can carry two I2C sensors:

- **An accelerometer** on the frame that carries both dishes: an ADXL355, or (tower firmware 0.9.0 and host 0.14.0 or later) the much cheaper ADXL345. One actuator moves the frame, so one sensor gives the elevation of both. It measures gravity, so it reads the true elevation above the horizon whatever the mast and tower are doing.
- **A BME280** inside the box: air temperature, humidity and pressure. The host works out the dew point and warns before anything condenses.

Both are 3.3 V parts and the Nano is a 5 V part, so they go through a level shifter. On RK-302 Rev B that's channels 3 and 4 of the shifter already on the board, with two headers: J2 "ELEV" for the lead from the elevation sensor on the dish frame and J3 "AIR" for the BME280. Both are pinned SDA, SCL, 3V3, GND from the square pad. On a Rev A, the [sensor board](docs/prototype/README.md#tower-sensor-board-dish-elevation-and-box-environment-for-a-rk-302-rev-a) does the same job with a second shifter module, and the same leads fit it.

![Tower sensors: ADXL355 and BME280 on I2C through the shifter's channels 3 and 4](docs/img/remtlm-tower-sensors-schematic.svg)

**ADXL355 or ADXL345:** what matters for elevation is how far the zero moves with temperature.

- **ADXL355:** guaranteed to 0.15 mg/°C (about 0.009°/°C) in a hermetic package, and its drift repeats, so a one-time temperature fit removes most of it. About 0.5° over a 60 °C year at worst, before the fit. The catch is the price of a breakout.
- **ADXL345** (GY-291 boards, a few dollars): about 0.8 mg/°C on X and Y (typical, no guaranteed maximum) and 4.5 mg/°C on Z. Over a 60 °C year that's roughly 2–3° on X or Y. It has no temperature sensor, so instead the station **re-zeroes it on the dish's 0° stop**: rest the dish on the stop and press the dashboard's Zero button (below). Do that every few weeks, or whenever the weather has changed a lot, and the drift is taken out where it's measured. Use its X or Y axis along the boresight, never Z.
- Don't use an ADXL335 (analog outputs, e.g. GY-61 boards) or an ADXL375 (a ±200 g shock sensor, about 3° per count for tilt). The firmware finds neither.

**Mounting:**
- Put the breakout on its own small, stiff plate, bolted to the dish frame. A large PCB flexes as it heats and cools, and the sensor reads that flex as tilt. A 4-wire lead (SDA, SCL, 3V3, GND) runs from it into the box; keep it under about 1 m, or use twisted pairs (SDA with GND, SCL with 3V3).
- The plate can sit at any roll about the boresight; only the axis along the boresight matters. Set it as `elev_axis` (`"x"`, `"y"` or `"z"`, with a `-` if it points backwards). For an ADXL345, stand the board on edge so its printed X (or Y) arrow points along the boresight.
- **ADXL345 (GY-291) wiring:** VCC to the lead's 3V3, GND to GND, SDA and SCL to theirs, **CS to 3V3** (I2C mode) and **SDO to GND** (address 0x53; to 3V3 for 0x1D). INT1 and INT2 stay unconnected. Many GY-291 boards strap CS and SDO already; tying them is harmless either way. If the elevation jumps when the E220 transmits, solder 18 pF (C0G) from SDA to GND and from SCL to GND right at the GY-291's pins; that cured it on the first tower unit. RK-302 Rev B also has them on the board (C6, C7).
- Shade the box from direct sun if you can: the smaller the temperature swing, the less there is to correct.
- The BME280 hangs on its own lead inside the box, off the walls and away from the warm parts: see [Mounting the BME280](docs/prototype/README.md#mounting-the-bme280).

**Calibration**, done once with a digital inclinometer:

1. Set `elev_axis` and restart the station service. The dashboard, or `python -m remkey.tlmview` with the service stopped, shows the raw angle.
2. With the dish on its 0° stop, hold the inclinometer on the dish rim (on a prime-focus dish the rim plane is square to the boresight) and note both readings. Repeat at a few angles across the range you use, e.g. 5°, 10° and 20°.
3. Enter the pairs as `elev_cal = [[raw, inclinometer], ...]` and restart. One pair sets the zero; two or more also correct the sensor's scale. The dashboard shows how well the line fits the points.
4. **Temperature, ADXL355, once:** leave the dish parked on the stop for a few weeks of changing weather (a 20 °C swing or more), then run `python -m remkey.elevfit remkey-tlm.csv --config station.toml`. It prints `elev_tc_deg_per_c` and `elev_t_ref_c` for `station.toml`, and how much they tighten the readings. Nothing needs repeating after that.
5. **Temperature, ADXL345: re-zero on the stop.** Drive the dish down onto its stop, wait until the dashboard has shown it still for 30 s, and press **Zero: dish is on the 0° stop** in the elevation card, then **OK** in the confirm box. The button is on the station's own dashboard (port 8080) only; the read-only cloud copy hides it. The station averages the last 30 s of readings and from then on adds the offset that makes them read the stop's elevation (`elev_stop_deg`, 0 by default). It refuses if the dish is moving, if the readings are unsteady (more than 0.5° of spread: wind), or if the reading is more than `elev_rezero_max_deg` (3°) from the stop, which catches a press with the dish raised. The very first zero accepts up to 20°, for a plate that isn't mounted square.
   - The offset is kept in `elev-zero.json` next to the telemetry CSV, so it survives restarts. It belongs to one sensor type and one set of `station.toml` elevation settings: change either and the dashboard asks for a new zero.
   - Every re-zero is also logged in that file with the box air temperature, which is the data for a temperature fit later on.
   - With an ADXL345, the inclinometer pairs in step 3 are optional: the re-zero sets the offset, and the scale is close to right because the angle comes from the ratio between axes. Add pairs at a few angles if you want to check or correct the scale.

The dashboard dial runs from `elev_min_deg` to `elev_max_deg` (default −2° to 22°).

**The BME280:** put it anywhere in the box, away from the buck converter and the Nano. A BMP280 breakout (sold as BME280 more often than you'd think) works too, but has no humidity sensor; the tower says which it found (`I:BMP280 ok (no humidity)`). The tower sends the chip's calibration constants after boot and every 5 minutes, so after a station restart the box air readings may take up to 5 minutes to appear.

**Firmware settings** (`config.h`): `TILT_ENABLE` and `ENV_ENABLE` (both on by default; a missing sensor costs one short packet every 30 s), and the live-mode settings `LIVE_PERIOD_MS` (200), `LIVE_HOLD_MS` (3000), `LIVE_THRESHOLD` (350 counts between the two-second means, about 0.08°; `LIVE_THRESHOLD_345` is 900, about 0.2°, which a 0.1°/s move reaches in about 4 s, for the noisier ADXL345), `LIVE_BASE_TICKS` (10: each window, in 200 ms ticks), `LIVE_CONFIRM` (2 checks in a row, to start live mode and to keep it going) and `TILT_TX_SETTLE_MS` (20: no sensor samples while the E220 transmits, or this long after, since its RF upsets the readings; 0.9.3+). Raise the threshold or `LIVE_CONFIRM` if wind sway still starts live mode; lower the threshold, or lengthen the windows, if a slower move isn't caught (longer windows start and end live mode later). **Host settings** (`station.toml`): `elev_axis`, `elev_cal`, `elev_tc_deg_per_c`, `elev_t_ref_c`, `elev_stop_deg`, `elev_rezero_max_deg`, `elev_zero_file`, `elev_smooth_s`, `elev_min_deg`, `elev_max_deg`, `env_rh_warn`, `env_dew_margin_c` and `env_altitude_m` (above 0 adds sea-level pressure); see `station.example.toml`.

### Box air in both boxes

From supply-box firmware 0.8.0 and host 0.12.0, the supply box at the tower base can carry a BME280 too. It reports like the tower box's: raw readings every 10 s (`$RE`) and the chip's calibration every 5 minutes (`$RF`), sent right behind the supply box's `$RS` in its slot. **The base Nano needs 0.8.0 as well**, or it rejects the new packets as bad.

![Supply box air: BME280 on the Nano's I2C through a BSS138 shifter, with an AMS1117 for its 3.3 V](docs/img/remtlm-psu-air-schematic.svg)

The supply box's I2C runs at 5 V (the INA226 module is on it) and the BME280 board you have is 3.3 V only, so it needs the same shifter and regulator as the tower box:

- **RK-301 Rev B:** both plug into the board above the Nano, and the BME280 lead goes to J2 "AIR": SDA, SCL, 3V3, GND from the square pad, the same order as the tower's J3.
- **RK-301 Rev A:** wire a BSS138 4-channel shifter module and an AMS1117-3.3 module by hand, most easily on a small ElectroCookie board: see [the hole-by-hole drawing](docs/prototype/README.md#supply-box-air-sensor-board-bme280-for-a-rk-301-rev-a). Tap the bus at the INA226 socket's pins (solder to them on the underside). The connections:

| From | To |
|---|---|
| INA226 socket SDA | shifter HV1 |
| INA226 socket SCL | shifter HV2 |
| INA226 socket VCC (+5 V) | shifter HV, AMS1117 VIN |
| INA226 socket GND | shifter GND (either), AMS1117 GND, BME280 GND and SDO |
| AMS1117 OUT (+3.3 V) | shifter LV, BME280 VCC and CSB |
| shifter LV1 | BME280 SDA |
| shifter LV2 | BME280 SCL |

  Leave the shifter's channels 3 and 4 unconnected. (Any two channels work; the drawing and the tower's sensor board use 1 and 2, the Rev B board 3 and 4.) Power the sensor from the AMS1117 module, as the tower box does, not from the Nano's 3V3 pin.

**Mounting:** the BME280 hangs on a 10–15 cm lead, stood off the box wall (the aluminum follows the outside temperature), away from the buck converter, the shunt, the Nano, the regulator and the E220, with its vent hole uncovered, and low in the box, where condensation starts. Details: [Mounting the BME280](docs/prototype/README.md#mounting-the-bme280).

**What you get:**
- The dashboard's **Box environment** card shows both boxes side by side, with everything the sensor gives (see "Web dashboard").
- The same alerts as the tower box, with the same limits: humidity at or above `env_rh_warn`, near condensation within `env_dew_margin_c` of the dew point, and the sensor not answering. Each alert names its box.
- `psu_air_c`, `psu_rh` and `psu_hpa` in `remkey-tlm.csv`, and both boxes in `tlmview` and the cloud summary.
- **Sea-level pressure:** set `env_psu_altitude_m` (the ground at the tower, in meters) and `env_altitude_m` (the top box) in `station.toml`.

**The long-term archive.** Every box air reading also goes into a record that's kept for good: one row per box per minute (the average of about six readings), one CSV per UTC day, in `env-archive\` next to `remkey-tlm.csv` (or `env_archive_dir`). Each row has the UTC and local time, the box (`tower` or `psu`), the number of readings, air temperature, humidity, dew point, pressure and sea-level pressure. That's about 200 KB a day for both boxes. With the cloud copy on, the station uploads each day's file to S3 every 5 minutes and keeps it there (see "Cloud copy"), so the history is there for questions asked in plain English long after the dashboard's 12 hours have rolled off.

### Calibrating the PA power sense

Detector outputs aren't linear in power (Kuhne says the same of MON), so remkey uses a table you measure:

1. Put a power meter (through a suitable attenuator) on the PA output. On the bench before installation is easiest.
2. Run `python -m remkey.tlmview --port <tower Nano port>` and key a carrier (Ctrl-U tune, or locally) at several drive levels.
3. For each level, note the meter's watts and the `PA pk` mV reading.
4. Enter the pairs in `station.toml` as `pa_cal = [[mV, W], ...]`. Four or five points spanning low to full power are plenty.
5. Do the same with the MKU's output for `xv_cal` if you want MON in watts too.

Until a table is entered, readings are shown in mV.

### Parsing the MKU status

The manual lists what `s` reports (sequencer delays, frequency settings, reference PLL state) but not the reply's exact format, so it is relayed and displayed as-is. Once you've captured a real reply (Ctrl-K, `tlmview`, or the station log), its fields can be parsed so that, for example, a reference-PLL problem raises an alert from the serial status as well as from LD.

## Protocol reference

- Network protocol: JSON lines over TCP, documented in `host/remkey/protocol.py`.
- Serial protocol: newline-terminated commands at 115200 baud, documented at the top of `firmware/remkey/remkey.ino`.
- Telemetry packets: `$RT,...` tower readings, `$RS,...` supply-box readings, `$RP,...` optional top-box supply readings, `$RK,...` transverter replies, from 0.7.0 `$RA,...` dish elevation, `$RB,...` box air and `$RC,...` the BME280's calibration constants, and from 0.8.0 `$RE,...` and `$RF,...`, the same two from the supply box, documented in `firmware/remtlm/tlm_proto.h`.

## Ideas for expansion

Ideas that have been looked into but not built. Each has its own page in `docs/`.

- **Off-the-shelf humidity sensors** ([docs/off-the-shelf-env-sensors.md](docs/off-the-shelf-env-sensors.md)): for stations that want humidity and condensation alerts without building an RK-301 or RK-302 box. It covers why the base's E220 can't receive a YoLink sensor, and compares sensors whose readings the station service could take in: Ecowitt (through an RTL-SDR and `rtl_433`, or Ecowitt's gateway), Shelly H&T Gen3, YoLink through its hub's API, SensorPush, SwitchBot and Govee. It ends with a sketch of how they'd feed the existing box-air alerts, dashboard and archive. The best fit is an Ecowitt sensor read locally, with no account. Nothing on that page is implemented or tested.

## Related

- [hamradiogenai](https://github.com/rusk2ua/hamradiogenai) ([website](https://rusk2ua.github.io/hamradiogenai/)): a guide to using generative AI for amateur radio projects. remkey is one of its gallery projects, and its field notes include remkey's real-station findings.
- [10ghzdx.com/mud2026](https://10ghzdx.com/mud2026): landing page for the author's Microwave Update 2026 talk, where remkey was one of the demos.

## License

MIT. © 2026 Rus Healy, K2UA.
