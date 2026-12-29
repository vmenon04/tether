# Tether on a Mac: design

Status: proposal, 2026-12-29. Nothing here is built.

Goal: someone with a WHOOP 5.0 and a Mac installs Tether with one command. The Mac reads the band and runs the server. No Docker, no Raspberry Pi. A menu-bar app shows the numbers.

This replaces the shape in issue #23, which proposed a DMG, an embedded Postgres and no Grafana. The goal there still holds: a second person's Mac shows their nights without help.

How facts are marked:

- **Verified**: read in the code, or run in a spike on this Mac (macOS 14.4.1, Apple Silicon) or against a published index.
- **Assumed**: believed, not checked. Each one that matters has a spike or a test in the plan.

## What the investigation changed

Five findings go against the brief or add to it. They come first because they change decisions.

1. **Homebrew no longer supports every Mac the app could.** Verified in Homebrew's formula index: `postgresql@16`, `grafana` and `uv` have prebuilt Mac packages only for Apple Silicon on macOS 15, 26 and 27. There are none for Intel or for macOS 13 and 14. Homebrew would compile from source there, or refuse. So "macOS 13+" is unworkable with services from Homebrew. Supported: **Apple Silicon, macOS 15 or later**. The owner's own Mac, on 14.4.1, is outside that.
2. **There is no Strain for today.** Verified in migration 0019: Strain for a day is computed only once the next night is stored. `build_home` shows yesterday's. The dropdown must show yesterday's Strain, and can show today's active minutes, which do count the day so far. A Strain for today would be a change to the metric, not to the app.
3. **A former WHOOP member's first drain can be nearly empty.** Verified in `band/drain.py`: a drain reads from the band's sync position, which the WHOOP app has been moving. Older history is still on the band, but only `drain --reread-hours` reaches it, and that asks for a typed confirmation. See [The first drain](#the-first-drain).
4. **A Grafana host variable without a default would break homelab.** Grafana replaces an unset variable with an empty string (Grafana's documentation). The homelab stack runs the `tether-grafana` image with its own environment, so the default must be set in `grafana/Dockerfile`.
5. **Stopping `auto_drain.py` does not stop the drain.** Verified by a spike: after SIGTERM or SIGINT, the process it started keeps running, and would keep the band's connection. An app that can quit needs this fixed first.

## The known gaps, checked

| Gap in the brief | Result |
| --- | --- |
| `Config.host` is required and `run_once` always pushes | Confirmed. A configuration without `host` raises `TypeError`. |
| The datasource hardcodes `db:5432` | Confirmed. The dashboards provider also hardcodes `/etc/grafana/dashboards`, which was not in the list. |
| Nothing creates the user and database natively | Confirmed. |
| No JSON for today's numbers | Confirmed. `build_home` also returns formatted strings ("7 h 12", "2 h ago"), so its raw values have to be kept. |
| Nothing supervises the processes outside Compose | Confirmed. |

More gaps found:

- `auto_drain.py` has no lock. Only launchd or systemd stops two runs from overlapping.
- It has no way to skip the "is it due" check, which "Drain now" needs.
- It always exits 0 once configured, whatever the outcome, and stores the outcome as an English sentence. The app needs a code.
- It gives no progress. The drain's output is collected and thrown away.
- `Config.load` rejects unknown keys, so an older script fails on a newer configuration file.
- `band.py` writes to `captures/` under the current directory. Data would end up inside the program folder.
- `alembic` reads only the process environment, while `Settings` also reads `.env`. A native start has to export the settings.
- `POSTGRES_HOST` defaults to `db`.
- The home page's empty state says to "copy the captures to the server".
- Nothing checks the `Host` header. A spike request with `Host: evil.example` was served. See [Security](#9-security).

## Where the docs and the code disagree

- `docs/operations.md` and `.env.example` say `BAND_STALE_HOURS` and `BAND_HISTORY_DAYS` can be set. `compose.yaml` passes neither to the containers, so on Docker they do nothing.
- The home page uses the default of `band_stale_hours`, not the configured value (`api/home.py`).
- `api/trends.py` lists Strain and steps among totals "whose newest day is still running (today so far, migration 0019)". That migration did this only for active, moderate and vigorous minutes.
- `scripts/push_ble.sh` says the worker imports captures "from the last three days". It imports any it has not imported, however old (`pipeline/importer.py`).
- `Dockerfile` says it is published to `ghcr.io/vmenon04/whoop` by `ci.yml`. It is `ghcr.io/vmenon04/tether`, by `release.yml`. `grafana/Dockerfile` also names `ci.yml`.

These are small fixes, in slice 1 of the plan.

## 1. The user's journey

### Finding it

The README gets a "On a Mac" section above the Docker quick start:

```sh
curl -fsSL https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh | bash
```

It is taken from the release, not from `main`, so the script always matches the version it installs. For a few minutes after a release the file may not be uploaded yet, and curl reports a 404.

The section states the limits before the command:

- WHOOP 5.0 only. Apple Silicon and macOS 15 or later.
- The band pairs with one device. Pairing the Mac unpairs the phone.
- On firmware 50.44.1.0, one band stopped handing over its history. Tether can't fix that from the app ([record](../history-authorization.md)).
- The numbers have been compared with WHOOP's for one person. Not medical advice.
- Everything stays on this Mac.

### Installing

The script reads answers from `/dev/tty`, because its own input is the script. It prints what it will do, then asks once before changing anything.

| Step | They see | Can fail | Message and next step |
| --- | --- | --- | --- |
| Check the Mac | "Apple Silicon, macOS 26.1: supported" | Intel, or macOS 14 or older | "Tether needs an Apple Silicon Mac on macOS 15 or later. Homebrew no longer provides Postgres for this one. You can use the Docker install: <link>." Stops. |
| Check space | "12 GB free" | Under 5 GB | "Tether needs about 5 GB free; this Mac has 3 GB. Free some space and run this again." Stops. |
| Find Homebrew | "Homebrew: found" | Not installed | "Tether needs Homebrew. Install it from https://brew.sh, then run this again." Stops. |
| Find an earlier install | nothing | See [Conflicts](#4-conflicts) | See there. |
| Ask the questions | Below | | |
| Install packages | "Installing postgresql@16, grafana, uv" | Network, or Homebrew itself | "Homebrew could not install grafana. Its message is above. Fix that and run this again; nothing else was changed." |
| Download Tether | "Tether 0.22.0" | Network, checksum | "The download did not match its checksum, so it was not installed. Run this again." |
| Python packages | "Installing Python packages" | Network | "uv could not install the Python packages. See <log>. Run this again to continue." |
| Database | "Database ready" | Postgres won't start | "Postgres did not start. See ~/Library/Logs/tether/postgres.log, or run `tether-mac status`." |
| Services | "Server ready at http://localhost:8000" | A port is taken | Picks the next free port and says so. Not an error. |
| App | "Opening Tether. Look for the ring in the menu bar." | | |

It doesn't install Homebrew itself. That needs an administrator password, and a script should not ask for one through a pipe.

Every step can be repeated. Running the command again continues a failed install, repairs a broken one, or updates an old one.

The questions, each with a default:

1. "Your time zone is Europe/London. Is that right? [Y/n]" It is read from the Mac and sets `LOCAL_TIMEZONE`.
2. "Your age, to estimate your maximum heart rate (Enter to skip):" It sets `HR_MAX_ESTIMATE` to 208 - 0.7 x age. Only the result is stored. Skipped: the band's own highest reading is used, and Strain reads high until a hard workout.
3. "Do you still use the WHOOP app with this band? [y/N]" See [section 7](#7-people-still-on-the-whoop-app).

Alerts are Mac notifications from the app. ntfy stays available through the settings file, and the installer doesn't ask about it.

### Pairing

Pairing happens in the app, not in Terminal, so that the Bluetooth prompt names Tether. The app opens a setup window with one step per screen.

| Step | They see | Can fail | Message and next step |
| --- | --- | --- | --- |
| Bluetooth | "Tether needs Bluetooth to read your band." Then the macOS prompt. | They refuse | "Bluetooth is off for Tether. Turn it on in System Settings, Privacy & Security, Bluetooth." Button: Open Settings. |
| Free the band | "On your phone, close the WHOOP app and turn Bluetooth off. The band talks to one device at a time." | | |
| Pairing mode | "Tap the band firmly, several times, until its light flashes blue. Then press Pair." | Not found | "No band found. Is the phone's Bluetooth off? Tap until the light flashes blue and try again straight away." Button: Try again. |
| macOS pairing | "Accept the pairing request if macOS shows one." | The band drops the connection | "The band didn't accept this Mac. It must be flashing blue. Tap it again, then press Try again." |
| | | The Mac holds an old bond | "This Mac remembers an old pairing. In System Settings, Bluetooth, choose WHOOP, then Forget This Device. Then try again." Button: Open Settings. |
| Done | "Paired. Band battery 64%." | The band's clock is wrong | "The band's clock is not set, so it isn't recording. Set it now?" Runs the existing `band.py clock`. |

The step runs `band.py status --gap 0 --no-prompt`. It already pairs, says hello and reads the battery and history range. It sends nothing new.

Pairing mode restarts the band, and it can stop recording for 10 to 70 minutes. The page says so, because the first evening will show a gap.

### The first drain

The app says how much there is and how long it takes: "About 9 days to read. This takes about an hour. Keep the Mac awake and the band near it." The estimate comes from the history range and the measured rate, about 6.5 minutes for a day of history. A full band, three weeks, takes about two and a half hours.

Then a progress line: "Read 2.2 MB, 9 minutes". Closing the window doesn't stop it.

| Can fail | Message and next step |
| --- | --- |
| The Mac sleeps, or the band goes out of range | "The band disconnected. Everything read so far is saved. Tether will continue within the hour, or press Drain now." |
| The band accepts the request and sends nothing | "The band sent no history. Nothing was lost. This has happened on firmware 50.44.1.0, and Tether can't fix it from here." Link to the record. |
| Nothing to read | "Your band had only 3 hours to hand over, because the WHOOP app already took the rest." Then the offer below. |

The last case is the likely one for anyone who stopped using the WHOOP app recently. The band still holds about three weeks. The app offers it once: "Read the older history too? This moves the band's sync position back, reads forward, and puts it back. Type reread to go ahead."

It runs the existing `band.py drain --reread-hours N` and passes on what the person typed. No new command is sent, and the consent stays typed and supervised. The whoop-ble skill says rewinds need the owner's approval, so this is [open question 3](#12-open-questions). Without it, the first Recovery takes six nights.

### The first view

The worker looks for captures every five minutes, so the page can take that long to fill. Until then the app says "Working out your nights. This takes a few minutes."

A new user's page has holes, and each needs a reason:

| Missing | Shown |
| --- | --- |
| No night yet | "Wear the band tonight. Your first night appears after the next drain." |
| Recovery | "Needs 5 earlier nights" |
| Strain | "Appears after your next night" |

### Every day

They wear the band. The app drains it when it is near. The menu bar shows last night's number. Nothing needs pressing.

### Alerts

One dot in the menu bar and one Mac notification. The same alert repeats at most every 20 hours, as today. The table is in [section 6](#what-the-dot-means).

### Updating

The dropdown has "Check for updates", and the command is `tether-mac update`.

They see: "Updating 0.22.0 to 0.23.0. Backing up. Updating the database. Restarting. Done." If it fails: "The update failed and 0.22.0 is running again. Your data is unchanged. Details: <log>."

### Uninstalling

`tether-mac uninstall` asks one question: "Keep your data? [Y/n]".

- **Keep.** Removes the services, the app, the program and the CLI. Leaves captures, the database and settings. Prints where they are and their size. Installing again picks them up.
- **Delete.** "This deletes 41 nights and all band recordings. The band keeps only about three weeks, so older nights can't be read again. Type delete to go ahead."

Both leave Homebrew's packages alone, since other things may use them, and print the command that removes them. Both remind the person to choose Forget This Device in Bluetooth settings. Nothing in Tether can remove a bond.

## 2. Components and process model

| Piece | Started by | Restarted by |
| --- | --- | --- |
| Postgres 16, Tether's own cluster | launchd, `local.tether.postgres` | launchd |
| `api` (uvicorn) | launchd, `local.tether.api` | launchd |
| `worker` | launchd, `local.tether.worker` | launchd |
| Grafana | launchd, `local.tether.grafana` | launchd |
| Tether.app | Login item | Nothing. See below. |
| `auto_drain.py`, then `band.py` | Tether.app | The next scheduled run |

These are user agents, not system daemons. They need no administrator rights, and they run while the person is logged in.

**Tether runs its own Postgres cluster.** It doesn't use `brew services` or Homebrew's default cluster. It uses Homebrew's program files with its own data folder, and listens on a Unix socket only. Verified by a spike with a folder name containing a space, as in "Application Support": `initdb`, all migrations, `setup-db`, the api, the worker and Grafana 12.0.0 all worked over the socket, with no TCP port open. This removes every conflict on 5432 and keeps other accounts out.

**Startup order.** launchd has no dependencies between agents, so each one waits for itself. `api` and `worker` start through a small launcher:

1. Read the settings file into the environment.
2. Wait up to 60 seconds for Postgres. If it isn't there, exit 1, and launchd tries again.
3. Take a lock file. If the database is behind the code, run `alembic upgrade head` and `tether setup-db`. Release it.
4. Replace itself with uvicorn or the worker.

Whichever starts first migrates, and the other waits. So migrations always come before the api, on every start, as with the `migrate` container. Grafana needs no order: its queries fail until the database is up, then work.

What happens when something stops:

| Event | Result |
| --- | --- |
| Postgres dies | launchd restarts it. Pages give errors meanwhile. The api recovers without a restart (verified). |
| api or worker dies | launchd restarts it, at most every 10 seconds. |
| Grafana dies | The same. Only the detailed dashboards are affected. |
| The app quits or crashes | The server keeps running, but nothing drains. The band keeps about three weeks. `tether-mac status` says so. |
| The app quits during a drain | It must stop the drain cleanly first. This needs slice 2. |
| The Mac sleeps during a drain | The band disconnects. What arrived is on disk, and the rest is still on the band. |
| The Mac sleeps otherwise | Nothing is lost. The app checks 30 seconds after waking. |
| Restart | Everything returns at login. With FileVault, that means after the password. |
| Homebrew upgrades Postgres or Grafana | The running one continues on the old files, and may fail if Homebrew deletes them. launchd then starts the new one. |

The app holds off idle sleep during a drain. It can't stop sleep when the lid closes.

One existing alert is weaker on a Mac. The worker repeats "band not drained" only in the hour of 12:00 local time (`health.should_alert`). A Mac asleep then skips that day's reminder. The app's own warning covers it.

## 3. File layout

Automatic drains already use `~/Library/Application Support/tether`, so everything goes there.

```text
~/Library/Application Support/tether/     mode 0700
  releases/0.22.0/                        the release's source, with its .venv
  current -> releases/0.22.0
  captures/                               the band's raw recordings
  postgres/                               the database
  run/                                    its socket, mode 0700
  grafana/                                Grafana's own state
  backups/
  tether.env                              settings and passwords, mode 0600
  install.json                            version, ports and URLs, for the app
  auto-drain-config.json                  as today
  auto-drain-state.json                   as today
  drain.lock
  drain-progress.json
~/Library/Logs/tether/                    one log per service, and auto-drain.log
~/Library/LaunchAgents/local.tether.*.plist
~/Applications/Tether.app
~/.local/bin/tether-mac
```

- **A release download, not a git checkout.** Two versions can sit side by side, so an update can go back. It needs no git, and nobody ends up on an unreleased commit. uv shares package files between the two, so the second is cheap (assumed).
- **Captures are the original.** The worker rebuilds the database from them, on a new install or with a new metrics version. So they stay outside `releases/`, and are the one folder that must be backed up. Time Machine covers it.
- `band.py` has to write there. It would read `CAPTURES_DIR`, the name the worker already uses. Unset, it writes to `captures/` as now.
- **Passwords never go into the plists**, which other accounts may be able to read.
- **Logs** need a limit. launchd doesn't rotate them. The launcher truncates a log over 10 MB when it starts.
- A Mac limits socket paths to 104 bytes. This one fits for account names up to 42 characters.

Captures grow. 71 captures from six weeks take 1.2 GB on the owner's Mac, some of them repeated reads. Nothing removes old ones. A year may be about 10 GB (estimate). Compressing old captures is later work.

## 4. Conflicts

| Found | What the installer does |
| --- | --- |
| Something on 5432, or a Homebrew Postgres | Nothing. Tether uses its own cluster and no port. The existing one is never touched. |
| Something on 8000 or 3001 | Takes the next free port, saves it in `install.json`, and prints the address. The app reads it from there. |
| Something takes the port later | The api can't start. `tether-mac status` names the program using it, and says to run the install command again, which picks a new port. |
| Docker Tether on this Mac | Both can run, on different ports. It says: "Tether is already running in Docker on port 8000. This install will be separate and start empty. To bring your nights over, give the path to its captures folder." Copying the captures rebuilds the nights. A WHOOP archive isn't in the captures and isn't moved. |
| An existing `auto-drain-config.json` with a `host` | Stops: "This Mac already drains to myserver. Installing here would replace that." It continues only with `--replace-drain`, and keeps a copy of the file. |
| The `local.tether.auto-drain` agent | Asks to remove it. Two schedules must not share one band. |
| Another computer drains this band | Can't be detected. Setup says: "If a Raspberry Pi or another computer drains this band, pairing this Mac unpairs it." |
| No Homebrew | Stops, with the link. |
| Intel, or macOS 14 or older | Stops, with the link to the Docker install. |

Intel needs a word more. The Python packages do have Intel wheels (verified in `uv.lock`), so only Postgres and Grafana stand in the way. Homebrew says it will stop running on Intel in or after September 2027 ([Homebrew 5.0.0](https://brew.sh/2025/11/12/homebrew-5.0.0)). It isn't worth supporting.

## 5. Bluetooth permission

macOS gives Bluetooth permission to a program, not to a person. When a program starts another, macOS decides which of them is responsible, and checks that one's permission.

**The design needs this to hold:** `band.py`, started by `auto_drain.py`, started by Tether.app, is covered by Tether's permission. **This is unverified.** Three things point different ways:

- Children usually inherit their parent app's responsibility ([Qt's account](https://www.qt.io/blog/the-curious-case-of-the-responsible-process)). It is why band.py run in Terminal asks for Terminal today.
- A developer reports a Python child of a Swift app losing other permissions ([Apple forum](https://developer.apple.com/forums/thread/805245)).
- `auto_drain.py` starts its child in a new session. Whether that matters is unknown.

### Proposed spike

Half a day, by a person at a Mac, before any app work. It needs clicks on system prompts and a band in range, so it was not done here. It uses `band.py scan`, which sends nothing to the band.

1. Build a small Tether.app with `NSBluetoothAlwaysUsageDescription`, signed with a self-signed certificate. A button runs `.venv/bin/python scripts/auto_drain.py`, set up so it only scans.
2. On a Mac or account that never gave Python this permission, press the button.
3. **Pass:** the prompt says Tether, the scan finds the band, and System Settings lists Tether and not Python.
4. Quit, reopen from the login item, and scan again. Expect no prompt.
5. Install a second build with the same certificate. Expect no prompt.
6. Repeat step 5 with an ad hoc signature. Expect a prompt, or a silent refusal.
7. Repeat on macOS 15 and the newest release.

The macOS log for `com.apple.TCC` names the responsible process, which settles any doubt.

If it fails, in order of preference:

1. Start Python directly from the app, without the new session, if that turns out to be the cause.
2. Put Python inside the app bundle, signed with the same certificate.
3. Go back to launchd running Python, and let the permission say Python. It works today, and only looks worse.

Rewriting the Bluetooth code in Swift is not an option. It would put a second program in charge of what is sent to the band.

### Signing and updates

macOS remembers the permission together with the app's signing requirement. Verified by a spike, building twice each way:

| Signature | Requirement | Across builds |
| --- | --- | --- |
| Ad hoc | The hash of that exact build | Changes every time |
| Self-signed | The app's identifier and the certificate's hash | Stays the same |

So an ad hoc app would very likely lose its permission on every update. Apple's engineers [describe the same problem](https://developer.apple.com/forums/thread/795739) for screen recording. That a self-signed requirement keeps the permission is assumed, and is step 5 of the spike.

**Recommendation: one self-signed certificate, used by CI for every release.**

- Made once, valid for 20 years. The key goes in a GitHub Actions secret available only to release jobs, with an offline copy.
- CI fails if the built app's requirement differs from the one recorded in the repo.
- If the key is lost, everyone grants permission once more. If it leaks, someone could sign an app that macOS takes for Tether, so it would be replaced.

The certificate gives a stable identity and nothing else. macOS doesn't trust it, and its security check still rejects the app (verified with `spctl`). The app opens because curl doesn't mark files as downloaded (verified: no quarantine attribute), so the check isn't made. That a current macOS then opens it without complaint is assumed, and part of the spike. The same zip downloaded in a browser would be blocked, so the docs never suggest that.

The alternative is the Apple Developer Program at $99 a year. It would remove these doubts, and is the way out if the spike goes badly.

## 6. The app

### Layout

```text
macapp/
  Package.swift
  Sources/TetherCore/     reading the API and files, the dot, the schedule. No UI.
  Sources/Tether/         the menu bar, windows and process handling
  Tests/TetherCoreTests/
  Info.plist
  build.sh                builds and signs Tether.app
```

Swift Package Manager, with no Xcode project. A spike with `MenuBarExtra`, `WKWebView`, CoreBluetooth and the login-item API compiled for macOS 13 with only Apple's command line tools, in under a minute.

### Finding the install

It reads `install.json` in the fixed folder: version, api URL, Grafana URL, and the path to `current`. If it's missing: "Tether's server isn't installed", with the command to copy. There is no path setting.

### What it shows

- **Menu bar:** a ring, one number, and a dot when something needs attention.
- **Dropdown:** last night's sleep, HRV, resting heart rate and Recovery. Yesterday's Strain. Active minutes today. Last drain, newest data, band battery. Warnings. "Drain now", "Open Tether", "Check for updates", "Quit".
- **Window:** the home and trends pages in a web view that stays on Tether's own address. Other links, Grafana included, open in the browser.

Numbers are as old as the last drain. If the newest night isn't last night, the menu bar shows a dash, not an old number, and the dropdown gives the date.

### `GET /api/today`

`build_home` already fetches these values and then formats them. It keeps the raw ones as well, and this endpoint returns them. No new query for a metric, and no new calculation.

```json
{
  "schema": 1,
  "version": "0.22.0",
  "generated_at": "2026-12-29T09:12:04Z",
  "day": "2026-12-29",
  "is_today": true,
  "night": {
    "asleep_hours": 7.2,
    "hrv_ms": 62.0,
    "resting_hr_bpm": 51.0,
    "recovery": 71.0
  },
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

| Field | Rule |
| --- | --- |
| `schema` | Goes up only when a field is removed or changes meaning. New fields don't change it. |
| `version` | The server's version, to notice a mismatch. |
| `day` | The wake date of the newest night. `null` before the first. |
| `is_today` | Whether `day` is today in `LOCAL_TIMEZONE`. |
| `recovery` | The percentile the home page shows, 0 to 100, not the stored z-score. |
| `tones` | `good`, `fair`, `low` or `none`, from the home page's rules. The app has no thresholds of its own. |
| `stale` | From `band_stale_hours` as configured. |
| Any number | `null` when there is no value. Never 0, never a string. |

- No data gives 200 with `day` and every number `null`. A database that's down gives 503 and `{"status": "unavailable"}`.
- Times are UTC. Responses carry `Cache-Control: no-store`.
- Last drain is not here. The api reads only the database, and the drain's state is a file on the Mac, which the app reads itself.
- It works on the Docker install too, behind the same login as the pages.

The app asks every five minutes, when the dropdown opens, after a drain, and after waking.

### What the dot means

One dot, one meaning: something needs the person. The first matching row gives the message. All of them are listed in the dropdown.

| Condition | Message | Action |
| --- | --- | --- |
| Sync position not put back | "Don't open the WHOOP app yet. The band's sync position wasn't restored." | Restore (`band.py restore`) |
| Bluetooth permission missing | "Bluetooth is off for Tether." | Open Settings |
| Old bond | "This Mac remembers an old pairing. Forget WHOOP in Bluetooth settings, then pair again." | Open Settings, Pair |
| No history sent | "The band sent no history. Nothing is lost yet." | Read more |
| Server not answering for 2 minutes | "Tether's server isn't running." | Restart it |
| Drained lately, but no new data for 12 hours | "The band has recorded nothing since Tuesday 22:10. If you were wearing it, its battery may have run flat and its clock needs setting." | Check the clock (`band.py clock`) |
| No good drain for 48 hours | "Not drained for 2 days. Bring the band near this Mac." | Drain now |
| Band battery at 15% or less | "Band battery 12%." | None |
| App and server versions differ | "Restart Tether to finish updating." | Restart |

The clock row matters more than it looks. After a flat battery the band stores nothing until its clock is set, while drains still succeed. It cost the owner four days in December. Automatic drains don't set the clock. The action runs an existing command when the person presses it.

A single failed drain, or a band that's out of range, shows no dot. It is normal.

### The schedule and "Drain now"

The app checks every ten minutes, on waking, and on opening. It runs `scripts/auto_drain.py`, which still decides whether a drain is due. The app never decides that itself.

`auto_drain.py` gains:

- **A lock**, held for the whole run on `drain.lock`. A second run exits at once with "a drain is already running". `tether-mac update` takes the same lock.
- **`--now`**, which skips the check for being due, and nothing else.
- **Progress**, written to `drain-progress.json` from the drain's own output.
- **`last_outcome_code`** in the state file, such as `stale_bond`, next to the sentence.
- **Clean stopping.** SIGTERM or SIGINT interrupts the drain, waits, and saves the state.

If a drain is running, "Drain now" isn't sent. The button reads "Draining, 9 minutes" and offers "Stop". If the lock is lost by a race, the app shows the running drain, not an error.

How often: the default in the code is about once a day. The owner's Pi drains hourly. On a Mac, hourly means this morning's numbers are there soon after waking, so the installer sets `interval_hours` to 1, but only with `restore` off. With `restore` on, each drain starts again from the same place, so it reads the whole backlog every time. The cost to the band's battery hasn't been measured.

### Launch at login

`SMAppService.mainApp`, macOS's own login item, with a switch in the dropdown. The person can also turn it off in System Settings, and the app shows the real state. Whether it accepts a self-signed app is assumed, and goes in the spike. If not, a launch agent opens the app at login.

A login item isn't restarted after a crash. That's acceptable: the band keeps three weeks, and the api and worker don't depend on the app.

## 7. People still on the WHOOP app

The band keeps one bond. So every drain costs these people a full round: phone Bluetooth off, Forget This Device on the Mac, pairing mode, drain, then pair the phone again.

If they answer yes to question 3:

- `restore` is on, so WHOOP still gets the history.
- Automatic drains are off. The app reads this from its own settings, not from `auto-drain-config.json`, which rejects unknown keys.
- "Drain now" opens the pairing steps, and ends with "Now turn your phone's Bluetooth on and pair the band in the WHOOP app."
- Warnings about missing drains are off.

Setup explains it before the choice:

> Your band can be paired with one device. While you use the WHOOP app, that is your phone. Each time Tether reads the band, the phone loses it, and you pair again in the WHOOP app afterwards. Tether puts the band's sync position back, so WHOOP still gets your data.
>
> Most people use Tether this way only to try it out. When you stop using the WHOOP app, turn on automatic drains here.

Turning on automatic drains later asks: "Have you stopped using the WHOOP app? From now on WHOOP will not receive your data." Then `restore` goes off.

The app never suggests the WHOOP app as a repair. It may also update the band's firmware, and one band stopped handing over history on a newer version.

Firmware commands are not in the app or the CLI, and no message mentions them. The band commands they may run are a fixed list: `scan`, `status`, `clock`, `drain` and `restore`. A test pins it.

## 8. Updates

`tether-mac update`, or the same thing from the dropdown:

1. Find the newest release. Stop if it's this one.
2. Download the source and app, and check them against the release's `SHA256SUMS`.
3. Build the new environment in `releases/<new>`. The old version is still running.
4. Take the drain lock. If a drain is running, wait, and say so.
5. Stop `api` and `worker`. Write a `pg_dump` to `backups/`, and keep the last five.
6. Point `current` at the new version. Rewrite the plists. Migrate.
7. Start the services. Wait for `/api/today` to answer with the new version.
8. Replace the app and open it.
9. Keep the previous release and delete older ones.

If step 6 or 7 fails, `current` goes back, the dump is restored if a migration ran, and the old version starts.

**No automatic updates at first.** The app checks only when asked, because a check tells GitHub this Mac's address, and the promise is that nothing leaves it.

**Version skew.** The app and server come from the same release, but the app can be running while the server changes. A higher `schema` than the app knows shows "Restart Tether to finish updating". Unknown fields are ignored.

**A new metrics version** recomputes every night from the captures when the worker starts. That exists today. It takes a while with a long history, and the app says "Recalculating your nights".

**Homebrew.** `brew upgrade` can move Grafana and Postgres at any time. Postgres 16 stays on 16. Grafana doesn't stay: Homebrew has 13.4.1 while the image is pinned to 12.0.0. In a spike, 13.4.1 loaded the three dashboards and answered a query. The panels weren't looked at, so slice 9 needs a person to open each one. The spike used Grafana's own download, not Homebrew's build.

**Postgres major versions.** Homebrew plans to deprecate `postgresql@16` on 2028-11-09 and disable it a year later (verified in its index). The move is a release of its own: install the new package, dump, create a new cluster beside the old one, restore, check the number of nights, switch, and keep the old folder until the next update. If the dump fails, the captures can rebuild it.

## 9. Security

**On the network.** The api and Grafana listen on 127.0.0.1. Grafana lets anyone who reaches it view, as in Compose, and editing needs the admin password. Postgres has no port at all. The Dockerfile's `--host 0.0.0.0` and `--forwarded-allow-ips "*"` must not be copied to the native start.

**Websites the person visits.** This is new on a Mac with a browser. A hostile site can point its own name at 127.0.0.1 and then read local pages as if they were its own (DNS rebinding). Tether answers any `Host` header today (verified), so it's exposed. Behind Cloudflare Access it isn't. The fix is an optional `ALLOWED_HOSTS` setting, `localhost,127.0.0.1` on a Mac, and unset on Docker. Grafana has its own setting for this, `GF_SERVER_ENFORCE_DOMAIN`. In the spike it redirected an unknown host to `localhost` and didn't serve it. This should ship before the installer does.

**Other accounts on the same Mac.** They can't read the files or the database: the folder is 0700 and the socket is inside it. They **can** open `http://localhost:8000` and Grafana while the owner is logged in, and see the health data. A port on 127.0.0.1 belongs to the whole Mac. Closing this needs a secret between the app and the api, which is a login of a kind, and rule 5 says the app has none. Recommendation: accept it and say so in the README. See [open question 7](#12-open-questions).

**Programs running as the same person** can read everything. So can anything else on their account. Out of scope.

**Passwords.** The installer makes three, with `openssl rand -hex 24`: the database, Grafana's database role, and Grafana's admin. They live in `tether.env`, mode 0600. They aren't printed, logged or passed as command arguments. The Keychain would hold them better, but the background services would then depend on it being unlocked.

**The installer.** `curl | bash` trusts GitHub and this repository's owner. The checksums come from the same place, so they catch a broken download and not a stolen account. The script is short, and the README links to it.

**The data.** FileVault protects it at rest. The installer mentions it if it's off.

## 10. Testing

### In CI, no band

| What | Where |
| --- | --- |
| Optional host, lock, `--now`, stopping, state codes | The existing Linux job, extending `tests/test_autodrain.py` and `tests/test_auto_drain_script.py` |
| `/api/today`: values, nulls, stale, 503, same numbers as the home page | The existing Linux job, with Postgres |
| Grafana variables: Compose and image defaults resolve to today's values | The existing Linux job |
| `tether-mac`: plists, settings, ports, update and rollback order | The existing Linux job, with a fake command runner |
| `tests/test_architecture.py`: a rule for the new `mac` part | The existing Linux job |
| Swift tests: reading `/api/today`, the dot's order, the schedule | A macOS runner |
| App build, signature and requirement | A macOS runner |
| Install, status, update from the previous release, uninstall both ways | A macOS runner |

The api test and the Swift tests read the same sample JSON files, so the two sides can't drift apart.

The main test suite can't run on a macOS runner, since it starts Postgres in Docker. It doesn't need to.

GitHub's macOS runners aren't clean. They come with Homebrew and other packages, and have no Bluetooth. So the install job can't prove the "no Homebrew" path or the permission prompt. Whether launchd agents work in a runner's session is assumed.

The new macOS job isn't a required check at first. It runs when `macapp/` or the installer changes, and a required check that is skipped would block merging.

### With `tests/fake_band.py`

The fake band replaces bleak and runs the real `band.py`. It can cover the setup steps' exit codes and messages, progress output, a stop during a drain, writing to `CAPTURES_DIR`, a band that sends nothing, and a failed restore. It can also check that `--now` sends exactly the same bytes as a scheduled drain. It can't cover macOS permission, bonds or real timing.

### With a real band and a person

- The permission spike.
- Pairing from new, and an old bond.
- A long first drain, a closed lid during it, and quitting the app during it.
- An update, then a drain with no new prompt.
- A whole install on a Mac that has never seen Tether.
- A second band. Everything so far is known from one.

## 11. Plan

Each slice is one pull request that leaves `main` working. The Docker and homelab installs must behave the same after every one.

**Phase A: groundwork.** Useful without the app.

| # | Title | Contains |
| --- | --- | --- |
| 1 | `docs: correct settings and image names that no longer match the code` | The disagreements above. Passes the two `BAND_*` settings through Compose. |
| 2 | `fix(band): stop the drain when the automatic drain is stopped` | Signal handling. Also helps the Pi. |
| 3 | `feat(band): make the server optional for automatic drains` | `host` may be absent: no push, no pending copy. Unknown keys are ignored with a warning. `CAPTURES_DIR` for `band.py`. |
| 4 | `feat(band): add a lock, --now and progress to automatic drains` | The rest of what the app needs. |
| 5 | `feat: let Grafana's database and dashboard paths be configured` | Two variables, with today's values as defaults in `compose.yaml` **and** `grafana/Dockerfile`. |
| 6 | `feat(today-page): serve today's numbers as JSON` | `/api/today`, and the home page using the configured stale limit. |
| 7 | `feat: refuse requests for unknown hosts when configured` | `ALLOWED_HOSTS`, unset by default. |

**Gate 1: the permission spike.** Its result goes into section 5. If it fails, section 5's fallbacks are chosen before phase C. Phase B doesn't depend on it.

**Phase B: the native server.** Usable from Terminal at the end.

| # | Title | Contains |
| --- | --- | --- |
| 8 | `feat(mac-app): run Tether's services natively under launchd` | A new `tether.mac` part, standard library only: settings, own Postgres cluster, launcher, plists, `tether-mac status`. |
| 9 | `feat(mac-app): install Tether on a Mac with one command` | `scripts/install_mac.sh`, uninstall, and the macOS install job. Not in the README yet. |
| 10 | `feat(mac-app): update a Mac install and roll back on failure` | `tether-mac update`. |

**Phase C: the app.**

| # | Title | Contains |
| --- | --- | --- |
| 11 | `feat(mac-app): add the menu-bar app` | `macapp/`, the menu bar, dropdown and window. Read-only. Needs approved screenshots. |
| 12 | `ci: build and sign Tether.app for each release` | The certificate, the zip and checksums. The job must not delay the images. |
| 13 | `feat(mac-app): drain the band from the app` | The schedule, "Drain now", the dot, notifications, login item. |
| 14 | `feat(mac-app): add first-run setup and pairing` | The setup window, first drain, and the WHOOP app question. |

**Gate 2: a second person.** They install it on their own Mac, with their own band, without help. This is issue #23's test, and the first evidence that any of this works on another band.

**Phase D: opening it up.**

| # | Title | Contains |
| --- | --- | --- |
| 15 | `docs: add the Mac install to the README` | The section above, a user guide, and changes to `architecture.md` and `operations.md`. After the privacy page (#40). |

## 12. Open questions

| # | Question | Recommendation |
| --- | --- | --- |
| 1 | Is Apple Silicon on macOS 15 or later enough? | **Yes.** Homebrew decides it. The other way is to download Grafana and a Postgres build directly, which means tracking their security fixes ourselves. Your own Mac needs an update before you can run this. |
| 2 | Is "still uses the WHOOP app" supported? | **As a trial, not as a daily mode.** Restore on, automatic drains off, as in section 7. |
| 3 | May setup offer a re-read of older history, with the typed confirmation? | **Yes, once, in setup only.** Otherwise most new users start with an empty page. It sends only what `--reread-hours` sends today. It is your call under the whoop-ble rules. |
| 4 | Which number does the menu bar show? | **Recovery**, as the ring and the number. It has a fixed scale, changes daily, and has a good, fair and low. The cost: a dash for the first nights. Hours asleep is the alternative, and works from night one. |
| 5 | "Today's Strain" doesn't exist. What instead? | **Yesterday's Strain and today's active minutes.** Both are already computed. |
| 6 | What is the CLI called? | **`tether-mac`.** `tether` is already the server's command, and has different jobs. |
| 7 | Can other accounts on the same Mac see the pages? | **Accept it for now, and say so.** Revisit if a user shares their Mac. |
| 8 | Swift or Python (rumps) for the app? | **Swift.** See below. |
| 9 | How often does it drain? | **Hourly without the WHOOP app.** Measure the band's battery over a week first. |
| 10 | Grafana from Homebrew, or a pinned download? | **Homebrew, as decided.** But its version moves on its own, and the image's doesn't. If a Grafana release breaks the dashboards, switch to the pinned download, which also runs natively (verified with 12.0.0). |
| 11 | Does the app check for updates itself? | **Not at first.** Only when asked. |
| 12 | Do Recovery and Strain get their own names first (#39)? | **Yes, before phase D.** It's easier before other people learn the names. |
| 13 | A firmware that withholds history can't be fixed from the app. Is that acceptable for other people? | **Yes, if the README says it before the install command.** Test a second band before phase D. |

**Swift or rumps.**

| | Swift | Python with rumps |
| --- | --- | --- |
| Bluetooth permission | Belongs to a real app with its own identity | Belongs to Python, unless it's packed into an app. That is the problem the app exists to solve. |
| Window and login item | Built in | Needs more libraries |
| Size | A small program (the spike's was 71 KB) | A whole Python inside the app, or a dependency on the installed one |
| When Python breaks | The app still runs, and can say so | The app breaks too |
| Cost | A second language, a macOS CI job, and tests in two places | One language, and tests in the existing suite |

Swift's cost stays small only while the app is thin: no metric, no threshold and no band command of its own.

## Spikes run for this document

All were temporary and have been deleted. None touched the band, the owner's data or the existing Postgres.

| Question | Result |
| --- | --- |
| Can Tether use Postgres over a socket, in a path with a space? | Yes: migrations, `setup-db`, api, worker and Grafana, with Homebrew's 16.9. |
| Does the api recover when Postgres restarts? | Yes. 503 while it was down, 200 after. |
| Does Grafana run natively with the repo's dashboards? | Yes, 12.0.0 and 13.4.1, over the socket, once the two paths are variables. Dashboards loaded and a query ran. Panels weren't checked by eye. |
| Does the app's shape build without Xcode? | Yes, for macOS 13 and later. Compiled only, never opened. |
| Does the signature change between builds? | Ad hoc, yes. Self-signed, no. |
| Does curl mark a download as quarantined? | No. Tested on 14.4.1 with a local file. |
| Does stopping `auto_drain.py` stop its child? | No, for SIGTERM and SIGINT. |
| Is the `Host` header checked? | No. |

Not run: the Bluetooth permission spike, opening the app, the login item, and Homebrew's own Grafana package.
