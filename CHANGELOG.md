# Changelog

Versions are per component: the Python host package (`host/`), the remkey keyer
firmware and the remtlm telemetry firmware each carry their own version.

## 2026-12-31 (host 0.15.0)

### Host 0.15.0
- **A second system can run alongside the station** (README section 9, "A second system"),
  for example a demo pair of boards on a laptop. `system = "k2ua-demo"` in its config puts
  the name in a badge next to the dashboard's title. A named system refuses to start with
  `cloud_bucket` set, because uploads would overwrite the original station's data.
- `keyer_port = ""` runs telemetry only: no keyer, and no remote clients accepted.
- `host/demo.example.toml`: a ready config for a telemetry-only demo.
- Nothing changes for a station without a `system` name.

### remtlm (still 0.9.3)
- `LORA_CHANNEL` can be set on the build command line (`-DLORA_CHANNEL=70`), to keep a
  second system off the first one's channel. The default is still 77, so existing boards
  don't need reflashing. Tried on real boards: a tower, base and supply box on channel 70,
  with the host on a Mac (2026-12-31).

## 2026-12-31 (dashboard label)

- The supply box card calls its DS18B20 reading "Box probe" instead of "supply box", which
  looked like the air temperature in the Box environment card. A `box_temp_name` of your
  own still shows as you wrote it; alerts, the chart and the client are unchanged.
  Page only, no version change.

## 2026-12-14 (RK-302 Rev B)

### Hardware
- RK-302 Rev B (still not ordered): C6 and C7, 18 pF C0G, from the 3.3 V SDA and SCL to
  GND just above the sensor headers J2/J3. On the bench, RF from the tower's own E220 made
  the GY-291 ADXL345 jumpy until 18 pF caps went on from SDA and SCL to GND at the sensor
  (2026-12-13); these put the same filter on the board. Board re-routed (DRC: 0
  unconnected pads, every pad on its net), BOM, renders and fab files rebuilt. Not yet
  built: the fix itself is tested only at the sensor end.
- Tower sensor schematic shows C6/C7; README and the prototype notes say to fit 18 pF at
  the GY-291 if the elevation jumps when the E220 transmits.

## 2026-12-13 (host 0.14.4, remtlm 0.9.3)

### remtlm 0.9.3 (tower only)
- **The dish no longer sticks in "moving".** On the bench, 0.9.2 went into live mode and
  never left it, and the elevation jumped by about a degree. Two causes, found in the
  tower's serial output: the ADXL345's readings shift by several counts whenever the E220
  transmits (the readings taken in the quiet guard after each `$RT` sat 2000-3400 counts
  away from the rest), and in live mode it transmits every 200 ms, so the "noise" was the
  transmitter, which kept live mode going; and 0.9.2 let a single check over the threshold
  keep live mode on. Now no sample is taken while the E220's AUX is low (sending) or for
  `TILT_TX_SETTLE_MS` (20 ms) after, and staying live needs the same `LIVE_CONFIRM` (2)
  checks in a row as starting it.
- Firmware simulation: a new test disturbs the readings only while AUX is low and checks
  that `$RA` stays clean and live mode doesn't start (0.9.2 fails it). Not yet on the tower.

### Host 0.14.4
- Elevation everywhere to 0.1°: the raw angle, the zero offset and its last change, the
  elevation chart, the zero alerts and refusals, and the station log.

## 2026-12-13 (host 0.14.3, remtlm 0.9.2)

### remtlm 0.9.2 (tower only)
- **Steadier, more sensitive "moving" for the dish elevation.** On a still shelf, an
  ADXL345's noise (one count is about 0.2° near level) crossed the old test, "an axis
  changed by more than the threshold between two 200 ms averages", every few seconds,
  and each false "moving" sent live packets with the noisy 200 ms readings. Yet a slow
  move, for peaking a signal, could stay under it. Now the mean of the last two seconds
  of 200 ms averages is compared with the mean of the two seconds before
  (`LIVE_BASE_TICKS` 10), on any axis, and two checks in a row over the threshold
  (`LIVE_CONFIRM` 2) start live mode. Noise and wind sway faster than about two seconds
  average out; a steady move doesn't. `LIVE_THRESHOLD_345` is now 900 counts, a net 0.2°
  between the two means, which a 0.1°/s move reaches in about 4 s (0.5°/s in about
  1.5 s, 1°/s in about 1 s). `LIVE_THRESHOLD` (ADXL355) stays 350. Live mode ends
  `LIVE_HOLD_MS` plus up to about 2 s after the dish stops. The ring of averages is kept
  in 16-count steps (int16) to save RAM.
- No packet change: base and supply box don't need reflashing for this.
- Firmware simulation: new tests that ±2-count jitter and a ±3-count 1.25 Hz sway
  don't start live mode (0.9.1 failed the first), and that a 0.1°/s move with noise
  does (about 4.2 s). Built in CI; not yet on the tower.

### Host 0.14.3
- **Smoother elevation on the dashboard, shown to 0.1°.** While the dish is still, the
  dial shows the mean of the last `elev_smooth_s` (10 s, new in station.toml; 0 = off) of
  readings. A still reading more than 0.2° from that mean starts it over, so a real move
  never lags. While the dish moves, the dial follows each live reading. The raw angle row
  shows 0.01°. The elevation chart shows what the dial shows; the Zero and the CSV use
  the readings as received.
- **Dish elevation: the button is now "Zero: dish is on the 0° stop"** (was "Re-zero").
  It still asks for confirmation before anything changes, and the confirm box now says
  plainly what OK does. The "not zeroed yet" hint and the station alerts use the new
  name too ("dish zeroed on the 0° stop"). Only the wording changed: the zero itself, its
  limits and `elev-zero.json` are the same. The button is on the station's own dashboard
  only; the read-only cloud copy hides it, as before.
- Tested with the host test suite (new smoothing tests in tests/test_adxl345.py) and a
  headless-browser render of the dish card (ADXL345 readings), not yet on the station.

## 2026-12-12 (host 0.14.2)

### Host 0.14.2
- **RF filter for the supply box.** Transmitting 1500 W on 28 MHz with the antenna about
  30 ft above the supply box made the current read erratically, sometimes negative. The
  RF is rectified in the INA226's shunt inputs, so the chip measures an offset that isn't
  there and the `$RS` carries it with a valid checksum. The station now drops a `$RS`
  whose current dips below `rf_i_floor` (-0.1 A) or whose voltage swings more than
  `rf_v_spread` (1.0 V) within one interval: no chart point, no min/max, no alert, and the
  client and dashboard hold the last good V and I (with the packet's own box temperature).
  The CSV still logs every reading as received. The dashboard's supply card counts the
  dropped readings ("RF-rejected readings"), the log notes them once a minute, and history
  reloaded from the CSV after a restart skips them too. `0` turns either check off.
- Negative current for 15 readings in a row raises one alert: steady RF pickup, or the
  shunt's sense leads reversed. It clears on the next good reading.
- `i_max_alert` needs `i_max_alert_packets` (2) readings in a row over the limit, so one
  wild peak no longer raises "tower current HIGH". Applies to both INA226s.
- `remkey.powerstats` leaves RF-dropped supply-box rows out of its ranges and suggested
  limits, and says how many it left out.
- Tested with the host test suite (new tests/test_rf_filter.py), not yet on the station.
  The real fix is in the hardware: ferrites and an RC filter at the INA226 inputs.

## 2026-12-11 (remtlm 0.9.1, host 0.14.1)

### remtlm 0.9.1 (all roles; the base is the one that needs it)
- Fix: at boot the Nano reads the E220's configuration. If a packet from the tower or
  the supply box was still coming out of the module at that moment, its last bytes
  landed in front of the reply and the read failed (`C:ERR read config: Save mode
  returned not recognized!`). The base then never polled the noise floor until its
  next reset. Now each role drops whatever is waiting, tries up to 5 times 300 ms
  apart, and reports an error only if all fail; the base then tries again every 30 s
  between packets. The module keeps receiving on its saved configuration throughout.

### Host 0.14.1
- A later `C:ok` after a `C:ERR` is logged as recovered. `C:written` (the first boot
  on a new module) is no longer reported as an E220 error.

## 2026-12-08 (remtlm 0.9.0, host 0.14.0)

### remtlm 0.9.0 (tower; the base and supply box don't need it)
- The dish elevation sensor can be an **ADXL345** (GY-291 boards) as well as an
  ADXL355. The tower tells them apart by chip ID at either address (0x1D or 0x53),
  sets the ADXL345 up for full resolution at +-2 g and a 25 Hz output rate, and scales
  its readings x1000 to the ADXL355's counts, so the host's math is the same for both.
  `$RA` says which chip it is in its ok field (1 = ADXL355, 2 = ADXL345, which has no
  temperature, so t_raw is 0). Older hosts read ok=2 as "answering".
- Movement detection uses `LIVE_THRESHOLD_345` (1500 counts, about 0.34 deg) for the
  noisier ADXL345, so sensor noise alone doesn't start live mode.
- Boot and status lines name the chip: `I:ADXL345 ok`, `I:ADXL345 not answering`,
  `I:dish sensor (ADXL355/ADXL345) not found`.

### Host 0.14.0
- **Re-zero on the dish's stop** (dashboard button in the elevation card). With the
  dish resting on its fixed stop, the station averages the last 30 s of still readings
  and from then on adds the offset that makes them read `elev_stop_deg` (0). This is
  how the ADXL345's temperature drift (a few degrees over a year) is taken out. Refused
  while the dish moves, with fewer than 3 still readings, with more than 0.5 deg of
  spread (wind), or more than `elev_rezero_max_deg` (3 deg; 20 for the first zero)
  from the stop. Kept in `elev-zero.json` next to the telemetry CSV, with a history of
  every re-zero and the box air temperature at the time; it applies only to the sensor
  type and `station.toml` elevation settings it was taken with.
- The dashboard, alerts, cloud summary and `tlmview` name the sensor and leave out the
  temperature for an ADXL345; `elev_tc_deg_per_c` is not applied to it.
- New settings: `elev_stop_deg`, `elev_rezero_max_deg`, `elev_zero_file`.

## 2026-12-05 (host 0.13.2)

### Host 0.13.2
- The Mac sidetone is now the default (`mac_sidetone = true`): it plays in the same
  headphones as the AnyDesk receive audio, and AirPods have proved fine for sending at
  18 WPM. Set `mac_sidetone = false` to use the travel Nano's tone; Ctrl-A still toggles.
- With no keyer version known (`--dry-run`) the client leaves the sidetone alone and says
  nothing, instead of warning about old firmware.

## 2026-12-05 (host 0.13.1)

### Host 0.13.1
- Fix: the serial reader asked pyserial for 64 bytes at a time, which waits until 64
  bytes arrive or the 0.2 s timeout passes. Short lines came through in clumps up to
  200 ms apart. That scrambled the Mac sidetone (a dit's key-down and key-up often
  landed together) and also delayed every paddle character on its way to the station.
  It now reads what's waiting, so each line is handled when its newline arrives.
- Key events (`Y:1` / `Y:0`) go from the serial thread straight to the tone generator
  instead of queueing on the event loop.

## 2026-12-05 (host 0.13.0, remkey 0.5.0)

### remkey firmware 0.5.0
- `Z:1` turns on key-event reports: every key-down and key-up (paddle or echoed text) is
  sent to the host as `Y:1` / `Y:0`. Off by default, so older clients see no change.
- Only the client (travel) Nano needs it; the station Nano doesn't need a reflash.

### Host 0.13.0
- Mac sidetone: with `mac_sidetone = true` (or **Ctrl-A**) the client plays the sidetone
  on the Mac's audio output from the keyer's `Y:` events, with 5 ms raised-cosine edges,
  and mutes the Nano's tone. New optional extra `.[sidetone]` (sounddevice, numpy).
  Settings `mac_sidetone_volume` and `mac_sidetone_device`. Warns when the output is
  Bluetooth, when the keyer firmware is older than 0.5.0, and when the audio packages are
  missing; a key-down held over 3 s is treated as a lost key-up and goes quiet.

## 2026-11-27 (remtlm 0.7.1)

### remtlm firmware
- The INA226 is found at any address from 0x40 to 0x4F, not just 0x40. A supply-box
  module strapped for 0x44 (A1 to VS) passed every wiring check but showed "not
  answering" on the dashboard. `INA226_ADDR` is still tried first; the boot and retry
  lines now say where it was found (`I:INA226 ok at 0x44`).
- `firmware/tools/i2c_check` reports the same acceptance rule.
- `LOCK_MONITOR` can be set on the command line (`-DLOCK_MONITOR=0`), like `PTT_SENSE`.
- Only the PSU image and a tower built with `PWR_ENABLE 1` behave differently; the tower
  and base Nanos need no reflash.

### Hardware
- `hardware/REVISIONS.md`: the three Rev A boards built and bench-tested together with
  0.7.1, with what was learned (INA226 at 0x44 on RK-301; `PTT_SENSE=0` on RK-302 Rev A).

## 2026-12-02 (client prototype board)

- `docs/prototype/proto-client-board.svg/.png`: the remkey client Nano on an ElectroCookie
  mini (pins in D and H, rows 2–16), finishing it with the 3.5 mm sidetone jack (D9, 220 Ω,
  100 µF, 10k; the unused A6/A7 rows as tie points) and the 10k speed pot (A0), with build
  steps. Hole and strip use checked by the generator.

## 2026-12-01 (host 0.12.1)

### Dashboard
- Calmer charts: a centered moving average that restarts at gaps, with a window that grows
  with the range shown (supply voltage 60 s, current average 20 s, temperatures 2 min; box
  air 10 min, 20 min at 12 h). The current's peak and the PA output aren't smoothed. The
  legend says how much each chart is smoothed.
- Minimum vertical spans, so noise below what matters draws flat: supply 1 V (100 mV
  shows as a tenth of the chart), current 1 A from zero, temperatures 5 °C, humidity
  10% RH, pressure 3 hPa, elevation 1°, PA output 50 mV (1 W calibrated).
- Box environment card: a box whose sensor isn't answering shows that once, in its Sensor
  row, and dashes in the rest of its column.

## 2026-11-30 (supply box air sensor prototype)

- `docs/prototype/proto-psu-sensors.svg/.png`: an ElectroCookie layout for adding the
  BME280 to a RK-301 Rev A supply box (BSS138 shifter, AMS1117-3.3, four wires to the
  INA226 socket's SDA, SCL, VCC and GND pins), with build steps and parts.

## 2026-11-30 (remtlm 0.8.0, host 0.12.0, RK-301 Rev B)

### remtlm firmware
- Supply box air: the PSU role reads a BME280 (or BMP280) like the tower box, sending raw
  readings as `$RE` every 10 s and the calibration as `$RF` every 5 minutes, right behind
  its `$RS` in the slot after each tower `$RT`, at most one of them per slot. "Not found"
  every 30 s when missing. `ENV_ENABLE` covers both roles.
- **Reflash the base** with 0.8.0: older base firmware rejects `$RE`/`$RF`. The base counts
  them as the supply box's for `R:psu` signal strength.
- PSU image 66% of flash, 48% of RAM; tower and base unchanged in behavior.

### Host
- Box air per box ("tower", "psu"): calibration, readings, alerts with the same limits
  (`env_rh_warn`, `env_dew_margin_c`) naming their box, `psu_air_c`/`psu_rh`/`psu_hpa` in
  the CSV, both boxes in `tlmview` and the cloud summary. `env_psu_altitude_m` for the
  supply box's sea-level pressure. 3-hour pressure trend for each box.
- Long-term box air archive: one row per box per minute, one CSV per UTC day, kept for good
  in `env-archive/` next to the telemetry CSV (`env_archive_dir`), and uploaded with the
  cloud copy to `data/archive/env/` with an index page (every 5 minutes, only changed files,
  backlog a few files per round).
- Dashboard: a "Box environment" card with both boxes side by side (temperature, humidity,
  dew point and margin, pressure, sea-level pressure, 3-hour trend, since reset), and a
  collapsible "Historical Environmental Data" section at the bottom with temperature and dew
  point, humidity and pressure charts for both boxes. Tower box air left the dish card and
  the temperatures chart. Redeploy the cloud page (`cloud/deploy.sh`).

### Hardware
- RK-301 Rev B: BSS138 shifter (channels 3 and 4), AMS1117-3.3 and J2 "AIR" above the Nano
  for the supply box's BME280. `docs/img/remtlm-psu-air-schematic.svg`; hand-wiring table
  for Rev A in the README.

## 2026-11-30 (docs)

- The 0.7.0 notes wrongly said the base Nano didn't need reflashing. It does: a base older
  than 0.7.0 logs `E:bad packet` for every `$RA`, `$RB` and `$RC`. README bring-up and the
  0.7.0 entry corrected.

## 2026-11-25 (overview diagrams)

### Docs
- README: "How remkey works" and "How remtlm works", each with a block diagram and a
  stand-alone narrative (one-paragraph summary, then the three key ideas) that can go
  straight into a talk. The ASCII diagrams stay as plain-text versions.
- `docs/img/remkey-block-diagram.svg/.png` and `remtlm-block-diagram.svg/.png` (PNG at
  3200 px wide for slides), generated by `docs/img/make_block_diagrams.py`.

## 2026-11-25 (remtlm 0.7.0, host 0.11.0, RK-302 Rev B)

### remtlm firmware
- Dish elevation: an ADXL355 on the frame that carries both dishes (10 and 24 GHz, one
  actuator, one sensor), on I2C. New `$RA` packet with the raw x/y/z average and the
  sensor temperature, sent just before each `$RT`.
- Live mode: while the dish moves (an axis changes by more than `LIVE_THRESHOLD` between
  200 ms averages), a `$RA` every 200 ms until it has been still for 3 s. Live packets
  skip the 450 ms after each `$RT` (the supply box's slot), and no MKU poll starts while
  the dish moves.
- Box air: a BME280 (or a BMP280, without humidity). `$RB` raw readings every 10 s, `$RC`
  calibration constants after boot and every 5 minutes.
- Both sensors are found at either I2C address, re-found if they drop out, and reported as
  "not found" every 30 s when missing. `TILT_ENABLE` / `ENV_ENABLE` in `config.h`.
- Tower image: 73% of flash, 62% of RAM (80% / 65% with the top-box INA226).
- **Reflash the base** with 0.7.0 or later: older base firmware rejects `$RA`, `$RB` and
  `$RC` as bad packets. (Corrected 2026-11-30: this entry first said the base needed no
  reflash.) The supply box ignores the new packets either way.

### Host
- Elevation from the raw axes (independent of the plate's roll), with a one-time
  calibration in `station.toml` (`elev_cal` inclinometer pairs, `elev_axis`) and a
  temperature coefficient fitted by the new `python -m remkey.elevfit`.
- BME280 compensation (Bosch reference formulas), dew point, optional sea-level
  pressure; alerts for box humidity (`env_rh_warn`) and near-condensation
  (`env_dew_margin_c`).
- Dashboard: a panel-meter elevation dial that follows the dish at 5 readings a second
  (new `elev` event on the live stream), box air readings, an elevation chart, box air in
  the temperatures chart. Cloud summary and `tlmview` show both.
- CSV log gains `elev_deg`, `elev_raw_deg`, `tilt_temp_c`, `box_air_c`, `box_rh`,
  `box_hpa` (an older log file is set aside and a new one started).

### Hardware
- RK-302 Rev B (not yet ordered): the shifter's spare channels 3 and 4 carry I2C to A4/A5;
  new 1x4 headers J2 "ELEV" (ADXL355 plate) and J3 "AIR" (BME280), pinned SDA, SCL,
  3V3, GND.
- `docs/prototype`: a sensor board for a RK-302 Rev A (ElectroCookie mini, the same BSS138
  4-channel module, same lead pinout).
- `docs/img/remtlm-tower-sensors-schematic.svg`.

## 2026-11-20 (tower checklist)

### Docs
- `docs/prototype/tower-checklist.pdf` and `.xlsx`: a 67-step assembly checklist for the
  tower-top prototype board, in build order, with meter and power-up checks.
  `make_checklist.py` regenerates both.

## 2026-11-20 (remtlm 0.6.1)

### remtlm firmware
- Key line: hysteresis (keyed below 1.0 V, released above 1.5 V), so a line near the
  threshold doesn't flicker.
- Lock and key-line changes still send a packet right away, but at most one extra
  packet per 300 ms (`CHANGE_GAP_MS`). On the bench, a floating A3 sent about 12
  packets a second, enough to crowd out the supply box on the shared channel.

## 2026-11-20 (remtlm 0.6.0, host 0.10.0)

### remtlm firmware
- The tower watches the key line to the sequencer: MKU CON1 pin 8, PTT out, active
  low, on A3 through a 100k pull-up and a 47k/22k divider (safe to about 15 V, open
  line reads "not keyed"). `$RT` gains two fields before the callsign: `ptt` (1 =
  keyed at any point in the interval, 0 = not, 2 = not monitored) and `ptt_mv` (line
  voltage). A change goes out right away. Base and PSU behavior is unchanged.

### Host
- Parses both the old 10-field and the new 12-field `$RT`.
- New alerts: "MKU transmitting but NO PA output" (MON at or above `mon_tx_mv`, PA
  sense below `pa_tx_mv`, for `pa_silent_s`), which says whether the key line was
  asserted, so you know whether to look at the sequencer/PA or the MKU; and "key line
  held KEYED" after `ptt_stuck_s`, with the supply current and PA heatsink temperature.
- The dashboard, cloud summary and `tlmview` show the key line; the CSV log gains
  `key_line` and `key_line_v` (an older log file is set aside and a new one started).

### Hardware
- RK-301, RK-302 and RK-303 Rev A are recorded as ordered (JLCPCB, 2026-11) and frozen.
- RK-302 Rev B: a #20 hole for MKU CON1 pin 8 (W16, "PTT 8") and the key-line network
  on A3 (R16 100k pull-up, R14 47k / R15 22k, C5 100 nF). Rerouted, DRC clean apart from
  the usual library-path notes and one single-spoke thermal on C5. New fab files.
- Tower signals schematic shows the network.

### Docs
- Tower prototype: the key-line network takes rows 12-13. The PTC moves into the
  +13.8 V lead, and the DS18B20 pull-up to the Nano carrier's D5/5V terminals.

## 2026-11-20 (tower prototype)

### Docs
- `docs/prototype/`: a one-board ElectroCookie layout for the tower-top node
  (`proto-tower-board`): the E220 in a tall socket lying over rows 1-8 with the buck
  on foam tape under it, the PA/MON/LD inputs, the MKU level shifter (3.3 V side from
  the Nano's 3V3 pin), two DS18B20s and the PTC. `make_proto.py` now checks the
  layout: every hole used once, one net per strip. README: build order, Nano and
  field-wire tables, parts, and bring-up steps.

## 2026-11-20 (remtlm 0.5.0, host 0.9.0)

### remtlm firmware
- The base reports signal strength. Its E220 now adds an RSSI byte to every packet
  it receives; the base prints it as `R:tower,<dBm>` or `R:psu,<dBm>` after the
  packet. Every 10 s, between packets, it also reads the module's noise-floor
  register and prints `N:<dBm>`. The first boot after the update rewrites the
  module's settings once (`C:written`). Tower and supply-box behavior is unchanged,
  so only the base Nano needs the new firmware.

### Host
- The station collects the `R:` and `N:` lines. The dashboard's tower and supply-box
  cards show "Signal at shack": latest RSSI, 5-minute average and worst case, and
  the margin over the noise floor (a warning below 10 dB). The cloud summary and
  `tlmview` show the same.

## 2026-11-20 (docs)

### Docs
- README, remtlm "Build and check": the `arduino-cli lib install` line for remtlm's
  libraries; how to set the role on the `arduino-cli compile` command line instead of
  editing `config.h`; the `atmega328old` fallback; CH340 vs. FTDI COM numbering; and
  how to use `i2c_check` to find a Nano with a damaged A4/A5 pin.

## 2026-11-18 (host 0.8.2)

### Host
- The station keeps the shack receiver's startup report. The telemetry port no longer
  flushes what the base Nano prints after its reset, so `V:remtlm … base` and
  `C:ok ch=…` (or `C:ERR …`) reach the log. The dashboard and the cloud summary now
  show a "Shack receiver" line: port open or disconnected, firmware version, and
  whether the Nano could read the E220's configuration. A `C:ERR` raises an alert.
- SerialLink holds any lines that arrive before the owner attaches its handler, so
  nothing printed right after the port opens is lost.

## 2026-11-18

### Docs
- `docs/prototype/`: hole-by-hole wiring diagrams for a bench prototype of the shack and
  supply-box nodes on ElectroCookie mini boards with Nano screw-terminal carriers. Covers
  the E220 board, the interface boards with the E220 dividers, and the supply-box power
  board with the polyfuse, buck and INA226. Includes Nano terminal lists, parts and
  bring-up order.

## 2026-11-15 (evening)

### Docs
- The 5 V buck is the fixed-output mini module (5–28 V in), not an adjustable MP1584:
  README parts table, build plan, hardware README, board BOMs and the supply-box and
  tower-power schematics updated, with nothing left to set. The schematics also show
  the 0.5 A polyfuse instead of a 1 A fuse. `VREF_MV` still comes from measuring the
  actual 5 V rail.

## 2026-11-15 (later)

### Hardware: part numbers and Rev A
- Boards numbered RK-301 (supply box), RK-302 (tower top) and RK-303 (shack base), all
  Rev A. The part number and revision come from `hardware/boards.json`, appear on the
  silkscreen, in the fab-file names and in the BOM header, and are logged in
  `hardware/REVISIONS.md` (frozen once ordered; changes after that start a new letter).
- #4-40 mounting holes near the corners (four, four, three), each with a 7.6 mm copper
  keep-out and a silk ring for the hardware.
- JLCPCB order-number position marked under each Nano.
- Letter-size fit-check prints with a 100 mm scale bar; the build re-routes a board
  until DRC shows nothing unconnected.

## 2026-11-15

### Hardware (new)
- `hardware/`: KiCad boards for the three remtlm nodes (supply box and tower
  top for Hammond 1590B boxes, plus the shack base), through-hole with the
  Nano, INA226, buck, shifter and 3.3 V modules in sockets. Wires solder straight
  into sized holes (#16 power, #18 probes, #20 signals). Each board has
  JLCPCB-ready Gerbers, a BOM and renders, and is generated by a script in
  `hardware/gen/` that also checks every pad's net after Freerouting routes it.
  Module footprints come from photos and a caliper reading: not yet test-fitted.

## 2026-11-13 (later)

### Host package 0.8.1
- Cloud copy: the station also uploads `data/summary.html` every minute, a
  plain, script-free page with the current readings and recent alerts, so Claude
  can read the station's status from any app (its web fetch reads HTML but not
  JSON from the site).
- New `host\Install-remkey.bat [cloud]`: installs into the same Python that
  `Start-remkey.bat` runs (`host\.venv` if present). The README now uses it;
  plain `py -m pip` missed the venv, so new dependencies never reached the station.
- "boto3 not installed" now names the Python the station runs and how to fix it.
- `pyproject.toml`: SPDX license string and the `remkey.web` package listed, which
  clears setuptools' deprecation warnings during install.

## 2026-11-13

### Host package 0.8.0: cloud copy of the dashboard
- The station service can push telemetry snapshots to S3 (`cloud_bucket` in
  `station.toml`): current state every 15 s, the last hour every minute, 12 hours
  every 5 minutes. Uploads run in a worker thread with short timeouts, one at a
  time; failures are logged once (then every 10 minutes) and never touch keying.
  The remote session (client address, PTT) is left out. Optional dependency:
  `pip install -e ".[cloud]"` (boto3).
- The dashboard page has a cloud mode: polls the uploaded JSON, shows how old the
  data is, read-only.
- New `cloud/`: CloudFormation template (private S3 bucket, CloudFront with an
  ACM certificate, a CloudFront Function for the password prompt and the secret
  path, Route 53 records, an IAM user that can only write `data/`) and
  `cloud/deploy.sh` to deploy it from the Mac. CI lints both.

### Host package 0.7.0: web dashboard
- The station service can serve a live telemetry page (`dash_port = 8080` in
  `station.toml`) for another computer, tablet or phone on the home network or
  Tailscale: supply box and tower-top readings, transverter status, history
  charts (15 min to 12 h, reloaded from `remkey-tlm.csv` after a restart) and the
  alert log. Plain asyncio, HTTP and Server-Sent Events: no new dependencies,
  and the page itself loads nothing from the internet.
- Buttons: add a marker (to the station log, the alert list and the Mac client),
  reset min/max and link counts, clear the alert list. Nothing on the page can
  key the radio or reach the tower.
- Answers only `dash_allow` addresses (default: private ranges and Tailscale),
  only to IP or plain machine/`*.local`/`*.ts.net` host names (DNS-rebinding
  guard), and takes button presses only with the page's own request header. If
  the dashboard can't start, keying still comes up.
- New module `host/remkey/dashboard.py`, page `host/remkey/web/dashboard.html`,
  tests `host/tests/test_dashboard.py`; README section 9 "Web dashboard".

## 2026-11-11

### remtlm firmware 0.4.0: supply box at the tower base
- New **PSU** role (`REMTLM_ROLE ROLE_PSU`, `pio run -e psu`) for a third Nano in
  the supply box at the tower base: INA226 + shunt on the supply output (voltage
  and current going up the tower, min / avg / max per interval) and one DS18B20
  for the box temperature, sent as a new `$RS` packet with its own sequence
  number and uptime. Same pins as the tower Nano for the E220, D5 and I2C.
- Both senders share channel 77. The PSU node listens and sends its `$RS` ~60 ms
  after each tower `$RT`, in the gap before the tower's next packet; with no
  tower heard for 3.5 s it sends every 2 s on its own. It only touches the
  DS18B20 bus right after its own packet, so the bus can't garble an incoming `$RT`.
- TOWER: the INA226 is now optional and off by default (`PWR_ENABLE 0`). Turn it
  on for a second INA226 at the top and a measured cable drop.
- BASE: accepts `$RS`. **Reflash the base**: 0.3.0 rejects `$RS` as a bad packet.
- INA226 reads are more robust next to SoftwareSerial (which holds interrupts off
  ~1 ms per received byte and can time out an I2C read): the INA226 counts as
  gone only after 5 failed reads in a row (`PWR_FAIL_LIMIT`), the PSU skips I2C
  while the E220's AUX is low (a packet arriving), and the tower skips it during
  an MKU serial poll.
- `TLM_MAX_LINE` 80 → 96 (worst-case `$RS` is 80 bytes with CR/LF).
- New host-side simulation of the sketch (`tests/firmware_sim/remtlm_sim.cpp`,
  mocked E220 / OneWire / INA226), run for tower, tower with INA226, base and psu
  by `tests/firmware_sim/run.sh`. CI also builds the psu and tower-with-INA226 images.

### Host package 0.6.0
- Parses `$RS`; separate link statistics, link-up and stale alerts for the
  supply box (`tower-base supply box lost`), a box temperature alert
  (`box_temp_name`, `box_temp_warn_c`), and voltage alerts labeled by where they
  were measured (`at tower base` / `tower-top`).
- Ctrl-V / the supply line show the base supply, box temperature and link loss;
  with a top INA226 as well, the top voltage and the measured cable drop. The
  cable-resistance fit uses only top-box voltage and says so when there is none.
- CSV: new `supply_at`, `box_temp_c` and `top_v_avg` columns (an old file is
  rotated aside automatically); supply-box rows are logged while the tower is silent.
- `powerstats` fits the cable only on top-box voltage; `tlmview` shows `$RS` lines.
- New schematic `docs/img/remtlm-psu-box-schematic.svg`; README section 9 and
  the build plan (new phase 5S) cover the supply box.

## 2026-10-28

### Station launcher
- `host/Start-remkey.bat`: starts the station service from its own folder (venv if
  present, else `py`) for a Task Scheduler "At log on" task; keeps the window
  open with the exit code if the service stops. README section 4 now uses it and
  covers switching console QuickEdit off in the registry, which closes the gap
  before remkey's own QuickEdit fix runs at logon.
- `.venv/` added to `.gitignore`; `.bat`/`.cmd` files kept with CRLF line endings.

### Host package 0.5.1
- `python -m remkey.e220`: read and decode an E220-900T22D's settings, or store
  remtlm's settings (`--write`), through any 3.3 V USB serial adapter such as an
  FT232. Wiring in README section 9. (`remkey.__version__` now matches
  `pyproject.toml`.)

## 2026-10-27

### Docs
- New `docs/remote-access-tailscale-nordvpn.md`: reach the station over Tailscale
  while NordVPN stays on the shack PC. Tested on the real station: NordVPN's
  firewall blocks inbound TCP on the Tailscale adapter, so the station listens on
  127.0.0.1 and `tailscale serve` publishes it to the tailnet. Also covers NordVPN
  settings (kill switch, Meshnet, why not to split-tunnel `tailscaled`), Mac/iPad
  limits, other station software, and a pre-trip test list. README section 5 now
  recommends Tailscale; `station.example.toml` defaults to `127.0.0.1`.

## 2026-10-26

### remkey firmware 0.4.1
- Long paddle runs now stream instead of waiting for the paddle to be released.
  A held dah paddle never leaves the 2-dit gap that ends a character, so the
  whole run used to sit in the decoder and was cut to 10 elements. Now, when a
  6th dah follows `-----`, the five go out as a `0` and the run continues, so
  the far end hears `0 0 0 ...` about one group behind, then the leftover (T, M,
  O or `{----}`) when you stop. Any other run that fills the 10-element buffer
  goes out as a raw pattern and continues, so nothing is dropped. Client Nano
  only; the station and host are unchanged. Simulation tests added.

### remkey firmware 0.4.0
- Fix: the station watchdog could fire spuriously right after a heartbeat. The
  heartbeat stamps `lastRxMs` with `millis()`, which can be a tick later than the
  loop's `now`; the unsigned `now - lastRxMs` then wrapped to ~4.29e9 and dropped
  PTT with `!:WDOG`. More serial traffic (CW text) made it much more likely. The
  comparison is now signed. Simulation regression test added.
- PTT input reports both edges: `B:P` when it closes, `B:R` when it opens, and
  `B:H` at power-up if it is already closed (instead of a phantom press).

### Host package 0.5.0
- Client: `ptt_switch = "latching"` in `client.toml` for an SPST toggle switch.
  Station PTT follows the switch; switch off is the graceful release. After a
  safety stop with the switch still ON, the client says so and waits for the
  switch to be cycled; a switch left ON at startup never keys. Default stays
  `"momentary"` (press toggles).
- Station: turns off Windows console QuickEdit at startup, so a stray click in
  the service window can no longer freeze it (and trip the Nano watchdog).
- Client: a connection timeout now prints `TimeoutError` instead of a blank
  `station link:` message.

## 2026-10-25

### remkey firmware 0.3.0
- PTT-off is a graceful release: queued CW is keyed out, then PTT is held for
  `PTT_HANG_MS` (2 s; the station service sets it with `J:<ms>`), restarted by any
  CW arriving meanwhile. `O` drops PTT immediately; the watchdog stays immediate.
- The Nano reports actual PTT output changes (`P:1` / `P:0`).
- Client: the PTT button reports a just-finished character before `B:P`.

### Host package 0.4.0
- Station: graceful release via the Nano; safety stops use `O`; `ptt_hang_ms` in
  `station.toml`; PTT state comes from the Nano's reports; Esc during a release
  drops PTT at once.
- Client: shows "releasing"; PTT pressed during a release keeps PTT on; quitting
  waits for the release (Ctrl-Q twice to force).

### remkey firmware 0.2.0
- On-board LED (D13) flashes with the CW being sent on both roles; polarity set by
  `LED_ACTIVE_LOW` (default 1).
- PTT indication moved to an optional external LED on D12.

## 2026-10-21 (later)

### remtlm firmware 0.3.0
- INA226 supply monitor on I2C: voltage at the tower enclosure and current through
  a high-side shunt, min/max/average per interval, sent as `$RP` packets.

### Host package 0.3.0
- Supply readings in the client (Ctrl-V, Ctrl-P, after-TX summary), alerts for
  low/high voltage, high/low current and INA226 failure, CSV columns.
- Cable loop resistance and supply voltage at the base, fitted from the readings,
  with a wire-gauge check.
- `python -m remkey.powerstats`: receive/transmit supply statistics from the CSV
  log and suggested alert limits.
- Default shunt is a 20 A / 75 mV panel-meter shunt (`SHUNT_UOHM 3750`, 21.8 A full scale).

### Fixes
- remkey firmware: keyer enums moved to `keyer_types.h` so the Arduino build's
  generated prototypes compile (CI failure on the client and station images).
- README: the 927 MHz link is part of the amateur station (Part 97), not Part 15.

## 2026-10-21

### Docs
- `docs/build-plan.md`: phased build checklist.

### Host package 0.2.0
- Tower telemetry: `$RT` readings and `$RK` transverter replies from the remtlm base
  Nano, calibration tables (mV to watts), link-loss statistics, CSV log.
- Client: Ctrl-P (tower readings), Ctrl-K (Kuhne MKU 10 G5 status and version),
  alerts for reference unlock, over-temperature and telemetry loss, peak PA power
  summary after each transmission.
- `python -m remkey.tlmview` bench viewer for calibration.

### remtlm firmware 0.2.0
- Kuhne MKU 10 G5 support: read-only serial polling (`v` at boot, `s` every
  minute), LD reference-lock on an analog input, second DS18B20 for the case.

### remtlm firmware 0.1.0
- Tower telemetry over an E220-900T22D LoRa link on 927.125 MHz: PA and
  transverter power sense (peak and average), lock input, DS18B20 temperature.

### Host package 0.1.0 / remkey firmware 0.1.0
- Remote paddle CW: client Nano decodes the paddle with local sidetone, station
  Nano re-keys with exact timing; PTT button; HMAC-authenticated TCP link;
  heartbeat and Nano watchdog safety-offs; keyboard CW and prosigns.
