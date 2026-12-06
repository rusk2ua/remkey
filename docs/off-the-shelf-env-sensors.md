# Idea: off-the-shelf humidity sensors for remtlm

**Status: an idea, not a feature.** Nothing here is built, and none of these
products has been tried with remkey. remtlm itself hasn't run on real hardware yet
(see the status note in the README). This page collects what was found in December
2026 so the work can start from facts. Check each "unverified" item before writing code.

## Why

remtlm already reports box air. A BME280 in the tower box (`$RB`, remtlm 0.7.0+) and
one in the supply box (`$RE`, 0.8.0+) give temperature, humidity, pressure and dew
point. They drive the humidity and condensation alerts (`env_rh_warn`,
`env_dew_margin_c`), the dashboard's Box environment card and the long-term
`env-archive\` CSVs.

That needs the RK-301 or RK-302 board, or a hand-wired Nano, an E220 and a level
shifter. Some stations only want humidity monitoring: in the shack, an outdoor
equipment box, or a feed-line entry panel. They'd rather buy a battery sensor than
build a box.

The question came from a friend's YoLink YS8003. Could the station side read it with
no hardware changes?

## Short answer on YoLink

No. The base's E220-900T22D can't receive a YoLink sensor:

- **The E220 isn't a raw LoRa radio.** Ebyte's firmware sits between the LLCC68 chip
  and the UART. You choose the channel, air rate, address and power. Ebyte's own
  framing goes on the air, so the module only exchanges packets with other Ebyte modules.
- **YoLink's radio protocol is closed.** The sensor pairs with a YoLink hub through
  the app and a cloud account, and YoLink says its traffic is encrypted. The YS8003
  manual says the sensor "does not connect directly" to Wi-Fi and needs a YoLink hub.
- **The base listens only for remtlm.** It sits on one channel (`LORA_CHANNEL` in
  `firmware/remtlm/config.h`) and forwards only checksummed `$R…` packets.

YoLink does offer APIs through its hubs. They're covered below with the other options.

## Options at a glance

"Local" means the readings reach the shack PC over the LAN, with no vendor servers
in the path. "Free" means no charge was found for API access. The Notes column says
where that's unconfirmed.

| Option | Extra hardware | Data path | Local? | API cost | Range | Notes |
|---|---|---|---|---|---|---|
| **Ecowitt WN31/WH31** + GW1100 or GW2000 gateway | Gateway (Wi-Fi) | Poll the gateway's LAN API, or the gateway pushes "Customized upload" (Ecowitt or Wunderground protocol) to a URL you choose | Yes | Free | Sub-GHz (915 MHz in North America) | Best overall fit. GW1100 local field names for WH31 channels unverified |
| **Ecowitt WH31 (or other 433/915 MHz sensors)** + RTL-SDR and `rtl_433` | RTL-SDR dongle on the shack PC | `rtl_433` decodes the sensor's transmissions and writes JSON lines | Yes | Free, no account | Sub-GHz | Cheapest. Decoder match for WH31 is an inference (see below) |
| **Shelly H&T Gen3** | None (Wi-Fi) | The device pushes by MQTT or webhook. It has a local HTTP/RPC API | Yes | Free | Home Wi-Fi only | Battery model sleeps between reports, so push, don't poll |
| **YoLink YS8003** + YoLink Local Hub (YS1606-UC) | Local Hub | Hub's LAN HTTP API (port 1080) and MQTT (port 18080) | Probably | Free | YoLink's long range | Offline operation not stated by YoLink. Early firmware issues reported |
| **YoLink YS8003** + any YoLink hub | Hub | Cloud HTTP API and cloud MQTT | No | Free | YoLink's long range | Sensor reports hourly, or sooner on a change |
| **SensorPush HT1 / HT.w** + G1 gateway | G1 gateway | Cloud API (`api.sensorpush.com/api/v1`) | No | Unconfirmed | Bluetooth to the gateway | Accept the API terms once in their dashboard |
| **SwitchBot Meter / Outdoor Meter** + SwitchBot Hub | Hub | Cloud API with a token and secret | No | Free | Bluetooth to the hub | 10,000 calls a day per account |
| **Govee** (H5100 series, H5179) | Wi-Fi model or Govee gateway | Cloud API with a key from the app | No | Unconfirmed | Bluetooth or Wi-Fi | Sensor support varies by model |

Govee and SwitchBot sensors also broadcast readings over Bluetooth, which can be
decoded locally without their cloud. Bluetooth reaches a few rooms, not a tower, so
that path is left out.

## Recommendation

1. **Ecowitt WN31/WH31 sensors**, read either through `rtl_433` or through an Ecowitt
   gateway. Both are fully local, need no account, and don't depend on a vendor's
   API staying free. The sensors sell widely and are well documented by the
   weather-station community. For an enclosure, the **WN31EP/WH31_EP** has its
   sensor on a lead (an SHT35 probe), so the electronics can stay outside the box
   and the probe can hang inside it, as the README says to mount the BME280.
2. **Shelly H&T Gen3** where Wi-Fi reaches: the shack, a basement or a garage.
3. **YoLink with the Local Hub** only for someone who already runs YoLink.
4. **The cloud-only options** (YoLink cloud, SensorPush, SwitchBot, Govee) work, but
   every reading depends on the vendor's servers and terms. They're a poor match for a
   station that already keeps everything local and only optionally copies it to the cloud.

## Details by option

### Ecowitt with a gateway

- The GW1100 manual describes **"DIY Upload Servers"**: the gateway sends readings to
  a custom server in the Ecowitt or Wunderground protocol. The station service would
  receive that HTTP request.
- The gateway also answers a **LAN API** that's polled by IP address alone. WeeWX's
  GW1000 driver works this way and was tested with WH31 and other sensors. That
  report was for the GW1000. GW1100 and GW2000 support for this API, and the exact
  field names for WH31 channels, are **unverified**. Check them against a working
  integration (WeeWX, or Ecowitt's own Home Assistant integration) before writing a parser.
- **Frequency:** Ecowitt lists 915 MHz for North America, 868 MHz for Europe and
  433 MHz elsewhere. The sensors and the gateway must be the same version. US and
  Canadian buyers get 915 MHz.
- Check the sensor's rating before putting it outdoors or in a damp box. The
  WN31EP/WH31_EP's probe on a lead is the better choice for an enclosure.

### RTL-SDR and rtl_433

- `rtl_433` runs on the shack PC with an RTL-SDR dongle and writes one JSON object per
  decoded packet (`-F json`), or publishes by MQTT. For 915 MHz sensors run it with
  `-f 915M`.
- rtl_433's "Ambient Weather WH31E Thermo-Hygrometer" decoder (protocol 113 in the
  list found) very likely covers the Ecowitt WH31, which is the same Fine Offset
  design. That's an **inference**. Confirm it by running `rtl_433 -f 915M -F json`
  next to a WH31 and checking the `model` and `channel` fields that come out.
- One user found Ecowitt decodes reliable only after correcting the dongle's
  frequency offset. Calibrate the dongle first.
- rtl_433 also decodes many AcuRite, La Crosse and Ambient Weather sensors, so a
  station may already own something it can read.
- The SDR receives only. Nothing in this path transmits.

### Shelly H&T Gen3

- Wi-Fi, with **MQTT**, **webhooks** (actions with URLs) and a local HTTP/RPC API on
  the device. No hub and no account needed.
- It sends a report when humidity changes by more than a threshold you set (1–20%).
  The battery model sleeps between reports, so the station should receive pushes
  (webhook or MQTT) and not poll it. A third-party integration guide says it also
  reports whether USB-C power is connected.
- Shelly's own docs disagree on the number of webhook URLs per action (10 vs. 5).
  Check the device's web UI.

### YoLink

- **Cloud:** create a "Personal Access Credentials" key (UAC) in the app (Account →
  Advanced Settings). Exchange it for a token at `/open/yolink/token`, then call
  `/open/yolink/v2/api`. Live events come by MQTT from `mqtt.api.yosmart.com`, port
  8003 (8004 for WebSocket). Limits: 5 connections at once, 10 new connections per
  5 minutes. A third-party plugin reports further rate limits on the cloud servers.
- **Local:** YoLink says the local API is "only available for Local Hub". Community
  projects identify that hub as the **YS1606-UC**. HTTP at
  `http://<hub IP>:1080/open/yolink/v2/api`, with a token from `/open/yolink/token`
  using a ClientId and ClientSecret from the app (Local Hub → Local Network →
  Integrations → Local API). MQTT on the hub at port 18080, with device events on
  `ylsubnet/{SubNetId}/+/report`. YoLink's local API pages don't list the
  temperature/humidity sensor's state fields. Community integrations for Home
  Assistant and Hubitat read temperature, humidity and battery from it. One user
  needed hub firmware 606 before the local API worked.
- **Report rate (YS8003 manual):** hourly, or sooner on a change of at least 2 °C
  within a minute, at least 5% RH over more than a minute, or an alert level crossed.

### SensorPush, SwitchBot, Govee

- **SensorPush:** needs the G1 Wi-Fi gateway. Documented cloud API (Swagger on their
  API page). The gateway relays readings about once a minute. No price for API access
  was found either way.
- **SwitchBot:** needs a SwitchBot Hub. Token and secret from the app (Profile →
  Preferences → Developer Options). 10,000 calls a day per account, shared by
  everything using that account. A one-minute poll of one sensor uses 1,440.
- **Govee:** API key requested in the Govee Home app. Community integrations report
  H5100–H5104 and H5179 working. Support for other models varies.

## How it would fit the station service (sketch)

This is a design sketch for whoever picks it up. None of it exists yet.

### Where readings go today

`TelemetryHub._on_env()` in `host/remkey/station.py` handles a `$RB`/`$RE` packet. It
turns the BME280's raw values into temperature, humidity and pressure using the
calibration from `$RC`/`$RF`, then does everything else keyed by the box name
(`tower` or `psu`):

- `self.env[box]`: the live values the dashboard and cloud summary show
- `self.history.add_env()`: the dashboard's history charts
- `self.extremes`: min/max since reset (keys `box_air`, `psu_air`, …)
- `self.archive.add()`: the long-term `env-archive\` CSV, which already has a `box` column
- the alerts: `dead:env…`, `env_rh…` and `env_dew…` flags, with `env_rh_warn` and
  `env_dew_margin_c` and their hysteresis

### Suggested change

1. **Split `_on_env()`.** Keep the BME280 compensation in `_on_env()` and move
   everything after it into a new `_on_env_reading(box, temp_c, rh, hpa)`. remtlm
   calls it after compensation. Each external source calls it with readings that are
   already in engineering units.
2. **Let boxes be named in config.** `BOX_NAMES` in `telemetry.py` is a fixed
   two-entry dict, and the dashboard's Box environment card shows two boxes side by
   side. Both need to take a list. The flag suffix (`"_" + box`) and the extremes keys
   already generalize.
3. **Allow missing pressure.** Most of these sensors have no barometer, so `hpa` will
   be `None`. Sea-level pressure already checks for that. History, extremes, the
   archive and the dashboard need checking.
4. **Keep external sensors out of `remkey-tlm.csv`.** That log is one row per tower
   packet with fixed columns. The env archive already records any box by name, so
   it's the right home. The cloud copy uploads the archive, so external boxes would go
   up with it.
5. **Staleness per source.** `tlm_stale_s` (10 s) suits LoRa packets every 2 s. A
   YoLink sensor may be silent for an hour. An Ecowitt sensor reports much more
   often (check the real interval). Give each source its own `stale_s` and its own "lost" alert.
6. **Battery.** Most of these report battery level or a low-battery flag. Add a
   low-battery alert.

### Adapters, simplest first

The host package's only runtime dependency is pyserial. The first three adapters
need nothing more:

- **rtl_433:** run it as a subprocess (`asyncio.create_subprocess_exec`), read JSON
  lines, and match each sensor by `model` and `channel` (or `id`).
- **HTTP push** (Ecowitt "Customized upload", Shelly webhooks): add a receive path to
  the dashboard's existing asyncio HTTP server, such as `/api/ingest/<source>`. It's
  already limited to `dash_allow` networks. Keep that limit, and don't expose this
  path through the cloud copy or a port forward.
- **LAN polling** (Ecowitt gateway API, YoLink Local Hub HTTP): `urllib` in a worker
  thread on a timer.
- **MQTT** (YoLink cloud or local, Shelly) and **cloud APIs** (SensorPush, SwitchBot,
  Govee, YoLink cloud): these need an MQTT client or tokens that refresh. Put them
  behind an optional extra, as `boto3` is for the cloud copy (`pip install -e ".[cloud]"`).

### Config sketch

Not implemented, for discussion only:

```toml
# One table per external humidity sensor. name becomes the box name in alerts,
# the dashboard and the env archive ("shack box", "feedline box").
[[env_source]]
name = "shack"
kind = "rtl_433"               # rtl_433 | ecowitt_push | ecowitt_poll | shelly_push | yolink_local
match = { model = "Fineoffset-WH31E", channel = 1 }   # check the real model string first
stale_s = 300

[[env_source]]
name = "feedline"
kind = "yolink_local"
host = "192.168.1.50"
device_id = "..."
stale_s = 7200                 # the YS8003 can go an hour between reports
# ClientId and ClientSecret go in station.toml, which is never committed
```

### Safety and project rules

- These are inputs only. Nothing in this path can key a transmitter, and the remkey
  keying path and the remtlm LoRa link don't change.
- Credentials (YoLink UAC or ClientSecret, SwitchBot token, Govee key) go only in
  `station.toml`, which is never committed.
- Tests: capture real payloads (rtl_433 JSON, an Ecowitt upload, a Shelly webhook, a
  YoLink report) as fixtures and test the parsers and `_on_env_reading()` with pytest,
  as the rest of the host package is tested. No hardware needed in CI.
- Docs ship with the code: README section 9, the CHANGELOG and a host version bump.

## Check before building

- [ ] rtl_433 decoder name and fields for a real WN31/WH31 at 915 MHz
- [ ] Ecowitt GW1100/GW2000 local API and Customized-upload field names for WH31 channels
- [ ] Whether the YoLink Local Hub keeps working with the internet down
- [ ] The YoLink temperature/humidity sensor's state fields in a real local-API report
- [ ] Whether SensorPush and Govee charge for API access
- [ ] Shelly H&T Gen3 webhook URL limit and payload, from a real device

## Sources

Checked December 2026.

- YS8003-UC Installation & User Guide (YoSmart, rev. Jun. 11, 2026): hub requirement, refresh rules, specifications
- [YoSmart API overview](https://doc.yosmart.com/docs/overall/intro), [UAC quick start](https://doc.yosmart.com/docs/overall/qsg_uac), [Open API V2](https://doc.yosmart.com/docs/protocol/openAPIV2/)
- [YoSmart Local API quick start](https://doc.yosmart.com/docs/overall/qsg_local), [Local API reference](https://doc.yosmart.com/docs/protocol/local_hub/openAPILocal/)
- [yolink-local-ha (Home Assistant, YS1606)](https://github.com/borenstein/yolink-local-ha), [Hubitat local-only YoLink app](https://community.hubitat.com/t/yolink-local-hub-hubitat-local-only-app-drivers-beta/156494), [Hubitat thread on the local API](https://community.hubitat.com/t/yolink-new-hub-local-api/154957)
- [homebridge-yolink (rate limits)](https://www.npmjs.com/package/homebridge-yolink)
- [Ecowitt GW1100 manual](https://oss.ecowitt.net/uploads/20241218/GW1100%20Manual%20.pdf), [WN31/WH31 product page](https://shop.ecowitt.com/collections/wifi-sensor/products/wh31), [WN31EP/WH31_EP](https://shop.ecowitt.com/products/wh31_ep), [Ecowitt frequency guide](https://shop.ecowitt.com/blogs/must-read/how-to-choose-the-right-radio-frequency-for-your-first-or-existing-ecowitt-device)
- [WeeWX GW1000 driver discussion](https://groups.google.com/g/weewx-development/c/bhtsW6WWtvQ), [WeeWX gw1000 recipe](https://github.com/weewx/weewx/wiki/gw1000-recipe), [Ecowitt Home Assistant integration](https://github.com/Ecowitt/ha-ecowitt-iot)
- [rtl_433 discussion listing the WH31E decoder](https://github.com/merbanan/rtl_433/discussions/3059), [rtl_433 and Ecowitt (frequency offset)](https://community.home-assistant.io/t/rtl-433-and-ecowitt-wn34l/681844)
- [Shelly H&T Gen3 web interface guide](https://us.shelly.com/blogs/documentation/shelly-h-t-gen3-web-interface-guide), [Shelly H&T Gen3 device page](https://us.shelly.com/blogs/documentation/shelly-h-t-gen3), [TapHome Shelly H&T Gen3 MQTT notes](https://taphome.com/en/compatibility/shelly-ht-gen3-mqtt/)
- [SensorPush Gateway Cloud API](https://www.sensorpush.com/api-information), [Home Assistant SensorPush Cloud](https://home-assistant.io/integrations/sensorpush_cloud)
- [SwitchBot API (community copy)](https://github.com/lie/SwitchBotAPI), [Home Assistant SwitchBot Cloud](https://www.home-assistant.io/integrations/switchbot_cloud)
- [Govee Developer Platform](https://developer.govee.com/docs), [Govee thermometer/hygrometer HA integration](https://community.home-assistant.io/t/govee-thermometer-hygrometer-home-assistant-integration/1014062)
