# Tether

[![ci](https://img.shields.io/github/actions/workflow/status/vmenon04/tether/ci.yml?branch=main&label=ci)](https://github.com/vmenon04/tether/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/vmenon04/tether?label=release)](https://github.com/vmenon04/tether/releases/latest)

Tether is a Mac app that reads a WHOOP 5.0 band over Bluetooth and shows your sleep, HRV, Recovery and Strain, computed with published methods. It needs no WHOOP subscription, and your data stays on your Mac.

![Pairing the band, the first night, and the menu-bar window, with made-up numbers](docs/images/mac.png)

## Install

You need a Mac with Apple Silicon, macOS 15 or later and [Homebrew](https://brew.sh). Pairing the band with your Mac unpairs your phone. Read [what to know first](docs/mac.md#before-you-start), then paste this into Terminal:

```sh
curl -fsSL https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh | bash
```

The guide: [Tether on a Mac](docs/mac.md). To run it on a server instead, see [With Docker](#with-docker).

## What it computes

- **Sleep:** when you fell asleep and woke up, and hours asleep
- **HRV:** heart rate variability while asleep
- **Resting heart rate**
- **Breathing rate**
- **Skin temperature**
- **Blood oxygen**
- **Recovery:** last night's HRV compared with your past week
- **Strain:** how hard your heart worked over the day
- **Active minutes and steps**
- **Workouts**, found automatically

How each one is computed, with sources: [Methods](https://docs.vasumenon.com/tether/).

Against WHOOP's own figures, for one person:

- HRV: correlation 0.85 over 26 nights (0.96 without one night of poor readings), average difference -2.8 ms.
- Resting heart rate: correlation 0.91 over 26 nights, average difference +0.1 bpm.
- Strain: correlation 0.93 over 24 days.

[Full comparison](docs/whoop-comparison.md).

## With Docker

For a home server or Linux. The pages and dashboards are the same.

![The Grafana Health dashboard, with anonymized data](docs/images/dashboard.png)

Needs Docker Compose, [uv](https://docs.astral.sh/uv/), and a Mac or Linux machine with Bluetooth.

```sh
git clone https://github.com/vmenon04/tether.git && cd tether
cp .env.example .env        # set the three passwords: openssl rand -hex 24
docker compose up -d --build
uv run --group ble python scripts/band.py drain --restore
```

The drain asks you to type `drain`, then prints, in part:

```text
Found WHOOP <serial>
Connected
hello: SUCCESS, reply body 107 bytes
  battery 56.1%, band clock 2026-12-21 20:24:12
  firmware 50.41.1.0
  100 chunks, 0.7 MB, 47 s
  200 chunks, 1.5 MB, 88 s
  300 chunks, 2.2 MB, 130 s
Drain ended with the band reporting HISTORY_COMPLETE: 300 chunks acknowledged in 130 s
```

The worker imports the capture from `captures/` within five minutes. Open <http://localhost:8000> for today's summary, <http://localhost:8000/trends> for trends, and <http://localhost:8000/health> for Grafana's detailed dashboards.

## Limitations

- WHOOP 5.0 only. Tested on one band, on firmware 50.43.2.0, 50.44.1.0 and 50.41.1.0. The protocol is reverse-engineered.
- The band keeps one Bluetooth bond, so draining unpairs your phone. Without `--restore`, the WHOOP app never receives the drained hours.
- Recovery and Strain are published analogues on different scales from WHOOP's, not its formulas.
- Firmware 50.44.1.0 stopped handing over its history on that band ([what happened](docs/history-authorization.md)).
- No login. Other accounts on the same computer can open the pages. Keep it on localhost or put it behind one ([deployment](docs/deployment.md)).
- The optional firmware install is irreversible and can leave the band unusable ([firmware](docs/firmware.md)).

## Documentation

Everything is on **[docs.vasumenon.com/tether](https://docs.vasumenon.com/tether)**. Start with [Getting started](https://docs.vasumenon.com/tether/getting-started/), [Band](https://docs.vasumenon.com/tether/band/) and [Methods](https://docs.vasumenon.com/tether/). What happens to your data: [Privacy](https://docs.vasumenon.com/tether/privacy/).

To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. The Bluetooth decoder in `src/tether/protocol/vendor/whoop5` is vendored from [LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0) under MIT ([details](src/tether/protocol/vendor/whoop5/VENDORED.md)).

Not affiliated with or endorsed by WHOOP, Inc. WHOOP is a trademark of WHOOP, Inc. Not a medical device or medical advice.
