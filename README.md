# Tether

[![ci](https://img.shields.io/github/actions/workflow/status/vmenon04/tether/ci.yml?branch=main&label=ci)](https://github.com/vmenon04/tether/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/vmenon04/tether?label=release)](https://github.com/vmenon04/tether/releases/latest)

Tether reads a WHOOP 5.0 band's stored history over Bluetooth, computes nightly and daily metrics from it with published methods, and shows them in Grafana. It needs no WHOOP subscription.

![The Grafana Health dashboard, with anonymized data](docs/images/dashboard.png)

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

## Quick start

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
- No login. Keep it on localhost or put it behind one ([deployment](docs/deployment.md)).
- The optional firmware install is irreversible and can leave the band unusable ([firmware](docs/firmware.md)).

## Documentation

Everything is on **[docs.vasumenon.com/tether](https://docs.vasumenon.com/tether)**. Start with [Getting started](https://docs.vasumenon.com/tether/getting-started/), [Band](https://docs.vasumenon.com/tether/band/) and [Methods](https://docs.vasumenon.com/tether/). What happens to your data: [Privacy](https://docs.vasumenon.com/tether/privacy/).

To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. The Bluetooth decoder in `src/tether/protocol/vendor/whoop5` is vendored from [LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0) under MIT ([details](src/tether/protocol/vendor/whoop5/VENDORED.md)).

Not affiliated with or endorsed by WHOOP, Inc. WHOOP is a trademark of WHOOP, Inc. Not a medical device or medical advice.
