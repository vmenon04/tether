# Tether

Tether is a Mac app that reads a WHOOP 5.0 band over Bluetooth and shows your sleep, heart rate variability (HRV), Recovery and Strain, without a WHOOP subscription.

[![ci](https://img.shields.io/github/actions/workflow/status/vmenon04/tether/ci.yml?branch=main&label=ci)](https://github.com/vmenon04/tether/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/vmenon04/tether?label=release)](https://github.com/vmenon04/tether/releases/latest)

![Pairing the band, the first night, and the menu-bar window, with made-up numbers](docs/images/mac.png)

> [!WARNING]
> **Before you start**
>
> - **Pairing the band with Tether unpairs your phone.** The band can be paired with one device at a time.
> - **Some firmware may not work.** On 50.44.1.0, our test band stopped handing over its history. [Installing older firmware](docs/firmware.md) fixed it, but that is experimental and can leave a band unusable.

## Requirements

- A Mac with Apple Silicon
- macOS 15 or later
- [Homebrew](https://brew.sh)
- A WHOOP 5.0 band

## Install on a Mac

Paste this into Terminal:

```sh
curl -fsSL https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh | bash
```

To read the script before you run it, [download install_mac.sh](https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh), open it in a text editor, then run `bash ~/Downloads/install_mac.sh`.

When the install is done, Tether opens and helps you pair your band. It then reads the band and shows your first night. After that, your numbers are in the menu bar.

[Tether on a Mac](docs/mac.md) covers setup, daily use, backups and problems.

## What it shows

- Sleep, Recovery and Strain
- HRV, resting heart rate and breathing rate
- Skin temperature and blood oxygen
- Steps, active minutes and workouts

For one person, we [compared Tether's numbers with WHOOP's](docs/whoop-comparison.md), night by night.

## Linux or a home server (Docker)

You need Docker Compose, [uv](https://docs.astral.sh/uv/), and a Mac or Linux computer with Bluetooth near the band.

**1. Start the server.** Download Tether and create its settings file:

```sh
git clone https://github.com/vmenon04/tether.git && cd tether
cp .env.example .env
```

Set three passwords in `.env`. `openssl rand -hex 24` makes a good one.

- `POSTGRES_PASSWORD` protects the database.
- `GRAFANA_ADMIN_PASSWORD` is for the admin account of Grafana, which shows the dashboards.
- `GRAFANA_DB_PASSWORD` lets Grafana read the database, but not change it.

Then run `docker compose up -d --build`.

**2. Read the band.** On Linux, [pair the band by hand](docs/docker.md#pair-the-band-on-linux) first. Then run:

```sh
uv run --group ble python scripts/band.py drain --restore
```

`band.py drain` copies the band's stored recordings to this computer, because the server can't read the band itself. Your numbers appear at <http://localhost:8000> within a few minutes. [Tether with Docker](docs/docker.md) is the full walkthrough.

## Limitations

- Tether has been tested with one band. WHOOP doesn't publish how the band works, so Tether relies on what other projects have worked out.
- Recovery and Strain use published methods and their own scales. They won't match WHOOP's numbers.
- The pages have no login. Anyone with an account on the same computer can open them. [Add a login](docs/deployment.md) before you put them online.

## Documentation

- [Methods](docs/index.md): how each number is computed, with sources
- [Reading the band](docs/band.md): the Bluetooth commands, and reading it automatically
- [Running the server](docs/operations.md): updates, backups and notifications
- [Privacy](docs/privacy.md): what is stored and what is sent
- [Architecture](docs/architecture.md): how the code is organized
- [Contributing](CONTRIBUTING.md)

The same pages are at [docs.vasumenon.com/tether](https://docs.vasumenon.com/tether).

## License

MIT. The code that decodes the band's data is copied from [LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0), also MIT ([details](src/tether/protocol/vendor/whoop5/VENDORED.md)).

Not affiliated with or endorsed by WHOOP, Inc. WHOOP is a trademark of WHOOP, Inc. Not a medical device or medical advice.
