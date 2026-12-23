# Tether

[![ci](https://img.shields.io/github/actions/workflow/status/vmenon04/tether/ci.yml?branch=main&label=ci)](https://github.com/vmenon04/tether/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/vmenon04/tether?label=release)](https://github.com/vmenon04/tether/releases/latest)

Tether reads a WHOOP 5.0 band's stored history over Bluetooth, computes nightly and daily metrics from it with published methods, and shows them in Grafana. It needs no WHOOP subscription.

![The Grafana Health dashboard, with anonymized data](docs/images/dashboard.png)

## What it computes

Sleep (GGIR's HDCZA and sustained inactivity), HRV (RMSSD), resting heart rate, respiratory rate (Count-adv), skin temperature, blood oxygen, a Recovery analogue (HRV against a 7-night baseline), Strain as Edwards's TRIMP, active minutes, steps and detected workouts. Methods and sources: [overview](docs/index.md).

Against WHOOP's own figures, for one person:

- HRV: correlation 0.96 over 21 nights, average difference -3.9 ms.
- Resting heart rate: correlation 0.95 over 21 nights, average difference +0.2 bpm.
- Strain: correlation 0.95 over 19 days.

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

The worker imports the capture from `captures/` within five minutes. Open <http://localhost:8000> for today's summary and <http://localhost:8000/health> for Grafana.

## Limitations

- WHOOP 5.0 only. Tested on one band, on firmware 50.43.2.0, 50.44.1.0 and 50.41.1.0. The protocol is reverse-engineered.
- The band keeps one Bluetooth bond, so draining unpairs your phone. Without `--restore`, the WHOOP app never receives the drained hours.
- Recovery and Strain are published analogues on different scales from WHOOP's, not its formulas.
- No login. Keep it on localhost or put it behind one ([deployment](docs/deployment.md)).
- The optional firmware install is irreversible and can leave the band unusable ([firmware](docs/firmware.md)).

## Documentation

Everything is on the docs site, **[docs.vasumenon.com/tether](https://docs.vasumenon.com/tether)**, built from [`docs/`](docs/):

- [Methods](https://docs.vasumenon.com/tether/): how each metric is computed, with citations
- [Getting started](https://docs.vasumenon.com/tether/getting-started/)
- [Band](https://docs.vasumenon.com/tether/band/): draining over Bluetooth, from a Mac or a Raspberry Pi
- [Deployment](https://docs.vasumenon.com/tether/deployment/) and [operations](https://docs.vasumenon.com/tether/operations/)
- [Architecture](https://docs.vasumenon.com/tether/architecture/)
- [WHOOP comparison](https://docs.vasumenon.com/tether/whoop-comparison/), [firmware](https://docs.vasumenon.com/tether/firmware/) and [history authorization](https://docs.vasumenon.com/tether/history-authorization/)

To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. The Bluetooth decoder in `src/tether/protocol/vendor/whoop5` is vendored from [LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0) under MIT ([details](src/tether/protocol/vendor/whoop5/VENDORED.md)).

Not affiliated with or endorsed by WHOOP, Inc. WHOOP is a trademark of WHOOP, Inc. Not a medical device or medical advice.
