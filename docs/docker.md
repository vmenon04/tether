# Tether with Docker

For Linux or a home server. If you have a Mac with Apple Silicon and macOS 15 or later, [the Mac app](mac.md) is easier.

![The Grafana Health dashboard, with anonymized data](images/dashboard.png)

Two parts work together:

- **The server** runs in Docker. It computes your numbers and shows them in a browser.
- **`scripts/band.py`** runs outside Docker, on a Mac or Linux computer with Bluetooth near the band. It copies the band's recordings to the `captures` folder, where the server finds them.

You need Docker Compose, [uv](https://docs.astral.sh/uv/) and a WHOOP 5.0 band.

## Start the server

1. Download Tether and create its settings file:

   ```sh
   git clone https://github.com/vmenon04/tether.git && cd tether
   cp .env.example .env
   ```

2. Set three passwords in `.env`. Make a different one for each with `openssl rand -hex 24`.

   | Setting | What it is for |
   | --- | --- |
   | `POSTGRES_PASSWORD` | The database |
   | `GRAFANA_ADMIN_PASSWORD` | The admin account of Grafana, which shows the dashboards |
   | `GRAFANA_DB_PASSWORD` | The account Grafana reads the database with. It can't change anything |

3. Set `LOCAL_TIMEZONE` to your time zone, for example `Europe/Paris`. It decides when a day starts.
4. Set `HR_MAX_ESTIMATE`, your estimated maximum heart rate, for Strain: 208 minus 0.7 times your age.
5. Start it:

   ```sh
   docker compose up -d --build
   ```

## Pair the band on Linux

On a Mac, skip this: the band pairs the first time you read it.

Linux doesn't pair the band by itself. Turn Bluetooth off on your phone, and tap the band until its light flashes blue. Then start `bluetoothctl` and type:

```text
agent NoInputNoOutput
default-agent
scan on
trust <address>
connect <address>
pair <address>
disconnect <address>
```

`bluetoothctl devices` prints the band's address once `scan on` has found it. On a Raspberry Pi, see [the notes for it](band.md#on-a-raspberry-pi-or-other-linux).

## Read the band

With the band nearby and Bluetooth off on your phone:

```sh
uv run --group ble python scripts/band.py drain --restore
```

The command asks you to tap the band until its light flashes blue, then press Enter. Once this computer is paired with the band, you can press Enter without tapping.

The command copies everything the band has not handed over yet. Normally the band then counts those recordings as delivered, and the WHOOP app never gets them. `--restore` puts that back afterwards, so the WHOOP app still receives them. Leave it out if you no longer use the WHOOP app.

It asks you to type `drain`, then prints, in part:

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

The server looks for new recordings every five minutes. If it runs on another computer, [copy them there](band.md#daily-use).

## See your numbers

| Page | Address |
| --- | --- |
| Today | <http://localhost:8000> |
| Trends | <http://localhost:8000/trends> |
| Grafana's detailed dashboards | <http://localhost:8000/health> |

They open only on the computer the server runs on.

## Next

- [Read the band automatically](band.md#automatic-drains)
- [Update and back up the server](operations.md)
- [Open it from elsewhere, behind a login](deployment.md)
