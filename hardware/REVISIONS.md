# remtlm board revisions

Part numbers: **RK-3xx** for the remtlm telemetry boards (RK = remkey; the 100 and 200
series are left for any keyer boards). Revisions are letters: A, B, C...

The part number and revision live in one place, `boards.json`. The build prints them on
each board's silkscreen and uses them in the fab-file names
(`<pn>-rev<rev>-<board>-gerbers.zip`) and the BOM header.

**Rules**

- A revision is open until it's ordered. Changes before the order stay in the same letter.
- Once a revision has been ordered, it's frozen: record the order here and tag the commit
  (`RK-301-revA`). Any later change starts the next letter. Bump it in `boards.json`, rebuild,
  and add a section below.
- Firmware and host versions are separate; a board revision lists the firmware it was
  tested with once it has been built.
- Every board with a microcontroller that has (or supports) I2C brings the bus out to a
  spare 1x4 header on 0.1 in pitch, in an easy-to-reach spot, even when nothing uses the
  bus yet, so a later sensor or module doesn't need a board spin. The standard pinout is
  SDA, SCL, VCC, GND from the square pad (as on RK-302's J3), with pull-up resistor
  footprints on SDA and SCL, left unfitted (DNP) when something else on the bus already
  pulls it up.

## Queued for the next revision

Not yet in the layouts; do these when each board is next opened.

- **RK-301 (supply box), Rev B (still open):** a spare 1x4 I2C header on the Nano's 5 V
  bus (SDA, SCL, +5V, GND: A4/A5, shared with the INA226), in addition to J2 "AIR" on the
  3.3 V side. Pull-up footprints to +5V on SDA and SCL, DNP: the INA226 module already
  pulls the bus up.
- **RK-303 (shack base), Rev B:** a spare 1x4 I2C header (SDA, SCL, +5V, GND from the
  Nano's A4/A5), with 4.7k pull-up footprints to +5V on SDA and SCL. Nothing else on this
  board pulls the bus up, so fit them when a device without its own pull-ups goes on.
  Rev A has no I2C pickup.

| Part number | Board | Current rev | Ordered | Tag |
|---|---|---|---|---|
| RK-301 | Supply box (tower base, Hammond 1590B) | B | Rev A: JLCPCB, 2026-11. Rev B: no | `RK-301-revA` |
| RK-302 | Tower top (Hammond 1590B) | B | Rev A: JLCPCB, 2026-11. Rev B: no | `RK-302-revA` |
| RK-303 | Shack base (USB, no box) | A | Rev A: JLCPCB, 2026-11 | `RK-303-revA` |

## RK-301 Rev B (2026-11)

Not yet ordered. Changes from Rev A:

- **Box air sensor (BME280), 3.3 V I2C.** In the free space above the Nano: a BSS138
  4-channel shifter in two 1x6 sockets (U4 LV row, U5 HV row, rotated 180° like the
  tower's), an AMS1117-3.3 module in a 1x3 socket (U6), and a 1x4 header J2 "AIR"
  (SDA, SCL, 3V3, GND from the square pad; the same order as RK-302 Rev B's J3). Only the
  shifter's channels 3 and 4 are used: HV3 SDA and HV4 SCL on the Nano's A4/A5 bus, which
  the INA226 shares. Needs supply-box firmware remtlm 0.8.0 or later.
- The part number and title moved to the top left, above the INA226 module, to make room.
- DRC: as Rev A (library-path notes only). 0 unconnected pads, every pad on its net.
- A Rev A board gets the same sensor with the shifter and regulator wired by hand
  (docs/img/remtlm-psu-air-schematic.svg; README section 9).

## RK-302 Rev B (2026-11)

Not yet ordered. Changes from Rev A:

- **Key line to the sequencer, watched on A3.** A new #20 wire hole, W16 "PTT 8", for
  MKU CON1 pin 8 (PTT out, active low), between GND 15 and PA SENSE. It also stays wired
  to the sequencer: the tower only listens.
- **R16 100k** pull-up from the line to +5 V, so an open line (sequencer unplugged or dead)
  reads about 2 V, not "keyed".
- **R14 47k / R15 22k** divider into A3, with **C5 100 nF** to GND. A3 stays under 5 V with
  up to about 15 V on the line, so pin 8 can be open collector or driven.
- Needs tower firmware remtlm 0.6.0 or later to report it. Rev A boards work with 0.6.0
  too, but A3 floats on them, so build their firmware with `PTT_SENSE 0` (on the
  arduino-cli command line: `-DPTT_SENSE=0`), or add the four parts off the board at the
  Nano's A3 socket pin.
- **Dish elevation and box air sensors (2026-11-25):** the shifter's spare channels 3 and 4
  now carry I2C: LV3/HV3 SDA (Nano A4), LV4/HV4 SCL (A5). Two new 1x4 headers on the
  3.3 V side, J2 "ELEV" (ADXL355 plate on the dish frame) and J3 "AIR" (BME280 in the
  box), pin order SDA, SCL, 3V3, GND (square pad = SDA), the same as the prototype
  sensor board. Needs tower firmware remtlm 0.7.0 or later. A Rev A board gets the
  same sensors through the prototype sensor board (docs/prototype).
- **18 pF on the sensor I2C lines (2026-12-14):** C6 (SDA) and C7 (SCL), 18 pF C0G discs
  on 2.5 mm pitch, from each 3.3 V line to GND, just above J2/J3. On the bench the E220's
  own transmissions made a GY-291 ADXL345 jumpy until 18 pF caps went on from SDA and SCL
  to GND at the sensor end of the lead (2026-12-13); these put the same filter at the board
  end. Keep the ones at the sensor too: the lead itself is what picks up the RF.
  About 18 pF more per line on a bus with 10k pull-ups is fine at 100 kHz.
- DRC: as Rev A (library-path notes only), plus single-spoke thermal-relief notes on two
  GND pads (C5 and R15 in the current routing; one spoke instead of two, both connected,
  solder fine). 0 unconnected pads.


## RK-301 / RK-302 / RK-303 Rev A (2026-11)

First release. All three ordered from JLCPCB in 2026-11 and frozen. The fab files are in
the `RK-30x-revA` tags.

- Through-hole, two layers. The Nano, INA226 (RK-301), buck, AMS1117-3.3 (RK-302) and
  BSS138 shifter (RK-302) modules sit in sockets. Wires solder into sized holes
  (#16 power, #18 probes, #20 signals).
- #4-40 mounting holes: 3.2 mm unplated, with a 7.6 mm copper keep-out and a silk ring
  for the standoff, split washer and pan head. Four each on RK-301 and RK-302, three on RK-303.
- 0.5 A-hold polyfuse on the logic supply (RK-301, RK-302).
- JLCPCB order-number position marked under the Nano.
- Buck module is the fixed 5 V output type (5–28 V in), not an adjustable MP1584: no
  setting needed (2026-11-15; description and docs only, no copper change).
- Paper fit check (2026-11-15): the buck, INA226 and Nano match the full-size prints.
  The 100 mm scale bar printed true.
- Pre-release drafts (2026-11-15, commits ffa92ff to cc20196) carried "v1.0" on the
  silkscreen, had M3 holes without keep-outs, and were never ordered.
- **Built and bench-tested 2026-11-27** with remtlm 0.7.1: all three boards together
  over LoRa, the supply box slotting its `$RS` after each tower `$RT`, dashboard clear.
  Not yet tested on the tower: PA sense, MKU MON, reference lock and MKU serial with the
  MKU connected; supply current under load; the ADXL355/BME280 sensor board; link margin
  over the real path.
  - RK-301: the INA226 module on hand is strapped for address **0x44** (A1 to VS), not
    0x40. remtlm 0.7.0 showed "not answering"; 0.7.1 searches 0x40–0x4F and finds it.
    Supply-side reading 14.616 V; −3 mA with no load (the INA226's zero offset).
  - RK-302: A3 has no key-line network on Rev A and floats, which reads as "keyed".
    Build the tower image with `PTT_SENSE=0` (arduino-cli:
    `-DREMTLM_ROLE=ROLE_TOWER -DPTT_SENSE=0`), or add the Rev B network by hand.
    On the bench, with no MKU connected, the reference-lock input reads unlocked; set
    `LOCK_MONITOR=0` on a station without an external 10 MHz reference.
  - The Nanos used have the current (Optiboot) bootloader: `cpu=atmega328`.
