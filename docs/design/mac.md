# Tether on a Mac

Status: proposal, 2026-12-29. All pull requests of the [plan](#plan) are built. The user guide is [mac.md](../mac.md). It replaces the plan in issue #23.

You install Tether with one command. Your Mac reads the band over Bluetooth, stores the data and computes the numbers, with no Docker and no second computer. A menu-bar app shows last night when clicked and opens the full pages in a window. It needs an Apple Silicon Mac on macOS 15 or later and a WHOOP 5.0.

```mermaid
flowchart LR
  Band([Band]) -- Bluetooth --> Drain[band.py]
  App[Tether.app] -- starts --> Drain
  Drain --> Captures[(captures)]
  Captures --> Worker[worker] --> DB[(Postgres)]
  DB --> API[api] --> App
  DB --> Grafana[Grafana]
```

The whole design rests on one assumption: that macOS lets `band.py` use Bluetooth because Tether.app has permission. That [holds on macOS 14](#bluetooth-permission), and must still be tested on macOS 15 and the newest version before a release.

## Terms

- **Drain:** copying the band's stored history to the Mac. The band holds about three weeks.
- **Capture:** the file a drain writes. The database can be rebuilt from captures.
- **Bond:** the band's Bluetooth pairing. It keeps only one, so pairing a Mac unpairs the phone.
- **Sync position:** the band's bookmark for what has been handed over. The WHOOP app and Tether both read from it and move it forward.
- **Restore:** putting the sync position back after a drain, so the WHOOP app still receives the same history.
- **Re-read:** moving the sync position back to read older history, then restoring it.

## Using it

### Install

```sh
curl -fsSL https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh | bash
```

The README states the limits above this command: the supported Macs, the single bond, and that one band stopped handing over history on firmware 50.44.1.0, which Tether can't fix from the app ([record](../history-authorization.md)).

The script says what it will do, asks for confirmation, then asks three questions:

1. Is this your time zone? The default comes from the Mac.
2. How old are you? This estimates the maximum heart rate for Strain. It can be skipped.
3. Do you still use the WHOOP app with this band? The default is no.

It installs `postgresql@16`, `grafana` and `uv` from Homebrew, downloads Tether, starts the services and opens the app. Running it again continues a failed install or repairs a broken one.

| Problem | Message |
| --- | --- |
| Unsupported Mac | "Tether needs an Apple Silicon Mac on macOS 15 or later. You can use the Docker install instead: <link>." |
| Less than 5 GB free | "Tether needs about 5 GB free; this Mac has 3 GB. Free some space and run this again." |
| No Homebrew | "Tether needs Homebrew. Install it from https://brew.sh, then run this again." |
| A Homebrew package fails | "Homebrew could not install grafana. Its message is above. Fix that and run this again." |
| Bad download | "The download did not match its checksum, so it was not installed. Run this again." |
| Python packages fail | "uv could not install the Python packages. See <log>, then run this again." |
| Postgres won't start | "Postgres did not start. See ~/Library/Logs/tether/postgres.log." |

### Pair the band

The app walks through pairing. This happens in the app so that macOS asks for Bluetooth permission for Tether, not for Terminal.

1. Allow Bluetooth.
2. On the phone, close the WHOOP app and turn Bluetooth off.
3. Press Start, then tap the band until its light flashes blue.
4. Accept the macOS pairing request if one appears.

Start runs `auto_drain.py --pair`, which repeats `band.py clock` for up to five minutes, so nobody has to press a button at the right moment. The window says what it finds: no band, a band that is not in pairing mode, or a pairing to accept. `band.py clock` pairs and also sets the band's clock if it is wrong, because a band without a clock records nothing. Pairing mode restarts the band and can stop recording for 10 to 70 minutes, which the app mentions.

| Problem | Message |
| --- | --- |
| Permission refused | "Bluetooth is off for Tether. Turn it on in System Settings, Privacy & Security, Bluetooth." |
| Band not found | "No band found. Is the phone's Bluetooth off? Tap until the light flashes blue and try again straight away." |
| Pairing refused | "The band didn't accept this Mac. Tap it until it flashes blue, then try again." |
| Old bond on the Mac | "This Mac remembers an old pairing. In System Settings, Bluetooth, choose WHOOP, then Forget This Device. Then try again." |

### The first drain

A day of history takes about 6.5 minutes to read, so a full band takes about two and a half hours. The app gives an estimate and shows progress. Closing the window doesn't stop it.

The setup window opens by itself the first time, and later from the dropdown.

Someone who used the WHOOP app until yesterday has little left to read, because the app already moved the sync position. The older history is still on the band. Setup offers to re-read all three weeks of it and asks the person to type `reread`. `band.py` checks the word, as it does in a terminal. Without this, Recovery first appears after six nights.

| Problem | Message |
| --- | --- |
| Disconnected | "The band disconnected. Everything read so far is saved. Tether will continue within the hour, or press Read the band now." |
| The band sends nothing | "The band sent no history. Nothing was lost, but Tether can't fix this from here." Links to the record. |

Nights appear within a minute or two of the drain ending: on a Mac the worker looks for new captures every minute, and leaves one alone while it is written. The setup window waits for that and ends with the first night. Until there is enough data, the page gives the reason: no night yet, Recovery needs five earlier nights, or Strain needs the next night.

### Every day

The app drains when the band is near and needs no attention. If something does, the Mac shows a notification.

### Update and uninstall

`tether-mac update`, or "Check for updates" in the app, moves to the newest release. If it fails, the old version is put back.

`tether-mac uninstall` asks whether to keep the data. Keeping it leaves the captures, database and settings for a later install. Deleting it needs a typed `delete`, after a warning that the band holds only about three weeks. Homebrew's packages stay, and the command to remove them is printed.

## How it runs

launchd, the macOS service manager, starts Postgres, `api`, `worker` and Grafana at login and restarts them if they stop. Tether.app is a login item and starts the drains.

Tether runs its own Postgres database server from Homebrew's program files. It listens on a private socket file instead of a network port, so it can't clash with another Postgres.

launchd can't start services in order, so `api` and `worker` each start through a small launcher. It waits for Postgres, applies any missing migrations, then starts the program. A lock makes the second one wait while the first migrates.

| If this happens | Then |
| --- | --- |
| A service dies | launchd restarts it. The api reconnects to Postgres on its own. |
| The app quits | The pages still work, but nothing drains until it opens again. |
| The Mac sleeps during a drain | The band disconnects. The next drain continues from there. |
| The Mac restarts | Everything returns at login. |

The app prevents idle sleep during a drain, but can't prevent sleep when the lid closes.

### Files

```text
~/Library/Application Support/tether/     readable only by you
  releases/<version>/                     the program and its Python packages
  current                                 link to the version in use
  captures/                               recordings from the band
  postgres/  run/  grafana/  backups/
  tether.env                              settings and passwords
  install.json                            version and addresses, read by the app
  auto-drain-config.json, auto-drain-state.json
~/Library/Logs/tether/
~/Library/LaunchAgents/local.tether.*.plist
~/Applications/Tether.app
~/.local/bin/tether-mac
```

Releases are downloaded, not cloned with git, so the previous version can be kept for a rollback. Captures live outside the program folder and are the one thing that must be backed up. They may grow by about 10 GB a year, and nothing deletes them yet.

### Conflicts

| Already on the Mac | What happens |
| --- | --- |
| Postgres, or anything on port 5432 | Nothing. Tether doesn't use the port. |
| Something on port 8000 or 3001 | The installer uses the next free port and prints it. |
| Tether in Docker | Both can run. The installer offers to copy its captures, which rebuilds the nights. A WHOOP archive isn't moved. |
| Automatic drains to a server | The installer stops, and replaces that setup only with `--replace-drain`. |
| The old drain agent | The installer asks to remove it. |

## Bluetooth permission

macOS gives Bluetooth permission to a program. When one program starts another, macOS decides which of them the permission belongs to. Usually it is the [app that started the chain](https://www.qt.io/blog/the-curious-case-of-the-responsible-process), but there is a report of a Python program [not inheriting other permissions](https://developer.apple.com/forums/thread/805245) from a Swift app.

**The result so far.** On macOS 14.4.1, on 2026-12-29, a minimal app started `band.py scan` the way `auto_drain.py` does. macOS held the app responsible for the script, although this Mac had already given Python the permission. The prompt named the app, and the scan found the band. There was no second prompt after reopening the app, or after replacing it with a new build signed with the same self-signed certificate. The app was built on the same Mac, not downloaded, and was not tried as a login item.

**The test.** Build a minimal Tether.app that runs `band.py scan`, which sends nothing to the band, through `auto_drain.py`. It needs a person, a band, and a Mac that has never given Python this permission. It passes if:

- the prompt names Tether, and the scan finds the band;
- there is no second prompt after reopening the app, or after installing a new build;
- the login item works, and macOS opens the app without a warning.

It still has to run on macOS 15 and on the newest version, with Tether.app itself. If the permission doesn't carry over, try starting Python without a new session, then putting Python inside the app. The last resort is to keep launchd and a permission that names Python, which works today.

**Signing.** macOS recognises an app by its signature. The simplest kind, an "ad hoc" signature, changes with every build, so each update would probably lose the permission. A self-signed certificate stays the same. CI should sign every release with one long-lived certificate, kept in a GitHub secret with an offline copy. `macapp/make_certificate.sh` makes it; the secrets are `MAC_CERTIFICATE` (the .p12 file in base64) and `MAC_CERTIFICATE_PASSWORD`. The signed app is part of the archive the installer downloads, so its version always matches the server's.

Apple doesn't recognise that certificate. The app should still open because files fetched with curl aren't marked as downloaded from the internet. If this turns out not to work, the alternative is the Apple Developer Program at $99 a year.

## The app

A small Swift app in `macapp/`, built with Swift Package Manager. It has no metrics, thresholds or band commands of its own. It finds the server through `install.json`.

- **Menu bar:** a plain icon that shows the app is running. No number or warning mark for now.
- **Dropdown:** sleep, HRV, resting heart rate and Recovery for last night; yesterday's Strain; today's active minutes; last drain, battery and warnings.
- **Window:** the existing Today and Trends pages, in a wider layout of their own, with the switch between them in the title bar. Grafana opens in the browser.

It shows yesterday's Strain because a day's Strain is computed only after the next night.

### `GET /api/today`

The home page already loads these values. This endpoint returns them before they are formatted, so nothing is computed twice.

```json
{
  "schema": 1,
  "version": "0.22.0",
  "generated_at": "2026-12-29T09:12:04Z",
  "day": "2026-12-29",
  "is_today": true,
  "night": {"asleep_hours": 7.2, "hrv_ms": 62.0, "resting_hr_bpm": 51.0, "recovery": 71.0},
  "tones": {"sleep": "good", "recovery": "good"},
  "yesterday": {"strain": 88.0, "steps": 9120},
  "today": {"active_minutes": 12.0},
  "band": {
    "newest_data_at": "2026-12-29T08:55:00Z",
    "stale": false,
    "battery_percent": 64,
    "battery_at": "2026-12-29T08:41:10Z"
  }
}
```

- A missing number is `null`. Before the first night, `day` is `null` too.
- `recovery` is the 0 to 100 figure from the home page. `tones` (`good`, `fair`, `low`, `none`) follow its rules.
- `stale` uses the configured `BAND_STALE_HOURS`.
- `schema` changes only if a field is removed or changes meaning.
- If the database is down, it answers 503.
- The last drain isn't included. The app reads it from the drain's own state file.

The app asks every five minutes, when the dropdown opens, after a drain and after waking.

### Warnings

The dropdown lists every warning that applies, in this order:

| When | Message | Button |
| --- | --- | --- |
| Restore failed | "Don't open the WHOOP app yet. The band's sync position wasn't put back." | Try again |
| No Bluetooth permission | "Bluetooth is off for Tether." | Open Settings |
| Old bond | "This Mac remembers an old pairing. Forget WHOOP in Bluetooth settings, tap the band until it flashes blue, then read it again." | Open Settings |
| The band sends nothing | "The band sent no history. Nothing is lost yet." | Read more |
| No answer from the server for 2 minutes | "Tether's server isn't running." | Restart |
| The newest data was 12 hours old when the band was last read | "The band has recorded nothing since Tuesday 22:10. If you were wearing it, its clock may need setting." | Check the clock |
| No complete drain for 48 hours | "Not read for 2 days. Bring the band near this Mac." | |
| Band battery at 15% or less | "Band battery 12%." | |
| App and server versions differ | "Restart Tether to finish updating." | Restart |

After a flat battery the band records nothing until its clock is set, even though drains still succeed. One failed drain, or a band out of range, is normal and shows no warning. A notification repeats at most every 20 hours.

### Drains

The app runs `scripts/auto_drain.py` every ten minutes and after waking. The script still decides whether a drain is due. The app starts doing this only after the first drain, which a person starts with "Read the band now", so macOS asks for Bluetooth when somebody expects it. The app opens at login; System Settings can switch that off.

The script needed these changes:

- a lock, so two drains can't overlap;
- `--now`, for "Read the band now", which skips only the check for whether one is due;
- `--restore` and `--clock`, for the buttons of those two warnings;
- a progress file;
- a short code for the last result, next to today's sentence;
- a clean stop. Before, stopping the script left the drain running and holding the band.

While a drain runs, the button shows its progress and offers Stop. Quitting the app stops it too. Drains are to become hourly, so that last night's numbers are ready soon after waking. This waits on a week of measuring what hourly drains cost the band's battery; until then one is due after 20 hours.

### People who still use the WHOOP app

Every drain unpairs their phone. They then have to pair again in the WHOOP app, and the Mac needs pairing again before the next drain. So for them automatic drains are off and restore is on. Setup says:

> Your band can be paired with one device. While you use the WHOOP app, that is your phone. Each time Tether reads the band, you will need to pair it again in the WHOOP app. Tether puts the band's sync position back, so WHOOP still gets your data.

They can turn on automatic drains once they stop using the WHOOP app, by unticking it in the setup window or with `tether-mac whoop-app no`. That turns restore off. With restore on, every drain would read the whole backlog again.

The app and CLI run only `scan`, `status`, `clock`, `drain` and `restore`. They have no firmware commands and never suggest the WHOOP app as a fix.

## Updates

An update prepares the new version while the old one runs. It then waits for any drain to finish, stops `api` and `worker`, backs up the database, switches versions, migrates and restarts. It counts as done when `/api/today` reports the new version, and the app is replaced last. On failure it restores the previous version, and the backup if a migration ran.

- **Checking.** The app checks for updates only when asked, since a check contacts GitHub.
- **Mismatched versions.** App and server come from the same release. If the app is still the old one, it asks to be restarted.
- **Homebrew.** `brew upgrade` can change Grafana's version at any time. The Docker image uses 12.0.0 and Homebrew has 13.4.1. Both load the dashboards, but nobody has looked at each panel in 13. Version 13 no longer contains the Postgres plugin and would download it, with others, when it starts. That is turned off, and the installer gets that one plugin in a fixed version.
- **Postgres.** Homebrew plans to deprecate version 16 on 2028-11-09 and disable it a year later. Moving to a new major version will be its own release, with a dump and restore into a new folder.

## Security

- **Network.** The api and Grafana accept connections only from this Mac. Postgres has no port. There is no login.
- **Other accounts on the Mac** can't read the files or database, but can open the pages in a browser. The README must say so.
- **Websites.** A malicious site can make a browser treat Tether's local address as its own and read the pages (DNS rebinding). `ALLOWED_HOSTS` stops this in Tether and `GF_SERVER_ENFORCE_DOMAIN` in Grafana. Both are off by default, and the installer must set them.
- **Passwords** are generated, and stored in `tether.env`, readable only by you. They never go into the launchd files.
- **The installer** is only as trustworthy as this GitHub repository. The checksum catches a broken download, not a stolen account.

## Testing

- **Existing Linux CI:** drain logic, `/api/today`, Grafana settings, and the installer's Python code with a fake command runner.
- **macOS CI:** Swift tests, the app build and signature, and install, update and uninstall. GitHub's Macs have no Bluetooth and already have Homebrew.
- **`tests/fake_band.py`:** pairing results, progress, stopping part-way, failed restores, and that `--now` sends the band exactly what a scheduled drain does.
- **By hand, with a real band:** the permission test, first pairing, an old bond, a long drain with the lid closed, and a drain after an update.

The api and Swift tests share sample JSON files, so the two sides stay in step.

## Plan

Each row is one pull request. Docker and homelab installs must work the same after every one.

| # | Pull request | Notes |
| --- | --- | --- |
| | **Groundwork** | |
| 1 | `fix: pass the band reminder settings through Compose` | [Listed below](#docs-that-disagree-with-the-code) |
| 2 | `fix(band): stop the drain when the automatic drain is stopped` | Also helps the Pi |
| 3 | `feat(band): make the server optional for automatic drains` | Also lets `band.py` write to `CAPTURES_DIR` |
| 4 | `feat(band): add a lock, --now and progress to automatic drains` | |
| 5 | `feat: let Grafana's database and dashboard paths be configured` | Defaults go in `compose.yaml` and `grafana/Dockerfile`. Without them homelab's Grafana loses its database. |
| 6 | `feat(today-page): serve today's numbers as JSON` | |
| 7 | `feat: refuse requests for unknown hosts when configured` | Off by default |
| | **Server on the Mac** | |
| 8 | `feat(mac-app): run Tether's services natively under launchd` | |
| 9 | `feat(mac-app): install Tether on a Mac with one command` | Includes uninstall and the macOS CI job |
| 10 | `feat(mac-app): update a Mac install and roll back on failure` | |
| | **App**, after the permission test passes | |
| 11 | `feat(mac-app): add the menu-bar app` | Shows data only |
| 12 | `ci: build and sign Tether.app for each release` | |
| 13 | `feat(mac-app): drain the band from the app` | Schedule, warnings, login item |
| 14 | `feat(mac-app): add first-run setup and pairing` | |
| | **Release**, after a second person installs it unaided with their own band | |
| 15 | `docs: add the Mac install to the README` | After the privacy page (#40) |

## Decisions

Made by the owner on 2026-12-29.

| Question | Decision |
| --- | --- |
| Which Macs? | Apple Silicon on macOS 15 or later. Homebrew has no ready-made packages for other Macs, and supporting them means shipping Postgres and Grafana ourselves. |
| People who still use the WHOOP app? | Supported as a trial, with manual drains. |
| One re-read during setup? | Yes, with the typed confirmation. |
| What does the menu bar show? | An icon only, for now. |
| Which activity numbers? | Yesterday's Strain and today's active minutes. A Strain for today would need a change to the metric. |
| The CLI's name? | `tether-mac`, since `tether` is already the server's command. |
| Other accounts on the Mac can see the pages? | Accepted for now, and stated in the README. |
| Swift or Python (rumps)? | Swift. It gives the Bluetooth permission a real app to belong to, and still runs if Python breaks. The cost is a second language and a macOS CI job. |
| How often to drain? | Hourly, once its cost to the band's battery is measured. |
| Grafana from Homebrew, or a pinned download? | Homebrew. Switch if an update breaks the dashboards. |
| Check for updates automatically? | Not at first. |
| Rename Recovery and Strain (#39)? | No. Decided on 2026-12-31. The guide says they are not WHOOP's. |
| Release it although some firmware may withhold history? | Yes, if the README says so and a second band has worked. |

## Evidence

### Tested

Temporary tests on macOS 14.4.1, Apple Silicon. Nothing was sent to the band.

| Question | Result |
| --- | --- |
| Does everything run on a socket-only Postgres? | Yes: migrations, api, worker and Grafana, with a space in the folder name |
| Does the api recover after Postgres restarts? | Yes |
| Do the dashboards load natively? | Yes, in Grafana 12.0.0 and 13.4.1 from Grafana's own downloads. Homebrew's build wasn't tested. |
| Does the app need Xcode? | No. A sample compiled with Apple's command line tools, but wasn't opened. |
| Does the app's identity survive a new build? | Self-signed, yes. Ad hoc, no. |
| Does curl mark downloads as coming from the internet? | No, for a local test file |
| Does stopping `auto_drain.py` stop the drain? | It didn't. Fixed in pull request 2 of the plan. |
| Does the app's Bluetooth permission cover `band.py`? | Yes, also after the app was replaced by a new build |
| Does Tether refuse an unknown host name? | Not by default. It does with `ALLOWED_HOSTS` set, and Grafana does with the setting above. |

Homebrew's package index, checked the same day, lists ready-made Mac packages for `postgresql@16`, `grafana` and `uv` only on Apple Silicon with macOS 15, 26 and 27.

### Not tested

- Whether the Bluetooth permission covers `band.py` on macOS 15 and later.
- Whether a self-signed app that was downloaded opens without a warning, and can be a login item.
- What hourly drains cost the band's battery.
- Any band other than the owner's.

### Docs that disagree with the code

Fixed in pull request 1 of the plan:

- `docs/operations.md` and `.env.example` offer `BAND_STALE_HOURS` and `BAND_HISTORY_DAYS`, but `compose.yaml` doesn't pass them on.
- `api/trends.py` says Strain and steps count today so far. Only active minutes do.
- `scripts/push_ble.sh` says the worker imports the last three days. It imports anything new.
- `Dockerfile` and `grafana/Dockerfile` name the wrong workflow, and `Dockerfile` the wrong image.
