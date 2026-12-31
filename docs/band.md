# Reading the band over Bluetooth (experimental)

WHOOP's API serves scores computed on WHOOP's servers, and only while you have a membership. The band itself stores a record every second: heart rate, R-R intervals, movement, steps, skin temperature, blood oxygen during sleep, and whether you are awake or asleep. This part of the project copies those records over Bluetooth and computes its own nightly and per-minute metrics, using published methods rather than WHOOP's.

It works with a **WHOOP 5.0** band, from a Mac or from Linux (tested on a Raspberry Pi 3B+ with BlueZ 5.55). The protocol was reverse-engineered by other projects, not documented by WHOOP; the decoder comes from [LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0). Expect rough edges. It has been tested on one band, on firmware 50.43.2.0, 50.44.1.0 and 50.41.1.0.

## Safety

The band only receives a short, fixed list of read and transfer commands (`src/tether/band/commands.py`), plus one write: setting its clock to the computer's current time. Configuration, alarms and anything undocumented are refused in code, and a test checks that. The one exception is firmware: an experimental, owner-gated procedure can stage an image and, with a second confirmation, install it. [firmware.md](firmware.md) describes it; nothing else ever sends a firmware command.

## How syncing works, and why it matters

- **Only one device can be connected.** The band keeps a single Bluetooth bond. Pairing a computer removes the phone's bond, so you re-pair in the WHOOP app afterwards.
- **A read can hide data from WHOOP.** The band hands each stored record to whichever device acknowledges it first. A plain drain therefore takes those hours away from the WHOOP app, unless you put the band's sync position back afterwards. That is what `--restore` does, and you should use it while you still use the WHOOP app.

## Daily use

```sh
uv run --group ble python scripts/band.py drain --restore     # band nearby, phone Bluetooth off
```

The capture is saved under `captures/`, which git ignores. It is biometric data; don't commit it. If you skipped days, add `--reread-hours N` to read back further; the sync position is always restored afterwards. `scripts/band.py --help` lists the other commands. `status`, `scan` and `hr` read nothing from the history.

The worker imports new captures every five minutes from `CAPTURES_DIR` (default `./captures`), however late they arrive: it records each file it has imported in `ble_imported_captures`. If the stack runs on another machine, copy the captures there:

```sh
TETHER_HOST=myserver TETHER_CAPTURES=/path/to/captures ./scripts/push_ble.sh
```

`CAPTURES_DIR` also tells `band.py` and `push_ble.sh` where this computer keeps its captures, if you don't want them in the repository.

Then reconnect the band in the WHOOP app.

### What a run leaves behind

Each run's folder holds the raw capture (`notifications.jsonl`: every command sent and every notification received), plus:

- `output.log`: everything the run printed, stdout and stderr, one timestamped line each.
- `diagnostics.json`: every command and its reply code, the transfer states (HISTORY_START, END, COMPLETE), events with battery levels decoded, the band's console text, the storage range before and after, how many history records arrived, and whether the transfer completed or was aborted. For a drain it also has why it stopped, including a timeout.

The diagnosis tells apart a band that **accepted** the history request from one that actually **started a transfer**. A band can answer the request with SUCCESS and then send nothing. `band.py report captures/<run>` prints the same diagnosis for any capture, including ones made before this existed.

When a transfer doesn't start, `transfer_stall` in `diagnostics.json` says what was observed: how long the computer waited after the band accepted, how many pages were pending, whether the history channel stayed silent, and whether the band kept answering other commands. It names no cause. `console_evidence` counts console lines about the certificate, locks, the clock and transfers. Console logs arrive inside history, so they describe earlier sessions, and none arrive when no transfer starts.

`--memfault` also records the band's Memfault diagnostics channel (`fd4b0007`). It only subscribes and sends no command. Each notification is saved twice: in `notifications.jsonl` with everything else, and in `memfault.jsonl` on its own, with its time and length. The bytes are never decoded or read as WHOOP frames. The `memfault` section of `diagnostics.json` groups them into messages by a rule seen on this band, not a published format, so the rule is stated with every result.

If drains report `accepted_but_no_transfer_started`, the band is withholding history. On this band that happened on firmware 50.44.1.0 from mid-December 2026, and was resolved on 17 December by a firmware downgrade to 50.41.1.0, after which a full drain recovered the backlog. [When the band withheld history](history-authorization.md) is the full record.

## If the battery runs flat

When the band's battery runs out, it restarts with its clock at 1 January 2000 and **stores nothing at all** until something sets the clock. Drains still succeed, but bring back no heart rate. The WHOOP app used to set the clock on every connect; without it, set it from the computer:

```sh
uv run --group ble python scripts/band.py clock            # sets it only if it is more than a minute off
uv run --group ble python scripts/band.py clock --check    # only read it
```

`status` and every drain print the band's clock; "no usable time" means it needs setting. Hours before the clock is set are lost: the band never recorded them.

## Automatic drains

An agent on the computer near the band can do the above for you, about once a day: launchd on a Mac, a systemd timer on Linux ([On a Raspberry Pi](#on-a-raspberry-pi-or-other-linux)). It drains when the last good drain was at least 20 hours ago and the band is in range, copies the captures to the server if it runs elsewhere, and tells you through ntfy when something needs you. Most hourly runs do nothing. It sends the band exactly what a manual `drain --restore` sends.

**Switch it on only once you no longer use the WHOOP app.** Every drain takes the band's one bond from the phone, so with the app still in use you would re-pair it every day.

It notifies you when:

- a drain fails, or the captures can't be copied (the copy is retried every hour);
- the band accepts the history request but sends nothing, as 50.44.1.0 did in December (nothing is acknowledged, so nothing is lost yet; the drain is tried again every hour);
- this Mac holds a bond the band has dropped (with the fix: forget the band in System Settings, Bluetooth, then one supervised drain). On Linux this case is not told apart and most likely shows up as "busy or unpaired";
- Bluetooth permission is missing;
- the band's sync position was not put back (sent every time, with the restore command);
- the band hasn't been drained for two days because it was out of range, busy, or every drain stopped part-way.

A drain counts as good only when the band reports it has sent everything. One that stops part-way (a disconnect, silence, a failed write) is copied to the server and tried again an hour later.

The same alert is repeated at most every 20 hours.

Stopping the agent during a drain also stops the drain and disconnects the band. What arrived is kept, and the next run reads the rest. With `restore` on, the sync position is not put back in that case, and you get the alert for it.

### Set up

1. Write `~/Library/Application Support/tether/auto-drain-config.json`:

   ```json
   {"repo": "/path/to/tether", "host": "myserver", "captures": "tether/captures",
    "ntfy_url": "https://ntfy.example/your-topic", "ntfy_token": null, "restore": true}
   ```

   `restore: true` puts the sync position back after each drain, as `--restore` does. Set it to `false` once nothing else syncs from the band. If the stack runs on this computer, leave out `host` and `captures`: nothing is copied. Optional: `captures_dir` (this computer's folder for captures, instead of `captures/` in the repository; the stack's `CAPTURES_DIR` must be the same), `interval_hours` (20), `missing_alert_hours` (48), `alert_repeat_hours` (20), `command_timeout_seconds` (10800: three hours, enough for the band's full three weeks of history; a day takes about 7 minutes).

2. Run one drain by hand with the band nearby, `uv run python scripts/auto_drain.py`, and accept any Bluetooth prompt. Check `~/Library/Logs/tether/auto-drain.log` and `uv run python scripts/auto_drain.py --status`. macOS grants Bluetooth to the program that asks, so if the agent later logs "Bluetooth permission missing", allow the Python it runs (`.venv/bin/python`) in System Settings, Privacy & Security, Bluetooth.

3. Install the agent, filling in the repository and `uv` paths:

   ```sh
   sed -e "s#REPO#$PWD#" -e "s#UV#$(command -v uv)#" scripts/launchd/local.tether.auto-drain.plist \
       > ~/Library/LaunchAgents/local.tether.auto-drain.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.tether.auto-drain.plist
   ```

To drain without waiting until one is due, run `uv run python scripts/auto_drain.py --now`. Only one drain runs at a time, whatever starts it; `--now` says so and exits with code 75 if one is running. While it runs, `drain-progress.json`, next to the state, says how far it has got.

Two more things can be asked for in the same way: `--restore` tries again to put the sync position back after a drain that could not, and `--clock` sets the band's clock if it is wrong, as after a flat battery. `--pair` does the same, but keeps trying for five minutes: start it, then tap the band until it flashes blue.

It runs only while the Mac is awake and you are logged in; asleep, it catches up at the next run. The band keeps about three weeks of history, so a few missed days lose nothing.

### Switch it off

```sh
launchctl bootout gui/$(id -u)/local.tether.auto-drain
rm ~/Library/LaunchAgents/local.tether.auto-drain.plist
```

The state (`auto-drain-state.json`) and configuration stay in `~/Library/Application Support/tether/`; delete them too to start over.

### On a Raspberry Pi, or other Linux

A Pi left next to where the band spends its nights drains it without a Mac being awake. Tested on a Raspberry Pi 3B+ (Raspberry Pi OS Bullseye, BlueZ 5.55, which is bleak's minimum, and its built-in Bluetooth). The bond moves to the Pi, so switch the Mac's agent off first.

1. **A lean environment.** numpy, scipy and pandas have no wheels for 32-bit ARM, and the drain needs none of them: give it only bleak and httpx.

   ```sh
   git clone https://github.com/vmenon04/tether.git ~/tether && cd ~/tether
   uv venv --python 3.12 .venv
   uv pip install --python .venv/bin/python "bleak>=1.0" httpx
   uv pip install --python .venv/bin/python --no-deps -e .
   ```

   Then run everything with `.venv/bin/python scripts/band.py ...` rather than `uv run`, which would try to install the whole project.

2. **Pair once.** BlueZ does not pair on its own when a data channel is first used, as macOS does. Tap the band until it flashes blue, then, with `bluetoothctl` (the band's address is printed by `bluetoothctl devices` after `scan on`):

   ```text
   agent NoInputNoOutput
   default-agent
   scan on
   trust <address>
   connect <address>
   pair <address>
   disconnect <address>
   ```

   **Keep the Pi's Wi-Fi off 2.4 GHz.** On a Pi 3B+, Wi-Fi and Bluetooth share one radio, and 2.4 GHz Wi-Fi traffic made most connections to the band fail with "Software caused connection abort" (`btmon` shows the controller's "Connection Failed to be Established", 0x3E). On 5 GHz, every attempt connected. Use Ethernet or a 5 GHz network. The Pi's Wi-Fi driver picks the access point in firmware and ignores `freq_list`, so pin the 5 GHz access point with `bssid=` in `wpa_supplicant.conf`, and keep a second entry for the same network without it as a fallback (`priority=2` and `priority=1`).

   If the Pi can't hold a 5 GHz connection, set `"pause_wifi": "wlan0"` in the configuration below. Each drain then takes Wi-Fi down for up to 75 seconds while it connects to the band; systemd brings it back even if the drain dies. Your user must be allowed to run `wpa_cli` (the `netdev` group).

   To pair again later, for instance after repeated "busy or unpaired" alerts, start with `bluetoothctl remove <address>`.

3. **The configuration**, in `~/.config/tether/auto-drain-config.json`, as above plus `"python": ".venv/bin/python"` (relative to `repo`):

   ```json
   {"repo": "/home/pi/tether", "python": ".venv/bin/python", "host": "myserver",
    "captures": "tether/captures", "ntfy_url": "https://ntfy.example/your-topic",
    "ntfy_token": null, "restore": false}
   ```

   The Pi needs ssh access to the server for `push_ble.sh`. A key that can only write captures is enough: on the server, prefix its `authorized_keys` line with `command="rrsync -wo /path/to/captures",restrict`, and set `"captures": "."`: rrsync takes paths relative to the folder it allows.

4. **The timer**, as a user unit that runs without a login:

   ```sh
   mkdir -p ~/.config/systemd/user
   cp scripts/systemd/tether-auto-drain.{service,timer} ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now tether-auto-drain.timer
   sudo loginctl enable-linger "$USER"
   ```

   The log is `~/.local/state/tether/auto-drain.log`, next to the state; `.venv/bin/python scripts/auto_drain.py --status` prints the state. To switch it off: `systemctl --user disable --now tether-auto-drain.timer`.

## What it computes

| Table | Contents |
| --- | --- |
| `ble_nights`, `metric_values` | Per night (the measures as rows of `metric_values`, one per metric): the sleep period and the seconds asleep, found with GGIR's published methods (HDCZA and sustained inactivity) on the band's gravity vector, then, over the seconds asleep only: RMSSD (HRV) with ectopic-beat correction (Kubios-style 200 ms threshold against a local median), the share of corrected beats (above 5% is flagged), resting heart rate, respiratory rate from R-R intervals (Count-adv), blood oxygen, skin temperature. |
| `ble_minutes` | Per minute, all day: heart rate, state, activity class, steps, movement, skin temperature. |
| `ble_events` | Every event the band logged: wrist on and off, charging, battery level, boots and more. |
| `ble_wear_days` (view) | Per day: hours the band recorded, and hours it was on the wrist (from the wrist events). |
| `ble_gaps` | Every stretch of two minutes or more with no record, and its cause. |

The Health and All metrics dashboards show them. Data health shows how complete the recordings are, daily wear time, the band's battery level, and every gap in its history with the cause: not worn, charging off the wrist, a pause after the band restarted (entering pairing mode restarts it), the battery ran flat, records missing, or unexplained. The last three mean lost data, and send an ntfy alert when a new one appears. How they compare with WHOOP's is in [whoop-comparison.md](whoop-comparison.md).

The comparison covers one band over a few weeks, so treat it as a sanity check, not a validation.

After a change to the metrics (a new metrics version), the worker recomputes every night from all the captures by itself the first time it starts. To force a full recompute, run `docker compose exec worker tether ble-import --all`.

The detailed protocol notes, with how well each fact is supported, are in `.claude/skills/whoop-ble/SKILL.md`.
